"""Carry the approved Lark requests (table 37) that reach the first ERP month into `VET HR Request`.

The Lark Approval forms close on 2026-12-31; requests approved there for days of January 2027 or later (a Tet leave in
February, a maternity leave) must still reach the ERP workday count. A request that ended before 2027-01-01 stays in the
Base. One record per Lark request, found again by its legacy key, so a second run changes nothing:

    bench --site <site> execute vet_hrm.requests.lark_carry_over.run \
        --kwargs '{"dump_dir": "...", "report_path": "...", "apply": 1, "confirm": "<site>"}'

A dry-run (the default) rolls everything back, and so does an apply that fails part way. The report holds counts and
Lark record ids only: no name, reason or amount. A row ERP refuses (a type that may not use annual leave, an end before
its start, no dates) is skipped and listed under `skipped` with its Lark record id and the reason; the rest is carried.

ERP opens with the closing 2026 leave balance, so the Base deducted none of this leave and ERP deducts it once. A
carried request of a leave type gets its own Leave Application (from the first day of 2027, same Leave Type, end and
half day), linked to the carried request as its approval and submitted, so the hrms Leave Ledger deducts it. A
Saturday is a half workday from 2026-11-01 (a whole one before): a full-day leave takes the first such Saturday of its
range as the half day of its morning (hrms holds one half day per leave, so each further one deducts a whole day, and
`leave_ledger` gives half of it back). When the Lark dates or type change, or the leave was made under another day rule, that Leave Application is cancelled (its ledger entry reverses) and a new one is submitted. The same Lark record
recalled, deleted, rejected or moved wholly before 2027 cancels the Leave Application and the carried request; a carried
request whose record is not in the dump at all is left as it is and listed under `missing_from_dump`, so a short or
older dump never cancels leave. A record whose Leave Application hrms refuses is skipped whole: `insufficient_balance`
for a Leave Type that may not go negative, `leave_refused` for any other refusal (an afternoon half day on a Saturday,
a half day that falls before 2027, an overlap), listed for HR. The carried records that
overlap another Leave Application are listed in `overlaps_native_leave`.

A Lark half-day, short or long leave request whose "use annual leave" cell is No is leave without pay: it is carried
as the leave-without-pay request type and Leave Type, never deducted from annual leave.

Run it for the leave year in progress with `"since": "2026-01", "all_states": 1`: every row that reaches a day of
2026 or later is carried, the rejected, recalled and deleted ones too (status as in the Base; a row still open in the
Base waits, listed as `undecided`), and the leave days deduct from the 2026 allocation through Leave Applications
(the Lark import then runs with `leave_used` = `leave_applications`, so the days are not reduced twice). The Lark
import runs first: a Leave Application needs its allocation. Keep one `since` for a site: a run with a later `since`
is refused while a carried request still ends before it. A leave whose days the Lark import already reduced by its
Adjustment is not carried (`used_days_adjusted`), so the days are never taken twice; `leave_used` of the report is the
site's setting (`vet_hrm_leave_used`). `lark_states` counts the rows by Base status. The run sends no e-mail and
makes no bell, ToDo or share.

A late arrival or early leave that uses annual leave is carried as a request only, never as a Leave Application. Its
0.25 day is deducted by the Lark import (`late_early_leave`): in `leave_applications` mode the allocation's one Leave
Adjustment holds 0.25 day for every approved such request of the year, carried ones included, so a request this run
carries or cancels is counted by the next import run (nightly order: import, then this carry).
"""

import contextlib
import json
from collections import Counter
from pathlib import Path

import frappe
from frappe.utils import cint, getdate
from hrms.hr.doctype.leave_application.leave_application import InsufficientLeaveBalanceError

from vet_hrm import lark_fields as F
from vet_hrm import lark_map
from vet_hrm.attendance.lark_attendance_map import employee_key
from vet_hrm.lark_import import LEAVE_USED_SETTING, USED_REASON, quiet
from vet_hrm.requests import rules as R
from vet_hrm.requests.approval import _CARRY_TOKEN, _DECISION_TOKEN, CARRY_FLAG, DECISION_FLAG, REQUEST
from vet_hrm.requests.guards import NoAnnualLeave, leave_fingerprint, work_saturdays

