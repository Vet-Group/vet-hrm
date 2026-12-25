"""The explanation of a day (`vet_hrm.attendance.explain`) on the schedule and the score matrix of the Base: which days
count, why a session is short, and which requests raise it. Pure."""

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from vet_hrm.attendance import base_rules, explain
from vet_hrm.attendance import engine as E
from vet_hrm.requests import rules as R

BASE = E.Settings(base_rules.SCHEDULE, base_rules.SCORES)
MON, TUE, WED, SAT, SUN = (date(2027, 1, n) for n in (4, 5, 6, 9, 10))
KINDS = {t["request_type"]: SimpleNamespace(name=t["request_type"], disabled=0, **t) for t in R.REQUEST_TYPES}
LATE, EARLY, EXPLAIN = "Đi trễ", "Về sớm", R.EXPLANATION


def at(day, *clocks, **kwargs):
	return [E.Punch(datetime.fromisoformat(f"{day} {clock}:00"), **kwargs) for clock in clocks]


def month(punches=(), requests=(), holidays=(), start=None, end=None) -> dict:
	return {
		"punches": list(punches),
		"requests": list(requests),
		"holidays": list(holidays),
		"employed_from": start,
		"employed_to": end,
		"unpaid_holidays": frozenset(),
	}


def filing(*refused):
	"""What filing answers for an offer: its days of annual leave, or None for one of the `refused` (type, annual)."""
	return lambda offer: None if (offer["type"], offer["annual"]) in refused else float(offer["annual"])


def told(inputs, day=MON, past=True, kinds=KINDS, waiting=(), settings=BASE, refused=()):
	return explain.explain(inputs, settings, day, past, kinds, list(waiting), filing(*refused))


def leave(day, session, label=R.SHORT_LEAVE, paid=True):
	return E.RequestDay(**R.leave_day(day, session, label, paid, paid))


def codes(session):
	return [reason["code"] for reason in session["reasons"]]


def offers(session):
	return {(o["type"], o["annual"]): o["day_final"] for o in session["offers"]}


FULL = ("07:25", "11:35", "12:55", "16:35")


def test_the_working_days_leave_out_sundays_holidays_and_days_outside_the_employment_dates():
	days = R.days(date(2027, 1, 1), date(2027, 1, 12))
	found = explain.reach(month(holidays=[date(2027, 1, 1)], start=MON, end=date(2027, 1, 11)), BASE, days)
	assert sorted(found) == [MON, TUE, WED, date(2027, 1, 7), date(2027, 1, 8), SAT, date(2027, 1, 11)]
	assert found[MON] == ({E.MORNING: 0.5, E.AFTERNOON: 0.5}, 1.0, False)
	assert found[SAT] == ({E.MORNING: 0.5}, 0.5, False)


def test_a_saturday_before_november_2026_was_a_whole_day():
	assert explain.reach(month(), BASE, [date(2026, 10, 3)])[date(2026, 10, 3)].total == 1.0
	assert explain.reach(month(), BASE, [date(2026, 11, 7)])[date(2026, 11, 7)].total == 0.5


def test_an_approved_absence_without_pay_is_not_a_short_day():
	away = [leave(MON, E.FULL_DAY, "Nghỉ Ốm đau (Bản thân)", paid=False), leave(TUE, E.MORNING, paid=False)]
	inputs = month(at(TUE, "12:55", "16:35"), away)
	found = explain.reach(inputs, BASE, [MON, TUE])
	assert (found[MON].total, found[MON].away) == (0, True)
	assert (found[TUE].total, found[TUE].away) == (0.5, True)
	assert told(inputs, MON)["sessions"] == told(inputs, TUE)["sessions"] == []
	short = told(month(at(TUE, "13:10", "16:35"), away), TUE)["sessions"]
	assert [s["session"] for s in short] == [E.AFTERNOON]


def test_a_full_day_has_nothing_to_repair():
	answer = told(month(at(MON, *FULL)))
	assert answer["final"] == 1.0 and answer["sessions"] == [] and answer["off"] is None
	assert [(p["way"], p["verdict"]) for p in answer["punches"]] == [
		("IN", "on_time"),
		("OUT", "on_time"),
		("IN", "on_time"),
		("OUT", "on_time"),
	]


