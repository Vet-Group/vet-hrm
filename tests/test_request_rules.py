from datetime import date, datetime, timedelta

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import lark_map
from vet_hrm.attendance import base_rules
from vet_hrm.attendance import engine as E
from vet_hrm.requests import rules as R


@pytest.mark.parametrize(
	("first", "last", "shown"),
	[
		((2027, 2, 17), (2027, 2, 18), ((2027, 2, 15), (2027, 2, 20))),  # inside one week
		((2027, 2, 19), (2027, 2, 22), ((2027, 2, 15), (2027, 2, 27))),  # Friday to Monday: both weeks
		((2027, 2, 21), (2027, 2, 21), ((2027, 2, 15), (2027, 2, 21))),  # a Sunday alone is shown
		((2027, 2, 19), (2027, 3, 1), ((2027, 2, 19), (2027, 3, 1))),  # its weeks are too many: its own days
		((2027, 2, 1), (2027, 7, 31), ((2027, 2, 1), (2027, 2, 14))),  # and those are cut at two weeks
	],
)
def test_the_days_shown_around_an_absence_are_its_weeks_and_never_more_than_two(first, last, shown):
	window = R.team_window(date(*first), date(*last))
	assert window == tuple(date(*day) for day in shown)
	assert (window[1] - window[0]).days < R.TEAM_DAYS


@pytest.mark.parametrize(
	("start", "end", "session", "shown"),
	[
		(date(2027, 2, 17), date(2027, 2, 17), R.AFTERNOON, (17, 17, R.AFTERNOON)),  # half a day
		(date(2027, 2, 17), date(2027, 2, 17), R.FULL_DAY, (17, 17, None)),
		(
			date(2027, 2, 20),
			date(2027, 2, 20),
			R.MORNING,
			(20, 20, None),
		),  # a Saturday: the session tells the type
		(date(2027, 2, 19), date(2027, 2, 20), R.MORNING, (19, 20, None)),  # so does the one of a range
		(
			date(2026, 11, 2),
			date(2027, 5, 1),
			None,
			(1, 28, None),
		),  # months of leave: only the days asked for
		(date(2027, 1, 30), date(2027, 2, 1), R.MORNING, (1, 1, None)),  # cut to one day, still no half day
		(date(2027, 2, 28), date(2027, 3, 2), None, (28, 28, None)),
	],
)
def test_an_absence_is_told_by_its_days_in_the_window_and_a_session_that_tells_no_type(
	start, end, session, shown
):
	first, last = R.month_bounds("2027-02")
	told = R.absence_shown(start, end, session, first, last)
	assert told == {"from": date(2027, 2, shown[0]), "to": date(2027, 2, shown[1]), "session": shown[2]}


def test_every_seeded_chain_parses_into_known_steps():
	for kind in R.REQUEST_TYPES:
		assert R.steps(kind["approval_chain"])[-1] in (R.QLTT, R.HCNS, R.CEO), kind["request_type"]
	assert R.steps(R.CHAINS[2]) == (R.QLTT, R.HCNS, R.CEO)
	assert R.steps(R.CHAINS[3]) == (R.HCNS, R.CEO)


def test_an_unknown_chain_is_refused():
	with pytest.raises(ValueError):
		R.steps("Quản lý trực tiếp → Kế toán")
	with pytest.raises(ValueError):
		R.steps("")


def test_labels_are_unique_and_leave_types_known():
	labels = [kind["request_type"] for kind in R.REQUEST_TYPES]
	assert len(labels) == len(set(labels))
	for kind in R.REQUEST_TYPES:
		on_leave = kind["target_doctype"] == R.LEAVE_APPLICATION
		assert bool(kind["leave_type"]) == on_leave, kind["request_type"]
		assert not kind["leave_type"] or kind["leave_type"] in R.LEAVE_TYPES


