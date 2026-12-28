"""A month with a salary change (paid in parts), HR's forced insurance, and designer overtime on the slip: the pure rules, and
a slip of each evaluated with the formulas of the structure."""

import math
import random
from datetime import date, timedelta
from fractions import Fraction
from types import SimpleNamespace

import pytest

from vet_hrm import vn_payroll, vn_pit
from vet_hrm.payroll import design_overtime, overtime, split
from vet_hrm.payroll import month as rules
from vet_hrm.requests import rules as R
from vet_hrm.tests import fake_payroll as fake

JAN = date(2027, 1, 31)
START, END = date(2027, 1, 1), date(2027, 1, 31)
MONTH_DAYS = 23.5
STANDARD = MONTH_DAYS  # an official position: no stage deduction


@pytest.fixture(autouse=True)
def synthetic_policy(monkeypatch):
	monkeypatch.setattr(vn_payroll, "VERIFIED_POLICIES", fake.policies())


def row(rng: random.Random, from_date: date, full: bool = False, **over) -> SimpleNamespace:
	"""A made-up salary row of a salary assignment."""
	return SimpleNamespace(
		**{**fake.assignment(rng), "from_date": from_date, "custom_vn_full_cong": int(full), **over}
	)


def days_of(first: date, last: date, credit: float = 1) -> dict:
	"""A day's credit of every working day of the range (no Sunday)."""
	return {
		d: credit
		for d in (first + timedelta(days=n) for n in range((last - first).days + 1))
		if d.weekday() != 6
	}


# ---------------------------------------------------------------- the parts of a month


def test_the_parts_are_the_rows_in_force_with_the_days_of_each():
	rng = random.Random(1)
	old, new = row(rng, date(2026, 6, 1)), row(rng, date(2027, 1, 20))
	first, second = split.parts([old, new], START, END)
	assert (first.row, first.first, first.last) == (old, START, date(2027, 1, 19))
	assert (second.row, second.first, second.last) == (new, date(2027, 1, 20), END)
	# A joiner's month starts the day they join.
	joined = date(2027, 1, 12)
	assert split.parts([old], joined, END)[0].first == joined


def test_a_day_is_paid_on_the_row_in_force_that_day():
	rng = random.Random(2)
	old, new = row(rng, date(2026, 6, 1)), row(rng, date(2027, 1, 20))
	month = split.parts([old, new], START, END)
	assert split.row_on(month, date(2027, 1, 19)) is old
	assert split.row_on(month, date(2027, 1, 20)) is new
	assert split.row_on(month, END) is new


@pytest.mark.parametrize(
	("total", "new_raw", "old_full", "new_full", "expected"),
	[
		(23.5, 9, False, False, (14.5, 9)),  # a whole month: the days since the raise are the new part
		(20, 9, False, False, (11, 9)),
		(30, 9, False, False, (14.5, 9)),  # above the standard days: the older part gives way
		(5, 9, False, False, (0, 5)),  # HR's total is below the days counted: the new part is cut
		(12, 9, False, True, (3, 20.5)),  # a full-day-credit new row takes what the old does not
		(12, 9, True, False, (14.5, 9)),
	],
)
def test_the_paid_days_are_split_between_the_old_and_the_new_row(
	total, new_raw, old_full, new_full, expected
):
	assert split.paid_split(total, new_raw, STANDARD, old_full, new_full) == expected
	old, new = split.paid_split(total, new_raw, STANDARD, old_full, new_full)
	assert old + new <= STANDARD


@pytest.mark.parametrize(
	"record", [{START: 0}, {START: 1}, days_of(START, END)], ids=["no punch", "a holiday", "punched"]
)
def test_a_raise_of_full_day_credit_staff_counts_from_its_day_whatever_they_punched(record):
	rng = random.Random(4)
	rows = [row(rng, date(2026, 1, 1), full=True), row(rng, date(2027, 1, 20), full=True)]
	paid = split.paid(split.parts(rows, START, END), record, sum(record.values()), STANDARD, False)
	# From Wednesday 20 to Sunday 31 January 2027: eight weekdays and two Saturdays.
	assert (paid.old, paid.new) == ([(rows[0], STANDARD - 9)], 9)


