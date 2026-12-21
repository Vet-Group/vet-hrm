"""Overtime pay of one employee and one month, and its split into the part within the legal hour limits (exempt from
income tax, component `TC`) and the part above them (taxable, component `TCVG`). Pure rules, no Frappe.

Rates: HR's answer of 2026-12-19 (the legal rates): 150 % on a working day, 200 % on a weekly rest day, 300 % on a
public holiday, night work +30 % of the hourly wage, night overtime a further +20 % of its overtime pay (Labour Code
2019 Article 98, Decree 145/2020/ND-CP Article 55). Limits: 40 hours a month and 200 hours a year (Article 107).
Exact fractions all the way, rounded once to the dong at the end, so the two parts always add up to the total.
"""

import math
from collections.abc import Callable
from datetime import date
from fractions import Fraction

RATE_SOURCE = "Labour Code 2019 Article 98, Decree 145/2020/ND-CP Article 55 (HR's answer of 2026-12-19)"
LIMIT_SOURCE = "Labour Code 2019 Article 107"
# The Labour Code 45/2019/QH14 is in force from 2021-01-01 (the limits); Decree 145/2020/ND-CP from 2021-02-01 (the rates).
LIMIT_FROM, RATE_FROM = date(2021, 1, 1), date(2021, 2, 1)
# Day types of `requests.rules.day_type`: a working day (Saturday included), Sunday, a public holiday.
COEFFICIENT = {"NT": Fraction(3, 2), "CN": Fraction(2), "NL": Fraction(3)}
NIGHT_PREMIUM = Fraction(3, 10)  # of the hourly wage, on each night minute
NIGHT_OVERTIME_PREMIUM = Fraction(1, 5)  # of the overtime pay of a night minute
MONTH_LIMIT_MINUTES = 40 * 60
YEAR_LIMIT_MINUTES = 200 * 60
# The Base divides overtime hours by 7 to get overtime days although the schedule is 7.5 hours; kept so that pay does not
# fall at the cutover. HR may ask for the schedule's hours instead: change it here, one place.
HOURS_PER_DAY = 7


def _exact(value) -> Fraction:
	return Fraction(str(value))


def hourly_wage(base: float, month_days: float) -> Fraction:
	"""One hour of pay: the salary row's base over the month's standard days, over the hours of a day."""
	days = _exact(month_days)
	if days <= 0:
		raise ValueError("the month has no standard days")
	return _exact(base) / days / HOURS_PER_DAY


def minute_factor(day_type: str, night: bool) -> Fraction:
	"""The multiple of the hourly wage that one minute of overtime pays (divide by 60 for the minute)."""
	coefficient = COEFFICIENT[day_type]
	return coefficient + NIGHT_PREMIUM + NIGHT_OVERTIME_PREMIUM * coefficient if night else coefficient


def entry_pay(day_minutes: int, night_minutes: int, day_type: str, hourly: Fraction) -> Fraction:
	return (
		hourly
		* (day_minutes * minute_factor(day_type, False) + night_minutes * minute_factor(day_type, True))
		/ 60
	)


def half_up(value: Fraction) -> int:
	return math.floor(value + Fraction(1, 2))


def sunday_trip_pay(
	trips: list[tuple[date, float]], base_on: Callable[[date], float], standard_days: float
) -> int:
	"""The Sunday credit of business trips, paid in money as the Base does: the base of the salary row in force on the trip's
	day over the month's standard days, times the credit. Summed over the month and rounded once."""
	if not trips:
		return 0
	standard = Fraction(str(standard_days))
	if not standard:
		raise ValueError("A month with no standard days has no daily wage.")
	return half_up(sum(Fraction(base_on(day)) * Fraction(str(cong)) / standard for day, cong in trips))


def overtime_pay(
	entries: list[tuple],
	base: float | Callable[[date], float],
	month_days: float,
	minutes_before_in_year: int = 0,
) -> tuple[int, int]:
	"""(pay within the limits, pay above them) of the month's approved overtime, in dong.

	`entries`: (date, day minutes, night minutes, day type) in the order they started, as `requests.api.month_overtime`
	gives them; `minutes_before_in_year`: the overtime minutes of the earlier months of the same year. The room left in
	the month is the smaller of the month's limit and what is left of the year's; an entry that crosses it is split by
	its minutes. `base` is the salary row's base, or a function of the day of an entry that gives the base of the row in
	force that day (a month with a salary change pays each entry on its own row).
	"""
	base_on = base if callable(base) else (lambda _day: base)
	room = max(0, min(MONTH_LIMIT_MINUTES, YEAR_LIMIT_MINUTES - minutes_before_in_year))
	total = within = Fraction(0)
	used = 0
	for _day, day_minutes, night_minutes, day_type in entries:
		minutes = day_minutes + night_minutes
		if not minutes:
			continue
		pay = entry_pay(day_minutes, night_minutes, day_type, hourly_wage(base_on(_day), month_days))
		fits = max(0, min(minutes, room - used))
		used += minutes
		total += pay
		within += pay * Fraction(fits, minutes)
	paid_within = half_up(within)
	return paid_within, half_up(total) - paid_within