def test_health_types_and_overtime():
	health = {kind["request_type"] for kind in R.REQUEST_TYPES if kind["is_health"]}
	assert "Nghỉ khám sức khoẻ định kỳ" in health
	assert all(
		kind["leave_type"] in (R.SICK, R.CHILD_SICK, R.MATERNITY)
		for kind in R.REQUEST_TYPES
		if kind["is_health"] and kind["leave_type"]
	)
	overtime = [kind for kind in R.REQUEST_TYPES if kind["is_overtime"]]
	assert [kind["request_type"] for kind in overtime] == ["Tăng ca"]
	assert R.steps(overtime[0]["approval_chain"]) == (R.QLTT, R.HCNS)
	assert not overtime[0]["counts_as_workday"]


def test_no_seed_field_holds_an_amount():
	words = ("amount", "salary", "pay", "rate", "price")
	assert not [key for key in R.REQUEST_TYPES[0] if any(word in key for word in words)]


def test_labels_are_valid_frappe_names():
	for kind in R.REQUEST_TYPES:
		assert not set("<>") & set(kind["request_type"]), kind["request_type"]
	assert set(R.LARK_LABELS.values()) <= {kind["request_type"] for kind in R.REQUEST_TYPES}


# ---------------------------------------------------------------- days, credit and overtime

D = date


def test_month_bounds_accept_text_and_dates():
	assert R.month_bounds("2027-02") == (D(2027, 2, 1), D(2027, 2, 28))
	assert R.month_bounds(D(2028, 2, 15)) == (D(2028, 2, 1), D(2028, 2, 29))
	assert R.month_bounds("2027-12-31") == (D(2027, 12, 1), D(2027, 12, 31))


def test_request_days_skip_sundays_and_holidays_and_cap_saturday():
	# Fri 2027-01-01 holiday, Sat 01-02, Sun 01-03, Mon 01-04.
	rows = R.request_days(D(2027, 1, 1), D(2027, 1, 4), "2027-01", R.FULL_DAY, True, None, {D(2027, 1, 1)})
	assert rows == [(D(2027, 1, 2), 0.5), (D(2027, 1, 4), 1.0)]


def test_request_days_half_session_type_credit_and_not_counted():
	assert R.request_days(D(2027, 1, 4), D(2027, 1, 4), "2027-01", R.MORNING, True, None, set()) == [
		(D(2027, 1, 4), 0.5)
	]
	assert R.request_days(D(2027, 1, 4), D(2027, 1, 5), "2027-01", None, True, 0.5, set()) == [
		(D(2027, 1, 4), 0.5),
		(D(2027, 1, 5), 0.5),
	]
	assert R.request_days(D(2027, 1, 4), D(2027, 1, 4), "2027-01", None, False, None, set()) == [
		(D(2027, 1, 4), 0.0)
	]


def test_request_days_overrides_and_month_clip():
	# Thu 2027-01-28 to Tue 02-02: workdays 28, 29, 30, Feb 1, 2 (Sunday 31 aside, never a workday credit); HR typed 4.
	rows = R.request_days(D(2027, 1, 28), D(2027, 2, 2), "2027-01", None, True, None, set(), 4)
	assert rows == [(D(2027, 1, 28), 0.8), (D(2027, 1, 29), 0.8), (D(2027, 1, 30), 0.8)]
	assert [
		d for d, _ in R.request_days(D(2027, 1, 28), D(2027, 2, 2), "2027-02", None, True, None, set())
	] == [
		D(2027, 2, 1),
		D(2027, 2, 2),
	]


def test_overtime_minutes_split_day_and_night_and_drop_short_spans():
	assert R.overtime_minutes(datetime(2027, 1, 4, 17), datetime(2027, 1, 4, 17, 29)) is None
	assert R.overtime_minutes(datetime(2027, 1, 4, 17), datetime(2027, 1, 4, 17, 30)) == (30, 0)
	assert R.overtime_minutes(datetime(2027, 1, 4, 20), datetime(2027, 1, 5, 7)) == (180, 480)
	assert R.overtime_minutes(datetime(2027, 1, 5, 4), datetime(2027, 1, 5, 8)) == (120, 120)


def test_day_type():
	assert R.day_type(D(2027, 1, 1), {D(2027, 1, 1)}) == R.HOLIDAY_DAY
	assert R.day_type(D(2027, 1, 3), set()) == R.SUNDAY_DAY
	assert R.day_type(D(2027, 1, 2), set()) == R.WORK_DAY


