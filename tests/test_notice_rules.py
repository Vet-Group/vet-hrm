import re
from datetime import date, datetime
from pathlib import Path

import pytest

from vet_hrm import notice_rules as N

START = date(2027, 1, 1)
MONDAY, SATURDAY, SUNDAY = date(2027, 1, 4), date(2027, 1, 9), date(2027, 1, 10)


def test_the_four_reminders_are_the_times_of_the_base():
	assert [(slot, f"{hour:02d}:{minute:02d}") for slot, hour, minute, _ in N.PUNCH_SLOTS] == [
		("morning_in", "07:15"),
		("morning_out", "11:30"),
		("afternoon_in", "12:45"),
		("afternoon_out", "16:30"),
	]
	assert set(N.PUNCH_TEXT) == {slot for slot, *_ in N.PUNCH_SLOTS}


def test_every_reminder_is_scheduled_by_the_hooks_with_its_cron_line():
	hooks = {}
	source = (Path(__file__).resolve().parents[1] / "vet_hrm" / "hooks.py").read_text(encoding="utf-8")
	exec(source, hooks)  # a literal-only file: no import to resolve
	cron = hooks["scheduler_events"]["cron"]
	for slot, hour, minute, saturday in N.PUNCH_SLOTS:
		assert cron[N.cron(hour, minute, saturday)] == [f"vet_hrm.notices.remind_{slot}"]
	assert cron["35 9 25 3 *"] == ["vet_hrm.notices.remind_leave_payout"]
	assert cron["* * * * *"] == ["vet_hrm.notices.remind_waiting"]


@pytest.mark.parametrize("slot", [row[0] for row in N.PUNCH_SLOTS])
def test_no_reminder_on_a_sunday_a_holiday_or_before_check_in_opens(slot):
	assert N.slot_runs(slot, MONDAY, False, START)
	assert not N.slot_runs(slot, SUNDAY, False, START)
	assert not N.slot_runs(slot, MONDAY, True, START)
	assert not N.slot_runs(slot, date(2026, 12, 31), False, START)


def test_only_the_morning_reminders_go_out_on_a_saturday():
	assert [slot for slot, *_ in N.PUNCH_SLOTS if N.slot_runs(slot, SATURDAY, False, START)] == [
		"morning_in",
		"morning_out",
	]


def test_cron_lines_are_five_fields_and_unique():
	lines = [N.cron(hour, minute, saturday) for _, hour, minute, saturday in N.PUNCH_SLOTS]
	assert len(set(lines)) == 4 and all(len(line.split()) == 5 for line in lines)
	assert re.fullmatch(r"15 7 \* \* 1-6", lines[0]) and lines[2] == "45 12 * * 1-5"


def test_a_reminder_that_runs_late_is_dropped():
	assert not N.stale("morning_in", datetime(2027, 1, 5, 7, 16))
	assert not N.stale("morning_in", datetime(2027, 1, 5, 7, 45))
	assert N.stale("morning_in", datetime(2027, 1, 5, 7, 46))
	assert N.stale("morning_in", datetime(2027, 1, 5, 10, 0))
	assert not N.stale("afternoon_out", datetime(2027, 1, 5, 16, 30))


def test_someone_away_on_leave_or_a_trip_is_not_reminded_for_the_part_of_the_day_they_are_away():
	assert N.away("morning_in", None) and N.away("afternoon_out", "Cả ngày") and N.away("morning_out", "")
	assert N.away("morning_in", "Sáng") and N.away("morning_out", "Sáng")
	assert not N.away("afternoon_in", "Sáng") and not N.away("afternoon_out", "Sáng")
	assert N.away("afternoon_in", "Chiều") and not N.away("morning_in", "Chiều")


def test_payout_is_what_the_leave_taken_leaves_of_the_carry_and_never_negative():
	assert N.payout_days(5, -2) == 3
	assert N.payout_days(5, -5.25) == 0
	assert N.payout_days(2, 0) == 2
	assert N.payout_days(0, -1) == 0
	assert N.payout_days(4.5, -0.25) == 4.25


def test_a_card_of_the_first_is_about_the_month_before_and_carries_no_figure_but_the_month():
	assert N.previous_month(date(2027, 2, 1)) == "2027-01"
	assert N.previous_month(date(2027, 1, 1)) == "2026-12"
	assert N.previous_month(date(2027, 3, 31)) == "2027-02"
	assert N.month_label("2027-01") == "01/2027"


def test_the_monthly_cards_are_scheduled_by_the_hooks_on_the_days_of_the_base():
	source = (Path(__file__).resolve().parents[1] / "vet_hrm" / "hooks.py").read_text(encoding="utf-8")
	for line, job in (
		("30 7 1 * *", "remind_workday_confirm"),
		("0 8-12 1 * *", "remind_workday_confirm"),
		("0 9 5 * *", "remind_payslip"),
		("30 9 6 * *", "remind_unconfirmed"),
	):
		assert f'"{line}": ["vet_hrm.notices.{job}"]' in source


def test_the_workday_card_waits_for_the_recompute_until_noon_and_then_goes_late():
	assert N.workday_card_step(True, 7) == "send"
	assert N.workday_card_step(False, 7) is None
	assert N.workday_card_step(False, 11) is None
	assert N.workday_card_step(False, 12) == "late"
	assert N.workday_card_step(True, 12) == "send"
