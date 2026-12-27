"""What the attendance board shows of a month, made from rows the engine and the requests module already produced.
Pure: no Frappe. The board adds no rule: it names the flags of a day and picks the people-days HR must look at.
"""

from datetime import date, timedelta

from vet_hrm.attendance.engine import PLACES, SUNDAY, employed_on

# The flags of `VET Workday Day`, as the chips of the board. "missing" is a punch the person forgot (`forgot_out`).
FLAG_CHIPS = {
	"holiday": "holiday",
	"late": "late",
	"early": "early",
	"forgot_out": "missing",
	"wrong_location": "wrong_location",
	"no_credit": "no_credit",
}
# Chips that need HR's eye: a day with one of them and no request covering it is an exception.
MISSING, WRONG_LOCATION = "missing", "wrong_location"
LEAVE, REQUEST = "leave", "request"
# The sessions of a request-day (`requests.rules`): the day is covered by a full-day request or by both halves.
MORNING, AFTERNOON = "Sáng", "Chiều"


def is_leave(request: dict, leave_types: frozenset[str]) -> bool:
	"""A request-day (a row of `month_requests`) that takes the person off work."""
	return request["type"] in leave_types or bool(request["uses_annual_leave"])


def chips(day: dict, requests: list[dict], leave_types: frozenset[str]) -> list[str]:
	"""The chips of one day: its flags, "leave" when an approved leave covers it, "request" when requests give it credit."""
	found = [chip for flag, chip in FLAG_CHIPS.items() if day.get(flag)]
	leave = any(is_leave(r, leave_types) for r in requests)
	if leave:
		found.append(LEAVE)
	elif day.get("request_cong", 0) > 0:
		found.append(REQUEST)
	return found


def uncounted(day: dict, requests: list[dict]) -> bool:
	"""Whether the engine left the requests of a day out: the day is outside the employment dates (`outside`). A stored
	day that has their credit was counted before the dates changed, and its total holds it until it is computed again."""
	return any(r["outside"] for r in requests) and not day.get("request_cong", 0) > 0


def covers_day(requests: list[dict]) -> bool:
	"""Whether the requests of a day, together, cover both of its halves (a request without a session is the whole day)."""
	sessions = {r.get("session") for r in requests}
	return None in sessions or "Cả ngày" in sessions or {MORNING, AFTERNOON} <= sessions


def exception_reasons(day: dict, requests: list[dict]) -> list[str]:
	"""Why HR must look at a day: a missing punch the requests do not explain (a request of one half leaves the other
	half's punch open), or a punch from the wrong place."""
	reasons = []
	if day.get("forgot_out") and not covers_day(requests):
		reasons.append(MISSING)
	if day.get("wrong_location"):
		reasons.append(WRONG_LOCATION)
	return reasons


def blank_days(first: date, last: date, before: date, known: set, employed: tuple) -> list[date]:
	"""The working days (not a Sunday) of `first`..`last` earlier than `before`, inside the employment dates `employed`,
	that are not in `known`. Holidays need no list: the engine stores a day row for each."""
	days = (first + timedelta(n) for n in range((min(last + timedelta(1), before) - first).days))
	return [d for d in days if d.weekday() != SUNDAY and employed_on(d, *employed) and d not in known]


def full_cong(assignments: list, until: date) -> set[str]:
	"""Who is paid the full standard days: the latest salary assignment from `until` or before says so. `assignments`
	newest first."""
	latest = {}
	for row in assignments:
		if row.from_date <= until:
			latest.setdefault(row.employee, bool(row.custom_vn_full_cong))
	return {employee for employee, full in latest.items() if full}


def request_total(days: list[dict]) -> float:
	return round(sum(day.get("request_cong", 0) for day in days), PLACES)
