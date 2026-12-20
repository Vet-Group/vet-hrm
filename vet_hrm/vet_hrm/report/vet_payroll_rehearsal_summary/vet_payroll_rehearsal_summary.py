"""The payroll rehearsal per month: employees compared, skipped and with any difference, then per line the employees
whose ERP figure differs from the Base. Counts only, never an amount."""

import frappe

from vet_hrm import access_fields as A
from vet_hrm.payroll.rehearsal import SKIPPED

ALL = "Mọi dòng"


def execute(filters=None):
	columns = [
		{"fieldname": "month", "label": "Tháng", "fieldtype": "Date", "width": 110},
		{"fieldname": "line", "label": "Dòng", "fieldtype": "Data", "width": 160},
		{"fieldname": "compared", "label": "NV đã so sánh", "fieldtype": "Int", "width": 130},
		{"fieldname": "skipped", "label": "NV bỏ qua", "fieldtype": "Int", "width": 110},
		{"fieldname": "differing", "label": "NV lệch", "fieldtype": "Int", "width": 110},
	]
	# get_list: only the records the user reads; their lines after that check.
	records = frappe.get_list(
		A.REHEARSAL, fields=["name", "month", "status", "differing_lines"], limit_page_length=0
	)
	month_of = {record.name: record.month for record in records}
	rows = {}
	for record in records:
		row = rows.setdefault(
			(record.month, ""),
			{"month": record.month, "line": ALL, "compared": 0, "skipped": 0, "differing": 0},
		)
		skipped = record.status == SKIPPED
		row["skipped" if skipped else "compared"] += 1
		row["differing"] += bool(record.differing_lines)
	for line in frappe.get_all(
		A.REHEARSAL_LINE,
		{"parenttype": A.REHEARSAL, "parent": ["in", list(month_of) or [""]], "differs": 1},
		["parent", "line"],
	):
		month = month_of[line.parent]
		row = rows.setdefault(
			(month, line.line),
			{"month": month, "line": line.line, "compared": rows[month, ""]["compared"], "differing": 0},
		)
		row["differing"] += 1
	return columns, [rows[key] for key in sorted(rows)]
