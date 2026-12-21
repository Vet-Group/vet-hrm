"""Pure checks of the own-data methods of 2026 (`vet_hrm.self_2026`): none takes an Employee, every query is filtered on the
session user's own Employee, an account without one reads nothing, and no personal or approval field is selected.
`frappe` is replaced by a recorder, so these run without a site; the same rules run on a real site in
`vet_hrm/tests/test_self_2026.py`."""

import importlib
import inspect
import sys
import types

import pytest

from vet_hrm import access_fields

OWN = "EMP-0001"


class _Row(dict):
	__getattr__ = dict.get  # like frappe._dict: a missing key is None


class _Frappe(types.ModuleType):
	class ValidationError(Exception):
		pass

	def __init__(self):
		super().__init__("frappe")
		self.calls = []
		self.logs = []
		self.rows = {}
		self.has_flag = True
		self.session = types.SimpleNamespace(user="own@example.test")
		self.local = types.SimpleNamespace(response_headers={})
		self.db = types.SimpleNamespace(
			get_value=lambda doctype, filters: f"{filters['employee']}-{filters['month']}"
		)

	def whitelist(self, **kwargs):
		def decorate(function):
			function.whitelisted_methods = kwargs["methods"]
			return function

		return decorate

	def _(self, text):
		return text

	def throw(self, message, exc=Exception):
		raise exc(message)

	def get_meta(self, doctype):
		return types.SimpleNamespace(has_field=lambda field: self.has_flag)

	def _read(self, doctype, kwargs):
		self.calls.append((doctype, kwargs))
		rows = [_Row(row) for row in self.rows.get(doctype, [])]
		return [row[kwargs["pluck"]] for row in rows] if kwargs.get("pluck") else rows

	def get_list(self, doctype, **kwargs):
		return self._read(doctype, kwargs)

	def get_all(self, doctype, **kwargs):
		return self._read(doctype, kwargs)


@pytest.fixture
def own(monkeypatch):
	fake = _Frappe()
	fake.employee = OWN
	utils = types.ModuleType("frappe.utils")
	utils.flt = lambda value, *_: float(value or 0)
	utils.nowdate = lambda: "2026-12-21"
	fake.utils = utils
	logged = types.ModuleType("frappe.core.doctype.access_log.access_log")
	logged.make_access_log = lambda **kwargs: fake.logs.append(kwargs)
	leave = types.ModuleType("hrms.hr.doctype.leave_application.leave_application")
	leave.get_leave_details = lambda employee, date: {
		"leave_allocation": {"Phép năm": {"total_leaves": 12, "leaves_taken": 6.5, "remaining_leaves": 5.5}},
		"leave_approver": "someone@example.test",
	}
	identity = types.ModuleType("vet_hrm.identity")
	identity.employee_of = lambda user: fake.employee
	modules = {
		"frappe": fake,
		"frappe.utils": utils,
		"frappe.core": types.ModuleType("frappe.core"),
		"frappe.core.doctype": types.ModuleType("frappe.core.doctype"),
		"frappe.core.doctype.access_log": types.ModuleType("frappe.core.doctype.access_log"),
		"frappe.core.doctype.access_log.access_log": logged,
		"hrms": types.ModuleType("hrms"),
		"hrms.hr": types.ModuleType("hrms.hr"),
		"hrms.hr.doctype": types.ModuleType("hrms.hr.doctype"),
		"hrms.hr.doctype.leave_application": types.ModuleType("hrms.hr.doctype.leave_application"),
		"hrms.hr.doctype.leave_application.leave_application": leave,
		"vet_hrm.identity": identity,
	}
	for name, module in modules.items():
		monkeypatch.setitem(sys.modules, name, module)
	monkeypatch.delitem(sys.modules, "vet_hrm.self_2026", raising=False)
	module = importlib.import_module("vet_hrm.self_2026")
	module.frappe = fake
	yield module, fake
	sys.modules.pop("vet_hrm.self_2026", None)


METHODS = ("workdays", "workday_month", "requests_and_leave", "payslips")


