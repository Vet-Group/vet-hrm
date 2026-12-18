"""Install-time setup: the Employee fields and the salary components the Vietnamese payroll needs, and the fields the
Lark profile import (`lark_import`) matches and fills.

Safe to run again: it creates what is missing and leaves what exists. Accounts and salary structures stay per company
and are set up by HR, not here.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.permissions import add_permission, update_permission_property

from vet_hrm import vn_pit
from vet_hrm.requests import leave_types

EMPLOYEE_FIELDS = {
	"Employee": [
		{
			"fieldname": "custom_vn_dependants",
			"label": "Số người phụ thuộc",
			"fieldtype": "Int",
			"insert_after": "marital_status",
			"non_negative": 1,
			"description": "Người phụ thuộc đã đăng ký giảm trừ gia cảnh",
		},
		{
			"fieldname": "custom_vn_pit_commitment",
			"label": "Đã nộp cam kết (không khấu trừ 10%)",
			"fieldtype": "Check",
			"insert_after": "custom_vn_dependants",
		},
	]
}

# The Lark record a row was imported from (`<table_id>:<record_id>`, or `<table_id>:<value>` for a master made from a
# value): what a later import matches on.
LEGACY_KEY = {
	"fieldname": "custom_lark_legacy_key",
	"label": "Mã Lark",
	"fieldtype": "Data",
	"unique": 1,
	"read_only": 1,
	"no_copy": 1,
}
DEPENDANT_TABLE = "custom_vn_dependant_details"
# The Employee table field and every field of VET Employee Dependant: a level no other app uses, so a rule another app
# or HR adds at level 1 never opens dependants.
DEPENDANT_PERMLEVEL = 7
LARK_FIELDS = {
	"Employee": [
		{**LEGACY_KEY, "insert_after": "employee_number"},
		{
			"fieldname": "custom_lark_company",
			"label": "Công ty (Lark)",
			"fieldtype": "Data",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "company",
		},
		# Personal data of third persons: a level of its own that only HR Manager and HR User read (PERMLEVEL_ROLES).
		{
			"fieldname": DEPENDANT_TABLE,
			"label": "Người phụ thuộc",
			"fieldtype": "Table",
			"options": "VET Employee Dependant",
			"permlevel": DEPENDANT_PERMLEVEL,
			"insert_after": "custom_vn_pit_commitment",
		},
	],
	**{
		doctype: [LEGACY_KEY] for doctype in ("Department", "Designation", "Holiday List", "Leave Allocation")
	},
}
PERMLEVEL_ROLES = ("HR Manager", "HR User")

_LATEST = vn_pit.latest()

# name, abbr, type, extra fields. Insurance depends on the company's caps, so its formulas live in the salary
# structure; the taxable income and tax formulas come from vn_pit. A structure uses either TNCN (contract of 3 months
# or more) or TNCN10 (no contract or under 3 months), never both.
SALARY_COMPONENTS = (
	("BHXH NLD", "BHXH", "Deduction", {}),
	("BHYT NLD", "BHYT", "Deduction", {}),
	("BHTN NLD", "BHTN", "Deduction", {}),
	# A memo line: shown on the slip, out of the totals and out of the ledger. It must come before TNCN.
	(
		"Thu nhap tinh thue",
		"TNTT",
		"Deduction",
		{
			"do_not_include_in_total": 1,
			"do_not_include_in_accounts": 1,
			"amount_based_on_formula": 1,
			"formula": vn_pit.taxable_formula(_LATEST),
			"description": "Thu nhập tính thuế tháng, chỉ để xem; không cộng vào tổng, không hạch toán.",
		},
	),
	(
		"Thue TNCN",
		"TNCN",
		"Deduction",
		{
			"amount_based_on_formula": 1,
			"formula": vn_pit.pit_formula(_LATEST),
			"description": "Thuế TNCN theo biểu lũy tiến tháng, cho hợp đồng từ 3 tháng.",
		},
	),
	(
		"Thue TNCN 10%",
		"TNCN10",
		"Deduction",
		{
			"amount_based_on_formula": 1,
			"formula": vn_pit.withholding_formula(),
			"description": "Khấu trừ 10% cho người không ký hợp đồng hoặc hợp đồng dưới 3 tháng.",
		},
	),
	("Phu cap an trua", "PCAN", "Earning", {"description": "Tiền ăn giữa ca trả bằng tiền."}),
	# Overtime and night work within the labour-law limits are exempt from 2026 (Law 109 Article 4 clause 8); only a
	# part above the legal limit is taxable (Decree 253 Article 26 clause 3), so it is paid on its own component.
	(
		"Tang ca",
		"TC",
		"Earning",
		{"description": "Tăng ca, làm đêm trong giới hạn luật lao động: miễn thuế."},
	),
	(
		"Tang ca vuot gioi han",
		"TCVG",
		"Earning",
		{"description": "Phần tăng ca vượt mức luật cho phép: chịu thuế."},
	),
)


# hrms e-mails every employee about a colleague's birthday or work anniversary (personal data) and holidays: off until
# HR turns them back on in HR Settings.
REMINDERS = ("send_birthday_reminders", "send_work_anniversary_reminders", "send_holiday_reminders")


def turn_off_reminders():
	"""Once per site: at the app's install and by its patch, never on a later migrate."""
	meta = frappe.get_meta("HR Settings")
	for field in REMINDERS:
		if meta.has_field(field):
			frappe.db.set_single_value("HR Settings", field, 0)


def install():
	# update=True puts the labels back if HR edited them.
	create_custom_fields(EMPLOYEE_FIELDS, update=True)
	create_custom_fields(LARK_FIELDS, update=True)
	from vet_hrm import lark_import  # lark import and identity: its fields (it imports this module)

	lark_import.install()
	if frappe.flags.in_install == "vet_hrm":  # the app's own install, not a patch that runs install again
		turn_off_reminders()
	for role in PERMLEVEL_ROLES:
		# Only when missing: a rule HR changed since (write removed, say) is left as it is.
		if not frappe.db.exists(
			"Custom DocPerm", {"parent": "Employee", "role": role, "permlevel": DEPENDANT_PERMLEVEL}
		):
			add_permission("Employee", role, permlevel=DEPENDANT_PERMLEVEL)
			update_permission_property("Employee", role, DEPENDANT_PERMLEVEL, "write", 1)
	for name, abbr, kind, extra in SALARY_COMPONENTS:
		if frappe.db.exists("Salary Component", name):
			continue
		if frappe.db.exists("Salary Component", {"salary_component_abbr": abbr}):
			# HR already uses this abbreviation for another component: leave theirs, the formulas need a rename.
			frappe.log_error(f"vet_hrm: abbreviation {abbr} is taken, {name} not created", "vet_hrm setup")
			continue
		frappe.get_doc(
			{
				"doctype": "Salary Component",
				"salary_component": name,
				"salary_component_abbr": abbr,
				"type": kind,
				"depends_on_payment_days": 0,
				**extra,
			}
		).insert(ignore_permissions=True)
	leave_types.install()  # requests: Leave Types, request types, Leave Application fields
	# The walls around pay and personal data, last: they list the fields every step before made. A fresh install marks
	# their patch done without running it.
	from vet_hrm.access import apply

	apply()
