"""Carry the approved Lark requests (table 37) that fall in the first ERP month into `VET HR Request`.

The Lark Approval forms close on 2026-12-31; requests approved there for days of January 2027 must still reach the ERP
workday count. One record per Lark request, found again by its legacy key, so a second run changes nothing:

    bench --site <site> execute vet_hrm.requests.lark_carry_over.run \
        --kwargs '{"dump_dir": "...", "report_path": "...", "apply": 1, "confirm": "<site>"}'

A dry-run (the default) rolls everything back, and so does an apply that fails part way. The report holds counts and
Lark record ids only: no name, reason or amount.

ERP opens with the closing 2026 leave balance, so the Base deducted none of this leave and ERP deducts it once. A
carried request of a leave type gets its own Leave Application (from the first day of `month`, same Leave Type, end and
half day), linked to the carried request as its approval and submitted, so the hrms Leave Ledger deducts it. When the
Lark dates or type change, that Leave Application is cancelled (its ledger entry reverses) and a new one is submitted;
when the Lark row is withdrawn, rejected or gone, the Leave Application and the carried request are cancelled. A
record whose Leave Application hrms refuses is skipped whole: `insufficient_balance` for a Leave Type that may not go
negative, `leave_refused` for any other refusal (a full Saturday, an overlap, a type too short for its days), listed
for HR. The carried records that overlap another Leave Application are listed in `overlaps_native_leave`.

A late arrival or early leave that uses annual leave is carried as a request only. Contract of the monthly leave close
(`leave_month.close`, leave work): it deducts 0.25 day of annual leave for every approved late-arrival or early-leave
request with `uses_annual_leave` in the month, carried ones included; leave days reach the ledger through Leave
Applications only.
"""

import contextlib
import json
from pathlib import Path

import frappe
from frappe.utils import cint, getdate
from hrms.hr.doctype.leave_application.leave_application import InsufficientLeaveBalanceError

from vet_hrm import lark_fields as F
from vet_hrm import lark_map
from vet_hrm.requests import rules as R
from vet_hrm.requests.approval import _CARRY_TOKEN, _DECISION_TOKEN, CARRY_FLAG, DECISION_FLAG, REQUEST
from vet_hrm.requests.guards import leave_fingerprint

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
	dump_dir: str, report_path: str, month: str = FIRST_MONTH, apply: int = 0, confirm: str | None = None
) -> dict:
	"""Create or update one carried request per approved table-37 row that covers a day of `month`, with its submitted
	Leave Application for a leave type; a carried request whose Lark row is no longer approved, or no longer in the
	dump, is cancelled. Returns the counts written to `report_path`."""
	apply = bool(cint(apply))
	if not Path(report_path).parent.is_dir():
		raise ValueError("the folder of report_path does not exist")
	if apply and confirm != frappe.local.site:
		raise frappe.ValidationError("confirm must be the site name")
	records = lark_map.load_dump(dump_dir)["tables"][F.REQUESTS]
	types = set(frappe.get_all("VET Request Type", pluck="name"))
	employees = dict(frappe.get_all("Employee", fields=["employee_number", "name"], as_list=True))
	carried = {
		row.lark_legacy_key: row.name
		for row in frappe.get_all(
			REQUEST, filters={"lark_legacy_key": ["is", "set"]}, fields=["name", "lark_legacy_key"]
		)
	}
	counts = dict.fromkeys(("created", "updated", "unchanged", "cancelled"), 0)
	skipped: dict[str, list[str]] = {}
	overlaps: list[str] = []
	first = R.month_bounds(month)[0]
	frappe.db.savepoint("lark_carry_over")
	try:
		seen = set()
		for record in records:
			seen.add(_carry(record, month, first, types, employees, carried, counts, skipped, overlaps))
		for key in carried.keys() - seen:  # gone from Lark
			_withdraw(frappe.get_doc(REQUEST, carried[key]), counts)
	except Exception:
		with contextlib.suppress(Exception):  # the original error is the one to see
			frappe.db.rollback(save_point="lark_carry_over")
		raise
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"month": month,
		**counts,
		"skipped": {reason: sorted(ids) for reason, ids in skipped.items()},
		"overlaps_native_leave": sorted(overlaps),
	}
	if not apply:
		frappe.db.rollback(save_point="lark_carry_over")  # an apply is committed by `bench execute`
	lark_map.write_private(report_path, json.dumps(report, ensure_ascii=False, indent=1))
	return report


