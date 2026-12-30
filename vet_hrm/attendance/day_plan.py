"""The punches a working day asks of a person, how each of them stands, and when a forgotten one is asked for again.
Pure: no Frappe, so every case is tested without a site. `reminders` sends what this module decides and the check-in card
shows the same steps, so a phone never says "forgotten" while the card says "done".

The hours are those of the working schedule in force (`engine.schedule_on`) and each punch is read by the engine
(`check_of`, `way_of`): no time of day is written here twice.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from math import ceil, floor

from vet_hrm.attendance import engine
from vet_hrm.attendance.calendar import SATURDAY, standard_credit
from vet_hrm.attendance.engine import AFTERNOON, IN, MORNING, OUT
from vet_hrm.attendance.explain import clock

SESSIONS = (MORNING, AFTERNOON)

# How a step stands.
DONE = "done"  # punched in time, or late or early with a request for it
LATE = "late"  # came in after the time allowed
LOST = "lost"  # came in when the session earned nothing any more (`engine.no_credit_window`)
EARLY = "early"  # left before the time allowed
MISSED = "missed"  # the time to punch is over
NOW = "now"  # it is time, and nothing is punched
NEXT = "next"  # not yet
OFF = "off"  # a request covers the session: no punch is asked for

# The reminders, in minutes: before the start of a session, between two of them, and the slower ones of who forgets to
# check out: each LATER once SOON is over, up to LAST after the end of the session.
LEAD, EVERY = 15, 10
SOON, LATER, LAST = 60, 30, 150
# "Too late" is said once, this long after the last arrival that counts.
AFTER = 5
# A reminder still goes out this long after its minute (a scheduler that runs late), never later.
GRACE = EVERY - 1
# Overtime that starts within this time of the end of a session goes on from it.
GOES_ON = 30
# Nobody is reminded from this minute on, whatever the overtime.
QUIET_FROM = 22 * 60
DAY = 24 * 60
# Without a single punch that day the person is more likely away than forgetful: they are asked to check out this often.
ABSENT_OUTS = 2


@dataclass(frozen=True)
class Step:
	"""One punch the day asks for. Minutes since midnight: `at` it is due, a punch counts for it until `until`."""

	session: str
	way: str
	at: int
	until: int

	@property
	def slot(self) -> str:
		return f"{'morning' if self.session == MORNING else 'afternoon'}_{self.way.lower()}"


@dataclass(frozen=True)
class Stand:
	step: Step
	state: str
	time: datetime | None = None


@dataclass(frozen=True)
class Asked:
	"""What the requests of a person, waiting or approved, say of one day."""

	off: frozenset[str] = frozenset()  # the sessions no punch is asked for
	excused: frozenset[str] = frozenset()  # the sessions with a request to come late or leave early
	overtime: tuple[tuple[int, int], ...] = ()  # from and to


@dataclass(frozen=True)
class Reminder:
	"""`minute` names it: the same one is never sent twice. `kind`: "due", "again", "late" (too late to come in) or
	"early" (the last check-out is before the end of the session)."""

	step: Step
	minute: int
	kind: str


def minute_of(moment: datetime) -> int:
	return moment.hour * 60 + moment.minute


def sessions_of(session: str | None) -> frozenset:
	"""The sessions a request covers: one, or the whole day when it names none (`engine._covers`)."""
	return frozenset({session}) if session in SESSIONS else frozenset(SESSIONS)


def steps_on(day: date, settings: engine.Settings) -> tuple[Step, ...]:
	"""The punches of `day`: four, two on a half Saturday, none on a Sunday."""
	credit = standard_credit(day)
	if not credit:
		return ()
	rows = engine.schedule_on(day, settings)
	steps = []
	for session in SESSIONS if credit == 1 else (MORNING,):
		arrive, leave = rows[(session, IN)], rows[(session, OUT)]
		last_in = floor(engine.required_hour(arrive.grace) * 60)
		if settings.missed_time_rule == engine.PROPORTIONAL:  # a later arrival is paid for the time worked
			last_in = ceil(engine.required_hour(leave.grace) * 60) - 1
		last_out = DAY - 1  # as `engine._classify`: only the morning gives way to the next session
		if session == MORNING:
			half = day.weekday() == SATURDAY and leave.saturday_out_max is not None
			last_out = ceil(engine.required_hour(leave.saturday_out_max if half else leave.out_max) * 60) - 1
		steps += [
			Step(session, IN, _minute(arrive.work_start), last_in),
			Step(session, OUT, _minute(leave.work_end), last_out),
		]
	return tuple(steps)


def _minute(hour: float | None) -> int:
	return round(engine.required_hour(hour) * 60)


def stand(
	steps: Iterable[Step], punches: list[datetime], asked: Asked, now: datetime, settings: engine.Settings
) -> list[Stand]:
	"""How each of `steps` stands at `now`. `punches`: those of the day that count (made by the person in the office), in
	order. The first punch of a session says how the person came in and the last check-out how they left, as in the
	engine."""
	read = [
		(moment, *engine.check_of(moment, True, settings), engine.way_of(moment, settings))
		for moment in punches
	]
	return [_stand(step, [row for row in read if row[1] == step.session], asked, now) for step in steps]


def _stand(step: Step, read: list[tuple], asked: Asked, now: datetime) -> Stand:
	if step.session in asked.off:
		return Stand(step, OFF)
	# The first punch of the session tells the arrival, the last check-out the leave.
	rows = read[:1] if step.way == IN else read[::-1]
	found = next((row for row in rows if row[3] == step.way), None)
	if found:
		moment, _, verdict, _ = found
		state = {"late": LATE, "early": EARLY, "no_credit": LOST}.get(verdict, DONE)
		return Stand(
			step, DONE if state in (LATE, EARLY) and step.session in asked.excused else state, moment
		)
	minute = minute_of(now)
	if minute > step.until or (
		step.way == IN and read
	):  # a check-out without an arrival: it can not come any more
		return Stand(step, MISSED)
	return Stand(step, NOW if minute >= step.at - (LEAD if step.way == IN else 0) else NEXT)


def changes_at(stands: list[Stand], now: datetime) -> int | None:
	"""The next minute of the day at which one of `stands` reads differently without a new punch; None: not today."""
	minute = minute_of(now)
	marks = [
		mark
		for one in stands
		if one.state in (NOW, NEXT)
		for mark in (one.step.at - (LEAD if one.step.way == IN else 0), one.step.until + 1)
	]
	return min((mark for mark in marks if mark > minute), default=None)


def reminder(stands: list[Stand], asked: Asked, now: datetime) -> Reminder | None:
	"""The one reminder that is due at `now`, or None. Who punched, on whatever device, is asked nothing more; nor is who
	has a request for the session, until that request is turned down."""
	minute = minute_of(now)
	if minute >= QUIET_FROM:
		return None
	came = any(one.time for one in stands)
	due = [found for one in stands if (found := _due(one, asked, minute, came))]
	return max(due, key=lambda found: found.minute, default=None)


def _due(one: Stand, asked: Asked, minute: int, came: bool) -> Reminder | None:
	step = one.step
	if one.state == EARLY:  # said once, at the end of the session: they may have pressed it by mistake
		return _pick(step, [step.at], minute, "early")
	if one.state == MISSED and step.way == IN:
		return _pick(step, [step.until + AFTER], minute, "late")
	if one.state != NOW:
		return None
	if step.way == IN:
		first, last = step.at if step.session in asked.excused else step.at - LEAD, step.until
	else:  # overtime may go on past the last minute of a morning: that punch is still asked for before it
		first = min(_leaves(step, asked), step.until + 1 - LEAD)
		last = first + LAST
	minutes = [*range(first, first + SOON, EVERY), *range(first + SOON, last + 1, LATER)]
	return _pick(step, minutes if came or step.way == IN else minutes[:ABSENT_OUTS], minute)


def _leaves(step: Step, asked: Asked) -> int:
	"""When the person leaves: the end of the session, or of the overtime that goes on from it."""
	end = step.at
	for start, until in sorted(asked.overtime):
		if start <= end + GOES_ON:
			end = max(end, until)
	return end


def _pick(step: Step, minutes: Iterable[int], now: int, kind: str | None = None) -> Reminder | None:
	minutes = [minute for minute in minutes if minute <= step.until or kind == "late"]
	passed = [minute for minute in minutes if minute <= now]
	if not passed or now - passed[-1] > GRACE:
		return None
	return Reminder(step, passed[-1], kind or ("due" if len(passed) == 1 else "again"))


def name_of(step: Step) -> str:
	return f"{'vào' if step.way == IN else 'ra'} ca {step.session.lower()}"


def message(found: Reminder) -> tuple[str, str]:
	"""The title and the text of a reminder (Vietnamese: the staff read it). It names the session and its hours, never a
	request or a reason, and no time left: a phone may show it minutes later."""
	step = found.step
	session = step.session.lower()
	if found.kind == "late":
		return (
			f"Đã quá giờ chấm công vào ca {session}",
			"Nếu bạn đã đi làm, hãy gửi đơn Giải trình công. Nếu bạn nghỉ, hãy gửi đơn xin nghỉ.",
		)
	if found.kind == "early":
		return (
			f"Bạn còn làm việc ca {session}?",
			f"Lượt chấm công ra gần nhất sớm hơn {clock(step.at)}. Nếu vẫn đang làm, hãy chấm công ra lại khi về.",
		)
	if found.kind == "due":
		text = (
			f"Ca {session} bắt đầu lúc {clock(step.at)}. Chạm để chấm công."
			if step.way == IN
			else "Hãy chấm công ra trước khi rời văn phòng."
		)
		return f"Đến giờ chấm công {name_of(step)}", text
	title = f"Bạn chưa chấm công {name_of(step)}"
	if step.way == IN:
		return title, f"Hãy chấm ngay: vào sau {clock(step.until)} thì ca {session} không được tính công."
	if step.until < step.at + LAST:  # a morning with an afternoon after it
		return title, f"Từ {clock(step.until + 1)} lượt chấm được tính cho ca chiều."
	return title, "Còn ở văn phòng thì hãy chấm ngay. Đã về thì gửi đơn Giải trình công."
