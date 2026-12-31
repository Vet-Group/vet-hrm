"""Golden tests of the công engine, written from the Lark Base rules (schedule 1.8, score matrix 1.9, punch table 35,
day and month totals 39.1 and 39.3). Made-up punches only: no person, no real record."""

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from vet_hrm.attendance import base_rules
from vet_hrm.attendance import engine as E

BASE = E.Settings(base_rules.SCHEDULE, base_rules.SCORES, missed_time_rule=E.BASE_MATRIX)
LAWFUL = E.Settings(base_rules.SCHEDULE, base_rules.SCORES, missed_time_rule=E.PROPORTIONAL)
DEFAULT = E.Settings(base_rules.SCHEDULE, base_rules.SCORES)

MON = date(2027, 1, 18)
SAT = date(2027, 1, 2)
SUN = date(2027, 1, 3)
V1_SAT = date(2026, 10, 3)


def at(day: date, clock: str, seq: int = 0, **kwargs) -> E.Punch:
	hour, minute, *second = (int(part) for part in clock.split(":"))
	return E.Punch(datetime(day.year, day.month, day.day, hour, minute, *second), seq=seq, **kwargs)


def late(day: date, session: str = E.MORNING, leave: bool = False) -> E.RequestDay:
	return E.RequestDay(day, session, "Đi trễ", uses_annual_leave=leave, cong=0.25)


def forgotten_before(day: date, count: int) -> list[E.Punch]:
	"""`count` earlier days of the month whose morning has an arrival and no check-out."""
	return [at(day - timedelta(days=7 * (n + 1)), "07:20") for n in range(count)] if count else []


def run(punches, requests=(), holidays=(), settings=BASE, **kwargs) -> E.Month:
	return E.compute(list(punches), list(requests), list(holidays), settings, **kwargs)


def morning(month: E.Month, day: date = MON) -> float:
	return next(d.morning for d in month.days if d.date == day)


# Each reachable row of the score matrix, on a Monday morning of schedule V2 (on time before 07:31, late until 08:01,
# leave from 11:30). Columns: punches, excuse request, forgotten check-outs earlier in the month, Base công, lawful công.
MATRIX_CASES = {
	"on time both": (["07:20", "11:35"], None, 0, 0.5, 0.5),
	"forgot out, 1st": (["07:20"], None, 0, 0.4, 0.4),
	"forgot out, 2nd": (["07:20"], None, 1, 0.4, 0.4),
	"forgot out, 3rd": (["07:20"], None, 2, 0.25, 0.0),
	"forgot in": (["11:35"], None, 0, 0.25, 0.25),
	"early leave": (["07:20", "10:30"], None, 0, 0.25, 0.375),
	"late arrival": (["07:45", "11:35"], None, 0, 0.25, 0.469),
	"late and early": (["07:45", "10:30"], None, 0, 0.0, 0.344),
	"late, forgot out 1st": (["07:45"], None, 0, 0.15, 0.15),
	"late, forgot out 2nd": (["07:45"], None, 1, 0.15, 0.15),
	"late, forgot out 3rd": (["07:45"], None, 2, 0.0, 0.0),
	"early, forgot in": (["10:30"], None, 0, 0.0, 0.0),
	"excused late": (["07:45", "11:35"], "late", 0, 0.25, 0.469),
	"excused, forgot out 1st": (["07:45"], "late", 0, 0.15, 0.15),
	"excused, forgot out 2nd": (["07:45"], "late", 1, 0.15, 0.15),
	"excused, forgot out 3rd": (["07:45"], "late", 2, 0.0, 0.0),
	"excused, forgot in": (["11:35"], "late", 0, 0.0, 0.0),
	"leave-excused late": (["07:45", "11:35"], "leave", 0, 0.5, 0.5),
	"leave-excused, forgot out 1st": (["07:45"], "leave", 0, 0.4, 0.4),
	"leave-excused, forgot out 2nd": (["07:45"], "leave", 1, 0.4, 0.4),
	"leave-excused, forgot out 3rd": (["07:45"], "leave", 2, 0.25, 0.0),
	"leave-excused, forgot in": (["11:35"], "leave", 0, 0.25, 0.25),
}


@pytest.mark.parametrize("case", MATRIX_CASES)
def test_score_matrix_row(case):
	clocks, excuse, earlier, base, lawful = MATRIX_CASES[case]
	punches = [at(MON, clock) for clock in clocks] + forgotten_before(MON, earlier)
	requests = [late(MON, leave=excuse == "leave")] if excuse else []
	assert morning(run(punches, requests)) == base
	assert morning(run(punches, requests, settings=LAWFUL)) == lawful