def _carry(record, month, first, types, employees, carried, counts, skipped, overlaps) -> str:
	row = R.lark_request(record)
	key = row["lark_legacy_key"]
	existing = frappe.get_doc(REQUEST, carried[key]) if key in carried else None
	if row["lark_status"] != R.LARK_APPROVED or not R.in_month(row, month):
		_withdraw(existing, counts)
		return key
	reason = (
		"unknown_type"
		if row["request_type"] not in types
		else "unknown_employee"
		if row["employee_number"] not in employees
		else None
	)
	if reason:
		skipped.setdefault(reason, []).append(record["record_id"])
		return key
	values = {key_: row[key_] for key_ in CARRIED if key_ != "employee"} | {
		"employee": employees[row["employee_number"]],
		"status": R.APPROVED,
		"lark_request_no": row["lark_request_no"],
		"lark_legacy_key": key,
	}
	own_leave = existing.leave_application if existing else None
	if frappe.db.exists(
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
	is_leave = (
		frappe.db.get_value("VET Request Type", values["request_type"], "target_doctype")
		== R.LEAVE_APPLICATION
	)
	if existing is not None and _same(existing, values) and (not is_leave or _submitted(own_leave)):
		counts["unchanged"] += 1
		return key
	frappe.db.savepoint("lark_carry_record")
	if existing is not None:
		_cancel_leave(own_leave)
	doc = existing or frappe.new_doc(REQUEST)
	_save(doc, values | {"leave_application": None, "leave_fingerprint": None})
	if is_leave:
		try:
			_submit_leave(doc, first)
		except frappe.ValidationError as error:
			frappe.db.rollback(save_point="lark_carry_record")  # nothing of this record is written
			frappe.clear_messages()
			reason = (
				"insufficient_balance"
				if isinstance(error, InsufficientLeaveBalanceError)
				else "leave_refused"
			)
			skipped.setdefault(reason, []).append(record["record_id"])
			return key
	counts["updated" if existing is not None else "created"] += 1
	return key


def _submit_leave(doc, first) -> None:
	"""The Leave Application of a carried leave: its days from `first` on, submitted with the carried request as its
	approval (the submit guard finds it by fingerprint)."""
	kind = frappe.get_cached_doc("VET Request Type", doc.request_type)
	start = max(getdate(doc.start_at), first)  # days before the month were deducted in the Base
	half = doc.session in (R.MORNING, R.AFTERNOON)
	leave = frappe.get_doc(
		{
			"doctype": R.LEAVE_APPLICATION,
			"employee": doc.employee,
			"company": frappe.db.get_value("Employee", doc.employee, "company"),
			"leave_type": kind.leave_type,
			"custom_request_type": kind.name,
			"from_date": start,
			"to_date": getdate(doc.end_at),
			"half_day": int(half),
			"half_day_date": start if half else None,
			"custom_session": doc.session if half else None,
			"status": "Approved",
			"follow_via_email": 0,
		}
	).insert(ignore_permissions=True)
	_save(doc, {"leave_application": leave.name, "leave_fingerprint": leave_fingerprint(leave)})
	leave.submit()


def _submitted(leave: str | None) -> bool:
	return bool(leave) and frappe.db.get_value(R.LEAVE_APPLICATION, leave, "docstatus") == 1


def _cancel_leave(leave: str | None) -> None:
	if _submitted(leave):
		frappe.get_doc(R.LEAVE_APPLICATION, leave).cancel()  # hrms reverses its ledger entry


def _withdraw(doc, counts) -> None:
	if doc is None or doc.status == R.CANCELLED:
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
