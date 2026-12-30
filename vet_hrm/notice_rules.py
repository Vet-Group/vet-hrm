"""Pure rules of the staff notices that replace the Base's workflows (26.A1 leave payout, the monthly cards); those of the
check-in reminders are in `attendance.day_plan`.
No frappe here, so they are tested without a site; `notices` sends what they decide."""

from datetime import date, timedelta

# Old annual leave carried in is paid in the March payroll (owner 02/11); HR is reminded on this day (26.A1).
PAYOUT_MONTH, PAYOUT_DAY = 3, 25


def payout_days(carried: float, taken: float) -> float:
	"""The carried days that are paid out: what is left of the carry-forward once the leave taken in its period (`taken`,
	negative, as hrms's `get_leaves_for_period` returns it, less the Saturday give-back the caller adds) is counted;
	never below 0."""
	return round(max(carried + taken, 0.0), 3)


def previous_month(day: date) -> str:
	"""The month before the one `day` is in, "YYYY-MM": the month a card of the 1st is about."""
	last = day.replace(day=1) - timedelta(days=1)
	return f"{last.year:04d}-{last.month:02d}"


def month_label(month: str) -> str:
	""" "01/2027" from "2027-01": the only figure a monthly notice carries."""
	return f"{month[5:7]}/{month[:4]}"


# The workday card of the 1st waits for the last recompute of the month it is about: tried at 07:30, then each hour.
WORKDAY_RETRY_UNTIL = 12


def workday_card_step(recomputed: bool, hour: int) -> str | None:
	""" "send" once the month is recomputed; "late" at the last hour without it (sent, with a note to HR); else None: the
	next hourly run tries again."""
	if recomputed:
		return "send"
	return "late" if hour >= WORKDAY_RETRY_UNTIL else None
