"""Carry the approved Lark requests (table 37) that fall in the first ERP month into `VET HR Request`.

The Lark Approval forms close on 2026-12-31; requests approved there for days of January 2027 must still reach the ERP
workday count. One record per Lark request, found again by its legacy key, so a second run changes nothing:

    bench --site <site> execute vet_hrm.requests.lark_carry_over.run \
        --kwargs '{"dump_dir": "...", "report_path": "...", "apply": 1, "confirm": "<site>"}'

A dry-run (the default) rolls everything back, and so does an apply that fails part way. The report holds counts and
Lark record ids only: no name, reason or amount.

Annual leave is deducted once. A carried request that uses annual leave is carried only when its Lark record id is in
`deducted_path` (a JSON list of the ids HR confirmed the Base already deducted); otherwise it is skipped as
`annual_leave_unproven` and a copy an earlier run carried is cancelled. The leave close of a month
(`leave_month.close`, leave work) deducts only request rows without `lark_legacy_key`: a carried row was deducted in
the Base. A native Leave Application cannot be submitted over a carried leave day (`guards.approved_leave`); the report
lists the carried records that overlap a native Leave Application in `overlaps_native_leave` for HR.
"""

import json
from pathlib import Path

import frappe
from frappe.utils import cint

from vet_hrm import lark_fields as F
from vet_hrm import lark_map
from vet_hrm.requests import rules as R
from vet_hrm.requests.approval import _DECISION_TOKEN, DECISION_FLAG, REQUEST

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
	month: str = FIRST_MONTH,
	apply: int = 0,
	confirm: str | None = None,
	deducted_path: str | None = None,
) -> dict:
	"""Create or update one carried request per approved table-37 row that covers a day of `month`; a carried request
	whose Lark row is no longer approved is cancelled. Returns the counts written to `report_path`."""
	apply = bool(cint(apply))
	if not Path(report_path).parent.is_dir():
		raise ValueError("the folder of report_path does not exist")
	if apply and confirm != frappe.local.site:
		raise frappe.ValidationError("confirm must be the site name")
	records = lark_map.load_dump(dump_dir)["tables"][F.REQUESTS]
	deducted = set(json.loads(Path(deducted_path).read_text(encoding="utf-8"))) if deducted_path else set()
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
	frappe.db.savepoint("lark_carry_over")
	try:
		for record in records:
			_carry(record, month, deducted, types, employees, carried, counts, skipped, overlaps)
	except Exception:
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


def _carry(record, month, deducted, types, employees, carried, counts, skipped, overlaps) -> None:
	row = R.lark_request(record)
	key = row["lark_legacy_key"]
	existing = frappe.get_doc(REQUEST, carried[key]) if key in carried else None
	live = row["lark_status"] == R.LARK_APPROVED and R.in_month(row, month)
	unproven = live and row["uses_annual_leave"] and record["record_id"] not in deducted
	if not live or unproven:
		if unproven:
			skipped.setdefault("annual_leave_unproven", []).append(record["record_id"])
		if existing and existing.status != R.CANCELLED:
			_save(existing, {"status": R.CANCELLED, "waiting_on": None, "current_approver": None})
			counts["cancelled"] += 1
		return
	reason = (
		"unknown_type"
		if row["request_type"] not in types
		else "unknown_employee"
		if row["employee_number"] not in employees
		else None
	)
	if reason:
		skipped.setdefault(reason, []).append(record["record_id"])
		return
	values = {key_: row[key_] for key_ in CARRIED if key_ != "employee"} | {
		"employee": employees[row["employee_number"]],
		"status": R.APPROVED,
		"lark_request_no": row["lark_request_no"],
		"lark_legacy_key": key,
	}
	if existing is None:
		_save(frappe.new_doc(REQUEST), values)
		counts["created"] += 1
	elif _same(existing, values):
		counts["unchanged"] += 1
	else:
		_save(existing, values)
		counts["updated"] += 1
	# A native leave on a carried day: its submit is refused; HR reads the id here.
	if frappe.db.exists(
		"Leave Application",
		{
			"employee": values["employee"],
			"docstatus": ["!=", 2],
			"from_date": ["<=", values["end_at"].date()],
			"to_date": [">=", values["start_at"].date()],
		},
	):
		overlaps.append(record["record_id"])


def _save(doc, values: dict) -> None:
	doc.update(values)
	doc.flags[DECISION_FLAG] = _DECISION_TOKEN
	if doc.is_new():
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
