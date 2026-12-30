"""The punches of a day and the reminders of the forgotten ones, on the schedule the company works by."""

import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from vet_hrm.attendance import day_plan as P
from vet_hrm.attendance.base_rules import SCHEDULE, SCORES
from vet_hrm.attendance.engine import AFTERNOON, MORNING, PROPORTIONAL, Settings

RULES = Settings(SCHEDULE, SCORES)
NOTHING = P.Asked()
MONDAY, SATURDAY, SUNDAY = date(2027, 1, 4), date(2027, 1, 9), date(2027, 1, 10)


def at(clock: str, day: date = MONDAY) -> datetime:
	return datetime.combine(day, datetime.strptime(clock, "%H:%M").time())


def states(now: str, punches=(), asked=NOTHING, day=MONDAY) -> dict[str, str]:
	stands = P.stand(P.steps_on(day, RULES), [at(p, day) for p in punches], asked, at(now, day), RULES)
	return {one.step.slot: one.state for one in stands}


def told(punches=(), asked=NOTHING, day=MONDAY, tick=5) -> list[tuple[str, str, str]]:
	"""(time, slot, kind) of every reminder of a day whose ticks are `tick` minutes apart, each sent once. A punch counts
	from its own time on."""
	sent, seen, now = [], set(), at("06:00", day)
	while now < at("23:00", day):
		made = [at(p, day) for p in punches if at(p, day) <= now]
		stands = P.stand(P.steps_on(day, RULES), made, asked, now, RULES)
		found = P.reminder(stands, asked, now)
		if found and (found.step.slot, found.minute) not in seen:
			seen.add((found.step.slot, found.minute))
			sent.append((now.strftime("%H:%M"), found.step.slot, found.kind))
		now += timedelta(minutes=tick)
	return sent


def times(rows, slot):
	return [time for time, found, _ in rows if found == slot]


def test_a_weekday_asks_for_four_punches_a_saturday_for_two_and_a_sunday_for_none():
	assert [(s.slot, s.at, s.until) for s in P.steps_on(MONDAY, RULES)] == [
		("morning_in", 450, 480),
		("morning_out", 690, 749),
		("afternoon_in", 780, 810),
		("afternoon_out", 990, 1439),
	]
	assert [(s.slot, s.at, s.until) for s in P.steps_on(SATURDAY, RULES)] == [
		("morning_in", 450, 480),
		("morning_out", 690, 1433),
	]
	assert P.steps_on(SUNDAY, RULES) == ()
	assert told(day=SUNDAY) == []


@pytest.mark.parametrize(
	("now", "punches", "expected"),
	[
		("07:00", (), ("next", "next", "next", "next")),
		("07:15", (), ("now", "next", "next", "next")),
		("08:00", (), ("now", "next", "next", "next")),
		("08:01", (), ("missed", "next", "next", "next")),
		("08:01", ("07:25",), ("done", "next", "next", "next")),
		("08:01", ("07:45",), ("late", "next", "next", "next")),
		("09:00", ("08:40",), ("lost", "next", "next", "next")),
		("11:00", ("07:25", "10:00"), ("done", "early", "next", "next")),
		("11:40", ("07:25",), ("done", "now", "next", "next")),
		("11:40", ("11:31",), ("missed", "done", "next", "next")),
		("12:30", ("07:25",), ("done", "missed", "next", "next")),
		("12:50", ("07:25", "11:31"), ("done", "done", "now", "next")),
		("13:20", ("07:25", "11:31", "13:15"), ("done", "done", "late", "next")),
		("16:31", ("07:25", "11:31", "12:55", "16:30"), ("done",) * 4),
		("17:00", ("07:25", "11:31", "12:55", "15:10"), ("done", "done", "done", "early")),
		("17:00", ("07:25", "11:31", "12:55", "15:10", "16:40"), ("done",) * 4),
	],
)
def test_each_punch_of_the_day_stands_as_the_engine_reads_it(now, punches, expected):
	assert tuple(states(now, punches).values()) == expected


def test_who_punches_on_time_hears_one_reminder_at_most_for_each_punch():
	assert told(("07:10", "11:30", "12:40", "16:30")) == []
	assert told(("07:20", "11:33", "12:47", "16:34")) == [
		("07:15", "morning_in", "due"),
		("11:30", "morning_out", "due"),
		("12:45", "afternoon_in", "due"),
		("16:30", "afternoon_out", "due"),
	]


def test_a_forgotten_arrival_is_asked_for_every_ten_minutes_until_it_no_longer_counts():
	rows = told()
	assert times(rows, "morning_in") == ["07:15", "07:25", "07:35", "07:45", "07:55", "08:05"]
	assert [kind for _, slot, kind in rows if slot == "morning_in"] == ["due", *["again"] * 4, "late"]
	assert times(rows, "afternoon_in") == ["12:45", "12:55", "13:05", "13:15", "13:25", "13:35"]


def test_a_forgotten_check_out_is_asked_for_often_then_less_often_and_never_all_evening():
	rows = told(("07:20", "12:50"))
	assert times(rows, "morning_out") == ["11:30", "11:40", "11:50", "12:00", "12:10", "12:20"]
	assert times(rows, "afternoon_out") == [
		"16:30", "16:40", "16:50", "17:00", "17:10", "17:20", "17:30", "18:00", "18:30", "19:00",
	]  # fmt: skip
	assert times(told(("07:20",), day=SATURDAY), "morning_out") == [
		"11:30", "11:40", "11:50", "12:00", "12:10", "12:20", "12:30", "13:00", "13:30", "14:00",
	]  # fmt: skip


