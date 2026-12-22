"""Pure rules of the staff notices that replace the Base's workflows (30.A1-A4 check-in reminders, 26.A1 leave payout).
No frappe here, so they are tested without a site; `notices` sends what they decide."""

from datetime import date, datetime, time, timedelta

from vet_hrm.requests.rules import AFTERNOON, MORNING

SUNDAY, SATURDAY = 6, 5

# The check-in reminders of the Base: (slot, hour, minute, sent on Saturdays too). The two of the afternoon skip them.
PUNCH_SLOTS = (
	("morning_in", 7, 15, True),
	("morning_out", 11, 30, True),
	("afternoon_in", 12, 45, False),
	("afternoon_out", 16, 30, False),
)
# What each reminder says (Vietnamese: the staff read it).
PUNCH_TEXT = {
	"morning_in": "Đã đến giờ chấm công vào ca sáng.",
	"morning_out": "Đã đến giờ chấm công ra ca sáng.",
	"afternoon_in": "Đã đến giờ chấm công vào ca chiều.",
	"afternoon_out": "Đã đến giờ chấm công ra ca chiều.",
}
# Old annual leave carried in is paid in the March payroll (owner 02/11); HR is reminded on this day (26.A1).
PAYOUT_MONTH, PAYOUT_DAY = 3, 25


def cron(hour: int, minute: int, saturday: bool) -> str:
	"""The cron line of a reminder, in the site's time zone: Monday to Saturday, or Monday to Friday."""
	return f"{minute} {hour} * * {'1-6' if saturday else '1-5'}"


def slot_runs(slot: str, day: date, holiday: bool, start: date) -> bool:
	"""Whether the reminder `slot` goes out on `day`: not before check-in opens, not on a Sunday or a company holiday
	(`holiday`), and the afternoon ones not on a Saturday."""
	_, _, _, saturday = next(row for row in PUNCH_SLOTS if row[0] == slot)
	if day < start or holiday or day.weekday() == SUNDAY:
		return False
	return saturday or day.weekday() != SATURDAY


def away(slot: str, session: str | None) -> bool:
	"""Whether someone on leave or a business trip for `session` of the day is away at the reminder `slot`: the whole day
	(or no session named), or the half the slot belongs to."""
	if session not in (MORNING, AFTERNOON):
		return True
	return slot.startswith("morning") == (session == MORNING)


def stale(slot: str, now: datetime, grace_minutes: int = 30) -> bool:
	"""Whether `now` is too long after the time of the reminder `slot` for it to be of use: a scheduler that was down
	and runs the missed lines late must not tell people at 10:00 to check in at 07:15."""
	_, hour, minute, _ = next(row for row in PUNCH_SLOTS if row[0] == slot)
	return now > datetime.combine(now.date(), time(hour, minute)) + timedelta(minutes=grace_minutes)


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
