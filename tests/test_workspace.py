"""Pure checks of the HR space of the Workspace: what its read methods ask for, and that none of it is pay or personal.

`frappe` is replaced by a recorder, so these run without a site.
"""

import importlib
import sys
import types

import pytest

from vet_hrm import access_fields

# Employee fields the VN payroll adds (vet_hrm.payroll.fields); personal, so the space never reads them.
EXTRA_SECRET = {"custom_vn_dependants", "custom_vn_pit_commitment"}
# The employee ids of a month's run report: level 0, but it is not for a list.
NEVER_LISTED = {"report"}


class _Frappe(types.ModuleType):
	class ValidationError(Exception):
		pass

	def __init__(self):
		super().__init__("frappe")
		self.calls = []
		self.readable = True
		self.rows = []
		self.space_user = True
		self.gated = []
		self.roles = ["HR User"]

	def whitelist(self, **kwargs):
		def decorate(function):
			function.whitelisted_methods = kwargs["methods"]
			return function

		return decorate

	def _(self, text):
		return text

	def get_roles(self):
		return list(self.roles)

	def only_for(self, roles):
		self.gated.append(tuple(roles))
		if not self.space_user:
			raise PermissionError

	def has_permission(self, doctype, ptype):
		return self.readable

	def get_list(self, doctype, **kwargs):
		self.calls.append((doctype, kwargs))
		return self.rows

	def throw(self, message, exc=Exception):
		raise exc(message)


@pytest.fixture
def workspace(monkeypatch):
	fake = _Frappe()
	monkeypatch.setitem(sys.modules, "frappe", fake)
	monkeypatch.delitem(sys.modules, "vet_hrm.workspace", raising=False)
	module = importlib.import_module("vet_hrm.workspace")
	module.frappe = fake
	yield module
	sys.modules.pop("vet_hrm.workspace", None)


def _listed(module):
	return {*module.REQUEST_FIELDS, *module.PAYROLL_FIELDS, *module.EMPLOYEE_FIELDS}


def _secret_names():
	return {
		name for levels in access_fields.FIELDS.values() for names in levels.values() for name in names
	} | EXTRA_SECRET


def test_the_listed_fields_share_no_name_with_the_secret_fields(workspace):
	assert _listed(workspace).isdisjoint(_secret_names())
	assert _listed(workspace).isdisjoint(NEVER_LISTED)


def test_the_secret_fields_are_known(workspace):
	assert {"ctc", "bank_ac_no", "cell_number"} <= _secret_names()


def test_every_method_is_get_only(workspace):
	for name in ("overview", "request_list", "payroll_list", "employee_list"):
		assert getattr(workspace, name).whitelisted_methods == ["GET"]


def test_a_list_reads_only_its_fields_and_is_capped(workspace):
	workspace.request_list(limit=workspace.MAX_LIMIT + 1)
	doctype, kwargs = workspace.frappe.calls[-1]
	assert doctype == "VET HR Request"
	# `is_health` is read only to hide the type of a health request; it never leaves the method
	assert kwargs["fields"] == [*workspace.REQUEST_FIELDS, "is_health"]
	assert kwargs["limit_page_length"] == workspace.MAX_LIMIT
	workspace.employee_list(limit=0)
	assert workspace.frappe.calls[-1][1]["limit_page_length"] == 1


def test_a_status_outside_the_options_is_refused(workspace):
	with pytest.raises(workspace.frappe.ValidationError):
		workspace.request_list(status="Pending' or 1=1 --")
	with pytest.raises(workspace.frappe.ValidationError):
		workspace.employee_list(status="Gone")
	assert not workspace.frappe.calls


def test_the_status_and_the_search_become_filters(workspace):
	workspace.request_list(status="Pending")
	assert workspace.frappe.calls[-1][1]["filters"] == [["status", "=", "Pending"]]
	workspace.employee_list(status="", search=" Nguyen ")
	assert workspace.frappe.calls[-1][1]["filters"] == [["employee_name", "like", "%Nguyen%"]]


def test_the_overview_reads_no_pay_doctype_and_no_payroll_field_but_month_and_status(workspace):
	workspace.overview()
	assert {doctype for doctype, _ in workspace.frappe.calls} == {
		"VET Payroll Month",
		"VET HR Request",
		"VET Salary Advance",
		"Employee",
	}
	payroll = next(kwargs for doctype, kwargs in workspace.frappe.calls if doctype == "VET Payroll Month")
	assert payroll["fields"] == ["name", "month", "status"]


def test_the_overview_leaves_out_what_the_user_may_not_read(workspace):
	workspace.frappe.readable = False
	assert workspace.overview() == {
		"requests_pending": None,
		"advances_pending": None,
		"employees_active": None,
		"latest_payroll_month": None,
	}
	assert not workspace.frappe.calls


def test_the_payroll_list_has_counts_by_status(workspace):
	workspace.frappe.rows = [{"status": "Paid", "n": 3}]
	answer = workspace.payroll_list()
	assert answer["by_status"] == {"Paid": 3}
	assert workspace.frappe.calls[0][1]["fields"] == list(workspace.PAYROLL_FIELDS)


def test_every_method_refuses_a_user_without_an_hr_role(workspace):
	assert set(workspace.SPACE_ROLES) == {"HR Manager", "HR User", "VET HR Viewer"}
	workspace.frappe.space_user = False
	for method in (
		workspace.overview,
		workspace.request_list,
		workspace.payroll_list,
		workspace.employee_list,
	):
		with pytest.raises(PermissionError):
			method()
	assert len(workspace.frappe.gated) == 4
	assert not workspace.frappe.calls


def _requests(workspace, roles):
	workspace.frappe.roles = roles
	workspace.frappe.rows = [
		{"name": "VHR-1", "request_type": "Nghỉ Ốm đau (Bản thân)", "is_health": 1},
		{"name": "VHR-2", "request_type": "Nghỉ phép năm", "is_health": 0},
	]
	return workspace.request_list()


def test_a_health_request_shows_its_type_to_hr_only(workspace):
	viewer = _requests(workspace, ["VET HR Viewer"])
	assert [row["request_type"] for row in viewer] == [None, "Nghỉ phép năm"]
	assert all("is_health" not in row for row in viewer)
	hr = _requests(workspace, ["HR Manager"])
	assert [row["request_type"] for row in hr] == ["Nghỉ Ốm đau (Bản thân)", "Nghỉ phép năm"]
	assert all("is_health" not in row for row in hr)
