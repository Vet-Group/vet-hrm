from datetime import date

import pytest

from vet_hrm import vn_pit

DEC = date(2026, 12, 31)


@pytest.mark.parametrize(
	("taxable", "tax"),
	[
		(0, 0),
		(10_000_000, 500_000),
		(30_000_000, 2_500_000),
		(60_000_000, 8_500_000),
		(100_000_000, 20_500_000),
		(150_000_000, 38_000_000),
	],
)
def test_bracket_edges(taxable, tax):
	assert vn_pit.monthly_pit(taxable, DEC) == tax


@pytest.mark.parametrize(
	"taxable", [0, 1, 9_999_999, 10_000_001, 25_000_000, 59_999_999, 60_000_001, 99_000_000, 2e8]
)
def test_formula_matches_the_table(taxable):
	formula = vn_pit.pit_formula(DEC)
	# Our own formula string, evaluated the way hrms evaluates a Salary Component formula.
	assert eval(formula, {"round": round, "max": max}, {"TNTT": taxable}) == vn_pit.monthly_pit(taxable, DEC)


def test_family_deduction_2026():
	assert vn_pit.family_deduction(0, DEC) == 15_500_000
	assert vn_pit.family_deduction(2, DEC) == 27_900_000


def test_no_rules_before_2026():
	with pytest.raises(ValueError):
		vn_pit.rules_on(date(2025, 12, 31))


@pytest.mark.parametrize(
	("payment", "commitment", "tax"),
	[(8_000_000, False, 800_000), (5_000_000, False, 500_000), (4_999_999, False, 0), (8_000_000, True, 0)],
)
def test_withholding_10(payment, commitment, tax):
	assert vn_pit.withholding_10(payment, commitment) == tax
