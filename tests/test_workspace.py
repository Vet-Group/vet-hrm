"""Pure checks of the HR space of the Workspace: what its read methods ask for, and that none of it is pay or personal.

`frappe` is replaced by a recorder, so these run without a site.
"""

import importlib
import sys
import types
from datetime import date, datetime, timedelta

import pytest

from vet_hrm import access_fields

NOW = datetime(2026, 12, 19, 15, 30)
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
		self.utils = types.SimpleNamespace(now_datetime=lambda: NOW)
		self.list_ends = {}  # company -> the last day of its Holiday List; one not named here has a list for ever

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
		return self.rows(kwargs) if callable(self.rows) else self.rows

	def throw(self, message, exc=Exception):
		raise exc(message)


@pytest.fixture
def workspace(monkeypatch):
	fake = _Frappe()
	monkeypatch.setitem(sys.modules, "frappe", fake)
	monkeypatch.delitem(sys.modules, "vet_hrm.workspace", raising=False)
	module = importlib.import_module("vet_hrm.workspace")
	workday = types.SimpleNamespace(
		holiday_gaps=lambda people, start, end: [who for who in people if fake.list_ends.get(who, end) < end]
	)
	monkeypatch.setattr(importlib.import_module("vet_hrm.attendance"), "workday", workday, raising=False)
	module.frappe = fake
	yield module
	sys.modules.pop("vet_hrm.workspace", None)


def _listed(module):
	return {
		*module.REQUEST_FIELDS,
		*module.ABSENCE_FIELDS,
		*module.PAYROLL_FIELDS,
		*module.EMPLOYEE_FIELDS,
		*module.PROBATION_FIELDS,
		*module.CONTRACT_FIELDS,
		*module.JOINER_FIELDS,
	}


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
	for name in (
		"overview",
		"request_list",
		"request_summary",
		"absences",
		"upcoming",
		"payroll_list",
		"employee_list",
	):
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
		workspace.upcoming,
	):
		with pytest.raises(PermissionError):
			method()
	assert len(workspace.frappe.gated) == 5
	assert not workspace.frappe.calls


def _requests(workspace, roles):
	workspace.frappe.roles = roles
	workspace.frappe.rows = [
		{
			"name": "VHR-1",
			"request_type": "Nghỉ Ốm đau (Bản thân)",
			"is_health": 1,
			"status": "Draft",
			"creation": NOW,
		},
		{
			"name": "VHR-2",
			"request_type": "Nghỉ phép năm",
			"is_health": 0,
			"status": "Draft",
			"creation": NOW,
		},
	]
	return workspace.request_list()


def test_a_health_request_shows_its_type_to_hr_only(workspace):
	viewer = _requests(workspace, ["VET HR Viewer"])
	assert [row["request_type"] for row in viewer] == [None, "Nghỉ phép năm"]
	assert all("is_health" not in row for row in viewer)
	hr = _requests(workspace, ["HR Manager"])
	assert [row["request_type"] for row in hr] == ["Nghỉ Ốm đau (Bản thân)", "Nghỉ phép năm"]
	assert all("is_health" not in row for row in hr)


def test_a_request_list_row_says_how_long_a_pending_request_waited(workspace):
	workspace.frappe.rows = [
		{"status": "Pending", "creation": NOW - timedelta(days=3), "is_health": 0},
		{"status": "Pending", "creation": NOW - timedelta(days=3, minutes=1), "is_health": 0},
		{"status": "Pending", "creation": NOW - timedelta(hours=5), "is_health": 0},
		{"status": "Approved", "creation": NOW - timedelta(days=30), "is_health": 0},
	]
	rows = workspace.request_list()
	assert [(row["waiting_days"], row["overdue"]) for row in rows] == [
		(3, False),
		(3, True),
		(0, False),
		(None, False),
	]
	assert all("creation" not in row for row in rows)


