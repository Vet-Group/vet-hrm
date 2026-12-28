"""The rules of the staff confirmation (`vet_hrm.confirm_rules`) and the shape of the methods that apply them
(`vet_hrm.confirm`), read from its source: no site is needed. What the methods do on a site is in
`vet_hrm/tests/test_confirm.py`."""

import ast
from datetime import datetime
from pathlib import Path

import pytest

from vet_hrm import confirm_rules as C

SOURCE = Path(__file__).resolve().parents[1] / "vet_hrm" / "confirm.py"


@pytest.mark.parametrize(
	("month", "locked", "blocked", "confirmed", "problem"),
	[
		("2027-01", False, False, False, None),
		("2027-01", False, False, True, "confirmed"),
		("2027-01", True, False, False, "locked"),
		("2027-01", False, True, False, "blocked"),
		("2027-02", False, False, False, "not_finished"),  # this month: not over
		("2027-03", False, False, False, "not_finished"),  # a month to come
		("2026-12", False, False, False, "out_of_scope"),  # the Base's month
	],
)
def test_a_workday_month_is_confirmed_once_over_and_before_the_lock(
	month, locked, blocked, confirmed, problem
):
	assert C.workday_problem(month, "2027-02", locked, blocked, confirmed) == problem


@pytest.mark.parametrize(
	("month", "status", "submitted", "confirmed", "problem"),
	[
		("2027-01", "Published", False, False, None),
		("2027-01", "Confirmed", False, False, None),
		("2027-01", "Confirmed", True, False, "closed"),  # submitted: frozen
		("2027-01", "Paid", False, False, "closed"),
		("2027-01", "Published", False, True, "confirmed"),
		("2027-01", "Slips drafted", False, False, "not_published"),  # unpublished: as if absent
		("2027-01", "Inputs ready", False, True, "not_published"),
		("2027-01", None, False, False, "not_published"),
		("2026-12", "Closed by Lark", False, False, "not_published"),
	],
)
def test_a_payslip_is_confirmed_while_published_and_not_submitted(
	month, status, submitted, confirmed, problem
):
	assert C.payslip_problem(month, status, submitted, confirmed) == problem


def test_a_complaint_comes_before_the_confirmation():
	assert C.complaint_problem("2027-01", False) is None
	assert C.complaint_problem("2027-01", True) == "confirmed"
	assert C.complaint_problem("2026-12", False) == "out_of_scope"


def test_only_published_months_show_their_slips():
	assert set(C.VISIBLE) == {"Published", "Confirmed", "Paid", "Closed"}
	assert set(C.OPEN) < set(C.VISIBLE)


def _methods() -> dict[str, ast.FunctionDef]:
	return {
		node.name: node
		for node in ast.parse(SOURCE.read_text(encoding="utf-8")).body
		if isinstance(node, ast.FunctionDef)
		and any("whitelist" in ast.unparse(decorator) for decorator in node.decorator_list)
	}


def test_every_method_names_its_verb_and_only_the_list_is_a_read():
	methods = _methods()
	assert set(methods) == {"my_confirm_workday", "my_payslips", "my_confirm_payslip", "my_file_complaint"}
	for name, node in methods.items():
		verbs = [ast.unparse(d) for d in node.decorator_list if "whitelist" in ast.unparse(d)]
		assert verbs == [f"frappe.whitelist(methods=['{'GET' if name == 'my_payslips' else 'POST'}'])"], name


def test_every_method_takes_typed_values_and_never_an_employee():
	for name, node in _methods().items():
		for arg in node.args.args:
			assert arg.annotation is not None, (name, arg.arg)
			assert arg.arg not in {"employee", "employee_name", "user", "name", "slip"}, (name, arg.arg)


def test_every_writing_method_is_rate_limited_per_user():
	for name, node in _methods().items():
		if name != "my_payslips":
			limits = [ast.unparse(d) for d in node.decorator_list if "rate_limit" in ast.unparse(d)]
			assert limits and all(
				"user_based=True" in line and "ip_based=False" in line for line in limits
			), name


def test_a_confirmation_counts_only_when_it_is_not_older_than_its_slip():
	made = datetime(2027, 2, 1, 9, 0)
	assert C.confirmed(datetime(2027, 2, 1, 9, 0), made)
	assert C.confirmed(datetime(2027, 2, 3), made)
	assert not C.confirmed(datetime(2027, 1, 31), made)  # copied from the slip this one amends
	assert not C.confirmed(None, made)
	rows = [
		{"employee": "A", "custom_vn_confirmed_on": datetime(2027, 2, 3), "creation": made},
		{"employee": "B", "custom_vn_confirmed_on": datetime(2027, 1, 31), "creation": made},
	]
	assert C.unconfirmed(rows) == {"B"}


def test_a_slip_of_a_paid_month_is_visible_so_it_can_be_complained_of_but_not_confirmed():
	assert C.visible("2027-01", "Paid")
	assert not C.visible("2027-01", "Slips drafted")
	assert not C.visible("2026-12", "Closed")
	assert C.payslip_problem("2027-01", "Paid", False, False) == "closed"
	assert C.complaint_problem("2027-01", False) is None