FIRST_MONTH = "2027-01"
CARRIED = (
	"employee",
	"request_type",
	"session",
	"start_at",
	"end_at",
	"uses_annual_leave",
	"override_cong",
	"sunday_cong",
)


def _same(doc, values: dict) -> bool:
	return all(
		str(doc.get(key) or "") == str(values.get(key) or "")
		for key in (*CARRIED, "status", "lark_request_no")
	)


def run(
	dump_dir: str,
	report_path: str,
	apply: int = 0,
	confirm: str | None = None,
	since: str = FIRST_MONTH,
	all_states: int = 0,
) -> dict:
	"""Create or update one carried request per approved table-37 row that reaches a day of `since` (a month,
	"YYYY-MM") or later, with its submitted Leave Application for a leave type; a carried request whose Lark row is no
	longer approved, or now lies wholly before `since`, is cancelled. With `all_states` a rejected, recalled or deleted row is
	carried with that status too and a row still open in the Base is listed as `undecided`. A row ERP refuses is
	skipped and listed. Returns the counts written to `report_path`."""
	with quiet():  # submitting a Leave Application would tell its employee and approvers
		return _run(dump_dir, report_path, apply, confirm, since, all_states)


def _run(dump_dir, report_path, apply, confirm, since, all_states) -> dict:
	apply = bool(cint(apply))
	if not Path(report_path).parent.is_dir():
		raise ValueError("the folder of report_path does not exist")
	if apply and confirm != frappe.local.site:
		raise frappe.ValidationError("confirm must be the site name")
	first = R.month_bounds(since)[0]
	all_states = bool(cint(all_states))
	records = lark_map.load_dump(dump_dir)["tables"][F.REQUESTS]
	types = set(frappe.get_all("VET Request Type", pluck="name"))
	employees = _employees()
	existing = frappe.get_all(
		REQUEST,
		filters={"lark_legacy_key": ["is", "set"]},
		fields=["name", "lark_legacy_key", "status", "end_at"],
	)
	if earlier := [
		row.lark_legacy_key
		for row in existing
		if row.status not in (R.CANCELLED, R.REJECTED) and getdate(row.end_at) < first
	]:
		# A run with a later `since` would cancel them and give their leave days back.
		raise frappe.ValidationError(
			f"{len(earlier)} carried requests end before {first}: keep the `since` of the site"
		)
	# Days the Lark import already took off an allocation by one Adjustment: a Leave Application would take them twice.
	adjusted = frappe.get_all(
		"Leave Adjustment",
		{"docstatus": 1, "reason_for_adjustment": USED_REASON},
		["employee", "from_date", "to_date"],
	)
	carried = {row.lark_legacy_key: row.name for row in existing}
	counts = dict.fromkeys(("created", "updated", "unchanged", "cancelled"), 0)
	skipped: dict[str, list[str]] = {}
	overlaps: list[str] = []
	frappe.db.savepoint("lark_carry_over")
	try:
		for record in records:
			_carry(record, first, all_states, types, employees, carried, counts, skipped, overlaps, adjusted)
		seen = {lark_map.legacy_key(F.REQUESTS, record["record_id"]) for record in records}
		# A carried request is cancelled by its own Lark row only, never by a row missing here.
		for row in existing:
			if row.lark_legacy_key not in seen and row.status != R.CANCELLED:
				skipped.setdefault("missing_from_dump", []).append(
					row.lark_legacy_key.removeprefix(f"{F.REQUESTS}:")
				)
	except Exception:
		with contextlib.suppress(Exception):  # the original error is the one to see
			frappe.db.rollback(save_point="lark_carry_over")
		raise
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"from": str(first),
		"all_states": all_states,
		# What the Lark import of this site does with the used days: with all_states it must be `leave_applications`.
		"leave_used": frappe.conf.get(LEAVE_USED_SETTING) or lark_map.LARK_ADJUSTMENT,
		"lark_states": dict(
			sorted(Counter(lark_map.text(record["fields"].get("2M_Status")) for record in records).items())
		),
		**counts,
		"skipped": {reason: sorted(ids) for reason, ids in skipped.items()},
		"overlaps_native_leave": sorted(overlaps),
	}
	if not apply:
		frappe.db.rollback(save_point="lark_carry_over")  # an apply is committed by `bench execute`
	lark_map.write_private(report_path, json.dumps(report, ensure_ascii=False, indent=1))
	return report