def test_a_designer_overtime_row_lists_items_and_quantities_only(workspace):
	workspace.frappe.rows = [
		{
			"name": "VHR-1",
			"request_type": "Tăng ca thiết kế",
			"status": "Draft",
			"creation": NOW,
			"is_health": 0,
		}
	]
	workspace.frappe.get_all = lambda doctype, **kwargs: [
		{"parent": "VHR-1", "item": "Banner", "quantity": 2, "unit_price": 5}
	]
	assert workspace.request_list()[0]["items"] == [{"item": "Banner", "quantity": 2}]


def _summary(workspace, roles):
	workspace.frappe.roles = roles

	def rows(kwargs):
		if kwargs.get("group_by") == "status":
			return [{"status": "Pending", "n": 4}, {"status": "Draft", "n": 1}]
		if kwargs.get("group_by") == "request_type, is_health":
			return [
				{"request_type": "Nghỉ Ốm đau (Bản thân)", "is_health": 1, "n": 2},
				{"request_type": "Nghỉ Thai sản (Lao động nữ)", "is_health": 1, "n": 1},
				{"request_type": "Nghỉ phép năm", "is_health": 0, "n": 2},
				{"request_type": "Tăng ca", "is_health": 0, "n": 5},
			]
		if kwargs.get("order_by") == "creation asc":
			return [{"creation": NOW - timedelta(days=6, hours=2)}]
		return [{"n": 3}]

	workspace.frappe.rows = rows
	return workspace.request_summary()


def test_the_summary_counts_every_status_with_one_grouped_query(workspace):
	_summary(workspace, ["HR User"])
	answer = workspace.request_summary()
	assert answer["by_status"] == {"Pending": 4, "Draft": 1}
	doctype, kwargs = workspace.frappe.calls[0]
	assert doctype == "VET HR Request"
	assert kwargs["group_by"] == "status"
	assert "filters" not in kwargs


def test_the_summary_folds_health_types_into_one_private_bucket_for_non_hr(workspace):
	viewer = _summary(workspace, ["VET HR Viewer"])
	assert viewer["pending_by_type"] == [
		{"request_type": "Tăng ca", "n": 5},
		{"request_type": None, "n": 3},
		{"request_type": "Nghỉ phép năm", "n": 2},
	]
	hr = _summary(workspace, ["HR Manager"])
	assert {row["request_type"] for row in hr["pending_by_type"]} >= {
		"Nghỉ Ốm đau (Bản thân)",
		"Nghỉ Thai sản (Lao động nữ)",
	}
	assert None not in {row["request_type"] for row in hr["pending_by_type"]}


def test_the_summary_counts_pending_requests_older_than_the_limit_and_the_oldest(workspace):
	answer = _summary(workspace, ["HR User"])
	assert answer["overdue_days"] == 3
	assert answer["pending_overdue"] == 3
	assert answer["oldest_pending_days"] == 6
	overdue = next(
		kwargs
		for _, kwargs in workspace.frappe.calls
		if ["creation", "<", NOW - timedelta(days=3)] in kwargs.get("filters", [])
	)
	assert ["status", "=", "Pending"] in overdue["filters"]
	workspace.frappe.rows = []
	empty = workspace.request_summary()
	assert empty["pending_overdue"] == 0
	assert empty["oldest_pending_days"] is None


def test_the_absences_are_approved_leave_types_that_touch_today_or_the_next_seven_days(workspace):
	workspace.absences()
	doctype, kwargs = workspace.frappe.calls[-1]
	assert doctype == "VET HR Request"
	assert ["status", "=", "Approved"] in kwargs["filters"]
	assert ["end_at", ">=", datetime(2026, 12, 19)] in kwargs["filters"]
	assert ["start_at", "<", datetime(2026, 12, 27)] in kwargs["filters"]
	assert kwargs["limit_page_length"] == workspace.ABSENCE_LIMIT
	assert kwargs["fields"] == [*workspace.ABSENCE_FIELDS, "is_health"]
	types_in = next(f for f in kwargs["filters"] if f[0] == "request_type")[2]
	assert types_in == list(workspace.ABSENCE_TYPES)