def test_a_day_without_a_punch_is_one_thing_to_repair():
	[session] = told(month())["sessions"]
	assert (session["session"], session["cong"], session["full"], codes(session)) == (
		E.FULL_DAY,
		0,
		1,
		["no_punch"],
	)
	assert offers(session) == {(EXPLAIN, False): 1.0, (R.SHORT_LEAVE, True): 1.0}


def test_a_saturday_without_a_punch_misses_the_morning_only():
	[session] = told(month(), SAT)["sessions"]
	assert (session["session"], session["full"]) == (E.MORNING, 0.5)
	assert offers(session) == {(EXPLAIN, False): 0.5, (R.HALF_DAY_LEAVE, True): 0.5}


def test_a_late_arrival_names_its_limit_and_only_annual_leave_raises_it():
	answer = told(month(at(MON, "07:45", *FULL[1:])))
	assert answer["final"] == 0.75 and answer["punches"][0]["verdict"] == "late"
	[session] = answer["sessions"]
	assert session["reasons"] == [{"code": "late", "at": "07:45", "limit": "07:31"}]
	assert offers(session) == {(LATE, True): 1.0}  # without annual leave the matrix pays the same quarter


def test_a_late_arrival_in_the_minute_of_the_limit_is_told_with_its_seconds():
	inputs = month([E.Punch(datetime(2027, 1, 4, 7, 31, 30)), *at(MON, *FULL[1:])])
	[session] = told(inputs)["sessions"]
	assert session["reasons"] == [{"code": "late", "at": "07:31:30", "limit": "07:31"}]


def test_an_early_leave_names_its_limit():
	[session] = told(month(at(MON, *FULL[:3], "16:10")))["sessions"]
	assert session["reasons"] == [{"code": "early", "at": "16:10", "limit": "16:30"}]
	assert (session["session"], offers(session)) == (E.AFTERNOON, {(EARLY, True): 1.0})


def test_the_offer_is_the_one_that_raises_the_day_most_among_those_filing_accepts():
	"""Late and early in one morning: without annual leave a request repairs a part, with it the whole."""
	inputs = month(at(MON, "07:45", "11:10", *FULL[2:]))
	[session] = told(inputs)["sessions"]
	assert codes(session) == ["late", "early"]
	assert offers(session) == {(LATE, True): 1.0, (EARLY, True): 1.0}
	assert [o["leave_days"] for o in session["offers"]] == [
		1.0,
		1.0,
	]  # as filing says, not a figure of its own
	[session] = told(inputs, refused=[(LATE, True), (EARLY, True)])["sessions"]
	assert offers(session) == {(LATE, False): 0.75, (EARLY, False): 0.75}


def test_a_leave_too_long_for_its_type_is_offered_as_the_next_longer_one():
	half, short = [(R.HALF_DAY_LEAVE, flag) for flag in (False, True)], (R.SHORT_LEAVE, True)
	morning, whole = month(at(MON, *FULL[2:])), month()
	for inputs, refused, offered in (
		(morning, [], R.HALF_DAY_LEAVE),
		(morning, half, R.SHORT_LEAVE),
		(morning, [*half, short], R.OVER_3_DAYS),
		(whole, [], R.SHORT_LEAVE),
		(whole, [short], R.OVER_3_DAYS),
	):
		[session] = told(inputs, refused=refused)["sessions"]
		assert offers(session) == {(EXPLAIN, False): 1.0, (offered, True): 1.0}


def test_the_limits_are_those_of_the_rule_in_force_on_the_day():
	october = date(2026, 10, 5)
	[session] = told(month(at(october, "07:25", "10:50", "12:55", "16:35")), october)["sessions"]
	assert session["reasons"] == [{"code": "early", "at": "10:50", "limit": "11:00"}]


def test_a_missing_check_out_is_repaired_by_an_explanation():
	[session] = told(month(at(MON, "07:25", *FULL[2:])))["sessions"]
	assert codes(session) == ["no_out"] and session["cong"] == 0.4
	assert offers(session) == {(EXPLAIN, False): 1.0}


