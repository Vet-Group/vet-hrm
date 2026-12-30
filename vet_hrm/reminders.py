"""The check-in reminders (30.A1-A4 of the Base, asked again until the punch is there): who is told, when, and what the
check-in card shows of the same day. `attendance.day_plan` decides; this module reads the day and sends.

A reminder goes to the devices and the open screens of the person with one tag, so a later one takes the place of the
one before. Who has punched, on whatever device, is asked nothing more, and what was shown elsewhere then turns into
"checked in". Behind the switch `punch_reminders` of VET HR Settings, off by default.
"""

from collections import defaultdict
from datetime import timedelta
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import get_datetime, getdate, now_datetime
from vet_erp.contract.notices import nudge

from vet_hrm import checkin
from vet_hrm.attendance import calendar, engine, workday
from vet_hrm.attendance import day_plan as P
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER
from vet_hrm.notices import DAY_SECONDS, HOME, PUNCH, QUEUE, _claim, is_on
from vet_hrm.requests import api as requests_api
from vet_hrm.requests import rules as R

TAG = "hr-punch"
# A reminder that reaches a device later than this says nothing any more: the next one is on its way.
TTL = P.EVERY * 60
# A receipt or a note about an earlier day stays true: a phone that was offline still gets it.
LONG_TTL = 3 * 3600
# The punches the last working day lacks are told once, in the morning, when people are at their desks.
GAP_AT = 10 * 60
# How far back the last working day is looked for: over the longest holiday, Tết with the weekends around it.
LOOK_BACK = 14
NOTHING = P.Asked()
NEW_REQUEST = "/workspace/hr/my/requests/new"
REQUEST, LEAVE = "VET HR Request", "Leave Application"


def _mark(kind: str, employee: str, day) -> str:
	return f"vet_hrm:punch_{kind}:{day}:{employee}"


def is_quiet(employee: str, day) -> bool:
	return bool(frappe.cache.exists(_mark("quiet", employee, day)))


def set_quiet(employee: str, day, quiet: bool) -> None:
	"""No more reminders on `day`, at the wish of the person, or again."""
	if quiet:
		frappe.cache.set_value(_mark("quiet", employee, day), 1, expires_in_sec=DAY_SECONDS)
	else:
		frappe.cache.delete_value(_mark("quiet", employee, day))


# ---------------------------------------------------------------- the day of a person


def staff(day, employee: str | None = None) -> list:
	"""Who has to punch on `day` and can be told: active, employed then, with a confirmed account, not on maternity leave
	and not paid the full month whatever they punch."""
	rows = frappe.get_all(
		"Employee",
		filters={
			"status": "Active",
			"user_id": ["is", "set"],
			CONFIRMED: ["is", "set"],
			**({"name": employee} if employee else {}),
		},
		fields=["name", "user_id", CONFIRMED_USER, "date_of_joining", "relieving_date", workday.WORK_STATUS],
	)
	rows = [
		row
		for row in rows
		if row.get(CONFIRMED_USER) == row.user_id
		and engine.employed_on(day, row.date_of_joining, row.relieving_date)
		and row.get(workday.WORK_STATUS) != workday.ON_MATERNITY
	]
	[full] = workday.full_cong([row.name for row in rows], [calendar.month_of(day)]) if rows else [set()]
	return [row for row in rows if row.name not in full]


def asked(day, statuses=(R.PENDING, R.APPROVED), employee: str | None = None) -> dict[str, P.Asked]:
	"""What the requests in `statuses` say of `day`, by person: a waiting one counts too, until it is turned down."""
	mine = {"employee": employee} if employee else {}
	kinds = {
		kind.name: kind
		for kind in frappe.get_all("VET Request Type", fields=["name", "voids_punch", "is_overtime"])
	}
	off, excused, overtime, filed = defaultdict(set), defaultdict(set), defaultdict(list), []
	for doc in frappe.get_all(
		REQUEST,
		filters={
			**mine,
			"status": ["in", list(statuses)],
			"start_at": ["<=", f"{day} 23:59:59"],
			"end_at": [">=", f"{day} 00:00:00"],
		},
		fields=["employee", "request_type", "session", "start_at", "end_at", "leave_application"],
	):
		kind = kinds.get(doc.request_type) or frappe._dict()
		if doc.leave_application:
			filed.append(doc.leave_application)  # the leave itself says which half of which day
		elif kind.is_overtime:
			start, end = get_datetime(doc.start_at), get_datetime(doc.end_at)
			overtime[doc.employee].append(
				(
					P.minute_of(start) if start.date() == day else 0,
					P.minute_of(end) if end.date() == day else 24 * 60,
				)
			)
		elif doc.request_type in engine.LATE_EARLY_TYPES:
			excused[doc.employee] |= P.sessions_of(doc.session)
		elif kind.voids_punch:
			off[doc.employee] |= P.sessions_of(doc.session)
	for leave in _leaves(day, mine, filed):
		half = leave.half_day and getdate(leave.half_day_date or leave.from_date) == day
		off[leave.employee] |= P.sessions_of((leave.custom_session or R.MORNING) if half else None)
	return {
		name: P.Asked(frozenset(off[name]), frozenset(excused[name]), tuple(overtime[name]))
		for name in {*off, *excused, *overtime}
	}


