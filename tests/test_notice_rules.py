from datetime import date
from pathlib import Path

from vet_hrm import notice_rules as N


def test_the_payout_and_the_waiting_requests_are_scheduled_by_the_hooks():
	hooks = {}
	source = (Path(__file__).resolve().parents[1] / "vet_hrm" / "hooks.py").read_text(encoding="utf-8")
	exec(source, hooks)  # a literal-only file: no import to resolve
	cron = hooks["scheduler_events"]["cron"]
	assert cron["35 9 25 3 *"] == ["vet_hrm.notices.remind_leave_payout"]
	assert cron["* * * * *"] == ["vet_hrm.notices.remind_waiting"]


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