def test_saturdays_of_a_range_skip_holidays():
	assert R.saturdays(D(2027, 1, 2), D(2027, 1, 2)) == [D(2027, 1, 2)]
	assert R.saturdays(D(2027, 1, 4), D(2027, 1, 8)) == []
	assert R.saturdays(D(2027, 1, 4), D(2027, 1, 16)) == [D(2027, 1, 9), D(2027, 1, 16)]
	assert R.saturdays(D(2027, 1, 4), D(2027, 1, 16), {D(2027, 1, 9)}) == [D(2027, 1, 16)]


# ---------------------------------------------------------------- Lark table 37


def _ms(text):
	return int(datetime.fromisoformat(text).replace(tzinfo=lark_map.TZ).timestamp() * 1000)


def test_lark_request_maps_one_record():
	row = R.lark_request(
		{
			"record_id": "recReqT1",
			"fields": {
				"4M_Request No": "[202612300001](https://example.invalid/approval)",
				"4L_NV-ID": [{"type": "text", "text": "VET9001"}],
				"4M_Loại đơn từ": "Nghỉ phép (> 3 ngày)",
				"4M_Ca làm việc": R.FULL_DAY,
				"4M_Ngày bắt đầu": _ms("2027-01-04T07:30:00"),
				"4M_Ngày kết thúc": _ms("2027-01-08T16:30:00"),
				"4M_Sử dụng phép năm": "Có",
				"2M_Status": "Approved",
			},
		}
	)
	assert row["lark_legacy_key"] == f"{F.REQUESTS}:recReqT1"
	assert row["lark_request_no"] == "202612300001"
	assert row["employee_number"] == "VET9001"
	assert row["request_type"] == R.OVER_3_DAYS
	assert row["start_at"] == datetime(2027, 1, 4, 7, 30)
	assert row["end_at"] == datetime(2027, 1, 8, 16, 30)
	assert (row["uses_annual_leave"], row["override_cong"], row["sunday_cong"]) == (1, 0, 0)
	assert R.ends_on_or_after(row, D(2027, 1, 8)) and not R.ends_on_or_after(row, D(2027, 1, 9))


def _leave_record(label, annual):
	cells = {"4M_Loại đơn từ": label, "4M_Sử dụng phép năm": "Có" if annual else "Không"}
	return {"record_id": "recLeaveU1", "fields": cells | {"4M_Ngày bắt đầu": _ms("2027-01-04T07:30:00")}}


def test_a_lark_leave_that_does_not_use_annual_leave_is_leave_without_pay():
	for label in ("Nghỉ phép nửa ngày (0.5 ngày)", "Nghỉ phép (≤ 3 ngày)", "Nghỉ phép (> 3 ngày)"):
		assert R.lark_request(_leave_record(label, annual=False))["request_type"] == R.UNPAID_LEAVE
	assert R.lark_request(_leave_record("Nghỉ phép (> 3 ngày)", annual=True))["request_type"] == R.OVER_3_DAYS
	# Other types keep their own, with or without annual leave.
	assert R.lark_request(_leave_record("Đi trễ", annual=False))["request_type"] == "Đi trễ"
	unpaid = next(k for k in R.REQUEST_TYPES if k["request_type"] == R.UNPAID_LEAVE)
	assert unpaid["leave_type"] == R.UNPAID and R.LEAVE_TYPES[R.UNPAID]["is_lwp"]


def test_a_request_without_an_end_reaches_no_day():
	assert not R.ends_on_or_after({"end_at": None}, D(2027, 1, 1))


def test_table_37_carries_no_money_or_reason_field():
	assert not any(word in name for name in F.ALLOW[F.REQUESTS] for word in ("Lương", "Lý do"))
	assert set(F.ALLOW[F.REQUESTS]).isdisjoint(F.EXCLUDED[F.REQUESTS])


def test_a_saturday_is_a_whole_workday_before_november_2026():
	last_whole, first_half = D(2026, 10, 31), D(2026, 11, 7)
	assert [R.session_cong(s, None, last_whole) for s in (R.FULL_DAY, R.MORNING, R.AFTERNOON)] == [
		1,
		0.5,
		0.5,
	]
	assert [R.session_cong(s, None, first_half) for s in (R.FULL_DAY, R.MORNING, R.AFTERNOON)] == [
		0.5,
		0.5,
		0,
	]
	assert R.saturdays(D(2026, 10, 24), first_half) == [first_half]