@pytest.mark.parametrize(
	("full", "expected"),
	[
		((True, True, True), (6.5, 8, 9)),
		((True, True, False), (6.5, 17, 0)),  # nothing punched on the new row, which is not full-day-credit
		((True, False, True), (6.5, 8, 9)),  # the plain row takes what the others leave
	],
)
def test_each_full_day_credit_row_of_three_counts_its_own_working_days(full, expected):
	rng = random.Random(5)
	firsts = (date(2026, 1, 1), date(2027, 1, 9), date(2027, 1, 20))
	rows = [row(rng, first, full=is_full) for first, is_full in zip(firsts, full, strict=True)]
	paid = split.paid(split.parts(rows, START, END), {START: 0}, 0, STANDARD, False)
	assert (*(days for _row, days in paid.old), paid.new) == expected


def test_the_days_of_every_older_part_are_counted_and_the_total_is_kept():
	rng = random.Random(3)
	rows = [row(rng, date(2026, 1, 1)), row(rng, date(2027, 1, 10)), row(rng, date(2027, 1, 20))]
	month = split.parts(rows, START, END)
	days = days_of(START, END)
	total = sum(days.values())
	paid = split.paid(month, days, total, STANDARD, False)
	assert [r for r, _ in paid.old] == rows[:2]
	assert sum(d for _, d in paid.old) + paid.new == pytest.approx(min(total, STANDARD))
	assert paid.new == split.days_in(days, date(2027, 1, 20), END)
	assert paid.ls_days == paid.new
	# One row: nothing is split, the slip pays the month's total.
	one = split.paid(split.parts(rows[:1], START, END), days, total, STANDARD, False)
	assert (one.old, one.new, one.ls_days) == ([], None, 0)


def test_the_older_rows_pay_their_days_with_the_formulas_of_the_slip():
	rng = random.Random(4)
	old = row(rng, date(2026, 6, 1), custom_vn_lunch=fake.amount(rng))
	salary, lunch = split.old_amounts([(old, 14.5)], STANDARD, MONTH_DAYS)
	assert salary == math.floor(old.base * 14.5 / STANDARD + 0.5)
	assert lunch == math.floor(old.custom_vn_lunch * 14.5 / MONTH_DAYS + 0.5)
	assert split.old_amounts([(old, 0)], STANDARD, MONTH_DAYS) == (0, 0)
	assert split.old_amounts([], STANDARD, MONTH_DAYS) == (0, 0)


# ---------------------------------------------------------------- a split-month payslip


def test_a_raise_on_the_20th_pays_each_part_on_its_own_row_and_keeps_the_insurance():
	rng = random.Random(5)
	old = row(rng, date(2026, 6, 1))
	new = row(rng, date(2027, 1, 20), base=old.base + fake.amount(rng))
	month = split.parts([old, new], START, END)
	days = days_of(START, END)
	total = sum(days.values())
	paid = split.paid(month, days, total, STANDARD, False)
	salary, lunch = split.old_amounts(paid.old, STANDARD, MONTH_DAYS)
	fields = rules.slip_fields(
		"2027-01",
		MONTH_DAYS,
		"CT",
		total,
		False,
		paid.ls_days,
		False,
		split=(sum(d for _, d in paid.old), paid.new),
	)
	# The slip pays the days of the new row; the insurance counts the whole month, so a raise does not drop it.
	assert fields["custom_vn_paid_days"] == paid.new
	assert fields["custom_vn_insured"] == 1
	values = vars(new) | fields | {"custom_vn_dependants": 0}
	extra = {"LTC_LSC": salary, "PCAN_LSC": lunch}
	out = vn_payroll.evaluate("progressive", JAN, values, extra, region=1)
	assert out["LTC"] == math.floor(new.base * paid.new / STANDARD + 0.5)
	assert out["PCAN"] == math.floor(new.custom_vn_lunch * paid.new / MONTH_DAYS + 0.5)
	assert out["PCNC"] == new.custom_vn_childcare  # the allowances of the slip are paid in full
	gross = sum(out[a] for a in vn_payroll.EARNINGS) + salary + lunch
	whole = sum(out[a] for a in vn_payroll.EARNINGS) - out["LTC"] - out["PCAN"]
	assert gross == out["LTC"] + salary + out["PCAN"] + lunch + whole
	# The pay of the month is the two parts: close to the new row's base over the new days plus the old row's over the old.
	assert out["LTC"] + salary == pytest.approx(
		new.base * paid.new / STANDARD + old.base * sum(d for _, d in paid.old) / STANDARD, abs=1
	)