# A Thursday of schedule V2 after 2026-11-25 (the morning runs 07:30-11:30, the afternoon 13:00-16:30), under the lawful
# rule. Each case lists the day's punches and what the morning and the afternoon earn.
THU = date(2026, 12, 3)
GOLDEN = {
	"four punches on time": (["07:30", "11:31", "13:00", "16:31"], 0.5, 0.5),
	"arrivals only": (["07:30", "13:00"], 0.4, 0.4),  # the 1st and 2nd forgotten check-out
	"leave punched at 10:05": (["07:30", "10:05"], 0.323, 0),
	"leave punched at 09:00": (["07:30", "09:00"], 0.188, 0),
	"arrive 09:45, leave 11:31": (["09:45", "11:31"], 0.219, 0),
	"lone punch at 00:10": (["00:10"], 0.4, 0),
	"lone punch at 23:55": (["23:55"], 0, 0.25),  # a forgotten arrival, never a whole afternoon
	"lone check-out at 11:31": (["11:31"], 0.25, 0),
}


@pytest.mark.parametrize("case", GOLDEN)
def test_golden_day_under_the_lawful_rule(case):
	clocks, morning_cong, afternoon_cong = GOLDEN[case]
	day = run([at(THU, clock) for clock in clocks], settings=LAWFUL).days[0]
	assert (day.morning, day.afternoon) == (morning_cong, afternoon_cong)


def test_arrivals_only_beyond_the_tolerance_earn_nothing():
	days = [date(2026, 12, d) for d in (1, 2, 3, 4, 7, 8, 9, 10, 11, 14)]
	month = run([at(day, "07:30") for day in days], settings=LAWFUL)
	assert [d.morning for d in month.days] == [0.4, 0.4] + [0.0] * 8


def test_an_approved_explanation_pays_a_forgotten_session_beyond_the_tolerance():
	days = [date(2026, 12, d) for d in (1, 2, 3, 4)]
	explanation = E.RequestDay(days[3], E.MORNING, "Giải trình công", True, True, cong=0.5)
	month = run([at(day, "07:30") for day in days], [explanation], settings=LAWFUL)
	assert [(d.morning, d.request_cong) for d in month.days] == [(0.4, 0), (0.4, 0), (0, 0), (0, 0.5)]


def test_an_hr_or_imported_punch_earns_nothing_and_does_not_disturb_the_employees_own():
	own = [at(THU, "07:30"), at(THU, "11:31")]
	typed = [at(THU, "07:00", no_credit=True), at(THU, "11:50", no_credit=True)]
	month = run(typed + own, settings=LAWFUL)
	assert month.days[0].morning == 0.5
	assert [p.score for p in month.punches if p.punch.no_credit] == [0, 0]
	assert run(typed, settings=LAWFUL).days[0].morning == 0
	row = {"time": datetime(2026, 12, 3, 7, 30), "location_valid": 1}
	assert [E.punch_from({**row, "source": s}).no_credit for s in ("self", "hr", "import")] == [
		False,
		True,
		True,
	]


def test_a_punch_of_the_lark_base_earns_credit_unless_the_base_ticked_no_credit():
	row = {"time": datetime(2026, 12, 3, 7, 30), "location_valid": 1, "source": "lark"}
	assert E.punch_from(row).no_credit is False
	assert E.punch_from({**row, "no_credit": 1}).no_credit is True
	assert E.punch_from({**row, "no_credit": 0}).no_credit is False
	assert E.punch_from({**row, "source": "self", "no_credit": None}).no_credit is False
	assert E.punch_from({**row, "location_valid": 0}).location_ok is False


def test_a_sunday_punch_earns_nothing_unless_an_approved_request_covers_the_day():
	punches = [at(SUN, "07:30"), at(SUN, "11:31")]
	day = run(punches, settings=LAWFUL).days[0]
	assert (day.morning, day.final, day.no_credit) == (0, 0, True)
	trip = E.RequestDay(SUN, E.MORNING, "Công tác", True, cong=0.5)
	assert run(punches, [trip], settings=LAWFUL).days[0].morning == 0.5