def _code(number: str | None):
	"""A staff code as the attendance import compares it: the Base writes one person as "VET53" and as "VET053"."""
	return employee_key(number) or number


def _employees() -> dict:
	"""Staff code -> Employee; a code two employees share is left out, so its requests are listed for HR."""
	names = {}
	for number, name in frappe.get_all("Employee", fields=["employee_number", "name"], as_list=True):
		names.setdefault(_code(number), []).append(name)
	return {code: found[0] for code, found in names.items() if code and len(found) == 1}


def _carry(record, first, all_states, types, employees, carried, counts, skipped, overlaps, adjusted) -> None:
	row = R.lark_request(record)
	key = row["lark_legacy_key"]
	existing = frappe.get_doc(REQUEST, carried[key]) if key in carried else None
	if not (row["start_at"] and row["end_at"]):
		skipped.setdefault("missing_dates", []).append(record["record_id"])
		return
	# One record's writes sit in a savepoint: a refusal rolls them back, lists the record and the run goes on.
	frappe.db.savepoint("lark_carry_record")
	refusal = "request_refused"
	try:
		status = (R.LARK_STATES if all_states else {R.LARK_APPROVED: R.APPROVED}).get(row["lark_status"])
		if status is None and all_states and R.ends_on_or_after(row, first):
			_withdraw(existing, counts)  # Lark no longer grants what ERP carried
			skipped.setdefault("undecided", []).append(record["record_id"])
			return
		if status is None or not R.ends_on_or_after(row, first):
			_withdraw(existing, counts)
			return
		reason = (
			"unknown_type"
			if row["request_type"] not in types
			else "unknown_employee"
			if _code(row["employee_number"]) not in employees
			else None
		)
		if reason:
			skipped.setdefault(reason, []).append(record["record_id"])
			return
		values = {key_: row[key_] for key_ in CARRIED if key_ != "employee"} | {
			"employee": employees[_code(row["employee_number"])],
			"status": status,
			"lark_request_no": row["lark_request_no"],
			"lark_legacy_key": key,
		}
		own_leave = existing.leave_application if existing else None
		if status == R.APPROVED and frappe.db.exists(
			"Leave Application",
			{
				"employee": values["employee"],
				"docstatus": ["!=", 2],
				"name": ["!=", own_leave or ""],
				"from_date": ["<=", values["end_at"].date()],
				"to_date": [">=", values["start_at"].date()],
			},
		):
			overlaps.append(record["record_id"])
		# Only an approved leave takes days from the ledger.
		is_leave = status == R.APPROVED and (
			frappe.db.get_value("VET Request Type", values["request_type"], "target_doctype")
			== R.LEAVE_APPLICATION
		)
		if is_leave and _adjusted(adjusted, values, first):
			skipped.setdefault("used_days_adjusted", []).append(record["record_id"])
			return
		if existing is not None and _same(existing, values) and (not is_leave or _posted(existing, first)):
			counts["unchanged"] += 1
			return
		if existing is not None:
			_cancel_leave(own_leave)
		doc = existing or frappe.new_doc(REQUEST)
		_save(doc, values | {"leave_application": None, "leave_fingerprint": None})
		if is_leave:
			refusal = "leave_refused"
			_submit_leave(doc, first)
		counts["updated" if existing is not None else "created"] += 1
	except frappe.ValidationError as error:
		frappe.db.rollback(save_point="lark_carry_record")  # nothing of this record is written
		frappe.clear_messages()
		if isinstance(error, InsufficientLeaveBalanceError):
			refusal = "insufficient_balance"
		elif isinstance(error, NoAnnualLeave):
			refusal = "no_annual_leave"
		skipped.setdefault(refusal, []).append(record["record_id"])