def _leaves(day, mine: dict, filed: list[str]) -> list:
	"""The leaves over `day`: those HR has posted, and the drafts of the requests `filed`, which stay Open until HR posts
	them (one HR turned down is Rejected and counts no more)."""
	covers = {**mine, "from_date": ["<=", day], "to_date": [">=", day]}
	fields = ["employee", "from_date", "half_day", "half_day_date", "custom_session"]
	rows = frappe.get_all(LEAVE, filters={**covers, "status": "Approved", "docstatus": 1}, fields=fields)
	if filed:
		drafts = {"name": ["in", filed], "status": ["in", ["Open", "Approved"]], "docstatus": 0}
		rows += frappe.get_all(LEAVE, filters={**covers, **drafts}, fields=fields)
	return rows


def _stands(steps, punches: list, ask: P.Asked, now, settings) -> list[P.Stand]:
	return P.stand(steps, [punch.time for punch in punches if punch], ask, now, settings)


def _look(employee: str, now) -> tuple | None:
	"""(the row of `staff`, what they asked for, how each punch of today stands); None before check-in opens, on a holiday
	of theirs, or for who need not punch."""
	day = getdate(now)
	found = staff(day, employee) if day >= checkin.START else []
	if not found or day in requests_api._holidays(employee, day, day):
		return None
	try:
		settings = workday.settings()
		steps = P.steps_on(day, settings)
	except (ValueError, KeyError):  # no rule in force: the card shows no hours either (`portal._shift`)
		return None
	ask = asked(day, employee=employee).get(employee, NOTHING)
	punches = workday.day_punches(day, employee).get(employee, [])
	return found[0], ask, _stands(steps, punches, ask, now, settings)


def day_of(employee: str, now) -> list[P.Stand]:
	"""The punches today asks of `employee` and how each stands, for the check-in card."""
	look = _look(employee, now)
	return look[2] if look else []


def gap_before(employee: str, day) -> tuple | None:
	"""(the last working day before `day`, the punches that are missing or came too late to count), while no request
	explains them; else None."""
	first = max(day - timedelta(days=LOOK_BACK), checkin.START)
	if first >= day:
		return None
	settings = workday.settings()
	holidays = requests_api._holidays(employee, first, day - timedelta(days=1))
	while (day := day - timedelta(days=1)) >= first:
		steps = P.steps_on(day, settings)
		if not steps or day in holidays:
			continue
		if not staff(day, employee):
			return None
		ask = asked(day, employee=employee).get(employee, NOTHING)
		punches = workday.day_punches(day, employee).get(employee, [])
		end = get_datetime(f"{day} 23:59:59")
		stands = _stands(steps, punches, ask, end, settings)
		# NOW at the last minute of a day that is over: the check-out never came.
		missed = [one.step for one in stands if one.state in (P.MISSED, P.LOST, P.NOW)]
		return (day, missed) if missed else None
	return None


# ---------------------------------------------------------------- sending


def tick() -> None:
	"""Cron, every five minutes of a working day: queue one look at who forgot to punch."""
	day = getdate(now_datetime())
	if day >= checkin.START and is_on(PUNCH):
		frappe.enqueue(
			"vet_hrm.reminders.send", queue=QUEUE, job_id="vet_hrm:punch_reminders", deduplicate=True
		)


