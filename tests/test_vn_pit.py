import math
import random
from datetime import date

import pytest

from vet_hrm import vn_pit

JUNE = date(2026, 6, 30)
DEC = date(2026, 12, 31)


def run(formula, **data):
	# Our own formula strings, evaluated the way hrms evaluates a Salary Component formula (component abbreviations
	# and slip fields as names; a component missing from the structure reads as 0).
	names = dict.fromkeys(
		(
			"TC",
			"PCAN",
			"PCAN_LSC",
			"BHXH",
			"BHYT",
			"BHTN",
			"custom_vn_dependants",
			"custom_vn_pit_commitment",
		),
		0,
	)
	return eval(formula, {"floor": math.floor, "max": max, "min": min}, names | data)


@pytest.mark.parametrize(
	("taxable", "tax"),
	[
		(-1, 0),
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


def test_progressive_sum_matches_the_quick_deduction_form():
	def progressive(t):
		tax, low = 0, 0
		for high, pct in ((10_000_000, 5), (30_000_000, 10), (60_000_000, 20), (100_000_000, 30), (None, 35)):
			if t > low:
				tax += ((t if high is None else min(t, high)) - low) * pct
			low = high or low
		return tax / 100

	rng = random.Random(2026)
	for t in [rng.randrange(0, 300_000_000, 1000) for _ in range(5000)]:
		assert vn_pit.monthly_pit(t, DEC) == round(progressive(t))


def test_formula_matches_the_function_to_the_dong():
	rng = random.Random(7)
	formula = vn_pit.pit_formula(DEC)
	for t in [rng.randrange(-1_000_000, 300_000_000) for _ in range(20000)]:
		assert run(formula, TNTT=t) == vn_pit.monthly_pit(t, DEC)


def test_family_deduction_2026():
	assert vn_pit.family_deduction(0, DEC) == 15_500_000
	assert vn_pit.family_deduction(2, DEC) == 27_900_000


def test_no_rules_before_2026():
	with pytest.raises(ValueError):
		vn_pit.rules_on(date(2025, 12, 31))


def test_taxable_income_leaves_out_exempt_overtime_and_lunch_up_to_the_cap():
	pay = dict(gross_pay=34_262_000, TC=2_262_000, PCAN=2_000_000, BHXH=2_080_000, BHYT=390_000, BHTN=260_000)
	# from July 2026 lunch is exempt up to 1.2M: 34.262 - 2.262 - 1.2 - 2.73 - 15.5 - 6.2
	assert run(vn_pit.taxable_formula(DEC), custom_vn_dependants=1, **pay) == 6_370_000
	# before July no cap is set here, so the whole cash lunch is taxable
	assert run(vn_pit.taxable_formula(JUNE), custom_vn_dependants=1, **pay) == 7_570_000
	assert run(vn_pit.taxable_formula(DEC), gross_pay=10_000_000) == 0


def test_taxable_gross_is_the_first_term_of_the_formulas():
	earnings = {"LTC": 30_000_000, "PCAN": 2_000_000, "TC": 2_262_000}
	insurance = dict(BHXH=2_080_000, BHYT=390_000, BHTN=260_000)
	gross = sum(earnings.values())
	assert vn_pit.taxable_gross(earnings, DEC) == gross - 2_262_000 - 1_200_000
	assert vn_pit.taxable_gross(earnings, JUNE) == gross - 2_262_000  # no lunch cap set before July
	assert vn_pit.taxable_gross(earnings, DEC, lunch=False) == gross - 2_262_000
	taxable = vn_pit.taxable_gross(earnings, DEC) - sum(insurance.values()) - vn_pit.family_deduction(1, DEC)
	assert (
		run(vn_pit.taxable_formula(DEC), gross_pay=gross, custom_vn_dependants=1, **earnings, **insurance)
		== taxable
	)
	withheld = vn_pit.half_up(vn_pit.taxable_gross(earnings, DEC, lunch=False) * vn_pit.WITHHOLDING_RATE)
	assert run(vn_pit.withholding_formula(), gross_pay=gross, **earnings) == withheld


@pytest.mark.parametrize(
	("payment", "commitment", "tax"),
	[(8_000_000, False, 800_000), (5_000_000, False, 500_000), (4_999_999, False, 0), (8_000_000, True, 0)],
)
def test_withholding_10(payment, commitment, tax):
	assert vn_pit.withholding_10(payment, commitment) == tax
	assert (
		run(vn_pit.withholding_formula(), gross_pay=payment, custom_vn_pit_commitment=int(commitment)) == tax
	)


def test_withholding_leaves_out_exempt_overtime():
	# 6M paid, 1M of it overtime within the limit: 10% of 5M
	assert run(vn_pit.withholding_formula(), gross_pay=6_000_000, TC=1_000_000) == 500_000
	assert run(vn_pit.withholding_formula(), gross_pay=5_500_000, TC=1_000_000) == 0