def test_a_part_time_split_uses_the_stage_standard_days():
	rng = random.Random(6)
	old, new = row(rng, date(2026, 6, 1)), row(rng, date(2027, 1, 20))
	standard = vn_payroll.standard_days(MONTH_DAYS, "PT")
	paid = split.paid(split.parts([old, new], START, END), days_of(START, END), 21, standard, False)
	assert sum(d for _, d in paid.old) + paid.new == pytest.approx(min(21, standard))


def test_a_joiner_with_a_raise_counts_the_insurance_days_from_the_joining_row():
	rng = random.Random(7)
	first, later = row(rng, date(2027, 1, 22)), row(rng, date(2027, 1, 28))
	month = split.parts([first, later], date(2027, 1, 22), END)
	days = days_of(date(2027, 1, 22), END)
	paid = split.paid(month, days, sum(days.values()), STANDARD, True)
	assert paid.ls_days == pytest.approx(sum(days.values()))
	fields = rules.slip_fields(
		"2027-01",
		MONTH_DAYS,
		"CT",
		sum(days.values()),
		False,
		paid.ls_days,
		True,
		split=(sum(d for _, d in paid.old), paid.new),
	)
	assert fields["custom_vn_insured"] == 0  # a joiner of 14 or fewer days carries no insurance


# ---------------------------------------------------------------- overtime on each day's row


def test_overtime_is_paid_on_the_row_in_force_on_each_day():
	rng = random.Random(8)
	old, new = row(rng, date(2026, 6, 1)), row(rng, date(2027, 1, 20))
	month = split.parts([old, new], START, END)
	entries = [(date(2027, 1, 5), 120, 0, "NT"), (date(2027, 1, 25), 120, 0, "NT")]
	within, over = overtime.overtime_pay(entries, lambda day: split.row_on(month, day).base, MONTH_DAYS)
	expected = sum(
		overtime.entry_pay(120, 0, "NT", overtime.hourly_wage(r.base, MONTH_DAYS)) for r in (old, new)
	)
	assert over == 0
	assert within == overtime.half_up(expected)
	# One base for every entry is what a fixed number gives.
	assert overtime.overtime_pay(entries, old.base, MONTH_DAYS) != (within, over) or old.base == new.base


# ---------------------------------------------------------------- HR forces the insurance


