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
	assert {group for *_, group, _sign in R.LINE_GROUPS} | {R.EMPLOYER_INSURANCE} == set(R.GROUPS) - {R.UNION}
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
	assert set(sales) == set(R.GROUPS) - {R.UNION}
	assert sales[R.GROSS]["rows"] == 2
	assert sales[R.GROSS]["amount"] == sum(R.amounts(one)[R.GROSS] for one in lines[:2])
	assert [(r["month"], r["department"]) for r in result["rows"]] == sorted(
		(r["month"], r["department"]) for r in result["rows"]
	)


def test_the_flags_mark_the_computed_and_the_provisional_group_only():
	rows = {row["line_group"]: row for row in R.totals([(JULY, DEPARTMENT, slip())])["rows"]}
	assert set(rows) == set(R.GROUPS) - {R.UNION}
	assert {group for group, row in rows.items() if row["computed"]} == {R.EMPLOYER_INSURANCE}
	assert {group for group, row in rows.items() if row["provisional"]} == {R.PIT}


def test_the_answer_holds_no_person_field():
	rows = R.totals([(JULY, DEPARTMENT, slip())])["rows"]
	assert all(
		set(row) == {"month", "department", "line_group", "amount", "rows", "computed", "provisional"}
		for row in rows
	)


def test_months_are_a_range_of_one_year_from_2026():
	assert R.months(JUNE) == [JUNE]
	assert R.months("2026-11", "2026-12") == ["2026-11", "2026-12"]
	assert R.months("2027-01") == ["2027-01"]
	assert R.months("2027-01", "2027-03") == ["2027-01", "2027-02", "2027-03"]
	for month, through in (
		("2026-12", "2026-11"),
		("2025-12", None),
		("2026-07", "2027-01"),
		("2026-13", None),
		("26-07", None),
		("2026-\u0663", None),
		("2026-07-01", None),
	):
		with pytest.raises(ValueError):
			R.months(month, through)


def test_the_2026_answer_is_unchanged():
	lines = {
		R.TOTAL_PAY: 12_000.5,
		R.BONUS_TOTAL: 1_000,
		R.BONUS_PERFORMANCE: 500,
		R.EMPLOYEE_INSURANCE_LINE: 1_050,
		R.PIT_LINE: 100,
		R.ADVANCE_LINE: 2_000,
		R.CLAWBACK_LINE: 30,
		R.NET_LINE: 8_821,
	}
	insured = lines | {R.INSURANCE_SALARY: 10_000}

	def row(department, group, amount):
		return {
			"month": JULY,
			"department": department,
			"line_group": group,
			"amount": amount,
			"rows": 1,
			"computed": group == "employer_insurance",
			"provisional": group == "pit_base",
		}

	paid = [("gross_salary", 10_501), ("bonus", 1_500), ("employee_insurance", 1_050)]
	rest = [("pit_base", 100), ("advance_deduction", 2_000), ("other_deduction", 30), ("net_pay", 8_821)]
	assert R.totals([(JULY, DEPARTMENT, insured), (JULY, "", lines)]) == {
		"rows": [row("", *found) for found in paid + rest]
		+ [row(DEPARTMENT, *found) for found in [*paid, ("employer_insurance", 2_150), *rest]],
		"missing": [{"month": JULY, "department": "", "employees": 1}],
	}


def salary_slip() -> tuple[list[tuple[str, int]], int]:
	"""The lines of one made-up Salary Slip with an amount on every component, and its net pay."""
	lines = [(abbr, fake.amount(RNG)) for abbr in [*R.SLIP_GROUP_OF, *R.SLIP_MEMO]]
	found = {abbr: amount for abbr, amount in lines}
	earned = sum(found[abbr] for abbr in (*R.SLIP_GROUPS[R.GROSS], *R.SLIP_GROUPS[R.BONUS]))
	taken = ("BHXH", "BHYT", "BHTN", "TNCN", "TNCN10", "TU", "TUT", "TT")
	return lines, earned - sum(found[abbr] for abbr in taken)


