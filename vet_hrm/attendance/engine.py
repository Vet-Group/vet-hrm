"""Công (workday credit) of one employee-month from punches, approved requests and holidays. Pure: no Frappe, so every
rule is tested without a site.

It reproduces the scoring of the Lark Base HRM (schedule 1.8, score matrix 1.9, punches 35, day and month totals 39.1
and 39.3), with these changes decided for the move to the ERP:

- `BASE_MATRIX` (the default, signed off by the owner on 2026-12-22) keeps the Base scores: an arrival after the grace
  (08:00 morning, 13:30 afternoon) and before the check-out window (09:30, 15:00) earns the session nothing even with an
  approved late request, and a late or early session with an approved request earns 0.25. `PROPORTIONAL` is the lawful
  alternative HR may choose: rows of the matrix flagged `deducts_beyond_missed_time` (Labour Code, Article 127) are
  paid for the time between the session's earliest and latest punch, and a session with one punch gets the Base
  forgotten-punch score within the monthly tolerance and nothing beyond it.
- Only check-ins the employee made themselves at a certified location earn công; HR-typed and imported ones earn
  nothing (HR corrects through an approved request, which adds its own công). A punch on a Sunday earns nothing unless
  an approved request covers the day, nor does one outside the employment dates.
- Request công comes per day from the requests module, so a request spanning several days no longer adds its whole
  công to each day.
- A punch on a public holiday earns nothing (HR ticked those by hand in the Base); holiday credit is counted per date
  in its own month, never for a Sunday, and only for dates the person was employed.
"""

from dataclasses import dataclass
from datetime import date, datetime
from itertools import pairwise
from math import ceil, floor, isfinite

from vet_hrm.attendance.calendar import SATURDAY, SATURDAY_HALF_FROM, SUNDAY

MORNING, AFTERNOON, FULL_DAY = "Sáng", "Chiều", "Cả ngày"
IN, OUT, KTC = "IN", "OUT", "KTC"
# Request types that excuse a late arrival or an early leave: they change the score of the session, add no công.
LATE_EARLY_TYPES = frozenset({"Đi trễ", "Về sớm"})
PROPORTIONAL, BASE_MATRIX = "Proportional", "Base matrix"
DAY_CAP = 1.0
PLACES = 3


@dataclass(frozen=True)
class ScheduleRule:
	"""One row of the working schedule: times in decimal hours of the day (7.5167 is 07:31)."""

	effective_from: date
	session: str
	check: str = ""
	on_time: float | None = None
	grace: float | None = None
	out_max: float | None = None
	saturday_out_max: float | None = None
	session_cong: float = 0.5
	saturday_factor: float = 1.0
	work_start: float | None = None
	work_end: float | None = None


@dataclass(frozen=True)
class ScoreRule:
	"""One row of the score matrix: the công of a session for its key."""

	effective_from: date
	in_factor: float
	out_factor: float
	late_early_request: bool
	forgot_out: (
		int | None
	)  # ordinal of the forgotten check-out in the month; None past the tolerance or when none
	annual_leave: bool
	no_credit: bool
	cong: float
	deducts_beyond_missed_time: bool = False


@dataclass(frozen=True)
class Settings:
	schedule: tuple[ScheduleRule, ...]
	scores: tuple[ScoreRule, ...]
	forgot_out_tolerance: int = 2
	saturday_day_cap: float = 0.5
	saturday_cap_from: date = SATURDAY_HALF_FROM
	missed_time_rule: str = BASE_MATRIX


@dataclass(frozen=True)
class Punch:
	time: datetime
	# Orders punches of the same second: the one recorded first ranks first (the Base kept the smaller Check-ID).
	seq: int | str | datetime = 0
	location_ok: bool = True
	no_credit: bool = False


# Who recorded a check-in (set server-side by the check-in guard): the person, HR, an import, or the Lark Base's
# attendance of 2026 (`vet_hrm.attendance.lark_2026`). Anything else, or nothing, blocks calculation for HR review.
SOURCES = frozenset({"self", "hr", "import", "lark"})
# The sources whose punches earn credit: the person's own, and the Base's, which kept the 2026 rules.
CREDITED = frozenset({"self", "lark"})


class UnverifiedCheckin(ValueError):
	"""A check-in without a known source or location verdict."""