def test_only_a_type_with_a_leave_type_is_an_absence(workspace):
	assert "Nghỉ phép (≤ 3 ngày)" in workspace.ABSENCE_TYPES
	assert "Nghỉ Ốm đau (Bản thân)" in workspace.ABSENCE_TYPES
	for not_away in ("Tăng ca", "Làm việc từ xa / tại nhà", "Nghỉ đi công tác", "Nghỉ việc", "Đi trễ"):
		assert not_away not in workspace.ABSENCE_TYPES


def test_the_absences_split_today_from_the_coming_days_and_hide_health_types(workspace):
	workspace.frappe.roles = ["VET HR Viewer"]
	workspace.frappe.rows = [
		{
			"name": "A",
			"request_type": "Nghỉ Ốm đau (Bản thân)",
			"is_health": 1,
			"start_at": NOW - timedelta(days=1),
		},
		{
			"name": "B",
			"request_type": "Nghỉ phép (≤ 3 ngày)",
			"is_health": 0,
			"start_at": datetime(2026, 12, 19, 8),
		},
		{
			"name": "C",
			"request_type": "Nghỉ phép (≤ 3 ngày)",
			"is_health": 0,
			"start_at": datetime(2026, 12, 20),
		},
	]
	answer = workspace.absences()
	assert [row["name"] for row in answer["today"]] == ["A", "B"]
	assert [row["name"] for row in answer["upcoming"]] == ["C"]
	assert answer["today"][0]["request_type"] is None
	assert answer["today"][1]["request_type"] == "Nghỉ phép (≤ 3 ngày)"
	assert all("is_health" not in row for rows in answer.values() for row in rows)
	workspace.frappe.roles = ["HR User"]
	workspace.frappe.rows = [
		{
			"name": "A",
			"request_type": "Nghỉ Ốm đau (Bản thân)",
			"is_health": 1,
			"start_at": NOW - timedelta(days=1),
		}
	]
	assert workspace.absences()["today"][0]["request_type"] == "Nghỉ Ốm đau (Bản thân)"


def _employee(name, **dates):
	return {"name": name, "employee_name": name, "department": "Kho", "status": "Active", **dates}


def _matches(row, filters):
	for field, op, value in filters:
		have = row.get(field)
		if op == "is":
			ok = not have if value == "not set" else bool(have)
		elif have is None:
			ok = False
		else:
			ok = {"=": have == value, ">=": have >= value, "<=": have <= value}[op]
		if not ok:
			return False
	return True


def _upcoming(workspace, employees):
	"""The answer of `upcoming` over `employees`, with `get_list` applying the filters it was given."""
	workspace.frappe.rows = lambda kwargs: [
		{field: row.get(field) for field in kwargs["fields"]}
		for row in sorted(
			employees, key=lambda r: r.get(kwargs.get("order_by", "name").split()[0]) or date.max
		)
		if "order_by" in kwargs and _matches(row, kwargs["filters"])
	]
	return workspace.upcoming()


def test_the_probation_window_is_today_to_thirty_days_and_skips_a_confirmed_probation(workspace):
	today = NOW.date()
	answer = _upcoming(
		workspace,
		[
			_employee("today", scheduled_confirmation_date=today),
			_employee("edge", scheduled_confirmation_date=today + timedelta(days=30)),
			_employee("late", scheduled_confirmation_date=today + timedelta(days=31)),
			_employee("past", scheduled_confirmation_date=today - timedelta(days=1)),
			_employee("done", scheduled_confirmation_date=today, final_confirmation_date=today),
			_employee("left", scheduled_confirmation_date=today, status="Left"),
			_employee("none"),
		],
	)
	assert [(row["name"], row["days"]) for row in answer["probation"]] == [("today", 0), ("edge", 30)]
	assert answer["probation"][0] == {
		"name": "today",
		"employee_name": "today",
		"department": "Kho",
		"date": today,
		"days": 0,
	}


