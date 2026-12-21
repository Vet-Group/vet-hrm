"""The payroll sheet: lines in groups, totals that add up, flags of an unusual slip, and only the fields on its list."""

import random
from datetime import date

from vet_hrm import vn_payroll
from vet_hrm.payroll import sheet
from vet_hrm.tests import fake_payroll as fake

START, END = date(2027, 1, 1), date(2027, 1, 31)


def detail(parentfield, abbr, amount):
	return {"parentfield": parentfield, "abbr": abbr, "salary_component": abbr, "amount": amount}


def slip(rng, **extra):
	return {
		"name": "SAL-1",
		"employee": "E1",
		"employee_name": "Person One",
		"department": "D1",
		"docstatus": 0,
		"custom_vn_paid_days": 24,
		"custom_vn_insured": 1,
		"custom_vn_dependants": 1,
		"gross_pay": 0,
		"total_deduction": 0,
		"net_pay": 0,
		**extra,
	}


def test_the_sums_of_a_row_follow_the_groups_and_the_totals_add_the_rows():
	rng = random.Random(3)
	rows = []
	for number in range(5):
		money = [fake.amount(rng) for _ in range(6)]
		lines = [
			sheet.line(detail("earnings", "LTC", money[0])),
			sheet.line(detail("earnings", "PCAN", money[1])),
			sheet.line(detail("deductions", "BHXH", money[2])),
			sheet.line(detail("deductions", "BHYT", money[3])),
			sheet.line(detail("deductions", "TNCN", money[4])),
			sheet.line(detail("deductions", "TU", money[5])),
			sheet.line(detail("deductions", "TNTT", fake.amount(rng))),
		]
		rows.append(sheet.row(slip(rng), lines, [sheet.NO_BANK] if number % 2 else []))
		assert rows[-1]["sums"][sheet.INCOME] == money[0] + money[1]
		assert rows[-1]["sums"][sheet.INSURANCE] == money[2] + money[3]
		assert (rows[-1]["sums"][sheet.TAX], rows[-1]["sums"][sheet.OTHER]) == (money[4], money[5])
	total = sheet.totals(rows)
	assert total["sums"][sheet.INCOME] == sum(r["sums"][sheet.INCOME] for r in rows)
	assert (total["slips"], total["flags"][sheet.NO_BANK]) == (5, 2)


def test_a_row_and_its_lines_hold_only_the_listed_fields():
	built = sheet.row(
		slip(random.Random(1), bank_account_no="never", salary_structure="x"),
		[sheet.line(detail("earnings", "LTC", 1))],
		[],
	)
	assert tuple(built) == sheet.ROW_FIELDS
	assert tuple(built["lines"][0]) == sheet.LINE_FIELDS
	assert not {"bank_account_no", "salary_structure", "docstatus_text"} & set(built)


def test_flags_mark_a_joiner_a_leaver_a_raise_and_a_missing_bank_or_code():
	person = {
		"date_of_joining": date(2027, 1, 12),
		"relieving_date": date(2027, 1, 30),
		"status": "Active",
		"custom_misa_code": "",
	}
	history = [(date(2027, 1, 15), fake.amount(random.Random(1), 2000, 3000)), (date(2026, 1, 5), 1000)]
	assert sheet.flags(person, START, END, history, False) == [
		sheet.NEW_JOINER,
		sheet.LEAVER,
		sheet.RAISE,
		sheet.NO_BANK,
		sheet.NO_MISA_CODE,
	]
	quiet = {
		"date_of_joining": date(2026, 3, 1),
		"relieving_date": None,
		"status": "Active",
		"custom_misa_code": "M1",
	}
	assert sheet.flags(quiet, START, END, [(date(2026, 3, 1), 5)], True) == []


def test_a_row_that_starts_before_the_month_or_pays_less_is_no_raise():
	assert not sheet.raised([(date(2026, 12, 20), 9), (date(2026, 1, 1), 5)], START, END)
	assert not sheet.raised([(date(2027, 1, 15), 4), (date(2026, 1, 1), 5)], START, END)
	assert sheet.raised([(date(2027, 1, 1), 9), (date(2026, 1, 1), 5)], START, END)


def test_the_groups_of_the_insurance_and_tax_lines_are_those_of_the_rules():
	assert {sheet.group_of("deductions", a) for a in vn_payroll.EMPLOYEE_INSURANCE} == {sheet.INSURANCE}
	assert {sheet.group_of("deductions", a) for a in vn_payroll.EMPLOYER_MEMO} == {sheet.EMPLOYER}
	assert {sheet.group_of("deductions", a) for a in sheet.INCOME_TAX} == {sheet.TAX}
	assert sheet.group_of("deductions", "TU") == sheet.OTHER
