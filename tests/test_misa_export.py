import io
import random
from datetime import date

import pytest

from vet_hrm import lark_map as M
from vet_hrm import vn_pit
from vet_hrm.payroll import misa
from vet_hrm.tests import fake_lark_dump as fake_dump
from vet_hrm.tests import fake_payroll as fake

DAY = date(2027, 1, 31)
HEADERS = [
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
]


def slip(seed: int = 1, progressive: bool = True, code: str | None = "VET901") -> dict:
	"""A made-up slip: every amount is drawn, nothing is computed by the code under test."""
	rng = random.Random(seed)

	def a() -> int:
		return fake.amount(rng)

	earnings = {"LTC": a(), "LTC_LSC": a(), "PCTN": a(), "PCAN": a(), "PCNO": a(), "TC": a(), "THK": a()}
	deductions = {"BHXH": a(), "BHYT": a(), "BHTN": a(), "TU": a(), "TUT": a(), "TT": a()}
	deductions |= {"BHXH_DN": a(), "BHTNLD_DN": a(), "BHYT_DN": a(), "BHTN_DN": a(), "KPCD_DN": a()}
	deductions["TNCN" if progressive else "TNCN10"] = a()
	if progressive:
		deductions["TNTT"] = a()
	# The slip's own total leaves the memo lines out (the employer's shares and TNTT).
	total = sum(
		deductions[x]
		for x in ("BHXH", "BHYT", "BHTN", "TU", "TUT", "TT", "TNCN", "TNCN10")
		if x in deductions
	)
	return {
		"employee": f"E{seed}",
		"misa_code": code,
		"scale_title": "Title of the scale",
		"si_base": a(),
		"dependants": 2,
		"progressive": progressive,
		"end_date": DAY,
		"earnings": earnings,
		"deductions": deductions,
		"total_deduction": total,
		"gross_pay": sum(earnings.values()),
		"net_pay": sum(earnings.values()) - total,
	}


def test_the_headers_are_the_23_of_the_template_in_order():
	assert list(misa.COLUMNS) == HEADERS
	assert len(set(HEADERS)) == 23


def test_every_mapped_column_is_a_column():
	assert set(misa.MAPPING) <= set(misa.COLUMNS)


def test_a_progressive_slip_fills_each_column_from_its_components():
	s = slip()
	e, d = s["earnings"], s["deductions"]
	row = misa.row(s)
	assert list(row) == HEADERS
	assert row["Mã nhân viên (*)"] == "VET901"
	assert row["Chức danh"] == "Title of the scale"
	assert row["Hệ số lương"] is None
	assert row["Lương cơ bản"] == e["LTC"] + e["LTC_LSC"]
	assert row["Phụ cấp thuộc quỹ lương"] == e["PCTN"]
	assert row["Phụ cấp khác"] == e["PCAN"] + e["PCNO"] + e["TC"] + e["THK"]
	assert row["Tổng số"] == sum(e.values())
	assert row["Số tiền tạm ứng"] == d["TU"] + d["TUT"]
	assert row["Lương đóng BH"] == s["si_base"]
	assert [row[f"{x} nhân viên đóng"] for x in ("BHXH", "BHYT", "BHTN")] == [d["BHXH"], d["BHYT"], d["BHTN"]]
	assert row["KPCĐ nhân viên đóng"] == 0
	assert row["Thuế TNCN"] == d["TNCN"]
	assert row["Cộng các khoản khấu trừ"] == s["total_deduction"]
	assert row["Thu nhập tính thuế TNCN"] == d["TNTT"]
	assert row["Số tiền còn được lĩnh"] == s["net_pay"] == row["Tổng số"] - row["Cộng các khoản khấu trừ"]
	assert row["BHXH công ty đóng"] == d["BHXH_DN"] + d["BHTNLD_DN"]
	assert row["BHYT công ty đóng"] == d["BHYT_DN"]
	assert row["BHTN công ty đóng"] == d["BHTN_DN"]
	assert row["KPCĐ công ty đóng"] == d["KPCD_DN"]


def test_the_tax_columns_follow_the_rules_of_vn_pit():
	s = slip()
	e = s["earnings"]
	rules = vn_pit.rules_on(DAY)
	row = misa.row(s)
	assert row["Giảm trừ gia cảnh"] == rules["self_deduction"] + 2 * rules["dependant_deduction"]
	assert row["Tổng thu nhập chịu thuế TNCN"] == sum(e.values()) - e["TC"] - min(
		e["PCAN"], rules["lunch_exempt"]
	)


def test_a_slip_withheld_at_10_percent_has_no_family_deduction_nor_lunch_exemption():
	s = slip(progressive=False)
	e = s["earnings"]
	row = misa.row(s)
	assert row["Giảm trừ gia cảnh"] == 0
	assert row["Thu nhập tính thuế TNCN"] == 0
	assert row["Thuế TNCN"] == s["deductions"]["TNCN10"]
	assert row["Tổng thu nhập chịu thuế TNCN"] == sum(e.values()) - e["TC"]