def _call(module, name):
	return getattr(module, name)(*(["2026-03"] if name == "workday_month" else []))


def test_every_method_reads_and_takes_no_employee(own):
	module, _ = own
	for name in METHODS:
		method = getattr(module, name)
		assert method.whitelisted_methods == ["GET"]
		assert set(inspect.signature(method).parameters) <= {"month"}


def test_no_answer_is_cached(own):
	module, fake = own
	for name in METHODS:
		fake.local.response_headers.clear()
		_call(module, name)
		assert fake.local.response_headers["Cache-Control"] == "private, no-store", name
	fake.employee = None
	for name in METHODS:  # an answer without an Employee is not cached either
		fake.local.response_headers.clear()
		_call(module, name)
		assert fake.local.response_headers["Cache-Control"] == "private, no-store", name


def test_a_failure_carries_no_message_and_no_chained_error(own, monkeypatch):
	module, fake = own

	def fail(doctype, kwargs):
		raise RuntimeError("amount 98765.5 of EMP-0001")

	monkeypatch.setattr(fake, "_read", fail)
	for name in METHODS:
		with pytest.raises(Exception) as caught:
			_call(module, name)
		error = caught.value
		assert "98765" not in str(error), name
		assert error.__suppress_context__ is True and type(error).__name__ == "VetHrmError", name


def test_an_account_without_an_employee_reads_nothing(own):
	module, fake = own
	fake.employee = None
	fake.rows = {
		"VET Monthly Workday": [{"name": "X"}],
		"VET Lark Payslip": [{"name": "X", "month": "2026-01-01"}],
	}
	for name in METHODS:
		answer = _call(module, name)
		assert answer["employee"] is False
		assert not answer.get("rows") and not answer.get("months") and not answer.get("requests")
	assert fake.calls == [] and fake.logs == []


def test_every_query_on_a_record_of_a_person_is_filtered_on_the_own_employee(own):
	module, fake = own
	fake.rows = {
		"VET Monthly Workday": [
			{
				"name": "WD-1",
				"month": "2026-03",
				"month_total": 1,
				"day_total": 1,
				"punch_total": 1,
				"holiday_credit": 0,
				"locked": 0,
				"blocked": 0,
				"unverified_checkins": 0,
			}
		],
		"VET Lark Payslip": [{"name": "VLP-1", "month": "2026-03-01"}],
		"Salary Slip": [],
	}
	for name in METHODS:
		_call(module, name)
	person_records = {
		"VET Monthly Workday",
		"VET HR Request",
		"Leave Application",
		"VET Lark Payslip",
		"Salary Slip",
	}
	queried = {doctype for doctype, _ in fake.calls}
	assert person_records <= queried
	for doctype, kwargs in fake.calls:
		if doctype in person_records:
			assert kwargs["filters"]["employee"] == OWN, doctype
		else:  # a child table: only the rows of a parent that passed the filter above
			assert "parent" in kwargs["filters"], doctype


def test_the_month_is_one_of_2026(own):
	module, _ = own
	for bad in ("", "2027-01", "2026-13", "2026-1", "2026-03-01", "x"):
		with pytest.raises(_Frappe.ValidationError):
			module.workday_month(bad)
	assert module.workday_month("2026-12")["found"] is False


def test_no_personal_note_or_approval_field_is_selected(own):
	module, fake = own
	for name in ("workdays", "workday_month", "requests_and_leave"):
		_call(module, name)
	personal = {field for levels in access_fields.FIELDS.get("Employee", {}).values() for field in levels} | {
		"reason",
		"decision_note",
		"description",
		"current_approver",
		"decided_by",
		"override_cong",
		"sunday_cong",
	}
	selected = {field for _, kwargs in fake.calls for field in kwargs.get("fields", [])}
	assert selected
	assert not selected & personal


def test_the_erp_side_is_not_ready_without_the_field_of_the_parallel_run(own):
	module, fake = own
	fake.has_flag = False
	fake.rows = {"VET Lark Payslip": [{"name": "VLP-1", "month": "2026-03-01"}]}
	answer = module.payslips()
	assert answer["erp_ready"] is False
	assert [row["month"] for row in answer["months"]] == ["2026-03"]
	assert "Salary Slip" not in {doctype for doctype, _ in fake.calls}