def punch_from(row) -> Punch:
	"""A stored check-in as a punch; unverified provenance blocks the calculation instead of becoming absence.
	The location verdict is the check-in guard's; it is never derived from coordinates here. Only a check-in the
	employee made themselves, or the Base's own, counts; a punch of HR or of an import is kept but earns nothing, and
	so does one the Base ticked "no credit" (`no_credit`)."""
	if row.get("source") not in SOURCES or row.get("location_valid") not in (0, 1):
		raise UnverifiedCheckin("Unverified check-in provenance or location; HR review is required.")
	return Punch(
		row["time"],
		row.get("creation") or 0,
		location_ok=bool(row["location_valid"]),
		no_credit=row["source"] not in CREDITED or bool(row.get("no_credit")),
	)


@dataclass(frozen=True)
class RequestDay:
	"""One day of an approved request or leave, as the requests module gives it."""

	date: date
	session: str | None
	type: str
	counts_as_workday: bool = False
	voids_punch: bool = False
	uses_annual_leave: bool = False
	cong: float = 0.0


@dataclass(frozen=True)
class ScoredPunch:
	punch: Punch
	date: date
	session: str
	kind: str
	klass: int  # 0 wrong location, 1 inside the allowed hours, 2 late arrival or early leave
	rank: int | None
	no_credit: bool
	forgot_out: int | None
	score: float


@dataclass(frozen=True)
class Day:
	date: date
	morning: float
	afternoon: float
	punch_total: float
	request_cong: float
	cap: float
	final: float
	late: bool
	early: bool
	forgot_out: bool
	wrong_location: bool
	no_credit: bool
	holiday: bool
	holiday_credit: float


@dataclass(frozen=True)
class Month:
	punches: tuple[ScoredPunch, ...]
	days: tuple[Day, ...]
	punch_total: float
	day_total: float
	holiday_credit: float


def _round(value: float) -> float:
	return round(value + 0.0, PLACES)


def _hour(moment: datetime) -> float:
	return moment.hour + moment.minute / 60 + (moment.second + moment.microsecond / 1e6) / 3600


def _in_force(rows, day: date) -> list:
	versions = [row.effective_from for row in rows if row.effective_from <= day]
	if not versions:
		raise ValueError(f"no rule in force on {day}")
	version = max(versions)
	return [row for row in rows if row.effective_from == version]


def schedule_on(day: date, settings: Settings) -> dict[tuple[str, str], ScheduleRule]:
	"""The schedule version in force on `day`: the latest one that starts on or before it."""
	return {(row.session, row.check): row for row in _in_force(settings.schedule, day)}


def _covers(request: RequestDay, session: str) -> bool:
	return request.session in (session, FULL_DAY, "", None)


def required_hour(value: float | None) -> float:
	if value is None or not isfinite(value) or not 0 <= value < 24:
		raise ValueError("Schedule hours must be finite values between 0 and 24.")
	return value


def _classify(punch: Punch, settings: Settings) -> tuple[date, float, str, str, int]:
	day, hour = punch.time.date(), _hour(punch.time)
	rows = schedule_on(day, settings)
	morning_out = rows[(MORNING, OUT)]
	out_max = morning_out.out_max
	if day.weekday() == SATURDAY and morning_out.saturday_out_max is not None:
		out_max = morning_out.saturday_out_max
	session = MORNING if hour < required_hour(out_max) else AFTERNOON
	rule_in, rule_out = rows[(session, IN)], rows[(session, OUT)]
	if required_hour(rule_in.grace) < hour < required_hour(rule_out.grace):
		kind = KTC
	elif hour - required_hour(rule_in.grace) <= 0.5:
		kind = IN
	else:
		kind = OUT
	if kind == KTC and settings.missed_time_rule == PROPORTIONAL:
		kind = IN  # a late arrival, paid for the time worked instead of losing the session
	if not punch.location_ok:
		klass = 0
	elif hour < required_hour(rule_in.on_time) or hour > required_hour(rule_out.on_time):
		klass = 1
	else:
		klass = 2
	return day, hour, session, kind, klass