def test_a_saturday_afternoon_earns_no_credit():
	saturday = D(2027, 1, 2)
	assert R.session_cong(R.AFTERNOON, None, saturday) == 0.0
	assert R.session_cong(R.MORNING, None, saturday) == 0.5
	assert R.session_cong(R.FULL_DAY, None, saturday) == 0.5


def test_a_type_covers_leave_up_to_its_limit_only():
	assert not R.too_long(R.SHORT_LEAVE, 3)
	assert R.too_long(R.SHORT_LEAVE, 3.5)
	assert not R.too_long(R.HALF_DAY_LEAVE, 0.5)
	assert R.too_long(R.HALF_DAY_LEAVE, 1)
	assert not R.too_long(R.OVER_3_DAYS, 30)  # the longest chain has no limit
	assert set(R.MAX_LEAVE_DAYS) <= {kind["request_type"] for kind in R.REQUEST_TYPES}


# One Monday of schedule V2: only the morning is worked (arrival 07:45, leave 11:35) and a
# late-arrival request covers it. The request must not add a credit on top of what the engine pays the session.
def _day_with_late_request(session, uses_annual_leave, rule=E.BASE_MATRIX):
	monday = D(2027, 1, 18)
	counts = R.earns_cong("Đi trễ", False, uses_annual_leave)
	rows = R.request_days(monday, monday, "2027-01", session, counts, None, set())
	requests = [
		E.RequestDay(
			day, session, "Đi trễ", counts_as_workday=cong > 0, uses_annual_leave=uses_annual_leave, cong=cong
		)
		for day, cong in rows
	]
	punches = [E.Punch(datetime(2027, 1, 18, hour, minute)) for hour, minute in ((7, 45), (11, 35))]
	settings = E.Settings(base_rules.SCHEDULE, base_rules.SCORES, missed_time_rule=rule)
	return E.compute(punches, requests, [], settings).days[0]


@pytest.mark.parametrize("session", [R.MORNING, R.FULL_DAY])
def test_a_late_request_with_annual_leave_pays_the_missed_time_once(session):
	day = _day_with_late_request(session, uses_annual_leave=True)
	assert (day.morning, day.afternoon, day.request_cong, day.final) == (0.5, 0.0, 0.0, 0.5)


@pytest.mark.parametrize("session", [R.MORNING, R.FULL_DAY])
def test_a_late_request_without_annual_leave_pays_a_quarter_under_the_base_matrix(session):
	day = _day_with_late_request(session, uses_annual_leave=False)
	assert (day.morning, day.request_cong, day.final) == (0.25, 0.0, 0.25)


@pytest.mark.parametrize("session", [R.MORNING, R.FULL_DAY])
def test_a_late_request_without_annual_leave_keeps_the_proportional_pay_when_hr_chooses_it(session):
	day = _day_with_late_request(session, uses_annual_leave=False, rule=E.PROPORTIONAL)
	assert (day.morning, day.request_cong, day.final) == (0.469, 0.0, 0.469)


def test_only_types_that_do_not_excuse_lateness_earn_a_credit_of_their_own():
	assert R.earns_cong("Giải trình công", True, False)
	assert R.earns_cong(R.SHORT_LEAVE, False, True)  # a carried leave on annual leave is a paid day
	assert not R.earns_cong(R.SHORT_LEAVE, False, False)
	for label in ("Đi trễ", "Về sớm"):
		assert not R.earns_cong(label, False, True)
		assert not R.earns_cong(label, True, True)


def test_a_filed_request_spans_a_year_at_most():
	start = datetime(2027, 1, 1)
	assert not R.span_too_wide(start, start + timedelta(days=R.MAX_SPAN_DAYS))
	assert R.span_too_wide(start, start + timedelta(days=R.MAX_SPAN_DAYS + 1))
	assert R.span_too_wide(datetime(1900, 1, 1), datetime(9999, 12, 31, 23, 59, 59))