def test_punches_outside_the_employment_dates_earn_nothing():
	punches = [
		at(MON, "07:30"),
		at(MON, "11:31"),
		at(MON + timedelta(days=1), "07:30"),
		at(MON + timedelta(days=1), "11:31"),
	]
	month = run(punches, settings=LAWFUL, employed_from=MON + timedelta(days=1))
	assert [d.morning for d in month.days] == [0, 0.5]
	month = run(punches, settings=LAWFUL, employed_to=MON)
	assert [d.morning for d in month.days] == [0.5, 0]


def test_requests_outside_the_employment_dates_earn_nothing():
	days = [MON + timedelta(days=n) for n in range(3)]
	leave = [E.RequestDay(day, E.FULL_DAY, "Phép năm", True, True, True, cong=1.0) for day in days]
	month = run([], leave, settings=LAWFUL, employed_from=days[1], employed_to=days[1])
	assert [(d.request_cong, d.final) for d in month.days] == [(0, 0), (1, 1), (0, 0)]


def test_every_matrix_row_is_seeded_and_flags_rows_that_take_more_than_the_missed_time():
	assert len(base_rules.SCORES) == 33
	flagged = {
		(r.in_factor, r.out_factor, r.late_early_request, r.forgot_out, r.annual_leave)
		for r in base_rules.SCORES
		if r.deducts_beyond_missed_time
	}
	assert (1, 0, False, 1, False) in flagged  # forgotten check-out on a worked day
	assert (0.5, 1, False, None, False) in flagged  # late arrival priced at half the session
	assert (1, 1, False, None, False) not in flagged
	assert all(r.cong == 0 for r in base_rules.SCORES if r.no_credit)


def test_the_base_matrix_is_the_default():
	assert DEFAULT.missed_time_rule == E.BASE_MATRIX


@pytest.mark.parametrize("case", MATRIX_CASES)
def test_the_default_settings_reproduce_the_score_matrix(case):
	clocks, excuse, earlier, base, _ = MATRIX_CASES[case]
	punches = [at(MON, clock) for clock in clocks] + forgotten_before(MON, earlier)
	requests = [late(MON, leave=excuse == "leave")] if excuse else []
	assert morning(run(punches, requests, settings=DEFAULT)) == base


@pytest.mark.parametrize("excuse", [None, "late", "leave"])
@pytest.mark.parametrize(
	("session", "clocks"), [(E.MORNING, ["08:15", "11:35"]), (E.AFTERNOON, ["13:45", "16:35"])]
)
def test_an_arrival_after_the_last_allowed_check_in_earns_the_session_nothing_even_with_a_request(
	session, clocks, excuse
):
	requests = [late(MON, session, leave=excuse == "leave")] if excuse else []
	day = run([at(MON, clock) for clock in clocks], requests, settings=DEFAULT).days[0]
	assert (day.morning, day.afternoon, day.final, day.no_credit) == (0, 0, 0, True)


@pytest.mark.parametrize(("excuse", "cong"), [(None, 0.25), ("early", 0.25), ("leave", 0.5)])
def test_an_early_leave_pays_a_quarter_with_a_request_and_half_with_annual_leave(excuse, cong):
	excuse_day = (
		[E.RequestDay(MON, E.MORNING, "Về sớm", uses_annual_leave=excuse == "leave", cong=0.0)]
		if excuse
		else []
	)
	assert morning(run([at(MON, "07:20"), at(MON, "10:30")], excuse_day, settings=DEFAULT)) == cong


def test_a_session_with_only_a_check_out_earns_a_quarter_and_uses_no_forgotten_check_out():
	days = [date(2027, 1, 4 + n) for n in range(4)]
	punches = [at(days[0], "11:35")] + [at(day, "07:20") for day in days[1:]]
	month = run(punches, settings=DEFAULT)
	assert [d.morning for d in month.days] == [0.25, 0.4, 0.4, 0.25]
	assert [p.forgot_out for p in month.punches] == [None, 1, 2, None]


def test_the_matrix_values_of_decision_d8_are_one_constant_each():
	assert (base_rules.EARLY_LEAVE_WITHOUT_REQUEST, base_rules.FORGOT_OUT_WITH_REQUEST) == (0.25, 0.15)
	early = [
		r for r in base_rules.SCORES if (r.in_factor, r.out_factor, r.late_early_request) == (1, 0.5, False)
	]
	forgot = [
		r
		for r in base_rules.SCORES
		if (r.in_factor, r.out_factor, r.late_early_request, r.annual_leave, r.no_credit)
		== (1, 0, True, False, False)
		and r.forgot_out
	]
	assert [r.cong for r in early] == [base_rules.EARLY_LEAVE_WITHOUT_REQUEST]
	assert [r.cong for r in forgot] == [base_rules.FORGOT_OUT_WITH_REQUEST] * 2


