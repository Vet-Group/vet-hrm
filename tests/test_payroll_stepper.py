"""The stepper of a payroll month: the steps are the statuses of the run, a count is its rows, a milestone is overdue only
while its step is not reached."""

import ast
from datetime import date
from pathlib import Path

from vet_hrm.payroll import month as rules
from vet_hrm.payroll import stepper

TODAY = date(2027, 1, 20)


def test_the_steps_are_the_statuses_a_month_moves_through_in_order():
	assert stepper.STEPS == (
		"Draft",
		"Công locked",
		"Inputs ready",
		"Slips drafted",
		"Published",
		"Confirmed",
		"Paid",
		"Closed",
	)
	assert set(stepper.STEPS) | {rules.LARK_CLOSED} == set(rules.STATUSES)
	for current, wanted in zip(stepper.STEPS, stepper.STEPS[1:], strict=False):
		assert rules.can_move(current, wanted) or current == rules.PAID or wanted == rules.INPUTS


def test_the_screen_has_words_for_every_problem_of_the_inputs_step():
	screen = Path(__file__).parents[1] / "frontend/src/lib/payrun.ts"
	labels = screen.read_text(encoding="utf-8").split("PROBLEM_LABEL", 1)[1]
	assert [code for code in rules.INPUT_PROBLEMS if f"\n  {code}: '" not in labels] == []


def test_every_action_is_a_whitelisted_post_step_of_the_run():
	tree = ast.parse((Path(stepper.__file__).parent / "run.py").read_text(encoding="utf-8"))
	posts = {
		node.name
		for node in tree.body
		if isinstance(node, ast.FunctionDef)
		and any("POST" in ast.unparse(decorator) for decorator in node.decorator_list)
	}
	for status, methods in stepper.ACTIONS.items():
		assert status in stepper.STEPS
		assert set(methods) <= posts


def test_a_step_is_done_current_or_to_do_and_only_the_current_one_holds_blockers():
	blockers = [stepper.item("no_draft_slips", [{"id": "2027-01", "name": "2027-01"}])]
	got = stepper.steps(rules.PUBLISHED, blockers)
	assert [step["state"] for step in got] == ["done"] * 4 + ["current"] + ["todo"] * 3
	assert [bool(step["blockers"]) for step in got] == [False] * 4 + [True] + [False] * 3
	assert all(step["state"] == "done" for step in stepper.steps(rules.LARK_CLOSED, [])) is True


def test_a_count_is_the_number_of_the_rows_it_opens():
	rows = [{"id": "E1", "name": "A"}, {"id": "E2", "name": "B"}]
	assert stepper.item("workday_blocked", rows)["count"] == len(rows) == 2


def test_a_milestone_is_overdue_while_its_step_is_not_reached():
	dates = {
		"workday_notice_on": date(2027, 1, 10),
		"payslip_notice_on": date(2027, 1, 25),
		"cutoff_on": date(2027, 1, 5),
	}
	late = {m["key"]: m["overdue"] for m in stepper.milestones(dates, rules.DRAFT, TODAY)}
	assert late == {"workday_notice_on": True, "payslip_notice_on": False, "cutoff_on": True, "pay_on": False}
	done = {m["key"]: m["overdue"] for m in stepper.milestones(dates, rules.CONFIRMED, TODAY)}
	assert done["workday_notice_on"] is False and done["cutoff_on"] is False


def test_milestone_dates_follow_the_calendar_order_and_a_gap_is_allowed():
	day = date(2027, 2, 1)
	ordered = {"workday_notice_on": day, "payslip_notice_on": date(2027, 2, 5), "cutoff_on": date(2027, 2, 6)}
	assert stepper.out_of_order(ordered) is None
	assert stepper.out_of_order({"workday_notice_on": day, "pay_on": date(2027, 2, 9)}) is None
	assert stepper.out_of_order({**ordered, "cutoff_on": date(2027, 2, 4)}) == "cutoff_on"
	assert (
		stepper.out_of_order({"payslip_notice_on": date(2027, 2, 5), "workday_notice_on": date(2027, 2, 6)})
		== "payslip_notice_on"
	)