def test_the_lines_of_a_salary_slip_add_up_by_group_with_the_memo_line_left_out():
	lines, net = salary_slip()
	found = {abbr: amount for abbr, amount in lines}
	amounts = R.slip_amounts(lines, float(net))
	assert amounts == {R.NET: net} | {
		group: sum(found[abbr] for abbr in abbrs) for group, abbrs in R.SLIP_GROUPS.items()
	}
	assert all(type(amount) is int for amount in amounts.values())
	assert [R.SLIP_GROUP_OF[abbr] for abbr in ("CTCN", "HPPS", "TCTK")] == [R.BONUS, R.GROSS, R.GROSS]
	assert R.SLIP_GROUPS[R.UNION] == ("KPCD_DN",)
	assert "KPCD_DN" not in R.SLIP_GROUPS[R.EMPLOYER_INSURANCE]
	# A component of no group without an amount changes nothing.
	assert R.slip_amounts([*lines, ("NEW", 0)], net) == amounts


@pytest.mark.parametrize(
	("extra", "net_gap", "refusal"),
	[
		([("NEW", 1000)], 0, ("unmapped", "NEW")),
		([("THK", 0.5)], 0, ("fraction", "THK")),
		([], 0.5, ("fraction", R.NET)),
		([], 1, ("unbalanced", "")),
		# An employer cost that hrms took from the net pay (its memo flag lost) does not balance either.
		([], -1000, ("unbalanced", "")),
	],
)
def test_a_salary_slip_the_books_would_get_wrong_is_refused(extra, net_gap, refusal):
	lines, net = salary_slip()
	with pytest.raises(ValueError) as error:
		R.slip_amounts([*lines, *extra], net + net_gap)
	assert error.value.args == refusal


def test_salary_slip_totals_count_a_missing_employer_insurance_and_nothing_is_provisional():
	lines, net = salary_slip()
	full = R.slip_amounts(lines, net)
	bare = {group: amount for group, amount in full.items() if group != R.EMPLOYER_INSURANCE}
	other = [(abbr, amount) for abbr, amount in lines if abbr not in R.SLIP_GROUPS[R.EMPLOYER_INSURANCE]]
	result = R.slip_totals([("2027-01", DEPARTMENT, full, lines), ("2027-01", DEPARTMENT, bare, other)])
	found, times = dict(lines), {R.EMPLOYEE_INSURANCE: 2, R.EMPLOYER_INSURANCE: 1}
	assert {row["line_group"]: row["components"] for row in result["rows"] if "components" in row} == {
		group: {abbr: found[abbr] * count for abbr in R.SLIP_GROUPS[group]} for group, count in times.items()
	}
	assert all(
		sum(row["components"].values()) == row["amount"] for row in result["rows"] if "components" in row
	)
	rows = by_group(result, "2027-01")
	assert tuple(rows) == R.GROUPS
	assert (rows[R.GROSS]["amount"], rows[R.GROSS]["rows"]) == (2 * full[R.GROSS], 2)
	assert (rows[R.EMPLOYER_INSURANCE]["rows"], rows[R.UNION]["rows"]) == (1, 2)
	assert {group for group, row in rows.items() if row["computed"]} == {R.EMPLOYER_INSURANCE, R.UNION}
	assert not any(row["provisional"] for row in rows.values())
	assert result["missing"] == [{"month": "2027-01", "department": DEPARTMENT, "employees": 1}]


def test_the_insurance_by_fund_stays_with_its_month_and_department():
	keys = [
		(month, department)
		for month in ("2027-01", "2027-02")
		for department in (DEPARTMENT, "Design - TEST")
	]
	slips = {key: salary_slip() for key in keys}
	result = R.slip_totals([(*key, R.slip_amounts(lines, net), lines) for key, (lines, net) in slips.items()])
	split = {
		(row["month"], row["department"], row["line_group"]): row["components"]
		for row in result["rows"]
		if "components" in row
	}
	assert split == {
		(*key, group): {abbr: dict(lines)[abbr] for abbr in R.SLIP_GROUPS[group]}
		for key, (lines, _net) in slips.items()
		for group in (R.EMPLOYEE_INSURANCE, R.EMPLOYER_INSURANCE)
	}
	assert len({tuple(funds.values()) for funds in split.values()}) == len(split)  # the made-up slips differ