def test_the_decided_states_of_the_base_take_their_erp_status():
	assert R.LARK_STATES == {
		"Approved": R.APPROVED,
		"Rejected": R.REJECTED,
		"Recalled": R.CANCELLED,
		"Deleted": R.CANCELLED,
		"Canceled": R.CANCELLED,
		"Terminated": R.CANCELLED,
	}


GO_OUT, ASSIGNED = "Ra ngoài trong giờ làm việc", "Làm việc theo phân công của cấp trên"


@pytest.mark.parametrize("label", [GO_OUT, ASSIGNED])
def test_a_go_out_or_assigned_work_request_pays_its_half_day_in_place_of_the_punches(label):
	kind = next(k for k in R.REQUEST_TYPES if k["request_type"] == label)
	assert (kind["voids_punch"], kind["counts_as_workday"], kind["cong_per_shift"]) == (1, 1, 0.5)
	monday = D(2027, 1, 18)
	earns = R.earns_cong(label, kind["counts_as_workday"], False)
	requests = [
		E.RequestDay(day, R.AFTERNOON, label, cong > 0, bool(kind["voids_punch"]) and cong > 0, False, cong)
		for day, cong in R.request_days(
			monday, monday, "2027-01", R.AFTERNOON, earns, kind["cong_per_shift"], set()
		)
	]
	punches = [E.Punch(datetime(2027, 1, 18, hour, minute)) for hour, minute in ((13, 0), (16, 35))]
	settings = E.Settings(base_rules.SCHEDULE, base_rules.SCORES)
	day = E.compute(punches, requests, [], settings).days[0]
	assert (day.afternoon, day.request_cong, day.final) == (0, 0.5, 0.5)


def test_only_a_go_out_and_assigned_work_count_less_than_a_day_per_request():
	part_day = {k["request_type"] for k in R.REQUEST_TYPES if R.counts_part_day(k["cong_per_shift"])}
	assert part_day == {GO_OUT, ASSIGNED}
	assert not any(map(R.counts_part_day, (None, 0.0, 1.0)))


def test_the_types_that_pay_nothing_or_are_paid_by_insurance_void_no_punch():
	by_label = {k["request_type"]: k for k in R.REQUEST_TYPES}
	for label in (R.UNPAID_LEAVE, "Nghỉ Ốm đau (Bản thân)", "Tăng ca", "Đi trễ", "Về sớm"):
		assert not by_label[label]["counts_as_workday"], label
	for label in ("Đi trễ", "Về sớm", "Tăng ca"):
		assert not by_label[label]["voids_punch"], label


def test_a_recalled_or_deleted_lark_request_is_cancelled_not_left_undecided():
	for state in ("Recalled", "Deleted", "Canceled", "Terminated"):
		assert R.LARK_STATES[state] == R.CANCELLED
	assert "Withdrawn" not in R.LARK_STATES
	assert "Under Review" not in R.LARK_STATES  # still waiting in the Base


@pytest.mark.parametrize("session", [R.FULL_DAY, None])
def test_a_whole_day_go_out_request_pays_half_a_day_as_the_base_does(session):
	"""The Base gives 0.5 for these requests whatever the session (LN05, LN37); asked of the owner whether a whole-day
	one should pay a half day per session instead."""
	kind = next(k for k in R.REQUEST_TYPES if k["request_type"] == GO_OUT)
	monday = D(2027, 1, 18)
	requests = [
		E.RequestDay(day, session, GO_OUT, cong > 0, cong > 0, False, cong)
		for day, cong in R.request_days(
			monday, monday, "2027-01", session, True, kind["cong_per_shift"], set()
		)
	]
	punches = [
		E.Punch(datetime(2027, 1, 18, hour, minute))
		for hour, minute in ((7, 20), (11, 35), (13, 0), (16, 35))
	]
	settings = E.Settings(base_rules.SCHEDULE, base_rules.SCORES)
	assert E.compute(punches, requests, [], settings).days[0].final == 0.5


# ---------------------------------------------------------------- chains and the annual-leave switch


def _kind(label):
	return next(kind for kind in R.REQUEST_TYPES if kind["request_type"] == label)