def _adjusted(adjusted: list, values: dict, first) -> bool:
	"""Whether the Lark import's Adjustment of the used days covers a day the request takes from `first` on."""
	return any(
		a.employee == values["employee"]
		and getdate(a.from_date) <= values["end_at"].date()
		and getdate(a.to_date) >= max(values["start_at"].date(), first)
		for a in adjusted
	)


def _leave_values(doc, first) -> dict:
	"""What the Leave Application of a carried leave holds: its days from `first` on."""
	kind = frappe.get_cached_doc("VET Request Type", doc.request_type)
	lark_start, end = getdate(doc.start_at), getdate(doc.end_at)
	start = max(lark_start, first)  # days before the month were deducted in the Base
	session, half_date = None, None
	if doc.session in (R.MORNING, R.AFTERNOON):
		# The session is that of the Lark start day: with that day before `first` there is no day to give it to.
		if lark_start < first:
			frappe.throw("The half day of the request lies before the first carried day.")
		session, half_date = doc.session, start
	elif saturdays := work_saturdays(doc.employee, kind.leave_type, start, end):
		session, half_date = R.MORNING, saturdays[0]  # a Saturday is a half workday
	return {
		"employee": doc.employee,
		"leave_type": kind.leave_type,
		"custom_request_type": kind.name,
		"from_date": start,
		"to_date": end,
		"half_day": int(bool(half_date)),
		"half_day_date": half_date,
		"custom_session": session,
	}


def _submit_leave(doc, first) -> None:
	"""The Leave Application of a carried leave, submitted with the carried request as its approval (the submit guard
	finds it by fingerprint)."""
	leave = frappe.get_doc(
		_leave_values(doc, first)
		| {
			"doctype": R.LEAVE_APPLICATION,
			"company": frappe.db.get_value("Employee", doc.employee, "company"),
			"status": "Approved",
			"follow_via_email": 0,
		}
	)
	leave.flags[CARRY_FLAG] = _CARRY_TOKEN
	leave.insert(ignore_permissions=True)
	_save(doc, {"leave_application": leave.name, "leave_fingerprint": leave_fingerprint(leave)})
	leave.submit()


def _posted(doc, first) -> bool:
	"""Whether the leave of a carried request is submitted with the days this run would give it: one made under an older
	rule is made again."""
	if not _submitted(doc.leave_application):
		return False
	wanted = _leave_values(doc, first)
	made = frappe.db.get_value(R.LEAVE_APPLICATION, doc.leave_application, list(wanted), as_dict=True)
	if getdate(made.from_date) < first:
		return True  # made with an earlier `since`: making it again would give back the days before `first`
	return all(str(made[key] or "") == str(value or "") for key, value in wanted.items())


def _submitted(leave: str | None) -> bool:
	return bool(leave) and frappe.db.get_value(R.LEAVE_APPLICATION, leave, "docstatus") == 1


def _cancel_leave(leave: str | None) -> None:
	if _submitted(leave):
		frappe.get_doc(R.LEAVE_APPLICATION, leave).cancel()  # hrms reverses its ledger entry


def _withdraw(doc, counts) -> None:
	if doc is None or doc.status in (R.CANCELLED, R.REJECTED):
		return
	_cancel_leave(doc.leave_application)
	_save(doc, {"status": R.CANCELLED, "waiting_on": None, "current_approver": None})
	counts["cancelled"] += 1


def _save(doc, values: dict) -> None:
	doc.update(values)
	doc.flags[DECISION_FLAG] = _DECISION_TOKEN
	doc.flags[CARRY_FLAG] = _CARRY_TOKEN
	if doc.is_new():
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