def test_the_two_payslips_of_a_month_are_side_by_side_and_each_read_is_logged(own):
	module, fake = own
	fake.rows = {
		"VET Lark Payslip": [{"name": "VLP-1", "month": "2026-03-01"}],
		"VET Lark Payslip Line": [
			{"parent": "VLP-1", "source": "41", "line": "4F_THỰC NHẬN 3 (final)", "value": 1500.0},
		],
		"Salary Slip": [
			{
				"name": "SS-1",
				"start_date": "2026-03-01",
				"end_date": "2026-03-31",
				"payment_days": 22,
				"gross_pay": 2000,
				"total_deduction": 400,
				"net_pay": 1600,
			},
			{
				"name": "SS-2",
				"start_date": "2026-02-01",
				"end_date": "2026-02-28",
				"payment_days": 20,
				"gross_pay": 1,
				"total_deduction": 0,
				"net_pay": 1,
			},
		],
		"Salary Detail": [
			{"parent": "SS-1", "parentfield": "earnings", "salary_component": "Base", "amount": 2000},
			{"parent": "SS-1", "parentfield": "deductions", "salary_component": "Insurance", "amount": 400},
			{
				"parent": "SS-1",
				"parentfield": "deductions",
				"salary_component": "Employer share",
				"amount": 300,
				"do_not_include_in_total": 1,
			},
		],
	}
	answer = module.payslips()
	assert answer["erp_ready"] is True
	assert [row["month"] for row in answer["months"]] == ["2026-03", "2026-02"]
	march, february = answer["months"]
	assert march["lark"]["paid"] == 1500.0
	assert march["erp"][0]["net"] == 1600.0
	assert march["erp"][0]["earnings"] == [{"label": "Base", "amount": 2000.0}]
	assert march["erp"][0]["deductions"] == [{"label": "Insurance", "amount": 400.0}]
	assert march["erp"][0]["memo"] == [{"label": "Employer share", "amount": 300.0}]
	assert february["lark"] is None and len(february["erp"]) == 1
	assert [(log["doctype"], log["document"]) for log in fake.logs] == [
		("VET Lark Payslip", OWN),
		("Salary Slip", OWN),
	]


def test_a_payslip_read_with_nothing_to_show_writes_no_log(own):
	module, fake = own
	assert module.payslips()["months"] == []
	assert fake.logs == []


def test_the_leave_balance_is_the_own_allocation_only(own):
	module, _ = own
	answer = module.requests_and_leave()
	assert answer["balances"] == [
		{"leave_type": "Phép năm", "total": 12.0, "taken": 6.5, "pending": 0.0, "remaining": 5.5}
	]
	assert "someone@example.test" not in str(answer)


def test_a_leave_a_request_already_shows_is_not_listed_twice(own):
	module, fake = own
	fake.rows = {
		"VET HR Request": [
			{
				"name": "VHR-1",
				"request_type": "Nghỉ phép",
				"session": None,
				"start_at": "2026-05-04 00:00:00",
				"end_at": "2026-05-04 23:59:59",
				"status": "Approved",
				"waiting_on": None,
				"leave_application": "HR-LAP-1",
			}
		],
		"Leave Application": [
			{
				"name": "HR-LAP-1",
				"leave_type": "Phép năm",
				"from_date": "2026-05-04",
				"to_date": "2026-05-04",
				"total_leave_days": 1,
				"half_day": 0,
				"status": "Approved",
			},
			{
				"name": "HR-LAP-2",
				"leave_type": "Phép năm",
				"from_date": "2026-06-01",
				"to_date": "2026-06-02",
				"total_leave_days": 2,
				"half_day": 0,
				"status": "Approved",
			},
		],
	}
	answer = module.requests_and_leave()
	assert [row["name"] for row in answer["requests"]] == ["VHR-1"]
	assert [row["from_date"] for row in answer["leaves"]] == ["2026-06-01"]
