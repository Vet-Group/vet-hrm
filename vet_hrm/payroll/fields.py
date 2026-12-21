"""The custom fields the payroll reads: slip fields set by the payroll run before a slip is inserted (`SLIP_FIELDS`),
the pay values of a Salary Structure Assignment (one per Lark salary row) and the stage code of an Employment Type.

Pure data, no Frappe: the payroll patch creates the fields, the formulas of `vn_payroll` read them, and the tests
check their levels. Amounts sit at the pay level and never in a list, a filter or the global search.
"""

from vet_hrm.vn_payroll import PAYROLL_REGION

PAY = 8  # the field level of pay amounts (HR roles and the pay viewer read it)

# Set on each Salary Slip before `insert()`; hrms merges the slip into the formula context, so the components read
# them by name. A slip made without them (all 0) gets 0 from every guarded formula.
SLIP_FIELDS = [
	{
		"fieldname": "custom_vn_payroll_region",
		"label": "Vùng lương đã xác minh",
		"fieldtype": "Int",
		"read_only": 1,
		"no_copy": 1,
		# hrms makes queued Payroll Entry slips without the slip fields: the default gives them the region.
		"default": str(PAYROLL_REGION),
		"insert_after": "payment_days",
	},
	{
		"fieldname": "custom_vn_payroll_month",
		"label": "Kỳ lương VET",
		"fieldtype": "Data",
		"read_only": 1,
		"no_copy": 1,
		"insert_after": "payment_days",
	},
	{
		"fieldname": "custom_vn_month_days",
		"label": "Ngày công chuẩn của tháng",
		"fieldtype": "Float",
		"read_only": 1,
		"insert_after": "custom_vn_payroll_month",
	},
	{
		"fieldname": "custom_vn_standard_days",
		"label": "Công chuẩn theo vị trí",
		"fieldtype": "Float",
		"read_only": 1,
		"insert_after": "custom_vn_month_days",
		"description": "Ngày công chuẩn của tháng trừ phần giảm theo giai đoạn",
	},
	{
		"fieldname": "custom_vn_paid_days",
		"label": "Công tính lương",
		"fieldtype": "Float",
		"read_only": 1,
		"insert_after": "custom_vn_standard_days",
	},
	{
		"fieldname": "custom_vn_new_ls_days",
		"label": "Công theo dòng lương mới",
		"fieldtype": "Float",
		"read_only": 1,
		"insert_after": "custom_vn_paid_days",
		"description": "Tháng có đổi dòng lương: số công từ ngày áp dụng dòng mới",
	},
	{
		"fieldname": "custom_vn_insured",
		"label": "Đóng bảo hiểm tháng này",
		"fieldtype": "Check",
		"read_only": 1,
		"insert_after": "custom_vn_new_ls_days",
	},
	# A slip of 2026 made by the parallel run: paid through Lark, no Payroll Entry, nothing posted to the ledger.
	{
		"fieldname": "custom_vn_paid_via_lark",
		"label": "Đã trả qua Lark",
		"fieldtype": "Check",
		"read_only": 1,
		"no_copy": 1,
		"insert_after": "custom_vn_insured",
	},
	# The dependants the slip is taxed on, counted for its month (`payroll.dependants`). hrms reads the slip's value before the
	# employee's, so the family deduction follows the month; the default only covers a slip no run made.
	{
		"fieldname": "custom_vn_dependants",
		"label": "Số người phụ thuộc trong tháng",
		"fieldtype": "Int",
		"read_only": 1,
		"no_copy": 1,
		"default": "0",
		"insert_after": "custom_vn_insured",
	},
	{
		"fieldname": "custom_vn_confirmed_on",
		"label": "Nhân viên xác nhận lúc",
		"fieldtype": "Datetime",
		"read_only": 1,
		"no_copy": 1,
		"insert_after": "custom_vn_insured",
	},
]


def _amount(fieldname: str, label: str, insert_after: str) -> dict:
	return {
		"fieldname": fieldname,
		"label": label,
		"fieldtype": "Currency",
		"options": "currency",
		"permlevel": PAY,
		"non_negative": 1,
		"insert_after": insert_after,
	}


SSA_FIELDS = [
	_amount("custom_vn_si_base", "Lương đóng bảo hiểm", "base"),
	_amount("custom_vn_lunch", "Phụ cấp ăn trưa (tháng)", "custom_vn_si_base"),
	_amount("custom_vn_childcare", "Phụ cấp nuôi con nhỏ", "custom_vn_lunch"),
	_amount("custom_vn_housing", "Phụ cấp nhà ở", "custom_vn_childcare"),
	_amount("custom_vn_other_allowance", "Phụ cấp khác", "custom_vn_housing"),
	_amount("custom_vn_responsibility", "Phụ cấp trách nhiệm", "custom_vn_other_allowance"),
	{
		"fieldname": "custom_vn_full_cong",
		"label": "Full công",
		"fieldtype": "Check",
		"insert_after": "custom_vn_responsibility",
		"description": "Hưởng đủ công chuẩn, không cần chấm công",
	},
	{
		"fieldname": "custom_vn_union_exempt",
		"label": "Miễn đoàn phí",
		"fieldtype": "Check",
		"insert_after": "custom_vn_full_cong",
	},
	# The Lark salary row it was imported from, as `setup.LEGACY_KEY`.
	{
		"fieldname": "custom_lark_legacy_key",
		"label": "Mã Lark",
		"fieldtype": "Data",
		"unique": 1,
		"read_only": 1,
		"no_copy": 1,
		"insert_after": "custom_vn_union_exempt",
	},
]

# The code a Vietnamese bank has in the VietQR link of a transfer (table 3.1 of the Base); not secret.
BANK_FIELDS = [
	{
		"fieldname": "custom_vietqr_code",
		"label": "Mã VietQR",
		"fieldtype": "Data",
		"insert_after": "bank_name",
	}
]

EMPLOYMENT_TYPE_FIELDS = [
	{
		"fieldname": "custom_vn_stage_code",
		"label": "Mã giai đoạn",
		"fieldtype": "Select",
		"options": "\nPT\nTTS\nHV\nTV\nCT\nDV",
		"insert_after": "employee_type_name",
		"description": "PT bán thời gian, TTS thực tập, HV học việc, TV thử việc, CT chính thức, DV dịch vụ",
	}
]

CUSTOM_FIELDS = {
	"Salary Slip": SLIP_FIELDS,
	"Salary Structure Assignment": SSA_FIELDS,
	"Employment Type": EMPLOYMENT_TYPE_FIELDS,
	"Bank": BANK_FIELDS,
}