def send() -> int:
	"""Queue `tell` for each person something is due for now, and return for how many. It looks at the clock and the switch
	again: a job that waited in the queue says what is true when it runs, or nothing."""
	from vet_hrm import portal  # it shows `day_of` on its card

	now = now_datetime()
	day, minute = getdate(now), P.minute_of(now)
	if day < checkin.START or not is_on(PUNCH) or not portal._is_open():
		return 0
	settings = workday.settings()
	steps = P.steps_on(day, settings)
	if not steps:
		return 0
	asks, punches, due = asked(day), workday.day_punches(day), 0
	for person in staff(day):
		if is_quiet(person.name, day):
			continue
		ask = asks.get(person.name, NOTHING)
		stands = _stands(steps, punches.get(person.name, []), ask, now, settings)
		if P.reminder(stands, ask, now):
			# Before `tell` reads the punches: one made from here on sends its receipt (`punched`).
			frappe.cache.set_value(_mark("told", person.name, day), 1, expires_in_sec=DAY_SECONDS)
		elif not _is_gap_time(minute, stands):
			continue
		frappe.enqueue("vet_hrm.reminders.tell", queue=QUEUE, employee=person.name)
		due += 1
	return due


def _is_gap_time(minute: int, stands: list[P.Stand]) -> bool:
	"""Not on a day the person is away: the card still says it when they are back."""
	return GAP_AT <= minute <= GAP_AT + P.GRACE and any(one.state != P.OFF for one in stands)


def tell(employee: str) -> bool:
	"""Tell one person the one thing that is due now. A job of its own: what fails for one stops nobody else, and who has
	punched since the look of `send` is told nothing."""
	now = now_datetime()
	look = _look(employee, now)
	if not look:
		return False
	person, ask, stands = look
	found = P.reminder(stands, ask, now)
	if found:
		return _remind(person, getdate(now), found)
	return _is_gap_time(P.minute_of(now), stands) and _tell_gap(person, getdate(now))


def _may_tell(person, day, what: str) -> bool:
	"""Only the first time: a replay of a finished job tells nobody twice."""
	return _claim(f"vet_hrm:punch:{day}:{what}:{person.name}", DAY_SECONDS)


def _remind(person, day, found: P.Reminder) -> bool:
	if not _may_tell(person, day, f"{found.step.slot}:{found.minute}"):
		return False
	title, body = P.message(found)
	actions = ()
	if found.kind == "late":
		actions = (
			{"title": R.EXPLANATION, "url": explain_url(day, [found.step])},
			{"title": _("Gửi đơn xin nghỉ"), "url": NEW_REQUEST},
		)
	return nudge(person.user_id, title, body, HOME, TAG, ttl=TTL, actions=actions)


def _tell_gap(person, day) -> bool:
	gap = gap_before(person.name, day)
	if not gap or not _may_tell(person, day, "gap"):
		return False
	before, missed = gap
	return nudge(
		person.user_id,
		_("Ngày {0} còn thiếu lượt chấm công").format(f"{before:%d/%m}"),
		_("Chưa được tính: {0}. Nếu bạn đã đi làm, hãy gửi đơn Giải trình công.").format(
			", ".join(P.name_of(step) for step in missed)
		),
		explain_url(before, missed),
		f"{TAG}-gap",
		ttl=LONG_TTL,
	)


def explain_url(day, steps: list[P.Step]) -> str:
	"""The request form opened on an explanation of `day` for the half of it that lacks `steps` (`MissedPunches` of the
	frontend): one for the whole day would void the punches of the other half."""
	sessions = {step.session for step in steps}
	session = sessions.pop() if len(sessions) == 1 else R.FULL_DAY
	return f"{NEW_REQUEST}?{urlencode({'type': R.EXPLANATION, 'day': str(day), 'session': session})}"


def punched(employee: str, user: str, way: str, moment) -> None:
	"""After a punch: what still says "forgotten" on another device of the person turns into the punch. Queued once the punch
	is stored, only when something was told today, and never a reason for a punch to fail."""
	try:
		told = _mark("told", employee, getdate(moment))
		if not frappe.cache.exists(told):
			return
		frappe.enqueue(
			"vet_hrm.reminders.send_punched",
			queue=QUEUE,
			enqueue_after_commit=True,
			user=user,
			way=way,
			clock=f"{get_datetime(moment):%H:%M}",
		)
		frappe.cache.delete_value(told)
	except Exception:  # best effort by design
		frappe.logger("vet_hrm").warning("the reminders shown elsewhere were not closed")


def send_punched(user: str, way: str, clock: str) -> bool:
	return nudge(
		user,
		_("Đã chấm công {0} lúc {1}").format("vào" if way == engine.IN else "ra", clock),
		_("Bạn không cần chấm lại trên thiết bị khác."),
		HOME,
		TAG,
		ttl=LONG_TTL,
		quiet=True,
	)
