"""The comparison math of the payroll rehearsal on made-up months: ERP's figures from the 2026 rule rows, what is carried
from the Base, which lines count as a difference, and that real payroll stays refused for 2026."""

import math
import random
from datetime import date

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import vn_payroll, vn_pit
from vet_hrm.attendance import calendar
from vet_hrm.payroll import month as rules
from vet_hrm.payroll import rehearsal_rules as R
from vet_hrm.tests import fake_payroll as fake

OFFICIAL = "CT"
PROGRESSIVE, FLAT = "progressive", "flat10"
EMPLOYEE = {"custom_vn_dependants": 1, "custom_vn_pit_commitment": 0}
REFERENCE = {
	"TC",
	*vn_payroll.EMPLOYEE_INSURANCE,
	*vn_payroll.EMPLOYER_MEMO,
	R.UNION_LINE,
	"TNCN",
	"TNCN10",
}


def assignment(rng: random.Random) -> dict:
	return {**fake.assignment(rng), "custom_vn_full_cong": 0}


def matching_base(month: str, ssa: dict, regime: str, workdays: float, extras: dict) -> dict:
	"""The Base cells of a month whose structure lines and employee insurance are ERP's own: `extras` holds the
	carried columns (overtime, advances, ...) by column."""
	cells = {R.WORKDAYS: workdays, **extras}
	carried = sum(value for column, value in extras.items() if column in (R.OVERTIME,))
	erp = R.erp_amounts(
		month, regime, ssa, OFFICIAL, workdays, False, EMPLOYEE, {"TC": carried, R.CARRIED: 0}
	)
	cells |= {column: erp[abbr] for abbr, column in R.EARNINGS.items()}
	cells[R.GROSS] = sum(erp[abbr] for abbr in vn_payroll.EARNINGS) + carried
	cells[R.EMPLOYEE_INSURANCE] = sum(erp[abbr] for abbr in vn_payroll.EMPLOYEE_INSURANCE)
	return cells


def by_line(rows: list[dict]) -> dict:
	return {row["line"]: row for row in rows}


def test_every_base_column_is_a_payslip_line_of_its_table():
	tables = {source: F.PAYSLIP_LINES[table] for table, source in F.PAYSLIP_SOURCE.items()}
	columns = [
		R.WORKDAYS,
		R.GROSS,
		R.OVERTIME,
		R.EMPLOYEE_INSURANCE,
		R.UNION_FEE,
		R.ADVANCE,
		R.CLAWBACK,
		*R.EARNINGS.values(),
	]
	for source, column in columns:
		assert column in tables[source], column
	assert R.SPLIT in tables
	assert R.SPLIT_DAYS in tables[R.SPLIT]
	assert set(R.EARNINGS) == set(vn_payroll.EARNINGS)


def test_the_insurance_formula_is_the_real_slips_one():
	# On the one verified policy both builders must give the same string: the rehearsal never drifts from real slips.
	verified = vn_payroll.VERIFIED_POLICIES[0]
	for abbr in vn_payroll.CAP_OF:
		assert R.contribution_formula(abbr, verified) == vn_payroll._contribution_formula(
			abbr, verified["from"], R.REGION
		)


def test_the_rehearsal_leaves_real_payroll_refused_for_2026():
	before = vn_payroll.VERIFIED_POLICIES
	rng = random.Random(1)
	month = "2026-03"
	R.rehearse(
		month,
		{R.WORKDAYS: calendar.standard_days(month)},
		assignment(rng),
		PROGRESSIVE,
		OFFICIAL,
		False,
		EMPLOYEE,
	)
	assert vn_payroll.VERIFIED_POLICIES is before
	with pytest.raises(vn_payroll.UnverifiedPayrollPolicy):
		rules.require_verified(month)
	with pytest.raises(vn_payroll.UnverifiedPayrollPolicy):
		vn_payroll.formulas(date(2026, 3, 31), R.REGION)


