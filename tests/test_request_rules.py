from datetime import date, datetime, timedelta

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import lark_map
from vet_hrm.attendance import base_rules
from vet_hrm.attendance import engine as E
from vet_hrm.requests import rules as R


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
	# Thu 2027-01-28 to Tue 02-02: workdays 28, 29, 30, Feb 1, 2 (Sunday 31 aside); HR typed 4 for all and 1 Sunday.
	rows = R.request_days(D(2027, 1, 28), D(2027, 2, 2), "2027-01", None, True, None, set(), 4, 1)
	assert rows == [
		(D(2027, 1, 28), 0.8),
		(D(2027, 1, 29), 0.8),
		(D(2027, 1, 30), 0.8),
		(D(2027, 1, 31), 1.0),
	]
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


# One Monday of schedule V2 under the lawful rule: only the morning is worked (arrival 07:45, leave 11:35) and a
# late-arrival request covers it. The request must not add a credit on top of what the engine pays the session.
def _day_with_late_request(session, uses_annual_leave):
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
	settings = E.Settings(base_rules.SCHEDULE, base_rules.SCORES)
	return E.compute(punches, requests, [], settings).days[0]


@pytest.mark.parametrize("session", [R.MORNING, R.FULL_DAY])
def test_a_late_request_with_annual_leave_pays_the_missed_time_once(session):
	day = _day_with_late_request(session, uses_annual_leave=True)
	assert (day.morning, day.afternoon, day.request_cong, day.final) == (0.5, 0.0, 0.0, 0.5)


@pytest.mark.parametrize("session", [R.MORNING, R.FULL_DAY])
def test_a_late_request_without_annual_leave_keeps_the_proportional_pay(session):
	day = _day_with_late_request(session, uses_annual_leave=False)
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
	assert R.LARK_STATES == {"Approved": R.APPROVED, "Rejected": R.REJECTED, "Withdrawn": R.CANCELLED}


def test_a_suspension_and_a_resignation_may_use_annual_leave_as_the_base_lets_them():
	kinds = {kind["request_type"]: kind for kind in R.REQUEST_TYPES}
	assert kinds["Tạm hoãn Hợp đồng lao động"]["may_use_annual_leave"] == 1
	assert kinds["Nghỉ việc"]["may_use_annual_leave"] == 1
	# Nothing else changed: sick leave and the like still take no annual leave.
	assert kinds["Nghỉ Ốm đau (Bản thân)"]["may_use_annual_leave"] == 0