def test_hr_forces_the_insurance_on_or_off_whatever_the_14_day_rule_says():
	rng = random.Random(9)
	short, full = 6, MONTH_DAYS
	for hr_flag in (True, False):
		for paid in (short, full):
			fields = rules.slip_fields("2027-01", MONTH_DAYS, "CT", paid, False, hr_flag=hr_flag)
			assert fields["custom_vn_insured"] == int(hr_flag)
	assert rules.slip_fields("2027-01", MONTH_DAYS, "CT", short, False)["custom_vn_insured"] == 0
	assert rules.slip_fields("2027-01", MONTH_DAYS, "CT", full, False)["custom_vn_insured"] == 1
	# Forced on, the funds are paid on the insured wage of the slip's row.
	ssa = fake.assignment(rng)
	fields = rules.slip_fields("2027-01", MONTH_DAYS, "CT", short, False, hr_flag=True)
	out = vn_payroll.evaluate("progressive", JAN, ssa | fields, region=1)
	assert all(out[abbr] > 0 for abbr in vn_payroll.EMPLOYEE_INSURANCE)
	off = rules.slip_fields("2027-01", MONTH_DAYS, "CT", full, False, hr_flag=False)
	out = vn_payroll.evaluate("progressive", JAN, ssa | off, region=1)
	assert not any(out[abbr] for abbr in vn_payroll.EMPLOYEE_INSURANCE)


def test_an_employee_without_a_row_follows_the_rules():
	flags = rules.insurance_flags([("E1", rules.INSURANCE_ON), ("E2", rules.INSURANCE_OFF)])
	assert flags == {"E1": True, "E2": False}
	assert flags.get("E3") is None


# ---------------------------------------------------------------- designer overtime


@pytest.mark.parametrize(("day_type", "coefficient"), [("NT", 1), ("CN", 2), ("NL", 3)])
def test_designer_overtime_pays_items_times_price_times_the_day_coefficient(day_type, coefficient):
	rng = random.Random(10)
	prices = {"Item A": fake.amount(rng), "Item B": fake.amount(rng)}
	asked = [(day_type, [("Item A", 3), ("Item B", 1)])]
	assert design_overtime.month_pay(asked, prices) == coefficient * (3 * prices["Item A"] + prices["Item B"])


def test_designer_overtime_of_several_requests_adds_up_and_rounds_once():
	prices = {"Item A": Fraction(1001, 3)}  # a price with a fraction of a dong
	asked = [("NT", [("Item A", 1)]), ("NT", [("Item A", 1)]), ("NT", [("Item A", 1)])]
	assert design_overtime.month_pay(asked, {"Item A": float(prices["Item A"])}) == 1001
	assert design_overtime.month_pay([], prices) == 0


def test_an_item_without_a_price_is_named_not_paid_as_zero():
	asked = [("NT", [("Item A", 1), ("Item B", 2)])]
	assert design_overtime.unpriced(asked, {"Item A": 5}) == ["Item B"]
	assert design_overtime.unpriced(asked, {"Item A": 5, "Item B": 0}) == ["Item B"]
	assert design_overtime.unpriced(asked, {"Item A": 5, "Item B": 5}) == []


def test_the_items_of_a_request_are_checked():
	assert design_overtime.items_problem([]) == "empty"
	assert design_overtime.items_problem([("A", 0)]) == "quantity"
	assert design_overtime.items_problem([("A", design_overtime.MAX_QUANTITY)]) is None
	assert design_overtime.items_problem([("A", design_overtime.MAX_QUANTITY + 1)]) == "quantity"
	assert design_overtime.items_problem([("A", 1), ("B", 10**9)]) == "quantity"
	assert design_overtime.items_problem([("A", 1), ("A", 2)]) == "duplicate"
	assert design_overtime.items_problem([("A", 1), ("B", 2)]) is None


def test_a_designer_overtime_line_is_taxable_and_outside_the_insurance():
	rng = random.Random(11)
	ssa = fake.assignment(rng)
	ssa["base"] *= 20  # well above the family deductions, so the taxable income is not clamped at 0
	d = {
		"custom_vn_month_days": MONTH_DAYS,
		"custom_vn_standard_days": STANDARD,
		"custom_vn_paid_days": STANDARD,
	}
	values = ssa | d | {"custom_vn_insured": 1, "custom_vn_dependants": 0}
	without = vn_payroll.evaluate("progressive", JAN, values, region=1)
	bonus = fake.amount(rng)
	with_line = vn_payroll.evaluate("progressive", JAN, values, {"TCTK": bonus}, region=1)
	# The insured wage is the salary row's: the funds do not move. The whole line is taxable income.
	assert {a: with_line[a] for a in vn_payroll.EMPLOYEE_INSURANCE} == {
		a: without[a] for a in vn_payroll.EMPLOYEE_INSURANCE
	}
	assert with_line["TNTT"] == without["TNTT"] + bonus
	assert "TCTK" not in vn_pit.EXEMPT_EARNINGS


