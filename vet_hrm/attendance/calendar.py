"""Months and standard days of the payroll calendar. Pure: no Frappe."""

import re
from calendar import monthrange
from datetime import date, timedelta

# From this date a Saturday is a half working day (schedule V2 of the Lark Base); before it a whole one.
SATURDAY_HALF_FROM = date(2026, 11, 1)
SATURDAY, SUNDAY = 5, 6
_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def month_bounds(month: str) -> tuple[date, date]:
	"""First and last day of a month written `YYYY-MM`; anything else raises ValueError."""
	if not isinstance(month, str) or not _MONTH.fullmatch(month):
		raise ValueError(f"a month is written YYYY-MM, got {month!r}")
	year, number = int(month[:4]), int(month[5:])
	return date(year, number, 1), date(year, number, monthrange(year, number)[1])


def month_of(day: date) -> str:
	return f"{day.year:04d}-{day.month:02d}"


def days_of(month: str) -> list[date]:
	start, end = month_bounds(month)
	return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def standard_credit(day: date) -> float:
	"""What DAY adds to the standard working days of its month."""
	if day.weekday() < SATURDAY:
		return 1
	if day.weekday() == SATURDAY:
		return 0.5 if day >= SATURDAY_HALF_FROM else 1
	return 0


def standard_days(month: str) -> float:
	"""Standard working days of a month (Base table 2.1): Monday to Friday count 1, a Saturday 0.5 from
	SATURDAY_HALF_FROM (1 before), Sunday 0. Public holidays stay inside: they are paid days."""
	return float(sum(standard_credit(day) for day in days_of(month)))
