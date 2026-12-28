"""No salary-sized number is written in the code or the tests: amounts in tests come from fake builders, figures of the
law from the dated rules of `vn_pit` / `vn_payroll`."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 10**5
# The dated rules and their tests, and the fake builders of test data.
EXEMPT = {"vn_pit.py", "vn_payroll.py", "test_vn_pit.py", "test_vn_payroll.py", "test_kpi_rules.py"}
# (file, value as text): numbers that are no amount.
ALLOWED = {
	("tests/test_lark_map.py", "1767546000000"): "a Lark date cell, epoch milliseconds",
	("tests/test_lark_map.py", "1234567.0"): "the parsed value of a Lark number cell",
	(
		"tests/test_attendance_calendar.py",
		"202701",
	): "a month written as a number: the calendar must refuse it",
	("vet_hrm/payroll/kpi_rules.py", "1000000000"): "the bound of one KPI, against a slip of the keyboard",
	("vet_hrm/attendance/engine.py", "1000000.0"): "microseconds in a second",
}


def literals(path: Path):
	for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
		if isinstance(node, ast.Constant) and type(node.value) in (int, float) and abs(node.value) >= LIMIT:
			yield node.lineno, node.value


def test_no_amount_literal_outside_the_dated_rules_and_fake_builders():
	found = [
		f"{rel}:{line} {value}"
		for path in sorted(ROOT.rglob("*.py"))
		if not {".git", ".venv", "node_modules"} & set(path.parts)
		and path.name not in EXEMPT
		and not path.name.startswith("fake_")
		for line, value in literals(path)
		if ((rel := path.relative_to(ROOT).as_posix()), str(value)) not in ALLOWED
	]
	assert found == []


def test_the_scan_sees_a_literal(tmp_path):
	sample = tmp_path / "sample.py"
	amount = 7 * LIMIT
	sample.write_text(f"net = {amount}\nsmall = {LIMIT - 1}\n", encoding="utf-8")
	assert list(literals(sample)) == [(1, amount)]