@pytest.mark.parametrize("day", [date(2026, 11, 2), date(2026, 11, 26), MON])
def test_the_check_out_windows_open_at_0930_and_1500_from_the_first_of_november(day):
	assert E.check_of(datetime(day.year, day.month, day.day, 9, 29, 59), True, DEFAULT) == (
		E.MORNING,
		"no_credit",
	)
	assert E.check_of(datetime(day.year, day.month, day.day, 9, 30), True, DEFAULT) == (E.MORNING, "early")
	assert E.check_of(datetime(day.year, day.month, day.day, 14, 59, 59), True, DEFAULT) == (
		E.AFTERNOON,
		"no_credit",
	)
	assert E.check_of(datetime(day.year, day.month, day.day, 15, 0), True, DEFAULT) == (E.AFTERNOON, "early")


def test_the_schedule_has_the_two_versions_of_the_base_only():
	assert {r.effective_from for r in base_rules.SCHEDULE} == {base_rules.V1, base_rules.V2}


def test_check_of_gives_no_credit_to_a_punch_between_the_last_arrival_and_the_check_out_window():
	moment = datetime(2027, 1, 18, 8, 30)
	assert E.check_of(moment, True, DEFAULT) == (E.MORNING, "no_credit")
	assert E.check_of(moment, False, DEFAULT) == (E.MORNING, "wrong_location")
	assert E.check_of(moment, True, LAWFUL) == (E.MORNING, "late")  # the lawful rule pays the time worked
	assert E.check_of(datetime(2027, 1, 18, 8, 0, 59), True, DEFAULT) == (E.MORNING, "late")
	assert E.way_of(moment, DEFAULT) == E.IN  # the button keeps its label: an arrival


def test_no_credit_window_names_the_session_and_its_limits_in_minutes():
	assert E.no_credit_window(datetime(2027, 1, 18, 8, 30), DEFAULT) == (E.MORNING, 480, 570)
	assert E.no_credit_window(datetime(2027, 1, 18, 14, 0), DEFAULT) == (E.AFTERNOON, 810, 900)
	assert E.no_credit_window(datetime(2027, 1, 18, 8, 0, 59), DEFAULT) is None
	assert E.no_credit_window(datetime(2027, 1, 18, 9, 30), DEFAULT) is None
	assert E.no_credit_window(datetime(2027, 1, 18, 8, 30), LAWFUL) is None


def test_a_request_that_voids_the_punches_pays_its_own_half_day_only():
	errand = E.RequestDay(MON, E.AFTERNOON, "Ra ngoài", True, True, cong=0.5)
	day = run([at(MON, "13:00"), at(MON, "16:35")], [errand], settings=DEFAULT).days[0]
	assert (day.afternoon, day.request_cong, day.final) == (0, 0.5, 0.5)


@pytest.mark.parametrize(
	("clock", "kind", "klass"),
	[
		("07:31:00", E.IN, 1),  # one minute of grace
		("07:31:01", E.IN, 2),  # late
		("08:00:59", E.IN, 2),  # still late, not yet the no-credit window
		("08:01:00", E.KTC, 2),  # the no-credit window opens
		("09:29:59", E.KTC, 2),
		("09:30:00", E.OUT, 2),  # from here a check-out, early until 11:30
		("11:29:59", E.OUT, 2),
		("11:30:00", E.OUT, 1),
		("12:29:59", E.OUT, 1),  # still the morning
		("12:30:00", E.IN, 1),  # the afternoon starts at the morning's out-max
		("13:31:00", E.KTC, 2),
		("15:00:00", E.OUT, 2),
		("16:30:00", E.OUT, 1),
	],
)
def test_session_type_and_class_by_time(clock, kind, klass):
	scored = run([at(MON, clock)]).punches[0]
	assert (scored.kind, scored.klass) == (kind, klass)
	assert scored.session == (E.MORNING if clock < "12:30" else E.AFTERNOON)


def test_a_first_punch_in_the_no_credit_window_loses_the_session_under_the_base_matrix():
	punches = [at(MON, "08:30"), at(MON, "11:35")]
	assert morning(run(punches)) == 0
	day = run(punches).days[0]
	assert day.no_credit
	# Lawful rule: a late arrival paid from 08:30.
	assert morning(run(punches, settings=LAWFUL)) == 0.375


