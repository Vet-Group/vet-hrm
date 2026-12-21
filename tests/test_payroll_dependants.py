"""The dependants of a payroll month from dated rows, and that the tax of a slip follows the number of its month."""

import random
from datetime import date

from vet_hrm import vn_payroll, vn_pit
from vet_hrm.payroll import dependants
from vet_hrm.tests import fake_payroll as fake

JAN, MAR = date(2027, 1, 31), date(2027, 3, 31)
# One dependant from January, a second from the middle of February, the first one ends in March.
ROWS = [(date(2027, 1, 1), date(2027, 3, 31)), (date(2027, 2, 15), None), (None, None)]


def test_the_count_changes_by_month_and_a_row_without_a_start_counts_in_none():
	assert [
		dependants.count(ROWS, month) for month in ("2026-12", "2027-01", "2027-02", "2027-03", "2027-04")
	] == [
		0,
		1,
		2,
		2,
		1,
	]


def test_a_row_counts_from_the_month_of_its_start_to_the_month_of_its_end():
	row = (date(2027, 1, 31), date(2027, 2, 1))
	assert [dependants.count([row], month) for month in ("2026-12", "2027-01", "2027-02", "2027-03")] == [
		0,
		1,
		1,
		0,
	]


def test_the_tax_of_a_slip_uses_the_count_of_its_month():
	rng, lower = random.Random(5), 0
	deduction = vn_pit.rules_on(MAR)["dependant_deduction"]
	assert dependants.count(ROWS, "2027-03") - dependants.count(ROWS, "2027-01") == 1
	for _ in range(50):
		slip = fake.assignment(rng) | fake.days(rng) | {"custom_vn_insured": 1}
		tntt = {}
		for day, month in ((JAN, "2027-01"), (MAR, "2027-03")):
			values = slip | {"custom_vn_dependants": dependants.count(ROWS, month)}
			tntt[month] = vn_payroll.evaluate("progressive", day, values, region=vn_payroll.PAYROLL_REGION)[
				"TNTT"
			]
		assert tntt["2027-03"] == max(0, tntt["2027-01"] - deduction)
		lower += tntt["2027-03"] < tntt["2027-01"]
	assert lower  # the second dependant lowered the taxable income of some slip


def test_rows_to_add_fill_the_base_count_and_a_second_run_adds_none():
	assert dependants.placeholder_rows(2, 0) == 2
	assert dependants.placeholder_rows(2, 1) == 1
	assert dependants.placeholder_rows(2, 2) == 0
	assert dependants.placeholder_rows(1, 3) == 0