def test_a_session_with_only_a_check_out():
	[session] = told(month(at(MON, *FULL[1:])))["sessions"]
	assert (codes(session), offers(session)) == (["no_in"], {(EXPLAIN, False): 1.0})


def test_the_window_that_earns_nothing_offers_no_late_request():
	answer = told(month(at(MON, "08:20", *FULL[1:])))
	assert answer["punches"][0]["verdict"] == "no_credit"
	assert answer["punches"][1]["verdict"] == "on_time"
	[session] = answer["sessions"]
	assert session["reasons"] == [{"code": "window", "at": "08:20", "limit": "08:00", "out_from": "09:30"}]
	assert offers(session) == {(EXPLAIN, False): 1.0, (R.HALF_DAY_LEAVE, True): 1.0}


def test_a_punch_at_the_wrong_place_and_one_hr_typed():
	punches = [*at(MON, *FULL[:2], location_ok=False), *at(MON, *FULL[2:], no_credit=True)]
	answer = told(month(punches))
	assert [p["verdict"] for p in answer["punches"]] == ["wrong_location"] * 2 + ["not_counted"] * 2
	morning, afternoon = answer["sessions"]
	assert morning["reasons"] == [{"code": "wrong_location", "at": "07:25"}]
	assert codes(afternoon) == ["not_counted"]
	assert offers(morning) == offers(afternoon) == {(EXPLAIN, False): 0.5}


def test_a_late_request_without_annual_leave_is_said_and_not_asked_twice():
	asked = E.RequestDay(MON, E.MORNING, LATE)
	[session] = told(month(at(MON, "07:45", *FULL[1:]), [asked]))["sessions"]
	assert codes(session) == ["late", "without_leave"] and session["reasons"][1]["type"] == LATE
	assert session["offers"] == []


@pytest.mark.parametrize(
	"clocks",
	[FULL, ("07:45", "11:35", *FULL[2:]), (FULL[0], *FULL[2:]), FULL[2:]],
	ids=["in order", "late", "no way out", "none"],
)
def test_an_approved_request_that_pays_less_is_the_reason_whatever_the_punches_say(clocks):
	asked = E.RequestDay(MON, E.MORNING, EXPLAIN, counts_as_workday=True, voids_punch=True, cong=0.25)
	[session] = told(month(at(MON, *clocks), [asked]))["sessions"]
	assert (session["reasons"], session["offers"]) == ([{"code": "replaced", "type": EXPLAIN}], [])


@pytest.mark.parametrize(
	"voids, codes_of, offered", [(True, "replaced", set()), (False, "no_punch", {R.HALF_DAY_LEAVE})]
)
def test_a_whole_day_that_a_request_half_pays_is_never_repaired_by_a_whole_day_of_leave(
	voids, codes_of, offered
):
	asked = E.RequestDay(MON, E.FULL_DAY, EXPLAIN, counts_as_workday=True, voids_punch=voids, cong=0.5)
	sessions = told(month(requests=[asked]))["sessions"]
	assert [(s["session"], s["cong"], codes(s)) for s in sessions] == [
		(E.MORNING, 0.25, [codes_of]),
		(E.AFTERNOON, 0.25, [codes_of]),
	]
	assert all({o["type"] for o in s["offers"]} == offered for s in sessions)


def test_a_waiting_request_takes_the_place_of_the_offers_of_its_session():
	late_twice = month(at(MON, "07:45", "11:35", "13:10", "16:35"))
	morning, afternoon = told(late_twice, waiting=[(LATE, E.MORNING)])["sessions"]
	assert (morning["waiting"], morning["offers"]) == ([LATE], [])
	assert afternoon["waiting"] == [] and offers(afternoon) == {(LATE, True): 1.0 - 0.25}
	[whole] = told(month(), waiting=[(EXPLAIN, E.FULL_DAY)])["sessions"]
	assert whole["waiting"] == [EXPLAIN] and whole["offers"] == []
	assert [s["session"] for s in told(month(), waiting=[(EXPLAIN, E.MORNING)])["sessions"]] == [
		E.MORNING,
		E.AFTERNOON,
	]


