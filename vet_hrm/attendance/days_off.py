"""The days a Holiday List gives off, as every reader takes them. A row that is no weekly off is a public holiday, which is
paid. A weekly off on another day than a Sunday is, from 2027 on, a day the company closes without pay (the days HR adds to
a holiday): as on a holiday nobody is asked to punch and no leave is taken, but it earns no công and overtime on it is that
of a working day."""

from datetime import date

from frappe.utils import getdate
from hrms.utils.holiday_list import get_holiday_dates_between_range, get_holidays_in_ranges_map

from vet_hrm.attendance.calendar import SUNDAY
from vet_hrm.lark_map import CUTOVER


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