def check_of(moment: datetime, location_ok: bool, settings: Settings) -> tuple[str, str]:
	"""The session and the verdict of one punch made at `moment`, as the engine reads it: "on_time", "late" (an arrival
	after the time allowed), "early" (a leave before it), "no_credit" (a punch between the last arrival and the first
	check-out of the session, which earns the session nothing under `BASE_MATRIX`) or "wrong_location". Only for what a
	person is told at once; the day's công stays the engine's `compute`."""
	_, _, session, kind, klass = _classify(Punch(moment, location_ok=location_ok), settings)
	if klass == 0:
		return session, "wrong_location"
	if kind == KTC:
		return session, "no_credit"
	return session, "on_time" if klass == 1 else ("early" if kind == OUT else "late")


def no_credit_window(moment: datetime, settings: Settings) -> tuple[str, int, int] | None:
	"""(session, last minute of the day to arrive, first minute to check out) when a punch at `moment` earns its session
	nothing, else None: the window between the arrival grace and the check-out grace of the session, under
	`BASE_MATRIX` only. Minutes since midnight, so the last arrival of 08:00 is 480."""
	day, _, session, kind, _ = _classify(Punch(moment), settings)
	if kind != KTC:
		return None
	rows = schedule_on(day, settings)
	return (
		session,
		floor(required_hour(rows[(session, IN)].grace) * 60),
		ceil(required_hour(rows[(session, OUT)].grace) * 60),
	)


def way_of(moment: datetime, settings: Settings) -> str:
	"""The way (in or out) the engine reads a punch made at `moment`: out for a leave, in for any other punch, so the label
	of a punch never disagrees with the verdict `check_of` gives it."""
	return OUT if _classify(Punch(moment, location_ok=True), settings)[3] == OUT else IN


def _score_key(row: ScoreRule) -> tuple:
	return (
		row.in_factor,
		row.out_factor,
		row.late_early_request,
		row.forgot_out,
		row.annual_leave,
		row.no_credit,
	)


def _matrix(day: date, settings: Settings, key: tuple) -> ScoreRule | None:
	rows = [row for row in _in_force(settings.scores, day) if _score_key(row) == key]
	return max(rows, key=lambda row: row.cong, default=None)


def _proportional(
	rule_in: ScheduleRule, rule_out: ScheduleRule, arrive: float, leave: float, annual: bool
) -> float:
	"""The session's công for the time worked inside it; with annual leave the missed time is paid as leave."""
	if annual:
		return rule_in.session_cong
	start, end = required_hour(rule_in.work_start), required_hour(rule_out.work_end)
	if end <= start:
		raise ValueError("The session end must follow its start.")
	worked = max(0.0, min(leave, end) - max(arrive, start))
	return rule_in.session_cong * worked / (end - start)


def validate_settings(settings: Settings) -> None:
	if settings.missed_time_rule not in (PROPORTIONAL, BASE_MATRIX):
		raise ValueError("Unknown missed-time policy.")
	if not 0 <= settings.forgot_out_tolerance <= 2:
		raise ValueError("Forgotten check-out tolerance must be between zero and two.")
	if not 0 < settings.saturday_day_cap <= 1:
		raise ValueError("Saturday credit cap must be above zero and at most one.")
	for version in {r.effective_from for r in settings.schedule}:
		rows = schedule_on(version, settings)
		for session in (MORNING, AFTERNOON):
			if (session, IN) not in rows or (session, OUT) not in rows:
				raise ValueError("Each schedule version needs both sessions and both checks.")
			arrival, departure = rows[(session, IN)], rows[(session, OUT)]
			for row in (arrival, departure):
				required_hour(row.on_time)
				required_hour(row.grace)
				for value in (row.session_cong, row.saturday_factor):
					if not isfinite(value) or not 0 <= value <= 1:
						raise ValueError("Schedule credit and factors must be between zero and one.")
			if required_hour(departure.work_end) <= required_hour(arrival.work_start):
				raise ValueError("The session end must follow its start.")
			required_hour(departure.out_max)
		for key in ((MORNING, OUT),):
			if rows[key].saturday_out_max is not None:
				required_hour(rows[key].saturday_out_max)
	for rule in settings.scores:
		if not all(isfinite(v) and 0 <= v <= 1 for v in (rule.in_factor, rule.out_factor, rule.cong)):
			raise ValueError("Score credit and factors must be finite values between zero and one.")
	# A newer version replaces the whole table, and a case it lacks earns nothing: one corrected row alone would take
	# the credit of every other case away.
	versions = {}
	for rule in settings.scores:
		versions.setdefault(rule.effective_from, set()).add(_score_key(rule))
	for before, after in pairwise(sorted(versions)):
		if versions[before] - versions[after]:
			raise ValueError(
				"A new score version replaces the whole table. Copy every row of the version before it, then change the ones you need."
			)