def test_an_approved_half_day_leaves_the_other_session():
	inputs = month(requests=[leave(MON, E.MORNING, R.HALF_DAY_LEAVE)])
	[session] = told(inputs)["sessions"]
	assert (session["session"], offers(session)) == (
		E.AFTERNOON,
		{(EXPLAIN, False): 1.0, (R.HALF_DAY_LEAVE, True): 1.0},
	)


def test_a_type_that_is_missing_or_disabled_is_not_offered():
	off = {**KINDS, EXPLAIN: SimpleNamespace(**{**vars(KINDS[EXPLAIN]), "disabled": 1})}
	del off[R.SHORT_LEAVE]
	[session] = told(month(), kinds=off)["sessions"]
	assert offers(session) == {(R.OVER_3_DAYS, True): 1.0}  # the longer type covers the day as well
	del off[R.OVER_3_DAYS]
	[session] = told(month(), kinds=off)["sessions"]
	assert session["offers"] == []


def test_an_offer_reads_the_rules_in_force_and_not_a_table():
	"""A matrix that pays a late request without annual leave in full makes the offer drop the leave."""
	scores = tuple(
		E.ScoreRule(**{**vars(rule), "cong": 0.5})
		if (rule.in_factor, rule.out_factor, rule.late_early_request, rule.annual_leave)
		== (1, 1, True, False)
		else rule
		for rule in base_rules.SCORES
	)
	[session] = told(month(at(MON, "07:45", *FULL[1:])), settings=E.Settings(base_rules.SCHEDULE, scores))[
		"sessions"
	]
	assert offers(session) == {(LATE, False): 1.0}


@pytest.mark.parametrize(
	("day", "inputs", "off"),
	[
		(SUN, month(), "sunday"),
		(MON, month(holidays=[MON]), "holiday"),
		(MON, month(start=TUE), "not_employed"),
	],
)
def test_a_day_off_says_why_and_explains_no_session(day, inputs, off):
	answer = told(inputs, day)
	assert (answer["off"], answer["sessions"]) == (off, [])


def test_a_day_that_is_not_over_is_not_short():
	answer = told(month(at(MON, "07:45")), past=False)
	assert answer["sessions"] == [] and answer["punches"][0]["verdict"] == "late"


def test_only_the_punches_that_count_carry_a_verdict():
	answer = told(month(at(MON, "07:25", "07:40", "10:00", "11:35", "12:55", "16:35")))
	assert [p["verdict"] for p in answer["punches"]] == [
		"on_time",
		"extra",
		"extra",
		"on_time",
		"on_time",
		"on_time",
	]


def test_the_list_and_the_opened_day_agree_on_what_is_short():
	"""The filter counts on `reach`, the opened day on the sessions: over many kinds of day they say the same."""
	clocks = [
		(),
		("07:25",),
		("07:45", "11:35"),
		("08:20",),
		("07:25", "10:00"),
		("11:35",),
		("07:25", "11:35"),
	]
	later = [(), ("12:55",), ("13:10", "16:35"), ("14:00", "16:35"), ("12:55", "16:35")]
	asked = [
		(),
		(E.RequestDay(MON, E.MORNING, LATE),),
		(leave(MON, E.MORNING),),
		(leave(MON, E.FULL_DAY, paid=False),),
	]
	for first in clocks:
		for second in later:
			for requests in asked:
				inputs = month(at(MON, *first, *second), requests)
				answer = told(inputs)
				can = explain.reach(inputs, BASE, [MON])[MON]
				assert bool(answer["sessions"]) == (answer["final"] < can.total), (first, second, requests)
				for session in answer["sessions"]:
					assert session["reasons"] and session["cong"] < session["full"]
					assert all(o["day_final"] > answer["final"] for o in session["offers"])


def test_forgotten_check_outs_are_counted_over_the_month():
	"""The third one of the month earns less than the first two: the day alone would not show it."""
	before = [p for n in range(2) for p in at(MON + timedelta(days=n), "07:25")]
	[session, _] = told(month([*before, *at(WED, "07:25")]), WED)["sessions"]
	assert session["cong"] == 0.25
