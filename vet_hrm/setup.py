"""Install-time setup: the Employee fields and the salary components the Vietnamese payroll needs, and the fields the
Lark profile import (`lark_import`) matches and fills.

Safe to run again: create missing components without overwriting existing formulas or flags. Reviewed policies gate
structure creation and payroll. Component accounts stay per company and are set by accounting, not here.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.permissions import add_permission, update_permission_property

from vet_hrm import checkin
from vet_hrm.attendance import workday
from vet_hrm.payroll import misa
from vet_hrm.requests import leave_types

EMPLOYEE_FIELDS = {
	"Employee": [
		{
			"fieldname": "custom_vn_dependants",
			"label": "Số người phụ thuộc",
			"fieldtype": "Int",
			"insert_after": "marital_status",
			"non_negative": 1,
			"read_only": 1,
			"description": "Số của Lark, chỉ để chuyển thành danh sách người phụ thuộc có ngày; phiếu lương tính từ danh sách đó",
		},
		{
			"fieldname": "custom_vn_pit_commitment",
			"label": "Đã nộp cam kết (không khấu trừ 10%)",
			"fieldtype": "Check",
			"insert_after": "custom_vn_dependants",
		},
		{
			"fieldname": "custom_no_annual_leave",
			"label": "Không cấp phép năm",
			"fieldtype": "Check",
			"insert_after": "holiday_list",
			"description": "Từ năm 2027, ERP không tự mở và không cộng phép năm cho nhân viên này.",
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

_MEMO = {"do_not_include_in_total": 1, "do_not_include_in_accounts": 1}

# PIT (TNCN, TNCN10) is withheld on the slip from January 2027 (accounting decision): a real deduction that reduces net
# pay and goes to the ledger; MISA AMIS only files the declarations. TNTT stays a memo line.
# name, abbr, type, extra fields. The formulas come from `vn_payroll.formulas` (the latest rule period on the component,
# the period of each structure on its rows); a component without one is entered by HR or the payroll run as Additional
# Salary. A structure uses either TNCN (contract of 3 months or more) or TNCN10 (no contract or under 3 months).
SALARY_COMPONENTS = (
	("Luong theo cong", "LTC", "Earning", {"description": "Lương gross theo công tính lương."}),
	("Phu cap an trua", "PCAN", "Earning", {"description": "Tiền ăn giữa ca trả bằng tiền."}),
	("Phu cap nuoi con nho", "PCNC", "Earning", {}),
	("Phu cap trach nhiem", "PCTN", "Earning", {}),
	("Phu cap nha o", "PCNO", "Earning", {}),
	("Phu cap khac", "PCK", "Earning", {}),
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
	(
		"Tang ca thiet ke",
		"TCTK",
		"Earning",
		{"description": "Tăng ca thiết kế tính theo sản phẩm: chịu thuế."},
	),
	("Cong tac chu nhat", "CTCN", "Earning", {"description": "Công tác Chủ nhật: chịu thuế."}),
	# A month with a salary change: the part paid on the old salary row, made by the payroll run (`payroll.split`).
	("Luong theo cong LS cu", "LTC_LSC", "Earning", {"description": "Phần lương theo dòng lương cũ."}),
	("Phu cap an trua LS cu", "PCAN_LSC", "Earning", {"description": "Phần ăn trưa theo dòng lương cũ."}),
	(
		"Hoan phep va phat sinh",
		"HPPS",
		"Earning",
		{"description": "Hoàn phép năm, thanh toán phát sinh, trợ cấp."},
	),
	("Thuong doanh thu thang", "TDT", "Earning", {}),
	("Thuong doanh thu moc", "TDTM", "Earning", {}),
	("Truy linh", "TRL", "Earning", {}),
	("Thuong khac", "THK", "Earning", {}),
	("Thuong KPI", "TKPI", "Earning", {}),
	("Thuong 7", "T7", "Earning", {}),
	("Thuong hieu suat", "THS", "Earning", {}),
	("BHXH NLD", "BHXH", "Deduction", {}),
	("BHYT NLD", "BHYT", "Deduction", {}),
	("BHTN NLD", "BHTN", "Deduction", {}),
	# A memo line: shown on the slip, out of the totals and out of the ledger. It must come before TNCN.
	(
		"Thu nhap tinh thue",
		"TNTT",
		"Deduction",
		{
			**_MEMO,
			"description": "Thu nhập tính thuế tháng, chỉ để xem; không cộng vào tổng, không hạch toán.",
		},
	),
	(
		"Thue TNCN",
		"TNCN",
		"Deduction",
		{
			"is_income_tax_component": 1,
			"description": "Thuế TNCN theo biểu lũy tiến tháng, cho hợp đồng từ 3 tháng; khấu trừ vào lương.",
		},
	),
	(
		"Thue TNCN 10%",
		"TNCN10",
		"Deduction",
		{
			"is_income_tax_component": 1,
			"description": "Thuế 10% cho người không ký hợp đồng hoặc hợp đồng dưới 3 tháng; khấu trừ vào lương.",
		},
	),
	("Tam ung luong", "TU", "Deduction", {}),
	("Tam ung thuong", "TUT", "Deduction", {}),
	("Truy thu", "TT", "Deduction", {}),
	# The employer's insurance and union levy: memo lines, out of the totals and the ledger.
	*(
		(
			name,
			abbr,
			"Deduction",
			{**_MEMO, "description": "Phần công ty đóng, chỉ để xem; không trừ vào lương."},
		)
		for name, abbr in (
			("BHXH DN", "BHXH_DN"),
			("BHTNLD DN", "BHTNLD_DN"),
			("BHYT DN", "BHYT_DN"),
			("BHTN DN", "BHTN_DN"),
			("KPCD DN", "KPCD_DN"),
		)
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


def install_misa_fields():
	create_custom_fields(misa.EMPLOYEE_FIELDS, update=True)


def install():
	# update=True puts the labels back if HR edited them.
	create_custom_fields(EMPLOYEE_FIELDS, update=True)
	create_custom_fields(LARK_FIELDS, update=True)
	from vet_hrm import lark_import  # lark import and identity: its fields (it imports this module)

	lark_import.install()
	install_misa_fields()
	if frappe.flags.in_install == "vet_hrm":  # the app's own install, not a patch that runs install again
		turn_off_reminders()
	for role in PERMLEVEL_ROLES:
		# Only when missing: a rule HR changed since (write removed, say) is left as it is.
		if not frappe.db.exists(
			"Custom DocPerm", {"parent": "Employee", "role": role, "permlevel": DEPENDANT_PERMLEVEL}
		):
			add_permission("Employee", role, permlevel=DEPENDANT_PERMLEVEL)
			update_permission_property("Employee", role, DEPENDANT_PERMLEVEL, "write", 1)
	# Payroll: custom fields, the components of SALARY_COMPONENTS, Payroll Settings and the salary structures.
	from vet_hrm.patches import payroll_structure

	payroll_structure.execute()
	leave_types.install()  # requests: Leave Types, request types, Leave Application fields
	checkin.install()  # check-in
	# The working schedule and score matrix of the workday engine; a fresh install marks their patch done unrun.
	workday.install()
	# The walls around pay and personal data, last: they list the fields every step before made. A fresh install marks
	# their patch done without running it.
	from vet_hrm.access import apply

	apply()
