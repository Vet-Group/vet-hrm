"""The dependants of an employee in a payroll month, from dated rows (`VET Employee Dependant`): a row counts in every month
from the one of its `registered_from` to the one of its `registered_to` (no end: still counted), the family deduction
of the slip follows that number, and a row without a start counts in no month. Pure rules, no Frappe."""

from datetime import date

from vet_hrm.attendance import calendar

# The month the counts of the Lark Base become dated rows by default: accounting registered the dependants from 2026.
START = date(2026, 1, 1)


def counts_in(month: str, row: tuple[date | None, date | None]) -> bool:
	"""Whether a dependant registered from `row[0]` to `row[1]` (both inclusive, either may be None) counts in `month`."""
	first, last = calendar.month_bounds(month)
	registered_from, registered_to = row
	return (
		registered_from is not None
		and registered_from <= last
		and (registered_to is None or registered_to >= first)
	)


def count(rows, month: str) -> int:
	"""The number of dependants of one employee in `month`: `rows` are (registered_from, registered_to) pairs."""
	return sum(counts_in(month, row) for row in rows)


def placeholder_rows(counted: int, existing: int) -> int:
	"""How many rows to add so that an employee whose Base count is `counted` has that many counted rows from the start month:
	`existing` is the number already counted in the start month, so a second run adds nothing."""
	return max(0, counted - existing)