def test_a_no_credit_window_tap_after_an_on_time_arrival_does_not_cancel_it():
	assert morning(run([at(MON, "07:20"), at(MON, "08:30"), at(MON, "11:35")])) == 0.5


def test_a_day_is_marked_without_credit_only_when_a_session_lost_it():
	full = [at(MON, "07:20"), at(MON, "11:35"), at(MON, "12:40"), at(MON, "16:35")]
	stray = at(MON, "09:20")
	assert not run([*full, stray]).days[0].no_credit
	# The afternoon counts, the morning began in the window and is lost.
	day = run([stray, *full[1:]]).days[0]
	assert (day.morning, day.afternoon, day.no_credit) == (0, 0.5, True)
	# An afternoon off does not turn a stray punch of a counted morning into a loss.
	assert not run([*full[:2], stray]).days[0].no_credit
	# Punches ticked "no credit" because an approved request pays the session, or the person is on leave in it.
	ticked = [at(MON, "07:27", no_credit=True), at(MON, "11:33", no_credit=True)]
	for request in (
		E.RequestDay(MON, E.MORNING, "Giải trình công", True, True, cong=0.5),
		E.RequestDay(MON, E.MORNING, "Nghỉ việc riêng không hưởng lương"),
	):
		assert not run([*ticked, *full[2:]], [request]).days[0].no_credit
	assert run([*ticked, *full[2:]]).days[0].no_credit
	# A late request does not save an arrival in the window; a request of the whole day covers both sessions.
	assert run([stray, *full[1:]], [late(MON, E.MORNING)]).days[0].no_credit
	for whole in (None, "", E.FULL_DAY):
		trip = E.RequestDay(MON, whole, "Nghỉ đi công tác", True, cong=1.0)
		assert not run([stray], [trip]).days[0].no_credit


def test_a_saturday_with_its_half_day_and_a_paid_holiday_are_not_marked_without_credit():
	saturday = MON + timedelta(days=5)
	punches = [at(saturday, "07:20"), at(saturday, "09:20"), at(saturday, "11:35")]
	assert not run(punches).days[0].no_credit
	assert run(punches[1:]).days[0].no_credit
	holiday = run([at(MON, "09:20")], holidays=[MON]).days[0]
	assert (holiday.holiday_credit, holiday.no_credit) == (1.0, False)


def test_only_the_first_valid_punch_of_a_session_carries_the_score():
	month = run([at(MON, "07:20"), at(MON, "07:21"), at(MON, "11:35"), at(MON, "11:40")])
	assert [p.score for p in month.punches] == [0.5, 0, 0, 0]
	assert [p.rank for p in month.punches] == [1, 2, 3, 4]
	assert month.days[0].punch_total == 0.5


def test_the_last_check_out_decides_early_leave():
	assert morning(run([at(MON, "07:20"), at(MON, "10:30"), at(MON, "11:40")])) == 0.5
	assert morning(run([at(MON, "07:20"), at(MON, "11:40"), at(MON, "10:30")])) == 0.5


def test_same_second_tie_goes_to_the_punch_recorded_first():
	month = run([at(MON, "07:20", seq=7), at(MON, "07:20", seq=3), at(MON, "11:35", seq=9)])
	ranks = {p.punch.seq: (p.rank, p.score) for p in month.punches}
	assert ranks == {3: (1, 0.5), 7: (2, 0), 9: (3, 0)}


def test_a_wrong_location_punch_has_no_rank_and_scores_nothing():
	month = run([at(MON, "07:20", location_ok=False), at(MON, "11:35")])
	assert [(p.klass, p.rank) for p in month.punches] == [(0, None), (1, 1)]
	assert morning(month) == 0.25  # the session counts as a forgotten arrival
	assert month.days[0].wrong_location


def test_forgotten_check_outs_count_in_order_across_the_month():
	days = [date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 6)]
	month = run([at(day, "07:20") for day in days])
	assert [d.morning for d in month.days] == [0.4, 0.4, 0.25]
	assert [p.forgot_out for p in month.punches] == [1, 2, None]
	assert all(d.forgot_out for d in month.days)
	# The afternoon counts too, in time order.
	month = run([at(days[0], "13:00"), at(days[0], "07:20"), at(days[1], "07:20")])
	assert [p.forgot_out for p in month.punches] == [2, 1, None]


