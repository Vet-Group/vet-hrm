"""The days a Holiday List gives off, as every reader takes them. A row that is no weekly off is a public holiday, which is
paid. A weekly off on another day than a Sunday is, from 2027 on, a day the company closes without pay (the days HR adds to
a holiday): as on a holiday nobody is asked to punch and no leave is taken, but it earns no công and overtime on it is that
of a working day."""

from datetime import date

from frappe.utils import flt, getdate
from hrms.utils.holiday_list import get_holiday_dates_between_range, get_holidays_in_ranges_map

from vet_hrm.attendance.calendar import SUNDAY
from vet_hrm.lark_map import CUTOVER
from vet_hrm.requests import rules as R


def _by_date(rows: list) -> dict[date, dict]:
	"""The rows by date, without the weekly off of each Sunday: a reader knows a Sunday without the list."""
	days = {getdate(row.holiday_date): row for row in rows}
	return {
		day: row
		for day, row in days.items()
		if not row.weekly_off or (day >= CUTOVER and day.weekday() != SUNDAY)
	}


def between(employee: str, start, end) -> dict[date, dict]:
	"""The days off of the employee between two dates, none without a list."""
	return _by_date(
		get_holiday_dates_between_range(
			employee, start, end, raise_exception_for_holiday_list=False, as_dict=True
		)
	)


def in_ranges(ranges: dict[str, list]) -> dict[str, dict[date, dict]]:
	"""The days off in the list ranges of many employees or companies (`get_holiday_list_ranges_for_employees`)."""
	return {key: _by_date(rows) for key, rows in get_holidays_in_ranges_map(ranges).items()}


def without_pay(days: dict[date, dict]) -> frozenset[date]:
	"""Those of `days` the company closes without pay."""
	return frozenset(day for day, row in days.items() if row.weekly_off)


def granted(leave, days: dict[date, dict]) -> set[date]:
	"""The days closed without pay that a posted leave still counts. hrms froze its days when it was posted: what they hold
	beyond the working days of today was granted, and taken off the balance, before the company closed these days. `days`
	are the days off over the whole leave."""
	span = [
		day for day in R.days(getdate(leave.from_date), getdate(leave.to_date)) if day.weekday() != SUNDAY
	]
	half = getdate(leave.half_day_date or leave.from_date) if leave.half_day else None
	left = flt(leave.total_leave_days) - sum(0.5 if day == half else 1.0 for day in span if day not in days)
	closed, kept = without_pay(days), set()
	for day in span:
		took = 0.5 if day == half else 1.0
		if day in closed and took <= left:
			kept.add(day)
			left -= took
	return kept
