"""The sheet MISA AMIS Kế toán imports as "Bảng lương cố định" (fixed salary): its columns, the mapping of salary
components to them, and one row per slip. Pure rules, no Frappe; `misa_export` reads the records and serves the file.

MISA matches the columns by name, so `COLUMNS` is exactly the 23 headers of its template in its order, in row 1.
MISA creates the accounting voucher from the imported sheet: no voucher file here.
"""

import io

from vet_hrm import vn_payroll, vn_pit

COLUMNS = (
	"Mã nhân viên (*)",
	"Chức danh",
	"Hệ số lương",
	"Lương cơ bản",
	"Phụ cấp thuộc quỹ lương",
	"Phụ cấp khác",
	"Tổng số",
	"Số tiền tạm ứng",
	"Lương đóng BH",
	"BHXH nhân viên đóng",
	"BHYT nhân viên đóng",
	"BHTN nhân viên đóng",
	"KPCĐ nhân viên đóng",
	"Thuế TNCN",
	"Cộng các khoản khấu trừ",
	"Giảm trừ gia cảnh",
	"Tổng thu nhập chịu thuế TNCN",
	"Thu nhập tính thuế TNCN",
	"Số tiền còn được lĩnh",
	"BHXH công ty đóng",
	"BHYT công ty đóng",
	"BHTN công ty đóng",
	"KPCĐ công ty đóng",
)

# The one mapping of salary components (abbreviations of `setup.SALARY_COMPONENTS`) to the amount columns they fill:
# column -> (the slip table they sit in, abbreviations summed). A column of no entry here is not a sum of components:
# `row` fills it (Mã nhân viên, Chức danh, Hệ số lương, Lương đóng BH, KPCĐ nhân viên đóng, Tổng số, Cộng các khoản
# khấu trừ, Giảm trừ gia cảnh, Tổng thu nhập chịu thuế TNCN, Số tiền còn được lĩnh).
# - Phụ cấp khác (`None`) is every earning in neither of the two columns above it (lunch, childcare, housing,
#   overtime, bonuses, arrears...), so a component added later still reaches Tổng số.
# - Phụ cấp thuộc quỹ lương is the responsibility allowance only: it counts in the insured wage; accounting to confirm.
# - Số tiền tạm ứng: the salary and bonus advances. A clawback (Truy thu) has no column of its own: it is in Cộng các
#   khoản khấu trừ (the slip's own total) only.
# - The employer's occupational accident fund (BHTNLD_DN, 0.5 %) is part of BHXH công ty đóng: 17 % + 0.5 % = 17.5 %.
# - KPCĐ nhân viên đóng is 0: there is no union before 2027 and no component for it.
EARNING, DEDUCTION = "earnings", "deductions"
BASIC = ("LTC", "LTC_LSC")
FUND_ALLOWANCES = ("PCTN",)
MAPPING = {
	"Lương cơ bản": (EARNING, BASIC),
	"Phụ cấp thuộc quỹ lương": (EARNING, FUND_ALLOWANCES),
	"Phụ cấp khác": (EARNING, None),
	"Số tiền tạm ứng": (DEDUCTION, ("TU", "TUT")),
	"BHXH nhân viên đóng": (DEDUCTION, ("BHXH",)),
	"BHYT nhân viên đóng": (DEDUCTION, ("BHYT",)),
	"BHTN nhân viên đóng": (DEDUCTION, ("BHTN",)),
	"Thuế TNCN": (DEDUCTION, ("TNCN", "TNCN10")),
	"Thu nhập tính thuế TNCN": (DEDUCTION, ("TNTT",)),
	"BHXH công ty đóng": (DEDUCTION, ("BHXH_DN", "BHTNLD_DN")),
	"BHYT công ty đóng": (DEDUCTION, ("BHYT_DN",)),
	"BHTN công ty đóng": (DEDUCTION, ("BHTN_DN",)),
	"KPCĐ công ty đóng": (DEDUCTION, ("KPCD_DN",)),
}
# Family deductions and the lunch exemption belong to a slip taxed by the progressive scale (`slip["progressive"]`, from
# its salary structure); a slip withheld at 10 % has neither.
TOLERANCE = 0.5  # of a dong: amounts are whole dong, a larger gap is a different amount
SHEET = "Bảng lương cố định"