def test_a_voided_session_does_not_use_up_a_forgotten_check_out():
	days = [date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 6)]
	explanation = E.RequestDay(days[0], E.MORNING, "Giải trình công", True, True, cong=0.5)
	month = run([at(day, "07:20") for day in days], [explanation])
	assert [(d.morning, d.request_cong, d.final) for d in month.days] == [
		(0, 0.5, 0.5),
		(0.4, 0, 0.4),
		(0.4, 0, 0.4),
	]


def test_saturday_v2_is_a_morning_capped_at_half_a_day():
	month = run([at(SAT, "07:20"), at(SAT, "16:00")])
	assert [p.session for p in month.punches] == [E.MORNING, E.MORNING]
	day = month.days[0]
	assert (day.morning, day.afternoon, day.cap, day.final) == (0.5, 0, 0.5, 0.5)
	leave = E.RequestDay(SAT, E.FULL_DAY, "Phép năm", True, True, True, cong=1.0)
	day = run([], [leave]).days[0]
	assert (day.request_cong, day.final) == (1.0, 0.5)


def test_saturday_v1_is_a_whole_day():
	month = run([at(V1_SAT, "07:20"), at(V1_SAT, "11:05"), at(V1_SAT, "12:45"), at(V1_SAT, "16:35")])
	day = month.days[0]
	assert (day.morning, day.afternoon, day.cap, day.final) == (0.5, 0.5, 1.0, 1.0)


def test_the_v2_afternoon_factor_zeroes_a_saturday_afternoon_when_the_morning_ends_early():
	early_end = tuple(
		r
		if not (r.effective_from >= base_rules.V2 and r.check == E.OUT and r.session == E.MORNING)
		else E.ScheduleRule(
			r.effective_from, r.session, r.check, r.on_time, r.grace, 12.5, 12.5, work_end=r.work_end
		)
		for r in base_rules.SCHEDULE
	)
	settings = E.Settings(early_end, base_rules.SCORES, missed_time_rule=E.BASE_MATRIX)
	month = run([at(SAT, "12:50"), at(SAT, "16:35")], settings=settings)
	assert month.days[0].afternoon == 0


def test_sunday_gets_no_request_cong():
	trip = E.RequestDay(SUN, E.FULL_DAY, "Công tác", True, cong=1.0)
	assert run([], [trip]).days[0].final == 0


def test_request_overlap():
	# A voiding request replaces the session's punches with its own công.
	leave = E.RequestDay(MON, E.MORNING, "Phép năm", True, True, True, cong=0.5)
	day = run([at(MON, "07:45"), at(MON, "11:35"), at(MON, "13:00"), at(MON, "16:35")], [leave]).days[0]
	assert (day.morning, day.afternoon, day.request_cong, day.final) == (0, 0.5, 0.5, 1.0)
	# A request that does not void adds to the punches, capped at one day.
	errand = E.RequestDay(MON, E.AFTERNOON, "Ra ngoài", True, cong=0.5)
	day = run([at(MON, "07:20"), at(MON, "11:35"), at(MON, "13:00"), at(MON, "16:35")], [errand]).days[0]
	assert (day.punch_total, day.request_cong, day.final) == (1.0, 0.5, 1.0)
	# A full-day request voids both sessions.
	full = E.RequestDay(MON, E.FULL_DAY, "Phép năm", True, True, True, cong=1.0)
	day = run([at(MON, "07:20"), at(MON, "16:35")], [full]).days[0]
	assert (day.punch_total, day.final) == (0, 1.0)
	# A late request of the other session does not excuse this one.
	day = run([at(MON, "07:45"), at(MON, "11:35")], [late(MON, E.AFTERNOON)]).days[0]
	assert (day.morning, day.late) == (0.25, True)
	# A request that does not count as a workday adds nothing.
	assert run([], [late(MON)]).days[0].final == 0


def test_a_request_spanning_days_adds_only_its_cong_of_each_day():
	days = [
		E.RequestDay(MON + timedelta(days=n), E.AFTERNOON, "Phép năm", True, True, True, 0.5)
		for n in range(3)
	]
	month = run([], days)
	assert [d.final for d in month.days] == [0.5, 0.5, 0.5]
	assert month.day_total == 1.5