@pytest.mark.parametrize("month", ["2026-01", "2026-06", "2026-07", "2026-12"])
@pytest.mark.parametrize("regime", [PROGRESSIVE, FLAT])
def test_a_month_the_base_paid_as_erp_has_no_difference(month, regime):
	rng = random.Random(month + regime)
	ssa = assignment(rng)
	workdays = calendar.standard_days(month) - rng.choice((0, 1, 2.5))
	extras = {
		R.OVERTIME: fake.amount(rng),
		R.ADVANCE: fake.amount(rng),
		R.UNION_FEE: fake.amount(rng),
	}
	rows = by_line(
		R.rehearse(
			month, matching_base(month, ssa, regime, workdays, extras), ssa, regime, OFFICIAL, False, EMPLOYEE
		)
	)
	assert [name for name, row in rows.items() if row["differs"]] == []
	assert rows[R.NET_LINE]["difference"] == 0
	assert rows[R.GROSS_LINE]["difference"] == 0
	tax = "TNCN" if regime == PROGRESSIVE else "TNCN10"
	assert rows[tax]["lark_value"] is None and rows[tax]["erp_value"] is not None


def test_an_allowance_paid_differently_shows_on_its_line_gross_and_net_only():
	rng = random.Random(2)
	month = "2026-04"
	ssa = assignment(rng) | {"custom_vn_housing": fake.amount(rng)}
	cells = matching_base(month, ssa, PROGRESSIVE, calendar.standard_days(month), {})
	gap = fake.amount(rng)
	cells[R.EARNINGS["PCNO"]] += gap
	cells[R.GROSS] += gap
	rows = by_line(R.rehearse(month, cells, ssa, PROGRESSIVE, OFFICIAL, False, EMPLOYEE))
	assert sorted(name for name, row in rows.items() if row["differs"]) == sorted(
		["PCNO", R.GROSS_LINE, R.NET_LINE]
	)
	assert (
		rows["PCNO"]["difference"]
		== rows[R.GROSS_LINE]["difference"]
		== rows[R.NET_LINE]["difference"]
		== -gap
	)


def test_a_rounding_dong_is_not_a_difference_but_two_are():
	rng = random.Random(3)
	month = "2026-05"
	ssa = assignment(rng)
	cells = matching_base(month, ssa, PROGRESSIVE, calendar.standard_days(month), {})
	for gap, differs in ((R.TOLERANCE, 0), (R.TOLERANCE + 1, 1)):
		shifted = cells | {R.EARNINGS["LTC"]: cells[R.EARNINGS["LTC"]] + gap}
		assert (
			by_line(R.rehearse(month, shifted, ssa, PROGRESSIVE, OFFICIAL, False, EMPLOYEE))["LTC"]["differs"]
			== differs
		)


def test_reference_lines_never_differ():
	rng = random.Random(4)
	month = "2026-08"
	ssa = assignment(rng)
	cells = matching_base(
		month, ssa, PROGRESSIVE, calendar.standard_days(month), {R.UNION_FEE: fake.amount(rng)}
	)
	cells[R.OVERTIME] = fake.amount(rng)  # overtime the gross does not hold: carried, never compared
	rows = R.rehearse(month, cells, ssa, PROGRESSIVE, OFFICIAL, False, EMPLOYEE)
	reference = [row for row in rows if row["line"] in REFERENCE]
	assert {row["line"] for row in reference} == REFERENCE - {"TNCN10"}
	assert all(row["note"] and not row["differs"] for row in reference)
	assert all(row["note"] is None for row in rows if row["line"] not in REFERENCE)