def test_late_and_early_requests_on_annual_leave_go_on_to_hr():
	for label in ("Đi trễ", "Về sớm"):
		kind = _kind(label)
		assert R.steps(R.chain_of(kind["approval_chain"], kind["chain_with_annual_leave"], 0)) == (R.QLTT,)
		assert R.steps(R.chain_of(kind["approval_chain"], kind["chain_with_annual_leave"], 1)) == (
			R.QLTT,
			R.HCNS,
		)


def test_only_late_and_early_types_have_a_longer_chain_with_annual_leave():
	longer = {kind["request_type"] for kind in R.REQUEST_TYPES if kind["chain_with_annual_leave"]}
	assert longer == set(R.LATE_EARLY_TYPES)
	for kind in R.REQUEST_TYPES:
		assert not kind["chain_with_annual_leave"] or R.steps(kind["chain_with_annual_leave"])


def test_leave_keeps_its_chain_and_limit_whether_or_not_it_takes_annual_leave():
	over = _kind(R.OVER_3_DAYS)
	assert R.chain_of(over["approval_chain"], over["chain_with_annual_leave"], 0) == R.CHAINS[2]
	assert R.chain_of(over["approval_chain"], over["chain_with_annual_leave"], 1) == R.CHAINS[2]
	assert R.too_long(R.SHORT_LEAVE, 5) and not R.too_long(R.SHORT_LEAVE, 3)


def test_the_switch_files_annual_leave_as_leave_without_pay_and_nothing_else():
	assert R.filing_leave_type(R.ANNUAL_LEAVE, 1) == R.ANNUAL_LEAVE
	assert R.filing_leave_type(R.ANNUAL_LEAVE, 0) == R.UNPAID
	assert R.filing_leave_type(R.PAID_PERSONAL, 0) == R.PAID_PERSONAL
	assert R.leave_types_of(R.ANNUAL_LEAVE) == (R.ANNUAL_LEAVE, R.UNPAID)
	assert R.leave_types_of(R.SICK) == (R.SICK,)
	for label in R.ANNUAL_LEAVE_TYPES:
		assert _kind(label)["leave_type"] == R.ANNUAL_LEAVE and _kind(label)["may_use_annual_leave"]


def test_a_request_asking_more_than_the_balance_is_over():
	assert R.over_balance(0, 0.25) and R.over_balance(1.5, 2)
	assert not R.over_balance(2, 2) and not R.over_balance(3, 0.5)
	assert not R.over_balance(None, 1)  # no annual leave set up: nothing to compare


def test_only_short_everyday_kinds_are_approved_from_the_list():
	simple = {
		kind["request_type"]
		for kind in R.REQUEST_TYPES
		if R.may_bulk(kind["request_type"], kind["is_health"], 1, "HR-LAP-1")
	}
	assert simple == {
		"Nghỉ phép nửa ngày (0.5 ngày)",
		"Nghỉ phép (≤ 3 ngày)",
		"Đi trễ",
		"Về sớm",
		"Giải trình công",
	}
	# Without pay, without the Leave Application that counts its days, or private by its own flag: opened to be decided.
	assert not R.may_bulk(R.SHORT_LEAVE, 0, 0, "HR-LAP-1")
	assert not R.may_bulk(R.HALF_DAY_LEAVE, 0, 1, None)
	assert not R.may_bulk(R.EXPLANATION, 1, 0, None)
	assert R.may_bulk("Đi trễ", 0, 0, None) and R.may_bulk(R.EXPLANATION, 0, 0, None)
	# The bulk kinds never reach the board, and a leave among them has a limit of days.
	assert not any(R.CEO in _kind(label)["approval_chain"] for label in R.BULK_KINDS)
	assert all(label in R.MAX_LEAVE_DAYS for label in R.BULK_KINDS if _kind(label)["leave_type"])


def test_the_direct_manager_comes_from_leave_approver_then_reports_to_then_department():
	assert R.approver_candidates("a@x", "b@x", ["c@x"]) == ["a@x", "b@x", "c@x"]
	assert R.approver_candidates(None, "b@x", ["c@x", "d@x"]) == ["b@x", "c@x", "d@x"]
	assert R.approver_candidates(None, None, ["c@x"]) == ["c@x"]
	assert R.approver_candidates(None, None, []) == []