def test_a_sunday_business_trip_is_paid_in_money_on_the_row_of_its_day():
	rng = random.Random(12)
	old, new = row(rng, date(2026, 6, 1)), row(rng, date(2027, 1, 20))
	month = split.parts([old, new], START, END)
	trips = [(date(2027, 1, 10), 1), (date(2027, 1, 24), 0.5)]
	pay = overtime.sunday_trip_pay(trips, lambda day: split.row_on(month, day).base, MONTH_DAYS)
	expected = (
		Fraction(old.base) / Fraction(str(MONTH_DAYS)) + Fraction(new.base) / Fraction(str(MONTH_DAYS)) / 2
	)
	assert pay == overtime.half_up(expected)
	assert overtime.sunday_trip_pay([], lambda day: old.base, MONTH_DAYS) == 0
	with pytest.raises(ValueError):
		overtime.sunday_trip_pay(trips, lambda day: old.base, 0)


def test_the_sunday_trip_line_is_taxable_and_outside_the_insurance():
	rng = random.Random(13)
	ssa = fake.assignment(rng)
	ssa["base"] *= 20
	d = {
		"custom_vn_month_days": MONTH_DAYS,
		"custom_vn_standard_days": STANDARD,
		"custom_vn_paid_days": STANDARD,
	}
	values = ssa | d | {"custom_vn_insured": 1, "custom_vn_dependants": 0}
	without = vn_payroll.evaluate("progressive", JAN, values, region=1)
	pay = fake.amount(rng)
	with_line = vn_payroll.evaluate("progressive", JAN, values, {rules.SUNDAY_TRIP: pay}, region=1)
	assert {a: with_line[a] for a in vn_payroll.EMPLOYEE_INSURANCE} == {
		a: without[a] for a in vn_payroll.EMPLOYEE_INSURANCE
	}
	assert with_line["TNTT"] == without["TNTT"] + pay
	assert rules.SUNDAY_TRIP not in vn_pit.EXEMPT_EARNINGS


def test_a_holiday_credit_counts_in_the_part_of_the_month_it_falls_in():
	rng = random.Random(14)
	old, new = row(rng, date(2026, 6, 1)), row(rng, date(2027, 1, 20))
	month = split.parts([old, new], START, END)
	days = {date(2027, 1, 18): 1, date(2027, 1, 20): 1, date(2027, 1, 21): 1}  # a paid holiday on the 21st
	paid = split.paid(month, days, 3, STANDARD, False)
	assert [days_ for _row, days_ in paid.old] == [1] and paid.new == 2


def test_the_parallel_run_owns_only_the_older_components():
	assert rules.owned_components(True) == ("TC", "TCVG", "TU", "TUT")
	assert rules.owned_components(False) == rules.OWNED_COMPONENTS


def test_the_run_owns_the_new_components_and_the_type_is_registered_like_overtime_by_the_hour():
	assert {rules.OLD_SALARY, rules.OLD_LUNCH, rules.DESIGN_OVERTIME} <= set(rules.OWNED_COMPONENTS)
	kind = next(k for k in R.REQUEST_TYPES if k["request_type"] == R.DESIGN_OVERTIME)
	assert R.steps(kind["approval_chain"]) == (R.QLTT, R.HCNS)  # the leader, then HR
	assert not kind["is_overtime"]  # overtime by the hour is a different type
	assert not kind["counts_as_workday"] and not kind["voids_punch"]
