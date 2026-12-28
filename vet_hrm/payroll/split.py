"""A month with a salary change: the month is paid in parts, each on the salary row in force for its days (the Base's
table 39.5). Pure rules, no Frappe.

The newest row carries the slip (its insured wage, its allowances in full, the days paid on it). The days paid on the
older rows come back as the two earnings `LTC_LSC` (salary) and `PCAN_LSC` (lunch), each part rounded to the dong with the
formulas of the slip. A row is any object with `from_date`, `base`, `custom_vn_lunch` and `custom_vn_full_cong`.
"""

import math
from datetime import date, timedelta
from typing import NamedTuple

from vet_hrm.attendance import calendar


class Part(NamedTuple):
	row: object
	first: date
	last: date


class Paid(NamedTuple):
	"""`old`: (row, days paid on it) of each earlier row of the month; `new`: days paid on the newest row, None when the
	month has one row (the slip then pays the month's total); `ls_days`: workdays since the row that started the month's
	change (the first row of a joiner, else the newest)."""

	old: list
	new: float | None
	ls_days: float


def parts(chain: list, anchor: date, end: date) -> list[Part]:
	"""The rows in force in the month, oldest first: `chain` starts with the row in force on `anchor` (the start of the
	month or the day a joiner joins) and goes on with each row that starts later, up to `end`."""
	firsts = [anchor, *(row.from_date for row in chain[1:])]
	lasts = [first - timedelta(days=1) for first in firsts[1:]] + [end]
	return [Part(row, first, last) for row, first, last in zip(chain, firsts, lasts, strict=True)]


def row_on(month_parts: list[Part], day: date):
	"""The salary row in force on `day`; a day before the first part belongs to the first."""
	return next((part.row for part in reversed(month_parts) if part.first <= day), month_parts[0].row)


def days_in(days: dict, first: date, last: date) -> float:
	return sum(value for day, value in days.items() if first <= day <= last)


def paid_split(month_total: float, new_raw: float, standard: float, old_full: bool, new_full: bool):
	"""(days paid on the older rows, days paid on the newest row). The month's paid total is `month_total` (HR's extra
	credit included) up to the standard days, the standard days when a row is "full-day-credit"; the newest row has the days
	counted from its start. A full-day-credit row takes what the other row does not."""
	old_raw = max(month_total - new_raw, 0)
	if new_full and not old_full:
		old = min(old_raw, standard)
		return old, standard - old
	if old_full and not new_full:
		new = min(new_raw, standard)
		return standard - new, new
	total = standard if old_full and new_full else min(month_total, standard)
	new = min(new_raw, total)
	return total - new, new


def _raw(part: Part, days: dict) -> float:
	"""The days of PART before any cap: those of the workday record, or the working days of the calendar on a
	"full-day-credit" row. Whoever has such a row need not punch, so the record does not say how long it was in force."""
	if not part.row.custom_vn_full_cong:
		return days_in(days, part.first, part.last)
	span = range((part.last - part.first).days + 1)
	return sum(calendar.standard_credit(part.first + timedelta(days=n)) for n in span)


def _allocate(paid: float, raws: list[float]) -> list[float]:
	"""Share `paid` days over the older parts, the oldest first; what the raw days do not cover goes to the last."""
	left, shares = paid, []
	for raw in raws:
		share = min(raw, left)
		shares.append(share)
		left -= share
	shares[-1] += left
	return shares


def paid(month_parts: list[Part], days: dict, month_total: float, standard: float, joiner: bool) -> Paid:
	"""The days paid on each part of a month, from the days of the workday record (`days`: date to the day's credit)."""
	newest = month_parts[-1]
	started = month_parts[0].row.from_date if joiner else newest.first
	ls_days = days_in(days, started, newest.last) if joiner or len(month_parts) > 1 else 0
	if len(month_parts) == 1:
		return Paid([], None, ls_days)
	older = month_parts[:-1]
	old_full = any(part.row.custom_vn_full_cong for part in older)
	old_days, new_days = paid_split(
		month_total,
		# the total less the days recorded since the raise are the older rows' unless one of them is full-day-credit
		_raw(newest, days) if old_full else days_in(days, newest.first, newest.last),
		standard,
		old_full,
		bool(newest.row.custom_vn_full_cong),
	)
	shares = _allocate(old_days, [_raw(part, days) for part in older])
	return Paid([(part.row, share) for part, share in zip(older, shares, strict=True)], new_days, ls_days)


def old_amounts(old: list, standard: float, month_days: float) -> tuple[int, int]:
	"""(salary, lunch) of the days paid on the older rows: base over the position's standard days, lunch over the month's
	standard days, the formulas of the slip, rounded per row."""
	salary = lunch = 0
	for row, days in old:
		if days > 0 and standard:
			salary += math.floor((row.base or 0) * days / standard + 0.5)
		if days > 0 and month_days:
			lunch += math.floor((row.custom_vn_lunch or 0) * days / month_days + 0.5)
	return salary, lunch
