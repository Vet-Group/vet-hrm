"""Carry the approved Lark requests (table 37) that fall in the first ERP month into `VET HR Request`.

The Lark Approval forms close on 2026-12-31; requests approved there for days of January 2027 must still reach the ERP
workday count. One record per Lark request, found again by its legacy key, so a second run changes nothing:

    bench --site <site> execute vet_hrm.requests.lark_carry_over.run \
        --kwargs '{"dump_dir": "...", "report_path": "...", "apply": 1, "confirm": "<site>"}'

A dry-run (the default) rolls everything back. The report holds counts and Lark record ids only: no name, reason or
amount. Leave filed on ERP since does not stop a carried request; HR reads the report for overlaps.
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
	dump_dir: str, report_path: str, month: str = FIRST_MONTH, apply: int = 0, confirm: str | None = None
) -> dict:
	"""Create or update one carried request per approved table-37 row that covers a day of `month`; a carried request
	whose Lark row is no longer approved is cancelled. Returns the counts written to `report_path`."""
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
	frappe.db.savepoint("lark_carry_over")
	for record in records:
		row = R.lark_request(record)
		key = row["lark_legacy_key"]
		existing = frappe.get_doc(REQUEST, carried[key]) if key in carried else None
		if row["lark_status"] != R.LARK_APPROVED or not R.in_month(row, month):
			if existing and existing.status != R.CANCELLED:
				_save(existing, {"status": R.CANCELLED, "waiting_on": None, "current_approver": None})
				counts["cancelled"] += 1
			continue
		reason = (
			"unknown_type"
			if row["request_type"] not in types
			else "unknown_employee"
			if row["employee_number"] not in employees
			else None
		)
		if reason:
			skipped.setdefault(reason, []).append(record["record_id"])
			continue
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
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"month": month,
		**counts,
		"skipped": {reason: sorted(ids) for reason, ids in skipped.items()},
	}
	if not apply:
		frappe.db.rollback(save_point="lark_carry_over")  # an apply is committed by `bench execute`
	lark_map.write_private(report_path, json.dumps(report, ensure_ascii=False, indent=1))
	return report


def _save(doc, values: dict) -> None:
	doc.update(values)
	doc.flags[DECISION_FLAG] = _DECISION_TOKEN
	if doc.is_new():
		doc.insert(ignore_permissions=True)
	else:
		doc.save(ignore_permissions=True)