def test_holidays():
	new_year = date(2027, 1, 1)
	month = run([at(new_year, "07:20"), at(new_year, "11:35")], holidays=[new_year])
	assert (month.days[0].punch_total, month.days[0].holiday, month.holiday_credit) == (0, True, 1.0)
	assert run([], holidays=[SAT]).holiday_credit == 0.5
	assert run([], holidays=[SUN]).holiday_credit == 0
	assert run([], holidays=[new_year], employed_from=MON).holiday_credit == 0
	assert run([], holidays=[V1_SAT]).holiday_credit == 1.0


def test_a_holiday_the_company_does_not_pay_earns_nothing_and_the_others_stay():
	tuesday = MON + timedelta(days=1)
	month = run([], holidays=[MON, tuesday], unpaid_holidays=frozenset({MON}))
	assert month.holiday_credit == 1.0
	assert [d.holiday for d in month.days] == [True, True]  # still a holiday on the board


def test_a_leave_granted_before_the_company_closed_the_day_still_counts():
	leave = E.RequestDay(SAT, E.MORNING, "Phép năm", True, True, True, 0.5)
	month = run(
		[at(SAT, "07:20"), at(SAT, "11:35")], [leave], holidays=[SAT], unpaid_holidays=frozenset({SAT})
	)
	assert (month.day_total, month.punch_total, month.holiday_credit) == (0.5, 0, 0)


def test_month_totals():
	month = run([at(MON, "07:20"), at(MON, "11:35"), at(MON, "13:00"), at(SAT, "07:20"), at(SAT, "11:35")])
	assert (month.punch_total, month.day_total) == (1.4, 1.4)
	assert E.month_total(month.day_total, 1.0, 0.5) == 2.9
	assert E.month_total(month.day_total, 1.0, 0.5, override=20.0) == 20.0


def test_no_schedule_in_force_raises():
	with pytest.raises(ValueError):
		run([at(date(2024, 12, 31), "07:20")])


def test_only_check_ins_from_the_guard_count_and_location_comes_from_its_verdict():
	moment = datetime(2027, 1, 4, 7, 20)
	row = {"time": moment, "creation": moment, "source": "self", "location_valid": 1}
	assert E.punch_from(row) == E.Punch(moment, moment, location_ok=True)
	assert E.punch_from({**row, "source": "hr", "location_valid": 0}).location_ok is False
	assert E.punch_from({**row, "source": "hr"}).no_credit is True
	assert E.punch_from({**row, "source": "import"}) is not None
	for source in (None, "", "other"):
		with pytest.raises(E.UnverifiedCheckin, match="Unverified"):
			E.punch_from({**row, "source": source})
	# Coordinates are never evidence of verification; missing verdict blocks instead of becoming absence.
	with pytest.raises(ValueError, match="Unverified"):
		E.punch_from({"time": moment, "source": "self", "latitude": 10.0, "longitude": 106.0})


@pytest.mark.parametrize("value", [None, -1, 24, float("nan"), float("inf")])
def test_invalid_schedule_hours_raise_before_arithmetic(value):
	with pytest.raises(ValueError, match="Schedule hours"):
		E.required_hour(value)


def test_no_punch_is_distinct_from_an_unverified_punch():
	assert run([]).day_total == 0
	assert run([], holidays=[MON]).holiday_credit == 1
	with pytest.raises(ValueError, match="Unverified"):
		E.punch_from({"time": datetime(2027, 1, 4, 7, 20)})


def test_holiday_and_paid_request_do_not_credit_the_same_day_twice():
	leave = E.RequestDay(MON, E.FULL_DAY, "Phép năm", True, True, True, 1)
	result = run([], [leave], holidays=[MON])
	assert result.day_total == 0
	assert E.month_total(result.day_total, result.holiday_credit) == 1


def test_the_morning_check_out_window_opens_at_0930_in_both_schedule_versions():
	assert run([at(date(2026, 10, 26), "09:45")]).punches[0].kind == E.OUT
	assert run([at(date(2026, 11, 2), "09:45")]).punches[0].kind == E.OUT


@pytest.mark.parametrize("row", base_rules.SCORES)
def test_matrix_key_matches_each_of_the_33_rows_including_zero_credit(row):
	key = (
		row.in_factor,
		row.out_factor,
		row.late_early_request,
		row.forgot_out,
		row.annual_leave,
		row.no_credit,
	)
	assert E._matrix(MON, BASE, key) == row


def test_unmatched_matrix_key_returns_no_credit():
	assert E._matrix(MON, BASE, (0.5, 0.5, True, None, True, False)) is None