def employed_on(day: date, employed_from: date | None, employed_to: date | None) -> bool:
	"""Whether `day` lies inside the employment dates, both ends included; None is an open end."""
	return (employed_from is None or day >= employed_from) and (employed_to is None or day <= employed_to)


def compute(
	punches: list[Punch],
	requests: list[RequestDay],
	holidays: list[date],
	settings: Settings,
	employed_from: date | None = None,
	employed_to: date | None = None,
	unpaid_holidays: frozenset[date] = frozenset(),
) -> Month:
	"""Score the punches of one employee-month and total each day and the month.

	`requests` are the approved request days of the month, `holidays` the public holiday dates of the month (weekly
	offs excluded), `unpaid_holidays` those of them the company does not pay, where a leave granted before the company
	closed the day still counts. Only the first valid punch of a session carries the session's score.
	"""
	validate_settings(settings)
	holiday_set = set(holidays)

	def employed(day: date) -> bool:
		return employed_on(day, employed_from, employed_to)

	by_day: dict[date, list[RequestDay]] = {}
	for request in requests:
		by_day.setdefault(request.date, []).append(request)

	rows = []
	for punch in punches:
		day, hour, session, kind, klass = _classify(punch, settings)
		voided = any(r.voids_punch and _covers(r, session) for r in by_day.get(day, ()))
		sunday = day.weekday() == SUNDAY and not any(_covers(r, session) for r in by_day.get(day, ()))
		rows.append(
			{
				"punch": punch,
				"date": day,
				"hour": hour,
				"session": session,
				"kind": kind,
				"klass": klass,
				"rank": None,
				"no_credit": punch.no_credit or voided or sunday or day in holiday_set or not employed(day),
				"forgot_out": None,
				"score": 0.0,
			}
		)

	sessions: dict[tuple[date, str], list[dict]] = {}
	for row in rows:
		sessions.setdefault((row["date"], row["session"]), []).append(row)
	facts = {}
	for key, group in sessions.items():
		valid = sorted(
			(r for r in group if r["klass"] and not r["punch"].no_credit),
			key=lambda r: (r["punch"].time, r["punch"].seq),
		)
		for rank, row in enumerate(valid, 1):
			row["rank"] = rank
		day, session = key
		excuses = [r for r in by_day.get(day, ()) if r.type in LATE_EARLY_TYPES and _covers(r, session)]
		ins = [r for r in valid if r["kind"] == IN]
		outs = [r for r in valid if r["kind"] == OUT]
		first = valid[0] if valid else None
		late = bool(first and first["kind"] == IN and first["klass"] == 2 and not excuses)
		early = bool(outs and outs[-1]["klass"] == 2 and not excuses)
		facts[key] = {
			"first": first,
			"valid": valid,
			"ins": ins,
			"outs": outs,
			"late": late,
			"early": early,
			"excused": bool(excuses),
			"annual": any(r.uses_annual_leave for r in excuses),
		}

	lawful = settings.missed_time_rule == PROPORTIONAL

	def short(f: dict) -> bool:
		"""A session with a punch missing: under the Base matrix an arrival without a check-out, under the lawful rule
		any session with one valid punch."""
		if f["first"] is None:
			return False
		return len(f["valid"]) == 1 if lawful else f["first"]["kind"] == IN and not f["outs"]

	# The month's forgotten punches, in order. Only the first ones up to the tolerance carry an ordinal.
	forgotten = sorted(
		(f["first"] for f in facts.values() if short(f)), key=lambda r: (r["punch"].time, r["punch"].seq)
	)
	for ordinal, row in enumerate((r for r in forgotten if not r["no_credit"]), 1):
		if ordinal <= settings.forgot_out_tolerance:
			row["forgot_out"] = ordinal

	for (day, session), f in facts.items():
		first = f["first"]
		if first is None or first["no_credit"] or first["kind"] == KTC:
			continue
		in_factor = 0.0 if not f["ins"] else 0.5 if f["late"] else 1.0
		out_factor = 0.0 if not f["outs"] else 0.5 if f["early"] else 1.0
		key = (
			in_factor,
			out_factor,
			f["excused"],
			first["forgot_out"] if first["kind"] == IN else None,
			f["annual"],
			False,
		)
		rule = _matrix(day, settings, key)
		if rule is None:
			if settings.missed_time_rule == PROPORTIONAL:
				raise ValueError("Missing workday score rule; HR must repair the matrix before calculation.")
			continue
		score = rule.cong
		if lawful and len(f["valid"]) == 1:
			score = rule.cong if first["forgot_out"] else 0.0
		elif lawful and rule.deducts_beyond_missed_time:
			rows_on = schedule_on(day, settings)
			rule_in, rule_out = rows_on[(session, IN)], rows_on[(session, OUT)]
			score = _proportional(
				rule_in, rule_out, f["valid"][0]["hour"], f["valid"][-1]["hour"], f["annual"]
			)
		if day.weekday() == SATURDAY:
			score *= schedule_on(day, settings)[(session, IN)].saturday_factor
		first["score"] = _round(score)

	days = []
	for day in sorted({r["date"] for r in rows} | set(by_day) | {h for h in holiday_set if employed(h)}):
		on_day = [r for r in rows if r["date"] == day]
		morning = _round(sum(r["score"] for r in on_day if r["session"] == MORNING))
		afternoon = _round(sum(r["score"] for r in on_day if r["session"] == AFTERNOON))
		request_cong = 0.0
		if day.weekday() != SUNDAY and (day not in holiday_set or day in unpaid_holidays) and employed(day):
			request_cong = _round(sum(r.cong for r in by_day.get(day, ()) if r.counts_as_workday))
		saturday_cap = day.weekday() == SATURDAY and day >= settings.saturday_cap_from
		cap = settings.saturday_day_cap if saturday_cap else DAY_CAP
		paid_holiday = (
			day in holiday_set and day.weekday() != SUNDAY and employed(day) and day not in unpaid_holidays
		)
		day_facts = [f for (d, _s), f in facts.items() if d == day]
		final = _round(min(morning + afternoon + request_cong, cap))
		# A stray punch next to one that earned the session, or one a request stands for, costs the person nothing.
		settled = {s for s, score in ((MORNING, morning), (AFTERNOON, afternoon)) if score} | {
			s
			for s in (MORNING, AFTERNOON)
			if any(_covers(r, s) and r.type not in LATE_EARLY_TYPES for r in by_day.get(day, ()))
		}
		days.append(
			Day(
				date=day,
				morning=morning,
				afternoon=afternoon,
				punch_total=_round(morning + afternoon),
				request_cong=request_cong,
				cap=cap,
				final=final,
				late=any(f["late"] for f in day_facts),
				early=any(f["early"] for f in day_facts),
				forgot_out=any(
					short(f) and f["first"]["kind"] == IN and not f["first"]["no_credit"] for f in day_facts
				),
				wrong_location=any(r["klass"] == 0 for r in on_day),
				no_credit=final < cap
				and not paid_holiday
				and any((r["no_credit"] or r["kind"] == KTC) and r["session"] not in settled for r in on_day),
				holiday=day in holiday_set,
				holiday_credit=(0.5 if saturday_cap else 1.0) if paid_holiday else 0.0,
			)
		)

	return Month(
		punches=tuple(ScoredPunch(**{k: v for k, v in r.items() if k != "hour"}) for r in rows),
		days=tuple(days),
		punch_total=_round(sum(d.punch_total for d in days)),
		day_total=_round(sum(d.final for d in days)),
		holiday_credit=_round(sum(d.holiday_credit for d in days)),
	)


def month_total(
	day_total: float, holiday_credit: float, manual_extra: float = 0.0, override: float | None = None
) -> float:
	"""The month's công: HR's override when set, else the days plus holiday credit plus HR's extra."""
	if override is not None:
		return _round(override)
	return _round(day_total + holiday_credit + (manual_extra or 0.0))
