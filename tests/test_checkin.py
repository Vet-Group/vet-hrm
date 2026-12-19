"""Pure checks of the check-in go-live gate, its fields and the consent notice, with Frappe and vet_erp stubbed."""

import ast
import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from vet_hrm import hooks, vet_contract

SOURCE = Path(__file__).parents[1] / "vet_hrm" / "checkin.py"
STUBBED = (
	"frappe.custom",
	"frappe.custom.doctype",
	"frappe.custom.doctype.custom_field",
	"frappe.custom.doctype.custom_field.custom_field",
	"frappe.utils",
	"vet_erp",
	"vet_erp.contract",
)


class IngressMissing(Exception):
	pass


def _throw(message, exc=None, title=None):
	raise RuntimeError(message)


@pytest.fixture
def checkin(monkeypatch):
	"""`vet_hrm.checkin` on a site with no Shift Location and no employees; returns it and the stubbed contract."""
	fake = MagicMock(_=lambda text: text)
	fake.throw.side_effect = _throw
	fake.db.get_value.return_value = None
	fake.get_all.return_value = []
	ingress = MagicMock(unsafe=True, IngressMissing=IngressMissing)  # names starting "assert"
	monkeypatch.setitem(sys.modules, "frappe", fake)
	for name in STUBBED:
		monkeypatch.setitem(sys.modules, name, MagicMock())
	monkeypatch.setitem(sys.modules, "vet_erp.contract.checkin", ingress)
	monkeypatch.delitem(sys.modules, "vet_hrm.checkin", raising=False)
	yield importlib.import_module("vet_hrm.checkin"), ingress
	sys.modules.pop("vet_hrm.checkin", None)


def test_go_live_and_readiness_refuse_while_the_app_registers_no_checkin_location(checkin, monkeypatch):
	module, ingress = checkin
	monkeypatch.delattr(vet_contract, "CHECKIN_LOCATION", raising=False)
	assert module.INGRESS_BLOCKED in module.go_live()["problems"]
	with pytest.raises(RuntimeError, match="CHECKIN_LOCATION"):
		module.go_live(apply=1)
	with pytest.raises(RuntimeError, match="CHECKIN_LOCATION"):
		module.assert_trusted_ingress()
	module.frappe.db.set_single_value.assert_not_called()  # HR Settings keep check-in closed
	ingress.assert_location_ingress.assert_not_called()


def test_with_a_registration_readiness_is_what_vet_erp_reports(checkin, monkeypatch):
	module, ingress = checkin
	monkeypatch.setattr(vet_contract, "CHECKIN_LOCATION", {"geofences": (), "fields": {}}, raising=False)
	ingress.assert_location_ingress.side_effect = IngressMissing("vet_erp does not hook before_save")
	with pytest.raises(RuntimeError, match="does not hook"):
		module.assert_trusted_ingress()
	assert "vet_erp does not hook before_save" in module.go_live()["problems"]
	ingress.assert_location_ingress.side_effect = None
	assert module.ingress_problem() is None
	module.assert_trusted_ingress()


def test_the_fields_are_the_ones_a_checkin_location_registration_names(checkin):
	module, _ = checkin
	fields = {field["fieldname"]: field for field in module.FIELDS["Employee Checkin"]}
	assert {name: field["fieldtype"] for name, field in fields.items()} == {
		"custom_vet_distance_m": "Int",
		"custom_vet_location_ok": "Check",
		"custom_vet_source": "Select",
	}
	assert {"self", "hr", "import"} <= set(fields["custom_vet_source"]["options"].split("\n"))
	assert all(field["read_only"] and field["permlevel"] >= 1 for field in fields.values())


def test_the_app_adds_no_handler_on_employee_checkin_and_certifies_nothing_itself():
	# vet_erp skips `validate` and `before_save` of a stored check-in, so no app may hook them (checkin_location.py).
	assert "Employee Checkin" not in hooks.doc_events
	assert "Employee Checkin" not in vet_contract.SAVE_GUARDS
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
