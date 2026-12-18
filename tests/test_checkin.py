"""Pure checks for the temporary release blocker and declared refusal boundaries."""

import ast
from pathlib import Path

from vet_hrm import hooks, vet_contract

SOURCE = Path(__file__).parents[1] / "vet_hrm" / "checkin.py"


def test_readiness_is_an_unconditional_release_blocker_not_a_setting():
	module = ast.parse(SOURCE.read_text(encoding="utf-8"))
	function = next(
		node
		for node in module.body
		if isinstance(node, ast.FunctionDef) and node.name == "assert_trusted_ingress"
	)
	statements = function.body[1:]  # docstring
	assert len(statements) == 1
	assert isinstance(statements[0], ast.Expr)
	call = statements[0].value
	assert isinstance(call, ast.Call)
	assert ast.unparse(call.func) == "frappe.throw"
	assert ast.unparse(call.args[0]) == "_(INGRESS_BLOCKED)"


def test_checkin_hooks_are_declared_refusal_guards_not_asynchronous_certification():
	events = hooks.doc_events["Employee Checkin"]
	assert set(events) == {"before_insert", "validate", "before_save", "on_trash"}
	assert vet_contract.SAVE_GUARDS["Employee Checkin"] == {
		event: (handler,) for event, handler in events.items()
	}
	module = ast.parse(SOURCE.read_text(encoding="utf-8"))
	assert not any(
		isinstance(node, ast.Call)
		and isinstance(node.func, ast.Attribute)
		and node.func.attr in {"enqueue", "enqueue_doc"}
		for node in ast.walk(module)
	)


def test_the_consent_notice_names_the_recipients_and_the_consequence_of_refusing():
	module = ast.parse(SOURCE.read_text(encoding="utf-8"))
	notice = next(
		ast.literal_eval(node.value)
		for node in module.body
		if isinstance(node, ast.Assign) and node.targets[0].id == "NOTICE"
	)
	assert "VET ERP" in notice and "Google" in notice and "không chấm công được" in notice


def test_the_consent_page_posts_the_agreement_and_links_on_to_the_app():
	page = (SOURCE.parent / "www" / "dong-y-cham-cong.html").read_text(encoding="utf-8")
	assert "/api/method/vet_hrm.checkin.give_consent" in page and 'href="/hrms"' in page
	assert 'CONSENT_PAGE = "/dong-y-cham-cong"' in SOURCE.read_text(encoding="utf-8")