def test_unsupported_forgotten_tolerance_blocks_instead_of_losing_worked_time():
	with pytest.raises(ValueError, match="tolerance"):
		run([at(MON, "07:20")], settings=replace(LAWFUL, forgot_out_tolerance=3))


def test_missing_score_rule_blocks_proportional_calculation():
	incomplete = tuple(r for r in base_rules.SCORES if not (r.in_factor == r.out_factor == 1))
	with pytest.raises(ValueError, match="Missing workday score rule"):
		run([at(MON, "07:20"), at(MON, "11:35")], settings=replace(LAWFUL, scores=incomplete))


@pytest.mark.parametrize("cap", [-0.5, 1.1, float("nan")])
def test_invalid_saturday_cap_cannot_make_negative_workdays(cap):
	with pytest.raises(ValueError, match="Saturday"):
		run([at(SAT, "07:20"), at(SAT, "11:35")], settings=replace(LAWFUL, saturday_day_cap=cap))


def test_incomplete_schedule_is_rejected_even_without_punches():
	with pytest.raises(ValueError, match="Each schedule"):
		run([], settings=replace(LAWFUL, schedule=base_rules.SCHEDULE[:-2]))


@pytest.mark.parametrize(
	("clock", "location_ok", "expected"),
	[
		("07:20", True, (E.MORNING, "on_time")),
		("07:45", True, (E.MORNING, "late")),
		("11:45", True, (E.MORNING, "on_time")),
		("16:00", True, (E.AFTERNOON, "early")),
		("16:40", True, (E.AFTERNOON, "on_time")),
		("07:20", False, (E.MORNING, "wrong_location")),
	],
)
def test_check_of_names_the_session_and_the_verdict_of_one_punch(clock, location_ok, expected):
	hour, minute = (int(part) for part in clock.split(":"))
	assert E.check_of(datetime(2027, 1, 18, hour, minute), location_ok, LAWFUL) == expected


@pytest.mark.parametrize(
	("day", "clock", "way"),
	[
		(18, "00:00", E.IN),
		(18, "09:29", E.IN),
		(18, "09:30", E.OUT),  # Monday: the mid-morning window is read as a leave
		(18, "12:29", E.OUT),
		(18, "12:30", E.IN),
		(18, "14:59", E.IN),
		(18, "15:00", E.OUT),
		(23, "09:30", E.OUT),  # Saturday: no afternoon, the morning leave stays out to the end of the day
		(23, "23:00", E.OUT),
	],
)
def test_way_of_reads_a_punch_by_its_time_and_agrees_with_check_of(day, clock, way):
	hour, minute = (int(part) for part in clock.split(":"))
	moment = datetime(2027, 1, day, hour, minute)
	assert E.way_of(moment, LAWFUL) == way
	verdict = E.check_of(moment, True, LAWFUL)[1]
	assert verdict != "early" or way == E.OUT  # an early leave is never labelled an arrival
	assert verdict != "late" or way == E.IN


def test_no_credit_window_limits_follow_a_round_grace_without_a_minute_of_drift():
	rows = tuple(
		E.ScheduleRule(
			r.effective_from,
			r.session,
			r.check,
			r.on_time,
			8.0,
			r.out_max,
			r.saturday_out_max,
			r.session_cong,
			r.saturday_factor,
			r.work_start,
			r.work_end,
		)
		if (r.session, r.check) == (E.MORNING, E.IN)
		else r
		for r in base_rules.SCHEDULE
	)
	settings = E.Settings(rows, base_rules.SCORES)
	assert E.no_credit_window(datetime(2027, 1, 18, 8, 30), settings) == (E.MORNING, 480, 570)


def test_a_newer_score_version_must_hold_every_case_of_the_one_before_it():
	later = date(2027, 2, 1)
	changed = replace(base_rules.SCORES[0], effective_from=later, cong=0.45)
	whole = tuple(replace(rule, effective_from=later) for rule in base_rules.SCORES[1:])
	E.validate_settings(replace(BASE, scores=(*base_rules.SCORES, changed, *whole)))
	with pytest.raises(ValueError, match="replaces the whole table"):
		E.validate_settings(replace(BASE, scores=(*base_rules.SCORES, changed)))


def test_an_emptied_saturday_cap_is_refused():
	with pytest.raises(ValueError, match="above zero"):
		E.validate_settings(replace(BASE, saturday_day_cap=0))
