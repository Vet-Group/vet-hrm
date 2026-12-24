"""Pure checks of the attendance board: the chips and the exception rule, and the shape of its endpoints read from the
source (no site needed): GET reads, POST writes, typed parameters, a role gate first, no read that skips permissions,
and no pay or personal field in what it lists."""

import ast
from pathlib import Path

from vet_hrm import access_fields
from vet_hrm.attendance import board_rows as B

BOARD = Path(__file__).resolve().parents[1] / "vet_hrm" / "attendance" / "board.py"
TREE = ast.parse(BOARD.read_text(encoding="utf-8"))
LEAVE = frozenset({"Nghỉ phép năm"})


def _request(kind="Làm việc từ xa", annual=False, session="Cả ngày"):
	return {"type": kind, "uses_annual_leave": annual, "session": session}


def test_a_day_shows_its_flags_as_chips():
	day = {"late": 1, "early": 0, "forgot_out": 1, "wrong_location": 1, "holiday": 0, "no_credit": 1}
	assert B.chips(day, [], LEAVE) == ["late", "missing", "wrong_location", "no_credit"]


def test_a_leave_day_has_a_leave_chip_and_a_credit_day_a_request_chip():
	assert B.chips({"request_cong": 1.0}, [_request("Nghỉ phép năm")], LEAVE) == ["leave"]
	assert B.chips({"request_cong": 1.0}, [_request(annual=True)], LEAVE) == ["leave"]
	assert B.chips({"request_cong": 0.5}, [_request()], LEAVE) == ["request"]
	assert B.chips({"request_cong": 0}, [_request()], LEAVE) == []


def test_a_missing_punch_is_an_exception_only_when_no_request_covers_the_day():
	assert B.exception_reasons({"forgot_out": 1}, []) == ["missing"]
	assert B.exception_reasons({"forgot_out": 1}, [_request()]) == []


def test_a_request_of_one_half_leaves_the_missing_punch_of_the_day_open():
	assert B.exception_reasons({"forgot_out": 1}, [_request(session="Chiều")]) == ["missing"]
	both = [_request(session="Sáng"), _request("Nghỉ phép năm", session="Chiều")]
	assert B.exception_reasons({"forgot_out": 1}, both) == []


def test_a_wrong_location_is_an_exception_even_with_a_request():
	assert B.exception_reasons({"wrong_location": 1, "forgot_out": 1}, []) == ["missing", "wrong_location"]
	assert B.exception_reasons({"wrong_location": 1}, [_request()]) == ["wrong_location"]


def test_a_late_day_is_no_exception():
	assert B.exception_reasons({"late": 1, "early": 1}, []) == []


def test_a_request_outside_the_employment_dates_is_not_counted():
	asked = [_request() | {"outside": True}]
	assert B.uncounted({"request_cong": 0}, asked) is True
	assert B.uncounted({"request_cong": 0}, [_request() | {"outside": False}]) is False
	assert B.uncounted({"request_cong": 0}, []) is False
	# The stored day has its credit (a month locked before the dates changed): the total holds it, so the board shows it.
	assert B.uncounted({"request_cong": 1.0}, asked) is False


def test_the_request_credit_of_a_month_is_the_sum_of_its_days():
	assert B.request_total([{"request_cong": 0.5}, {"request_cong": 1.0}, {}]) == 1.5


def _functions():
	return {
		node.name: node
		for node in TREE.body
		if isinstance(node, ast.FunctionDef)
		and any("whitelist" in ast.unparse(decorator) for decorator in node.decorator_list)
	}


def test_reads_are_get_and_writes_are_post():
	methods = {
		name: ast.literal_eval(next(k.value for k in node.decorator_list[0].keywords if k.arg == "methods"))
		for name, node in _functions().items()
	}
	assert methods == {
		"board": ["GET"],
		"person_month": ["GET"],
		"adjust": ["POST"],
		"lock_month": ["POST"],
	}


def test_every_parameter_is_typed_and_every_method_gates_on_roles_first():
	for node in _functions().values():
		assert all(arg.annotation for arg in node.args.args), node.name
		first = next(
			s for s in node.body if not isinstance(s, ast.Expr) or not isinstance(s.value, ast.Constant)
		)
		assert "only_for" in ast.unparse(first), node.name


def test_writes_are_for_hr_manager_alone():
	for name in ("adjust", "lock_month"):
		first = next(
			s
			for s in _functions()[name].body
			if not isinstance(s, ast.Expr) or not isinstance(s.value, ast.Constant)
		)
		assert ast.unparse(first) == "frappe.only_for('HR Manager')"


def test_no_read_of_the_board_has_a_row_cap():
	# A month of the company is bounded by its month: a cap would cut people or days off the board without a word.
	limits = [
		ast.unparse(kw.value)
		for node in ast.walk(TREE)
		if isinstance(node, ast.Call)
		for kw in node.keywords
		if kw.arg == "limit_page_length"
	]
	assert limits and set(limits) == {"0"}


def test_the_board_reads_through_permissions():
	source = BOARD.read_text(encoding="utf-8")
	# `_with_requests` only lists employee ids, as `month_requests` reads them (get_all), to skip the people without.
	lookup = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_with_requests")
	assert "get_all" not in source.replace(ast.get_source_segment(source, lookup), "")
	assert "ignore_permissions" not in source


def _listed():
	values = {}
	for node in TREE.body:
		if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
			name = node.targets[0].id
			if name in ("RECORD_FIELDS", "DAY_FIELDS", "PENDING_FIELDS"):
				values[name] = ast.literal_eval(node.value)
	return values


def test_no_pay_or_personal_field_is_listed():
	secret = {name for levels in access_fields.FIELDS.values() for names in levels.values() for name in names}
	listed = _listed()
	assert set(listed) == {"RECORD_FIELDS", "DAY_FIELDS", "PENDING_FIELDS"}
	assert {name for names in listed.values() for name in names}.isdisjoint(secret)
