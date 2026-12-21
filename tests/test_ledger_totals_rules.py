"""The monthly payroll totals on made-up payslips: every mapped Base column exists, the groups add up as the Base's total
pay does, a month split in parts is not counted twice, the employer insurance is computed from the dated rules and left
out (and counted) when the insurance salary is missing, and the answer holds nothing of a person."""

import random
from decimal import ROUND_HALF_UP, Decimal

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import vn_payroll
from vet_hrm.payroll import ledger_totals_rules as R
from vet_hrm.tests import fake_payroll as fake

RNG = random.Random(5)
JUNE, JULY = "2026-06", "2026-07"
DEPARTMENT = "Sales - TEST"


def slip(*left_out: tuple[str, str]) -> dict:
	"""The mapped lines of one made-up payslip, less the columns `left_out`."""
	lines = {
		R.TOTAL_PAY: fake.assignment(RNG)["base"],
		R.BONUS_TOTAL: fake.amount(RNG),
		R.BONUS_PERFORMANCE: fake.amount(RNG),
		R.ADVANCE_LINE: fake.amount(RNG),
		R.CLAWBACK_LINE: fake.amount(RNG),
		R.NET_LINE: fake.amount(RNG),
		R.PIT_LINE: fake.amount(RNG),
		R.EMPLOYEE_INSURANCE_LINE: fake.amount(RNG),
		R.INSURANCE_SALARY: insurance_salary(),
	}
	return {column: value for column, value in lines.items() if column not in left_out}


def insurance_salary(below: int | None = None) -> int:
	"""A made-up insurance salary, under `below` when given."""
	return next(
		value
		for _ in range(1000)
		if (value := fake.assignment(RNG)["custom_vn_si_base"]) < (below or value + 1)
	)


def half_up(value: float) -> int:
	return int(Decimal(repr(value)).quantize(Decimal(1), ROUND_HALF_UP))


def by_group(result: dict, month: str = JULY) -> dict:
	return {row["line_group"]: row for row in result["rows"] if row["month"] == month}


def test_every_mapped_column_is_a_payslip_line_of_its_table():
	pay_fields = {
		(F.PAYSLIP_SOURCE[table], name)
		for table, names in F.PAY_FIELDS.items()
		if table in F.PAYSLIP_SOURCE
		for name in names
	}
	assert R.COLUMNS <= pay_fields
	assert {group for *_, group, _sign in R.LINE_GROUPS} | {R.EMPLOYER_INSURANCE} == set(R.GROUPS)
	# The split parts of table 39.5 are never read: the month total is in tables 40 and 41.
	assert not any(source.startswith(F.PAYSLIP_SOURCE[F.PAY_SPLIT]) for source, _ in R.COLUMNS)


def test_the_gross_salary_is_the_total_pay_less_the_bonuses():
	lines = slip()
	found = R.amounts(lines)
	assert found[R.GROSS] + found[R.BONUS] == lines[R.TOTAL_PAY]
	assert found[R.BONUS] == lines[R.BONUS_TOTAL] + lines[R.BONUS_PERFORMANCE]


def test_the_paste_of_the_total_pay_wins_over_the_live_line():
	lines = slip()
	pasted = lines[R.TOTAL_PAY] + fake.amount(RNG)
	found = R.amounts({**lines, R.TOTAL_PAY_PASTE: pasted})
	assert found[R.GROSS] + found[R.BONUS] == pasted
	assert R.amounts({R.TOTAL_PAY_PASTE: pasted}).keys() == {R.GROSS}


def test_a_group_without_a_line_is_absent_and_a_bonus_alone_gives_no_gross():
	assert R.amounts({}) == {}
	assert R.amounts({R.BONUS_TOTAL: fake.amount(RNG)}).keys() == {R.BONUS}


def test_a_month_split_in_parts_is_counted_once():
	lines = slip()
	parts = {
		(f"39.5#{part}", column): fake.amount(RNG)
		for part in (1, 2)
		for column in F.PAYSLIP_LINES[F.PAY_SPLIT]
	}
	assert R.totals([(JULY, DEPARTMENT, lines | parts)]) == R.totals([(JULY, DEPARTMENT, lines)])


def test_lark_lines_are_rounded_to_the_dong_and_added_as_integers():
	one = {R.TOTAL_PAY: 10.5, R.EMPLOYEE_INSURANCE_LINE: 2.5}
	two = {R.TOTAL_PAY: 20.4, R.EMPLOYEE_INSURANCE_LINE: 3.5}
	rows = by_group(R.totals([(JULY, DEPARTMENT, one), (JULY, DEPARTMENT, two)]))
	assert rows[R.GROSS]["amount"] == 11 + 20
	assert rows[R.EMPLOYEE_INSURANCE]["amount"] == 3 + 4
	assert all(type(row["amount"]) is int for row in rows.values())


