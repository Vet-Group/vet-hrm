"""Pure checks for the temporary release blocker and declared refusal boundaries."""

import ast
from pathlib import Path

from vet_hrm import hooks, vet_contract

SOURCE = Path(__file__).parents[1] / "vet_hrm" / "checkin.py"


def test_readiness_refuses_on_any_ingress_problem_and_has_no_bypass():
	module = ast.parse(SOURCE.read_text(encoding="utf-8"))
	function = next(
		node
		for node in module.body
		if isinstance(node, ast.FunctionDef) and node.name == "assert_trusted_ingress"
	)
	statements = function.body[1:]  # docstring
	assert len(statements) == 1
	check = statements[0]
	assert isinstance(check, ast.If) and not check.orelse
	assert ast.unparse(check.test) == "(problems := ingress_problems())"
	assert [ast.unparse(s) for s in check.body] == ["frappe.throw(_blocked(problems))"]


def test_checkin_hooks_are_declared_refusal_guards_not_asynchronous_certification():
	events = hooks.doc_events["Employee Checkin"]
	# vet_erp skips `validate` and `before_save` of a stored Employee Checkin and forbids other apps to add them.
	assert set(events) == {"before_insert", "before_validate", "on_trash"}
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


def test_the_registration_names_the_three_fields_the_app_creates_and_one_office():
	registered = vet_contract.CHECKIN_LOCATION
	assert registered["fields"] == {
		"distance": "custom_vet_distance_m",
		"ok": "custom_vet_location_ok",
		"source": "custom_vet_source",
	}
	text = SOURCE.read_text(encoding="utf-8")
	for name in registered["fields"].values():
		assert f'"fieldname": "{name}"' in text
	[fence] = registered["geofences"]
	assert (fence["name"], fence["radius_m"]) == ("DD01", 200)
	# The office of the Lark Base HRM (Nha Trang), not the not-registered marker.
	assert 12.0 < fence["lat"] < 12.6 and 109.0 < fence["lng"] < 109.4
	assert 'LOCATION = "DD01"' in text and "RADIUS_M = 200" in text


def test_the_consent_notice_says_who_gets_the_position_what_is_kept_and_what_refusing_means():
	module = ast.parse(SOURCE.read_text(encoding="utf-8"))
	notice = next(
		ast.literal_eval(node.value)
		for node in module.body
		if isinstance(node, ast.Assign) and node.targets[0].id == "NOTICE"
	)
	assert "VET ERP" in notice and "không lưu tọa độ" in notice and "Giải trình công" in notice
	assert "địa chỉ mạng (IP)" in notice and "khoảng cách 0 m" in notice  # the punch that reads no position
	assert "Google" not in notice  # the check-in card shows no map


def test_the_consent_page_posts_the_agreement_and_links_on_to_the_app():
	page = (SOURCE.parent / "www" / "dong-y-cham-cong.html").read_text(encoding="utf-8")
	assert (
		"/api/method/vet_hrm.checkin.give_consent" in page
		and 'href="/workspace/hr/my/home"' in page
		and "/hrms" not in page
	)
	assert 'CONSENT_PAGE = "/dong-y-cham-cong"' in SOURCE.read_text(encoding="utf-8")


def test_checkin_does_not_import_identity_at_module_level():
	"""identity reaches lark_import, which reaches setup, which imports checkin: a top-level import is a cycle."""
	module = ast.parse(SOURCE.read_text(encoding="utf-8"))
	for node in module.body:
		if isinstance(node, ast.ImportFrom) and node.module == "vet_hrm":
			assert "identity" not in {alias.name for alias in node.names}