def test_the_contract_window_is_today_to_forty_five_days(workspace):
	today = NOW.date()
	answer = _upcoming(
		workspace,
		[
			_employee("b", contract_end_date=today + timedelta(days=45)),
			_employee("a", contract_end_date=today),
			_employee("late", contract_end_date=today + timedelta(days=46)),
			_employee("past", contract_end_date=today - timedelta(days=1)),
		],
	)
	assert [(row["name"], row["days"]) for row in answer["contract"]] == [("a", 0), ("b", 45)]


@pytest.mark.parametrize(
	("today", "last_day", "year"),
	[
		(date(2026, 11, 30), date(2026, 12, 31), None),
		(date(2026, 12, 1), date(2026, 12, 31), 2027),
		(date(2026, 12, 1), date(2027, 12, 31), None),
		(date(2027, 1, 2), date(2026, 12, 31), 2027),
		(date(2027, 1, 2), date(2027, 12, 31), None),
	],
	ids=["November", "December", "December with a list", "still none in January", "January with a list"],
)
def test_from_december_the_next_year_without_a_holiday_list_is_named(workspace, today, last_day, year):
	workspace.frappe.list_ends["VET"] = last_day
	workspace.frappe.utils.now_datetime = lambda: datetime(today.year, today.month, today.day, 9)
	workspace.frappe.rows = lambda kwargs: [{"company": "VET"}] if kwargs["fields"] == ["company"] else []
	assert workspace.upcoming()["holiday_year"] == year


def test_the_joiners_are_this_month_and_the_next_fourteen_days(workspace):
	answer = _upcoming(
		workspace,
		[
			_employee("first", date_of_joining=date(2026, 12, 1)),
			_employee("last month", date_of_joining=date(2026, 11, 30)),
			_employee("soon", date_of_joining=date(2027, 1, 2)),
			_employee("too far", date_of_joining=date(2027, 1, 3)),
		],
	)
	assert [(row["name"], row["days"]) for row in answer["joiners"]] == [("first", -18), ("soon", 14)]


def test_the_upcoming_lists_read_only_their_fields_and_are_capped(workspace):
	workspace.frappe.rows = []
	assert workspace.upcoming() == {"probation": [], "contract": [], "joiners": [], "holiday_year": None}
	assert len(workspace.frappe.calls) == 4
	for doctype, kwargs in workspace.frappe.calls:
		assert doctype == "Employee"
		assert ["status", "=", "Active"] in kwargs["filters"]
		assert kwargs["limit_page_length"] == workspace.UPCOMING_LIMIT
	assert [kwargs["fields"] for _, kwargs in workspace.frappe.calls] == [
		list(workspace.PROBATION_FIELDS),
		list(workspace.CONTRACT_FIELDS),
		list(workspace.JOINER_FIELDS),
		["company"],
	]
	assert not {"date_of_birth", "birthday"} & _listed(workspace)


def test_pending_requests_come_oldest_first_and_a_page_more_is_read_on_asking(workspace):
	workspace.request_list(status="Pending")
	kwargs = workspace.frappe.calls[-1][1]
	assert (kwargs["order_by"], kwargs["limit_page_length"]) == ("creation asc, name asc", 50)
	workspace.request_list(status="Approved", pages=3)
	kwargs = workspace.frappe.calls[-1][1]
	assert (kwargs["order_by"], kwargs["limit_page_length"]) == ("creation desc, name desc", 150)
	workspace.request_list(pages=10**9)
	assert workspace.frappe.calls[-1][1]["limit_page_length"] == 50 * workspace.MAX_PAGES


def test_the_employee_list_says_how_many_match_with_the_same_filters(workspace):
	workspace.frappe.rows = lambda kwargs: [{"n": 230}] if kwargs["fields"][0] != "name" else []
	assert workspace.employee_list(search="Mau") == {"rows": [], "total": 230}
	(_, listed), (_, counted) = workspace.frappe.calls[-2:]
	assert counted["filters"] == listed["filters"]
