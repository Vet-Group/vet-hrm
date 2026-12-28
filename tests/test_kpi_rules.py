import random
from datetime import date

import pytest

from vet_hrm import vn_payroll, vn_pit
from vet_hrm.payroll import kpi_rules as K

JAN, FEB = date(2027, 1, 31), date(2027, 2, 28)
PAY_DAY, NEXT_MONTH = date(2027, 2, 10), date(2027, 3, 10)


def slip(gross, insurance=525_000, dependants=0, day=JAN):
	"""(taxable amount before the family deductions, tax withheld) of a made-up slip."""
	base = K.slip_base({"LTC": gross}, {"BHXH": insurance}, day)
	return base, vn_pit.monthly_pit(max(0, base - vn_pit.family_deduction(dependants, day)), day)


def test_the_worked_example():
	paid = [slip(20_000_000)]
	assert paid == [(19_475_000, 198_750)]
	assert K.tax(15_000_000, K.PROGRESSIVE, PAY_DAY, paid=paid) == 1_198_750


@pytest.mark.parametrize("gross", [18_000_000, 30_000_000, 50_000_000, 90_000_000, 130_000_000])
def test_salary_and_kpi_apart_are_taxed_as_one_payment(gross):
	for kpi in (1, 999_999, 12_345_678, 80_000_000):
		base, withheld = slip(gross, dependants=1)
		together = vn_pit.monthly_pit(max(0, base + kpi - vn_pit.family_deduction(1, JAN)), JAN)
		assert (
			K.tax(kpi, K.PROGRESSIVE, PAY_DAY, paid=[(base, withheld)], dependants=1) == together - withheld
		)


def test_a_deduction_the_salary_did_not_use_up_is_left_for_the_kpi():
	paid = [slip(10_000_000)]  # 6,025,000 of the deduction is left
	assert K.tax(6_025_000, K.PROGRESSIVE, PAY_DAY, paid=paid) == 0
	assert K.tax(7_025_000, K.PROGRESSIVE, PAY_DAY, paid=paid) == 50_000


def test_the_kpis_of_one_payment_month_add_up_in_any_split():
	rng = random.Random(7)
	for _ in range(300):
		paid = [slip(rng.randrange(5_000_000, 120_000_000, 1000), dependants=rng.randrange(3))]
		first, second = rng.randrange(1, 40_000_000), rng.randrange(1, 40_000_000)
		dependants = 0
		one = K.tax(first, K.PROGRESSIVE, PAY_DAY, paid=paid, dependants=dependants)
		two = K.tax(second, K.PROGRESSIVE, PAY_DAY, paid=[*paid, (first, one)], dependants=dependants)
		assert one + two == K.tax(first + second, K.PROGRESSIVE, PAY_DAY, paid=paid, dependants=dependants)


def test_a_late_kpi_is_taxed_with_the_salary_paid_in_its_own_month():
	"""The KPI of January paid in March goes with the salary of February, paid in March."""
	february = slip(40_000_000, day=FEB)
	late = K.tax(10_000_000, K.PROGRESSIVE, NEXT_MONTH, paid=[february])
	assert late == vn_pit.monthly_pit(february[0] + 10_000_000 - 15_500_000, FEB) - february[1]


def test_without_a_salary_in_the_month_the_whole_deduction_is_the_kpis():
	assert K.tax(15_500_000, K.PROGRESSIVE, PAY_DAY) == 0
	assert K.tax(16_500_000, K.PROGRESSIVE, PAY_DAY) == 50_000


def test_the_tax_is_never_below_zero():
	assert K.tax(1_000_000, K.PROGRESSIVE, PAY_DAY, paid=[(19_475_000, 9_000_000)]) == 0


@pytest.mark.parametrize(
	("kpi", "commitment", "withheld"),
	[(4_999_999, False, 0), (5_000_000, False, 500_000), (5_000_000, True, 0)],
)
def test_without_a_long_contract_each_payment_stands_alone(kpi, commitment, withheld):
	paid = [(8_000_000, 800_000)]
	assert K.tax(kpi, K.FLAT, PAY_DAY, paid=paid, commitment=commitment) == withheld


def test_the_base_of_a_slip_is_the_first_term_of_its_taxable_income():
	earnings = {"LTC": 20_000_000, "PCAN": 1_500_000, "TC": 2_000_000, "TCVG": 300_000, "TKPI": 1_000_000}
	insurance = dict.fromkeys(vn_payroll.EMPLOYEE_INSURANCE, 100_000)
	base = K.slip_base(earnings, insurance | {"TU": 5_000_000, "TNCN": 1}, JAN)
	assert base == 20_000_000 + 1_500_000 - 1_200_000 + 300_000 + 1_000_000 - 300_000


@pytest.mark.parametrize(
	("month", "day", "problem"),
	[
		("2027-01", PAY_DAY, None),
		("2027-01", NEXT_MONTH, None),
		("2027-01", JAN, "pay_date"),
		("2026-12", PAY_DAY, "month"),
		("2027-13", PAY_DAY, "month"),
		("01/2027", PAY_DAY, "month"),
	],
)
def test_the_month_and_the_pay_date(month, day, problem):
	assert K.month_problem(month, day) == problem


def test_lines_that_cannot_be_kept():
	lines = [
		{"employee": "A", "kpi": 1},
		{"employee": "B", "kpi": 0},
		{"employee": "C", "kpi": 1.5},
		{"employee": "D", "kpi": True},
		{"employee": "A", "kpi": 2},
	]
	assert K.line_problems(lines) == {"twice": ["A"], "amount": ["B", "C", "D"]}
	assert K.line_problems([{"employee": "A", "kpi": 5}]) == {}
