"""Why a day of one person counts less than it can, and which request would repair it. Pure: no Frappe.

No credit rule lives here. What a day can count, what it counts now and what it would count with one more approved
request are all `engine.compute`; the only knowledge of its own is what each request type means (`_REPAIRS`).

`inputs` is what `workday.month_inputs` gives: the arguments of `engine.compute` for one employee-month, aside from the
settings. The whole month goes in for a single day, because the forgotten check-outs are counted over the month.
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from math import ceil, floor
from typing import NamedTuple

from vet_hrm.attendance import engine
from vet_hrm.attendance.engine import AFTERNOON, FULL_DAY, IN, KTC, MORNING, OUT
from vet_hrm.requests import rules as R

LATE, EARLY = "Đi trễ", "Về sớm"
SESSIONS = (MORNING, AFTERNOON)
# An approved absence that pays no workday: its sessions are not missing anything.
ABSENCES = {t["request_type"] for t in R.REQUEST_TYPES if t["target_doctype"] == R.LEAVE_APPLICATION} | set(
	R.LEAVE_TYPES
)
# What a person may truthfully file for each reason. Whether it raises the day is the engine's answer, never this table's.
_REPAIRS = {
	"late": (LATE,),
	"early": (EARLY,),
	"no_punch": (R.EXPLANATION, R.HALF_DAY_LEAVE),
	"window": (R.EXPLANATION, R.HALF_DAY_LEAVE),
	"no_in": (R.EXPLANATION,),
	"no_out": (R.EXPLANATION,),
	"wrong_location": (R.EXPLANATION,),
	"not_counted": (R.EXPLANATION,),
}


class Reach(NamedTuple):
	"""What a working day can count: per session, and the day. `away` is an approved absence without pay on it."""

	sessions: dict[str, float]
	total: float
	away: bool


def clock(minutes: int) -> str:
	return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _limits(day: date, session: str, settings: engine.Settings) -> tuple[int, int]:
	"""The last minute to arrive on time and the first to leave on time, since midnight."""
	rows = engine.schedule_on(day, settings)
	return (
		floor(engine.required_hour(rows[(session, IN)].on_time) * 60),
		ceil(engine.required_hour(rows[(session, OUT)].on_time) * 60),
	)


def _compute(inputs: dict, settings: engine.Settings, **changes) -> engine.Month:
	return engine.compute(**{**inputs, **changes}, settings=settings)


def _day_of(month: engine.Month, day: date) -> engine.Day | None:
	return next((row for row in month.days if row.date == day), None)


def reach(inputs: dict, settings: engine.Settings, days: list[date]) -> dict[date, Reach]:
	"""The working days among `days` and what each can count: the engine's result for someone who arrived and left on time.
	A Sunday, a holiday or a day outside the employment dates counts nothing then, so it is not in the answer."""
	punches = []
	for day in days:
		midnight = datetime.combine(day, datetime.min.time())
		for session in SESSIONS:
			arrive, leave = _limits(day, session, settings)
			punches += [
				engine.Punch(midnight + timedelta(minutes=arrive - 1)),
				engine.Punch(midnight + timedelta(minutes=leave + 1)),
			]
	answer = {}
	for row in _compute(inputs, settings, punches=punches, requests=[]).days:
		if not row.final:
			continue
		absences = [r for r in inputs["requests"] if r.date == row.date and r.type in ABSENCES and not r.cong]
		sessions = {
			session: cong
			for session, cong in zip(SESSIONS, (row.morning, row.afternoon), strict=True)
			if cong and not any(engine._covers(r, session) for r in absences)
		}
		answer[row.date] = Reach(sessions, min(sum(sessions.values()), row.cap), bool(absences))
	return answer


def _verdict(row: engine.ScoredPunch, last_out: int | None) -> str:
	"""What the engine made of one punch. `last_out` is the rank of the check-out that counts in its session."""
	if row.punch.no_credit:
		return "not_counted"
	if not row.klass:
		return "wrong_location"
	if row.no_credit:
		return "no_effect"
	if row.rank != (last_out if row.kind == OUT else 1):
		return "extra"
	if row.kind == KTC:
		return "no_credit"
	return "on_time" if row.klass == 1 else ("early" if row.kind == OUT else "late")


def _reasons(rows: list, covering: list, limits: tuple[int, int], settings: engine.Settings) -> list[dict]:
	"""Why the session of `rows` (its scored punches) is not full, each with the times it is about; `covering` are the
	approved requests on it."""

	def reason(code, row=None, **more):
		return {"code": code, **({"at": f"{row.punch.time:%H:%M}"} if row else {}), **more}

	replacing = next((r for r in covering if r.voids_punch), None)
	if replacing:  # the punches do not count, whatever they say: the session is worth what this request pays
		return [reason("replaced", type=replacing.type)]
	if not rows:
		return [reason("no_punch")]
	valid = sorted((r for r in rows if r.rank), key=lambda r: r.rank)
	if not valid:
		wrong = next((r for r in rows if not r.klass and not r.punch.no_credit), None)
		return [reason("wrong_location", wrong) if wrong else reason("not_counted", rows[0])]
	first, outs = valid[0], [r for r in valid if r.kind == OUT]
	if first.kind == KTC:
		_, last_in, out_from = engine.no_credit_window(first.punch.time, settings)
		return [reason("window", first, limit=clock(last_in), out_from=clock(out_from))]
	found = []
	if first.kind == OUT:
		found.append(reason("no_in"))
	elif first.klass == 2:
		late = reason("late", first, limit=clock(limits[0]))
		if late["at"] == late["limit"]:  # 07:31:30 is late, "07:31" is not
			late["at"] = f"{first.punch.time:%H:%M:%S}"
		found.append(late)
	if not outs:
		found.append(reason("no_out"))
	elif outs[-1].klass == 2:
		found.append(reason("early", outs[-1], limit=clock(limits[1])))
	excuses = [r for r in covering if r.type in engine.LATE_EARLY_TYPES]
	if excuses and not any(r.uses_annual_leave for r in excuses):
		found.append(reason("without_leave", type=excuses[0].type))
	return found


def _filed(kind, day: date, session: str, annual: bool) -> engine.RequestDay:
	"""The day of a request of `kind` as attendance would read it once approved."""
	if kind.target_doctype == R.LEAVE_APPLICATION:
		return engine.RequestDay(**R.leave_day(day, session, kind.name, annual, annual))
	earns = R.earns_cong(kind.name, kind.counts_as_workday, annual)
	[(_, cong)] = R.request_days(day, day, day, session, earns, kind.cong_per_shift, set())
	return engine.RequestDay(**R.hr_request_day(day, session, kind.name, kind.voids_punch, annual, cong))


def _choices(name: str, session: str) -> tuple[str, ...]:
	"""The request types that stand for one repair, the first that can be filed is offered: a leave next to other leave
	can be more than its type covers, and a whole day is always more than a half-day one."""
	if name != R.HALF_DAY_LEAVE:
		return (name,)
	return R.ANNUAL_LEAVE_TYPES[1:] if session == FULL_DAY else R.ANNUAL_LEAVE_TYPES


def _offers(inputs, settings, day, session, reasons, kinds, final, leave_days) -> list[dict]:
	"""The requests that would raise the day above `final`, each with what the day would count and the annual leave it
	takes. Of one type the request that raises the day most among those `leave_days` does not refuse, without annual leave
	when that is as good."""
	approved = {r.type for r in inputs["requests"] if r.date == day and engine._covers(r, session)}

	def offer(name: str) -> dict | None:
		kind = kinds.get(name)
		if not kind or kind.disabled or name in approved:
			return None
		raising = []
		for annual in (False, True) if kind.may_use_annual_leave else (False,):
			requests = [*inputs["requests"], _filed(kind, day, session, annual)]
			then = _day_of(_compute(inputs, settings, requests=requests), day).final
			if then > final:
				raising.append({"type": name, "session": session, "annual": annual, "day_final": then})
		for row in sorted(raising, key=lambda row: -row["day_final"]):
			if (days := leave_days(row)) is not None:
				return {**row, "leave_days": days}
		return None

	repairs = dict.fromkeys(name for reason in reasons for name in _REPAIRS.get(reason["code"], ()))
	found = (next(filter(None, map(offer, _choices(name, session))), None) for name in repairs)
	return [row for row in found if row]


def explain(
	inputs: dict,
	settings: engine.Settings,
	day: date,
	past: bool,
	kinds: dict,
	waiting: list,
	leave_days: Callable[[dict], float | None],
) -> dict:
	"""One day: what it counts now, its punches with the engine's verdict, why it is a day off, and, for a `past` day that
	counts less than it can, each short session with its reasons and the requests that would raise the day. `kinds` are
	the request types by name; `waiting` the (type, session) of requests that would change the day once decided: a
	session one of them covers gets no offer. `leave_days` answers how many days of annual leave filing an offer would
	take, None when filing would refuse it."""
	month = _compute(inputs, settings)
	row = _day_of(month, day)
	final = row.final if row else 0.0
	of_day = [r for r in month.punches if r.date == day]
	last_out = {
		r.session: r.rank for r in sorted(of_day, key=lambda r: r.rank or 0) if r.kind == OUT and r.rank
	}
	answer = {
		"final": final,
		"off": None,
		"punches": [
			{
				"time": f"{r.punch.time:%Y-%m-%d %H:%M:%S}",
				"way": OUT if r.kind == OUT else IN,
				"verdict": _verdict(r, last_out.get(r.session)),
			}
			for r in of_day
		],
		"sessions": [],
	}
	can = reach(inputs, settings, [day]).get(day)
	if not can:
		if not engine.employed_on(day, inputs["employed_from"], inputs["employed_to"]):
			answer["off"] = "not_employed"
		else:
			answer["off"] = "holiday" if day in inputs["holidays"] else "sunday"
		return answer
	if not past or final >= can.total:
		return answer
	requests = [r for r in inputs["requests"] if r.date == day]
	short = []
	for session, full in can.sessions.items():
		covering = [r for r in requests if engine._covers(r, session)]
		cong = sum(r.score for r in of_day if r.session == session) + sum(
			r.cong if r.session == session else r.cong * full / sum(can.sessions.values())
			for r in covering
			if r.counts_as_workday
		)
		if cong < full:
			short.append(
				{
					"session": session,
					"cong": round(cong, engine.PLACES),
					"full": full,
					"reasons": _reasons(
						[r for r in of_day if r.session == session],
						covering,
						_limits(day, session, settings),
						settings,
					),
					"waiting": [name for name, asked in waiting if asked in (session, FULL_DAY, "", None)],
				}
			)
	if len(short) == 2 and all(s["reasons"] == [{"code": "no_punch"}] for s in short):
		morning, afternoon = short
		if not (morning["cong"] or afternoon["cong"]) and morning["waiting"] == afternoon["waiting"]:
			# A day nobody punched is one thing to repair, not two.
			short = [{**morning, "session": FULL_DAY, "full": morning["full"] + afternoon["full"]}]
	for entry in short:
		entry["offers"] = (
			[]
			if entry["waiting"]
			else _offers(inputs, settings, day, entry["session"], entry["reasons"], kinds, final, leave_days)
		)
	return {**answer, "sessions": short}