def test_an_earning_no_column_names_still_reaches_the_total():
	s = slip()
	s["earnings"]["NEW"] = fake.amount(random.Random(5))
	row = misa.row(s)
	assert row["Tổng số"] == sum(s["earnings"].values())
	assert row["Phụ cấp khác"] >= s["earnings"]["NEW"]


def test_a_slip_without_a_code_or_title_gives_empty_cells_and_is_reported_by_id():
	slips = [slip(1), slip(2, code=None), slip(3, code=""), slip(4)]
	slips[0]["scale_title"] = None
	assert misa.missing_codes(slips) == ["E2", "E3"]
	assert misa.row(slips[1])["Mã nhân viên (*)"] == ""
	assert misa.row(slips[0])["Chức danh"] == ""
	assert misa.missing_codes([slip()]) == []


def consistent(s: dict) -> dict:
	"""`s` with the TNTT line a payroll run would have written for its lines and dependants (worked out here by hand)."""
	e, d = s["earnings"], s["deductions"]
	rules = vn_pit.rules_on(DAY)
	taxable = (
		sum(e.values())
		- e["TC"]
		- min(e["PCAN"], rules["lunch_exempt"])
		- (d["BHXH"] + d["BHYT"] + d["BHTN"])
		- rules["self_deduction"]
		- s["dependants"] * rules["dependant_deduction"]
	)
	d["TNTT"] = max(0, taxable)
	return s


def test_the_taxable_income_line_must_fit_the_lines_and_the_dependants_of_the_employee():
	rich = consistent(slip(1))
	rich["earnings"]["LTC"] = (
		3 * vn_pit.rules_on(DAY)["self_deduction"]
	)  # far above the deductions: TNTT above 0
	assert consistent(rich)["deductions"]["TNTT"] > 0
	assert misa.taxable_income_matches(rich)
	rich["dependants"] += 1  # HR changed the count after the run
	assert not misa.taxable_income_matches(rich)
	assert misa.taxable_income_matches(slip(2, progressive=False))


def test_a_progressive_slip_with_zero_taxable_income_may_have_no_tnts_line():
	s = consistent(slip(3))
	assert s["deductions"]["TNTT"] == 0
	del s["deductions"]["TNTT"]  # HRMS may drop a zero line: still a progressive slip
	assert misa.taxable_income_matches(s)
	row = misa.row(s)
	rules = vn_pit.rules_on(DAY)
	assert row["Giảm trừ gia cảnh"] == rules["self_deduction"] + 2 * rules["dependant_deduction"]
	assert row["Thu nhập tính thuế TNCN"] == 0


def test_the_sheet_has_one_header_row_and_a_row_per_slip():
	openpyxl = pytest.importorskip("openpyxl")
	rows = [misa.row(slip(1)), misa.row(slip(2))]
	rows[1]["Chức danh"] = "=1+1"
	rows[0]["Chức danh"] = "Title\x07 of\x00 scale"
	book = openpyxl.load_workbook(io.BytesIO(misa.workbook_bytes(rows)))
	sheet = book.active
	assert [c.value for c in sheet[1]] == HEADERS
	assert sheet.max_row == 3
	assert sheet["A2"].value == "VET901"
	assert sheet["D2"].value == rows[0]["Lương cơ bản"]
	assert sheet["C2"].value is None
	assert sheet["B3"].value == "=1+1"
	assert sheet["B3"].data_type == "s"  # text, never a formula
	assert sheet["B2"].value == "Title of scale"  # a control character would make the file unreadable


def test_the_lark_import_plan_never_carries_a_misa_field(tmp_path):
	planned = M.plan(
		M.load_dump(fake_dump.write_dump(tmp_path)), M.config({"company": "ERP Test Co"}, date(2026, 12, 18))
	)
	mine = {f["fieldname"] for f in misa.EMPLOYEE_FIELDS["Employee"]}
	assert planned["employees"]
	assert all(not mine & set(employee) for employee in planned["employees"])


def test_the_employee_fields_are_declared_as_decided():
	fields = {f["fieldname"]: f for f in misa.EMPLOYEE_FIELDS["Employee"]}
	assert fields["custom_misa_code"]["unique"] == 1
	assert fields["custom_misa_code"]["label"] == "Mã nhân viên MISA"
	assert fields["custom_misa_unit"]["options"].split("\n") == [
		"",
		*"BOD Design DVKH HCNS KD TCKT TNKT VH".split(),
	]
	assert fields["custom_vn_scale_title"]["label"] == "Chức danh theo thang bảng lương"
	assert "custom_misa_section" in fields