@pytest.mark.parametrize(
	("month", "rule_from"), [("2026-06", date(2026, 1, 1)), ("2026-07", date(2026, 7, 1))]
)
def test_insurance_is_capped_by_the_base_salary_of_the_month(month, rule_from):
	rng = random.Random(month)
	row = next(r for r in vn_payroll.RULES if r["from"] == rule_from)
	cap = vn_payroll.SI_CAP_MULTIPLE * row["base_salary"]
	ssa = assignment(rng) | {"custom_vn_si_base": cap + fake.amount(rng)}
	erp = R.erp_amounts(month, PROGRESSIVE, ssa, OFFICIAL, calendar.standard_days(month), False, EMPLOYEE, {})
	assert erp["BHXH"] == vn_pit.half_up(cap * row["employee"]["BHXH"])
	assert erp["KPCD_DN"] == vn_pit.half_up(cap * row["employer"]["KPCD_DN"])
	unemployment_cap = vn_payroll.UI_CAP_MULTIPLE * row["regional_minimum"][R.REGION]
	assert erp["BHTN"] == vn_pit.half_up(
		min(ssa["custom_vn_si_base"], unemployment_cap) * row["employee"]["BHTN"]
	)


def test_a_month_with_fourteen_unpaid_days_carries_no_insurance():
	rng = random.Random(5)
	month = "2026-09"
	ssa = assignment(rng)
	workdays = calendar.standard_days(month) - vn_payroll.UNINSURED_FROM_DAYS
	erp = R.erp_amounts(month, PROGRESSIVE, ssa, OFFICIAL, workdays, False, EMPLOYEE, {})
	assert {erp[abbr] for abbr in vn_payroll.CAP_OF} == {0}
	assert erp["LTC"] == math.floor(ssa["base"] * workdays / calendar.standard_days(month) + 0.5)


def test_the_regime_comes_from_the_structure_label():
	for regime, (label, _) in vn_payroll.STRUCTURES.items():
		assert R.regime_of(f"{label} 2027-01 R2 - VET") == regime
	assert R.regime_of("Another structure") is None
	assert R.regime_of("") is None


@pytest.mark.parametrize("month", ["2025-12", "2027-01", "2026-13", "2026-1"])
def test_only_months_of_2026_are_rehearsed(month):
	assert not R.MONTH.fullmatch(month)


def test_a_month_takes_the_stage_of_its_own_salary_row():
	# Official now, on a 10 % row earlier in 2026 (probation): that month carries no insurance.
	assert R.stage_in_month(FLAT, OFFICIAL) is None
	# On probation now, on an official row earlier in 2026: that month is official and insured.
	assert R.stage_in_month(PROGRESSIVE, "TV") == OFFICIAL
	# The current stage stands when it has the row's regime (a part-time row keeps its day deduction).
	assert R.stage_in_month(FLAT, "PT") == "PT"
	assert R.stage_in_month(PROGRESSIVE, OFFICIAL) == OFFICIAL
	rng = random.Random(6)
	month = "2026-02"
	ssa = assignment(rng)
	days = calendar.standard_days(month)
	earlier = R.erp_amounts(month, FLAT, ssa, R.stage_in_month(FLAT, OFFICIAL), days, False, EMPLOYEE, {})
	assert {earlier[abbr] for abbr in vn_payroll.CAP_OF} == {0}
	later = R.erp_amounts(
		month, PROGRESSIVE, ssa, R.stage_in_month(PROGRESSIVE, "TV"), days, False, EMPLOYEE, {}
	)
	assert later["BHXH"] > 0


def test_only_two_parts_with_workdays_split_a_month():
	def part(n: int, days: float) -> dict:
		return {(f"{R.SPLIT}#{n}", R.SPLIT_DAYS): days, (f"{R.SPLIT}#{n}", "4F_LTT2-Ăn trưa"): 100.0}

	month = {R.WORKDAYS: 26.0}
	assert not R.split_month(month)
	assert not R.split_month(
		{**month, **part(1, 0.0), **part(2, 26.0)}
	)  # the new salary row starts on the 1st
	assert not R.split_month({**month, **part(1, 26.0)})
	assert R.split_month({**month, **part(1, 10.0), **part(2, 16.0)})