@pytest.mark.parametrize(
	("one", "other", "by_day", "clash"),
	[
		(("08:00", "09:00", R.MORNING), ("09:00", "10:00", R.MORNING), False, False),  # touching ends
		(("08:00", "09:00", R.MORNING), ("08:30", "10:00", R.MORNING), False, True),
		(("08:00", "09:00", R.MORNING), ("09:00", "10:00", R.MORNING), True, True),  # the hours say nothing
		(("08:00", "17:00", R.MORNING), ("08:00", "17:00", R.AFTERNOON), False, False),
		(("08:00", "17:00", R.FULL_DAY), ("08:00", "17:00", R.AFTERNOON), False, True),
		(("08:00", "17:00", None), ("08:00", "17:00", R.AFTERNOON), False, True),  # none is the whole day
		(("08:00", "17:00", ""), ("08:00", "17:00", None), False, True),
		(("00:00", "00:00", R.MORNING), ("00:00", "00:00", R.MORNING), False, True),  # a day without hours
		(("00:00", "00:00", None), ("14:00", "15:00", None), False, True),
		(("08:30", "09:30", R.MORNING), ("10:30", "10:30", R.MORNING), False, False),  # the end not typed yet
		(("10:30", "10:30", R.MORNING), ("10:30", "10:30", R.MORNING), False, True),
	],
)
def test_two_requests_clash_over_the_same_time_and_half_of_the_day(one, other, by_day, clash):
	def at(day, asked):
		return *(datetime.fromisoformat(f"{day} {time}") for time in asked[:2]), asked[2]

	assert R.overlap(at("2027-01-05", one), at("2027-01-05", other), by_day) is clash
	assert R.overlap(at("2027-01-05", other), at("2027-01-05", one), by_day) is clash
	assert not R.overlap(at("2027-01-05", one), at("2027-01-06", other), by_day)


FRIDAY, SATURDAY, MONDAY = date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 11)
LONG_WEEKEND = [(FRIDAY, 1.0, R.FULL_DAY), (SATURDAY, 0.5, R.FULL_DAY), (MONDAY, 1.0, R.FULL_DAY)]


@pytest.mark.parametrize(
	("free", "paid", "unpaid"),
	[
		(2.5, (FRIDAY, MONDAY, None, 2.5), None),
		(2.25, (FRIDAY, MONDAY, R.MORNING, 2.0), (MONDAY, MONDAY, R.AFTERNOON, 0.5)),  # by the half day
		(1.5, (FRIDAY, SATURDAY, None, 1.5), (MONDAY, MONDAY, None, 1.0)),
		(1.0, (FRIDAY, FRIDAY, None, 1.0), (SATURDAY, MONDAY, None, 1.5)),
		(0.5, (FRIDAY, FRIDAY, R.MORNING, 0.5), (FRIDAY, MONDAY, R.AFTERNOON, 2.0)),
		(0.25, None, (FRIDAY, MONDAY, None, 2.5)),
		(0.0, None, (FRIDAY, MONDAY, None, 2.5)),
		(-3.0, None, (FRIDAY, MONDAY, None, 2.5)),  # carried from the year before
	],
)
def test_the_days_left_go_to_the_first_days_of_a_leave_and_the_others_are_without_pay(free, paid, unpaid):
	parts = R.leave_parts(R.cut_days(LONG_WEEKEND, free))
	shown = {part["annual"]: (part["from"], part["to"], part["session"], part["days"]) for part in parts}
	assert len(parts) == len(shown)
	assert (shown.get(True), shown.get(False)) == (paid, unpaid)


def test_half_a_day_of_leave_is_never_cut_and_keeps_its_session():
	asked = [(FRIDAY, 0.5, R.AFTERNOON)]
	for free, annual in ((0.5, True), (0.25, False)):
		[part] = R.leave_parts(R.cut_days(asked, free))
		assert (part["annual"], part["half"], part["session"]) == (annual, FRIDAY, R.AFTERNOON)