def test_who_never_came_is_not_asked_all_day_to_check_out():
	rows = told()
	assert times(rows, "morning_out") == ["11:30", "11:40"]
	assert times(rows, "afternoon_out") == ["16:30", "16:40"]


def test_a_request_for_the_day_or_for_a_half_of_it_silences_what_it_covers():
	assert told(asked=P.Asked(off=P.sessions_of(None))) == []
	assert told(asked=P.Asked(off=P.sessions_of("Cả ngày"))) == []
	morning = told(asked=P.Asked(off=P.sessions_of(MORNING)))
	assert {slot for _, slot, _ in morning} == {"afternoon_in", "afternoon_out"}
	afternoon = told(("07:20", "11:31"), P.Asked(off=P.sessions_of(AFTERNOON)))
	assert afternoon == [("07:15", "morning_in", "due"), ("11:30", "morning_out", "due")]


def test_who_asked_to_come_late_is_asked_from_the_start_and_an_excused_punch_is_done():
	late = P.Asked(excused=frozenset({MORNING}))
	assert times(told(asked=late), "morning_in")[0] == "07:30"
	assert states("09:00", ("07:50",), late)["morning_in"] == "done"
	assert states("11:00", ("07:20", "10:00"), late)["morning_out"] == "done"
	assert states("09:00", ("08:20",), late)["morning_in"] == "lost"  # a request gives no credit back


def test_who_works_overtime_is_asked_to_check_out_when_it_ends():
	came = ("07:20", "11:31", "12:50")
	assert times(told(came, P.Asked(overtime=((990, 1140),))), "afternoon_out")[0] == "19:00"
	later = P.Asked(overtime=((1140, 1260),))  # from 19:00: they may go home in between
	assert times(told(came, later), "afternoon_out")[0] == "16:30"
	late = times(told(came, P.Asked(overtime=((990, 1290),))), "afternoon_out")
	assert late == ["21:30", "21:40", "21:50"]  # nobody is reminded from 22:00
	assert times(told(came, P.Asked(overtime=((990, 1439),))), "afternoon_out") == []


@pytest.mark.parametrize("until", [780, 735, 710])
def test_overtime_over_lunch_still_asks_for_the_morning_check_out_before_the_afternoon_begins(until):
	asked = P.Asked(overtime=((690, until),))
	rows = times(told(["07:20"], asked), "morning_out")
	assert rows[0] == ("11:50" if until == 710 else "12:15")
	assert rows[-1] <= "12:29"


def test_paid_by_the_time_worked_a_late_arrival_is_asked_for_until_a_punch_is_a_check_out():
	rules = replace(RULES, missed_time_rule=PROPORTIONAL)
	steps = P.steps_on(MONDAY, rules)
	assert steps[0].until == 569  # 09:29
	stands = P.stand(steps, [], NOTHING, at("09:15"), rules)
	assert stands[0].state == P.NOW
	assert "sau 09:29" in P.message(P.reminder(stands, NOTHING, at("09:15")))[1]


def test_an_early_check_out_is_questioned_once():
	rows = told(("07:20", "11:31", "12:50", "15:10"))
	assert rows[-1] == ("16:30", "afternoon_out", "early")
	assert len(times(rows, "afternoon_out")) == 1


def test_a_scheduler_that_runs_late_says_what_is_true_then_or_nothing():
	slow = told(tick=7)
	assert len(times(slow, "morning_in")) == 6  # the same reminders, at its own minutes
	stands = P.stand(P.steps_on(MONDAY, RULES), [], NOTHING, at("10:00"), RULES)
	assert P.reminder(stands, NOTHING, at("10:00")) is None


def test_the_text_names_the_session_and_the_hours_of_the_schedule():
	def text(now, punches=(), day=MONDAY):
		stands = P.stand(P.steps_on(day, RULES), [at(p, day) for p in punches], NOTHING, at(now, day), RULES)
		return P.message(P.reminder(stands, NOTHING, at(now, day)))

	assert text("07:15") == ("Đến giờ chấm công vào ca sáng", "Ca sáng bắt đầu lúc 07:30. Chạm để chấm công.")
	title, body = text("07:55")
	assert title == "Bạn chưa chấm công vào ca sáng" and "08:00" in body
	assert text("08:05")[0] == "Đã quá giờ chấm công vào ca sáng"
	assert "12:30" in text("11:40", ("07:20",))[1]
	assert "Giải trình công" in text("16:40", ("07:20", "11:31", "12:50"))[1]
	assert "Giải trình công" in text("11:40", ("07:20",), SATURDAY)[1]
	assert "16:30" in text("16:30", ("07:20", "11:31", "12:50", "15:10"))[1]


def test_the_hooks_look_every_five_minutes_of_a_working_day():
	hooks = {}
	source = (Path(__file__).resolve().parents[1] / "vet_hrm" / "hooks.py").read_text(encoding="utf-8")
	exec(source, hooks)  # a literal-only file: no import to resolve
	[line] = [
		line for line, jobs in hooks["scheduler_events"]["cron"].items() if jobs == ["vet_hrm.reminders.tick"]
	]
	minutes, hours, *_, days = line.split()
	first, last = map(int, re.fullmatch(r"(\d+)-(\d+)", hours).groups())
	assert (minutes, days) == ("*/5", "1-6")
	assert first * 60 <= P.steps_on(MONDAY, RULES)[0].at - P.LEAD and last == P.QUIET_FROM // 60 - 1
