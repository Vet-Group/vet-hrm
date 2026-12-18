"""Install-time payroll setup: the Employee fields and the salary components the Vietnamese payroll needs.

Safe to run again: it creates what is missing and leaves what exists. Accounts and salary structures stay per company
and are set up by HR, not here.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm import vn_pit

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

_LATEST = vn_pit.RULES[-1]["from"]

# name, abbr, type, extra fields. Insurance and taxable income depend on the company's caps and allowances, so their
# formulas live in the salary structure; the tax formulas come from vn_pit.
SALARY_COMPONENTS = (
	("BHXH NLD", "BHXH", "Deduction", {}),
	("BHYT NLD", "BHYT", "Deduction", {}),
	("BHTN NLD", "BHTN", "Deduction", {}),
	# A memo line: shown on the slip, out of the totals and out of the ledger.
	(
		"Thu nhap tinh thue",
		"TNTT",
		"Deduction",
		{"do_not_include_in_total": 1, "do_not_include_in_accounts": 1},
	),
	(
		"Thue TNCN",
		"TNCN",
		"Deduction",
		{"amount_based_on_formula": 1, "formula": vn_pit.pit_formula(_LATEST)},
	),
	(
		"Thue TNCN 10%",
		"TNCN10",
		"Deduction",
		{
			"amount_based_on_formula": 1,
			"formula": f"0 if custom_vn_pit_commitment else (round(gross_pay * {vn_pit.WITHHOLDING_RATE:g}) "
			f"if gross_pay >= {vn_pit.WITHHOLDING_FROM} else 0)",
		},
	),
	# Overtime and night work within the labour-law limits are exempt from 2026 (Law 109 Article 4 clause 8); only a
	# part above the legal limit is taxable (Decree 253 Article 26 clause 3), so it is paid on its own component.
	("Tang ca", "TC", "Earning", {}),
	("Tang ca vuot gioi han", "TCVG", "Earning", {}),
)


def install():
	create_custom_fields(EMPLOYEE_FIELDS, update=True)
	for name, abbr, kind, extra in SALARY_COMPONENTS:
		if frappe.db.exists("Salary Component", name):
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