@pytest.mark.parametrize("month", [JUNE, JULY])
def test_the_employer_insurance_is_computed_from_the_rule_row_of_the_month(month):
	end = R.calendar.month_bounds(month)[1]
	rule = vn_payroll.rules_on(end)
	region = vn_payroll.PAYROLL_REGION
	cap = vn_payroll.SI_CAP_MULTIPLE * rule["base_salary"]
	for salary in (insurance_salary(cap), 3 * cap):
		funds = {
			"BHXH_DN": min(salary, cap),
			"BHTNLD_DN": min(salary, cap),
			"BHYT_DN": min(salary, vn_payroll.HI_CAP_MULTIPLE * rule["base_salary"]),
			"BHTN_DN": min(salary, vn_payroll.UI_CAP_MULTIPLE * rule["regional_minimum"][region]),
		}
		expected = sum(half_up(base * rule["employer"][abbr]) for abbr, base in funds.items())
		lines = {R.EMPLOYEE_INSURANCE_LINE: fake.amount(RNG), R.INSURANCE_SALARY: salary}
		row = by_group(R.totals([(month, DEPARTMENT, lines)]), month)[R.EMPLOYER_INSURANCE]
		assert row["amount"] == expected
		assert row["computed"] is True


def test_the_union_levy_is_not_an_insurance():
	assert R.UNION_LEVY in vn_payroll.EMPLOYER_MEMO
	rule = vn_payroll.rules_on(R.calendar.month_bounds(JULY)[1])["employer"]
	salary = insurance_salary()
	lines = {R.INSURANCE_SALARY: salary}
	row = by_group(R.totals([(JULY, DEPARTMENT, lines)]))[R.EMPLOYER_INSURANCE]
	assert row["amount"] < sum(half_up(salary * rate) for rate in rule.values())


def test_no_insurance_salary_means_no_employer_row_and_a_count_never_a_guess():
	insured, uninsured = slip(R.INSURANCE_SALARY), {R.TOTAL_PAY: fake.amount(RNG)}
	result = R.totals([(JULY, DEPARTMENT, insured), (JULY, DEPARTMENT, insured), (JULY, "", uninsured)])
	assert R.EMPLOYER_INSURANCE not in by_group(result)
	assert result["missing"] == [{"month": JULY, "department": DEPARTMENT, "employees": 2}]


def test_rows_group_by_month_department_and_group_with_the_payslip_count():
	lines = [slip(), slip(), slip()]
	result = R.totals(
		[
			(JULY, DEPARTMENT, lines[0]),
			(JULY, DEPARTMENT, lines[1]),
			(JULY, "", lines[2]),
			(JUNE, "", lines[2]),
		]
	)
	assert result["missing"] == []
	sales = {r["line_group"]: r for r in result["rows"] if r["department"] == DEPARTMENT}
	assert set(sales) == set(R.GROUPS)
	assert sales[R.GROSS]["rows"] == 2
	assert sales[R.GROSS]["amount"] == sum(R.amounts(one)[R.GROSS] for one in lines[:2])
	assert [(r["month"], r["department"]) for r in result["rows"]] == sorted(
		(r["month"], r["department"]) for r in result["rows"]
	)


def test_the_flags_mark_the_computed_and_the_provisional_group_only():
	rows = {row["line_group"]: row for row in R.totals([(JULY, DEPARTMENT, slip())])["rows"]}
	assert set(rows) == set(R.GROUPS)
	assert {group for group, row in rows.items() if row["computed"]} == {R.EMPLOYER_INSURANCE}
	assert {group for group, row in rows.items() if row["provisional"]} == {R.PIT}


def test_the_answer_holds_no_person_field():
	rows = R.totals([(JULY, DEPARTMENT, slip())])["rows"]
	assert all(
		set(row) == {"month", "department", "line_group", "amount", "rows", "computed", "provisional"}
		for row in rows
	)


def test_months_are_a_range_of_2026():
	assert R.months(JUNE) == [JUNE]
	assert R.months("2026-11", "2026-12") == ["2026-11", "2026-12"]
	for month, through in (
		("2026-12", "2026-11"),
		("2025-12", None),
		("2027-01", None),
		("2026-07", "2027-01"),
		("2026-13", None),
		("26-07", None),
		("2026-\u0663", None),
		("2026-07-01", None),
	):
		with pytest.raises(ValueError):
			R.months(month, through)