# The MISA AMIS identity of an employee, entered by HR: never from the Lark import, never derived from the Employee id
# (a MISA code does not always equal it). ERP follows MISA for the unit. The codes are `VET` and 3 digits.
UNITS = ("BOD", "Design", "DVKH", "HCNS", "KD", "TCKT", "TNKT", "VH")
EMPLOYEE_FIELDS = {
	"Employee": [
		{
			"fieldname": "custom_misa_section",
			"label": "MISA AMIS",
			"fieldtype": "Section Break",
			"insert_after": "custom_vn_si_deregister_reason",  # the last field of the Lark identity block
		},
		{
			"fieldname": "custom_misa_code",
			"label": "Mã nhân viên MISA",
			"fieldtype": "Data",
			"unique": 1,
			"no_copy": 1,
			"insert_after": "custom_misa_section",
		},
		{
			"fieldname": "custom_misa_unit",
			"label": "Bộ phận MISA",
			"fieldtype": "Select",
			"options": "\n".join(("", *UNITS)),
			"insert_after": "custom_misa_code",
		},
		{
			"fieldname": "custom_vn_scale_title",
			"label": "Chức danh theo thang bảng lương",
			"fieldtype": "Data",
			"insert_after": "custom_misa_unit",
			"description": "Chức danh trong thang bảng lương của nhân sự, dùng cho MISA và BHXH; khác chức danh công việc",
		},
	]
}


def _sum(lines: dict, abbrs) -> float:
	return sum(lines.get(abbr, 0) for abbr in abbrs)


def _number(value: float):
	return int(value) if float(value).is_integer() else value


def row(slip: dict) -> dict:
	"""The sheet row of one slip. `slip`: `misa_code`, `scale_title`, `si_base`, `dependants`, `end_date`, `earnings` and
	`deductions` (abbr -> amount), `progressive` (taxed by the progressive scale) and the slip's own `total_deduction`,
	`gross_pay` and `net_pay`."""
	earnings, deductions = slip["earnings"], slip["deductions"]
	progressive = slip["progressive"]
	named = {abbr for table, abbrs in MAPPING.values() if table == EARNING and abbrs for abbr in abbrs}
	out = {column: 0 for column in COLUMNS}
	for column, (table, abbrs) in MAPPING.items():
		lines = earnings if table == EARNING else deductions
		out[column] = (
			sum(amount for abbr, amount in earnings.items() if abbr not in named)
			if abbrs is None
			else _sum(lines, abbrs)
		)
	out["Mã nhân viên (*)"] = slip["misa_code"] or ""
	out["Chức danh"] = slip["scale_title"] or ""
	out["Hệ số lương"] = None
	out["Tổng số"] = sum(earnings.values())
	out["Lương đóng BH"] = slip["si_base"]
	out["Cộng các khoản khấu trừ"] = slip["total_deduction"]
	out["Giảm trừ gia cảnh"] = (
		vn_pit.family_deduction(slip["dependants"] or 0, slip["end_date"]) if progressive else 0
	)
	out["Tổng thu nhập chịu thuế TNCN"] = vn_pit.taxable_gross(earnings, slip["end_date"], lunch=progressive)
	out["Số tiền còn được lĩnh"] = slip["net_pay"]
	return {
		column: _number(value) if isinstance(value, int | float) else value for column, value in out.items()
	}


def taxable_income_matches(slip: dict) -> bool:
	"""Whether the TNTT line of a progressive slip (a missing one reads 0: HRMS may drop a zero line) is what `vn_pit` gives
	from the slip's own lines and its dependants. False when the lines no longer fit the rules (changed since the run): the tax columns would then disagree with the slip."""
	if not slip["progressive"]:
		return True
	deductions = slip["deductions"]
	taxable = (
		vn_pit.taxable_gross(slip["earnings"], slip["end_date"])
		- sum(deductions.get(abbr, 0) for abbr in vn_payroll.EMPLOYEE_INSURANCE)
		- vn_pit.family_deduction(slip["dependants"] or 0, slip["end_date"])
	)
	return abs(max(0, taxable) - deductions.get("TNTT", 0)) <= TOLERANCE


def missing_codes(slips: list[dict]) -> list[str]:
	"""The employees of `slips` without a MISA code, sorted, each once (ids only)."""
	return sorted({slip["employee"] for slip in slips if not slip["misa_code"]})


def workbook_bytes(rows: list[dict], columns: tuple[str, ...] = COLUMNS, title: str = SHEET) -> bytes:
	"""An .xlsx with the headers of `columns` in row 1 and one row per entry of `rows`."""
	from openpyxl import Workbook  # frappe ships it; the pure tests skip what needs it
	from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

	book = Workbook()
	sheet = book.active
	sheet.title = title
	sheet.append(list(columns))
	for values in rows:
		sheet.append(
			[
				ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v
				for v in (values[column] for column in columns)
			]
		)
	for cells in sheet.iter_rows(min_row=2):
		for cell in cells:
			if isinstance(cell.value, str):
				cell.data_type = "s"  # text stays text: a title starting with "=" is never a formula
	buffer = io.BytesIO()
	book.save(buffer)
	return buffer.getvalue()
