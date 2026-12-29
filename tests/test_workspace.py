"""Pure checks of the HR space of the Workspace: what its read methods ask for, and that none of it is pay or personal.

`frappe` is replaced by a recorder, so these run without a site.
"""

import importlib
import operator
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

	class PermissionError(Exception):
		pass

	def __init__(self):
		super().__init__("frappe")
		self.calls = []
		self.readable = True
		self.rows = []
		self.space_user = True
		self.gated = []
		self.roles = ["HR User"]
		self.session = types.SimpleNamespace(user="viewer@example.test")
		self.flags = {}
		self.utils = types.SimpleNamespace(now_datetime=lambda: NOW)
		self.contracts = []
		self.dependants = []
		self.logged = []
		# request type -> its health flag; `db.get_value` answers None for one that is not there
		self.health = {"Nghỉ phép năm": 0, "Tăng ca": 0, "Nghỉ Ốm đau (Bản thân)": 1}
		self.db = types.SimpleNamespace(get_value=lambda doctype, name, field: self.health.get(name))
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
		if doctype == "VET Employment Contract":
			return [dict(row) for row in self.contracts]
		return self.rows(kwargs) if callable(self.rows) else self.rows

	def get_all(self, doctype, **kwargs):
		self.calls.append((doctype, kwargs))
		assert doctype == "VET Employee Dependant"
		return [
			{field: row[field] for field in kwargs["fields"]}
			for row in self.dependants
			if _matches({"parenttype": "Employee", **row}, kwargs["filters"])
		]

	def log_error(self, title, message, defer_insert=False):
		self.logged.append((title, message, defer_insert))

	def throw(self, message, exc=Exception):
		raise exc(message)


@pytest.fixture
def workspace(monkeypatch):
	fake = _Frappe()
	monkeypatch.setitem(sys.modules, "frappe", fake)
	monkeypatch.delitem(sys.modules, "vet_hrm.workspace", raising=False)
	monkeypatch.delitem(sys.modules, "vet_hrm.requests.private", raising=False)
	module = importlib.import_module("vet_hrm.workspace")
	workday = types.SimpleNamespace(
		holiday_gaps=lambda people, start, end: [who for who in people if fake.list_ends.get(who, end) < end]
	)
	monkeypatch.setattr(importlib.import_module("vet_hrm.attendance"), "workday", workday, raising=False)
	leave_month = types.SimpleNamespace(to_check=lambda: {"errors": [], "year_closed": []})
	monkeypatch.setattr(importlib.import_module("vet_hrm"), "leave_month", leave_month, raising=False)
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
		*module.LEFT_FIELDS,
		*module.JOINER_FIELDS,
	}


def _secret_names():
	# `status` is secret on a slip only (it can be "Withheld"), and the next test keeps slips out of the module.
	return {
		name
		for doctype, levels in access_fields.FIELDS.items()
		for names in levels.values()
		for name in names
		if (doctype, name) != ("Salary Slip", "status")
	} | EXTRA_SECRET


def test_the_module_reads_no_salary_slip(workspace):
	with open(workspace.__file__, encoding="utf-8") as source:
		assert "Salary Slip" not in source.read()


def test_the_listed_fields_share_no_name_with_the_secret_fields(workspace):
	assert _listed(workspace).isdisjoint(_secret_names())
	assert _listed(workspace).isdisjoint(NEVER_LISTED)


def test_the_secret_fields_are_known(workspace):
	assert {"ctc", "bank_ac_no", "cell_number"} <= _secret_names()


def test_every_method_is_get_only(workspace):
	for name in (
		"today",
		"request_list",
		"request_summary",
		"request_filters",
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
	assert kwargs["fields"] == [*workspace.REQUEST_FIELDS, *workspace.BULK_FIELDS, "is_health"]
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


def test_the_payroll_list_has_counts_by_status(workspace):
	workspace.frappe.rows = [{"status": "Paid", "n": 3}]
	answer = workspace.payroll_list()
	assert answer["by_status"] == {"Paid": 3}
	assert workspace.frappe.calls[0][1]["fields"] == list(workspace.PAYROLL_FIELDS)


def test_every_method_refuses_a_user_without_an_hr_role(workspace):
	assert set(workspace.SPACE_ROLES) == {"HR Manager", "HR User", "VET HR Viewer"}
	workspace.frappe.space_user = False
	for method in (
		workspace.today,
		workspace.request_list,
		workspace.request_summary,
		workspace.request_filters,
		workspace.payroll_list,
		workspace.employee_list,
		workspace.upcoming,
	):
		with pytest.raises(PermissionError):
			method()
	assert len(workspace.frappe.gated) == 7
	assert not workspace.frappe.calls


def _requests(workspace, roles):
	workspace.frappe.roles = roles
	workspace.frappe.rows = [
		{
			"name": "VHR-1",
			"start_at": NOW - timedelta(days=1),
			"request_type": "Nghỉ Ốm đau (Bản thân)",
			"is_health": 1,
			"status": "Draft",
			"creation": NOW,
		},
		{
			"name": "VHR-2",
			"start_at": NOW - timedelta(days=2),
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


def test_the_hours_of_a_health_request_are_for_hr_only(workspace):
	start, end = datetime(2027, 1, 4, 7, 30), datetime(2027, 1, 4, 11, 30)
	for roles, shown in (
		(["VET HR Viewer"], (datetime(2027, 1, 4), datetime(2027, 1, 4, 23, 59, 59))),
		(["HR User"], (start, end)),
	):
		workspace.frappe.roles = roles
		workspace.frappe.rows = [
			{
				"name": "VHR-1",
				"status": "Draft",
				"creation": NOW,
				"is_health": 1,
				"start_at": start,
				"end_at": end,
			}
		]
		[row] = workspace.request_list()
		assert (row["start_at"], row["end_at"]) == shown


def test_a_request_list_row_says_how_long_a_pending_request_waited(workspace):
	workspace.frappe.rows = [
		{
			"name": f"VHR-{place}",
			"status": status,
			"creation": NOW - waited,
			"is_health": 0,
			"start_at": NOW - timedelta(days=place),
		}
		for place, (status, waited) in enumerate(
			(
				("Pending", timedelta(days=3)),
				("Pending", timedelta(days=3, minutes=1)),
				("Pending", timedelta(hours=5)),
				("Approved", timedelta(days=30)),
			)
		)
	]
	rows = workspace.request_list()
	assert [(row["waiting_days"], row["overdue"]) for row in rows] == [
		(3, False),
		(3, True),
		(0, False),
		(None, False),
	]
	assert all("creation" not in row for row in rows)


def test_what_marks_a_row_for_the_list_never_leaves_it(workspace):
	workspace.frappe.rows = [
		{
			"name": "VHR-1",
			"status": "Approved",
			"creation": NOW,
			"start_at": NOW,
			**dict.fromkeys(workspace.BULK_FIELDS, "x"),
		}
	]
	[row] = workspace.request_list()
	assert row["can_bulk"] is False
	assert not set(workspace.BULK_FIELDS) & set(row)


def test_a_designer_overtime_row_lists_items_and_quantities_only(workspace):
	workspace.frappe.rows = [
		{
			"name": "VHR-1",
			"request_type": "Tăng ca thiết kế",
			"status": "Draft",
			"creation": NOW,
			"start_at": NOW,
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
	assert kwargs["filters"] == []


def test_the_list_and_its_counts_take_the_same_filters(workspace):
	asked = {"request_type": "Tăng ca", "department": "Kho - V", "search": " 50%_A "}
	expected = [
		["request_type", "=", "Tăng ca"],
		["department", "=", "Kho - V"],
		["employee_name", "like", "%50\\%\\_A%"],
	]
	workspace.request_list(status="Pending", **asked)
	assert workspace.frappe.calls[-1][1]["filters"] == [["status", "=", "Pending"], *expected]
	workspace.frappe.calls.clear()
	workspace.request_summary(**asked)
	by_status, *pending = [kwargs["filters"] for _, kwargs in workspace.frappe.calls]
	assert by_status == expected
	assert len(pending) == 3
	assert all(filters[:4] == [["status", "=", "Pending"], *expected] for filters in pending)


def test_a_long_search_is_cut(workspace):
	workspace.request_list(search="a" * 500)
	assert workspace.frappe.calls[-1][1]["filters"] == [["employee_name", "like", f"%{'a' * 80}%"]]


def test_only_hr_may_filter_by_a_health_type(workspace):
	sick = "Nghỉ Ốm đau (Bản thân)"
	workspace.frappe.roles = ["VET HR Viewer"]
	for method in (workspace.request_list, workspace.request_summary):
		told = set()
		# A health type and one that does not exist are refused alike, before anything is read.
		for asked in (sick, "Nghỉ gì đó"):
			with pytest.raises(workspace.frappe.ValidationError) as refused:
				method(request_type=asked)
			told.add(str(refused.value))
		assert len(told) == 1
	assert not workspace.frappe.calls
	# A request that is private by its own flag stays out of a plain type's answer too.
	workspace.request_list(request_type="Tăng ca")
	assert ["is_health", "=", 0] in workspace.frappe.calls[-1][1]["filters"]
	workspace.frappe.roles = ["HR User"]
	workspace.request_list(request_type=sick)
	assert workspace.frappe.calls[-1][1]["filters"] == [["request_type", "=", sick]]


def test_only_hr_is_offered_the_health_types(workspace):
	asked = []
	workspace.frappe.get_all = lambda doctype, **kwargs: (
		asked.append((doctype, kwargs["filters"])) or ["Tăng ca"]
	)
	workspace.frappe.rows = [{"department": "Kho - V"}]
	for roles in (["VET HR Viewer"], ["HR User"]):
		workspace.frappe.roles = roles
		assert workspace.request_filters() == {"types": ["Tăng ca"], "departments": ["Kho - V"]}
	assert asked == [("VET Request Type", {"is_health": 0}), ("VET Request Type", {})]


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
	assert kwargs["limit_page_length"] == 0
	workspace.frappe.rows = [
		{"name": f"VHR-{n:03}", "request_type": "Any", "is_health": 0, "start_at": NOW}
		for n in range(150, 0, -1)
	]
	shown = [row["name"] for row in workspace.absences()["today"]]
	assert shown == [f"VHR-{n:03}" for n in range(1, workspace.ABSENCE_LIMIT + 1)]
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


OPERATORS = {
	"=": operator.eq,
	">=": operator.ge,
	"<=": operator.le,
	"<": operator.lt,
	"in": lambda have, value: have in value,
	"not in": lambda have, value: have not in value,
}


def _matches(row, filters):
	for field, op, value in filters:
		have = row.get(field)
		if op == "is":
			ok = not have if value == "not set" else bool(have)
		elif have is None:
			ok = op in ("<", "<=")  # Frappe reads an empty date as the earliest one
		else:
			ok = OPERATORS[op](have, value)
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
		if "group_by" not in kwargs and _matches(row, kwargs["filters"])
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


def _contract(employee, start, end, kind="Có thời hạn", document="Hợp đồng lao động"):
	"""A contract from `start` to `end` days from today."""
	today = NOW.date()
	return {
		"employee": employee,
		"contract_type": kind,
		"document_kind": document,
		"start_date": today + timedelta(days=start),
		"end_date": None if end is None else today + timedelta(days=end),
	}


def _contract_ends(workspace, *contracts, **values):
	workspace.frappe.contracts = list(contracts)
	people = sorted({row["employee"] for row in contracts})
	answer = _upcoming(workspace, [_employee(name, **values) for name in people])
	return [(row["name"], row["days"]) for row in answer["contract"]]


def test_the_contract_window_is_thirty_days_back_to_forty_five_ahead_soonest_first(workspace):
	ends = {"b": 45, "a": 0, "late": 46, "ended": -30, "long ended": -31}
	contracts = [_contract(name, -400, end) for name, end in ends.items()]
	assert _contract_ends(workspace, *contracts) == [("ended", -30), ("a", 0), ("b", 45)]
	assert workspace.upcoming()["contract"][1] == {
		"name": "a",
		"employee_name": "a",
		"department": "Kho",
		"date": NOW.date(),
		"days": 0,
	}
	assert _contract_ends(workspace, *contracts, status="Left") == []


@pytest.mark.parametrize(
	("newer", "shown"),
	[
		(("Có thời hạn", "Hợp đồng lao động", 300), False),
		(("Không thời hạn", "", None), False),
		(("Không thời hạn", "Hợp đồng lao động", 20), False),
		(("Có thời hạn", "Quyết định", 300), False),
		(("Có thời hạn", "Phụ lục hợp đồng", 300), True),
		(("Thay đổi mức đóng BHXH", "", None), True),
		(("Thay đổi chức vụ", "Quyết định", None), True),
		((None, "Quyết định", None), True),
		((None, None, None), False),
	],
)
def test_a_newer_contract_replaces_the_one_that_ends_and_an_addendum_does_not(workspace, newer, shown):
	kind, document, end = newer
	contracts = [_contract("a", -10, end, kind, document), _contract("a", -400, 20)]
	assert _contract_ends(workspace, *contracts) == ([("a", 20)] if shown else [])


def test_a_contract_signed_ahead_is_the_successor_and_an_older_one_hides_nothing(workspace):
	assert _contract_ends(workspace, _contract("a", -400, 20), _contract("a", 21, 386)) == []
	assert _contract_ends(workspace, _contract("a", -800, 40), _contract("a", -400, 20)) == [("a", 20)]


def test_a_fixed_term_contract_without_an_end_date_is_listed_after_the_dated_ones(workspace):
	contracts = [
		_contract("no end", -400, None),
		_contract("dated", -400, 20),
		_contract("open", -400, None, "Không thời hạn"),
		_contract("trial", -20, None, "Thử việc"),
		_contract("renewed", -400, None),
		_contract("renewed", -10, 300),
	]
	assert _contract_ends(workspace, *contracts) == [("dated", 20), ("no end", None), ("trial", None)]
	assert workspace.upcoming()["contract"][1]["date"] is None
	[work] = workspace._contract_work(NOW.date())
	assert (work["count"], work["no_end"], work["urgent"]) == (3, 2, True)


@pytest.mark.parametrize("follows", [("Không thời hạn", None), ("Có thời hạn", 300)])
def test_a_trial_gives_way_to_the_contract_of_the_same_start_date(workspace, follows):
	kind, end = follows
	trial, contract = _contract("a", -20, None, "Thử việc"), _contract("a", -20, end, kind)
	assert _contract_ends(workspace, trial, contract) == _contract_ends(workspace, contract, trial) == []


def test_who_works_without_any_contract_is_listed_the_longest_first(workspace):
	today = NOW.date()
	people = {"has one": -90, "addendum only": -60, "nothing": -30, "today": 0, "tomorrow": 1}
	employees = [_employee(name, date_of_joining=today + timedelta(days=d)) for name, d in people.items()]
	employees.append(_employee("left", date_of_joining=today - timedelta(days=90), status="Left"))
	employees.append(_employee("no joining date"))
	gone = {"date_of_joining": today - timedelta(days=90), "relieving_date": today - timedelta(days=5)}
	employees.append(_employee("past the last day", **gone))
	assert [row["name"] for row in _upcoming(workspace, employees)["no_contract"]] == [
		"has one",
		"addendum only",
		"nothing",
		"today",
	]
	workspace.frappe.contracts = [
		_contract("has one", -90, -40),  # it has ended, but it is a contract
		_contract("addendum only", -60, None, document="Phụ lục hợp đồng"),
	]
	rows = _upcoming(workspace, employees)["no_contract"]
	assert [(row["name"], row["days"]) for row in rows] == [
		("addendum only", -60),
		("nothing", -30),
		("today", 0),
	]


def test_who_may_not_read_contracts_gets_none_and_no_error(workspace):
	workspace.frappe.contracts = [_contract("a", -400, 20)]
	workspace.frappe.readable = False
	workspace.frappe.rows = []
	answer = workspace.upcoming()
	assert answer.pop("no_account") == []
	assert set(answer.values()) == {None}
	assert "VET Employment Contract" not in {doctype for doctype, _ in workspace.frappe.calls}


def test_the_contracts_shown_are_capped_after_the_replaced_ones_are_out(workspace):
	many = [_contract(f"{n:03d}", -400, 20) for n in range(workspace.UPCOMING_LIMIT + 5)]
	replaced = [
		_contract(f"r{n:03d}", start, end) for n in range(150) for start, end in ((-400, 5), (6, 300))
	]
	assert _contract_ends(workspace, *replaced, *many) == [
		(f"{n:03d}", 20) for n in range(workspace.UPCOMING_LIMIT)
	]


def test_who_is_past_the_last_working_day_and_still_active_is_listed(workspace):
	today = NOW.date()
	answer = _upcoming(
		workspace,
		[
			_employee("yesterday", relieving_date=today - timedelta(days=1)),
			_employee("today", relieving_date=today),
			_employee("tomorrow", relieving_date=today + timedelta(days=1)),
			_employee("long ago", relieving_date=today - timedelta(days=200)),
			_employee("left", relieving_date=today - timedelta(days=1), status="Left"),
			_employee("stays"),
		],
	)
	assert [(row["name"], row["days"]) for row in answer["left_active"]] == [
		("long ago", -200),
		("yesterday", -1),
	]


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
	workspace.frappe.rows = lambda kwargs: [{"company": "VET"}] if kwargs["fields"] == ["company"] else []
	assert workspace._holiday_year(today) == year
	work = workspace._holiday_work(today)
	assert [(entry["count"], entry["year"]) for entry in work] == ([(1, year)] if year else [])
	assert all(entry["urgent"] == (year == today.year) for entry in work)


def test_a_gap_in_the_last_days_of_this_year_does_not_hide_the_next_year(workspace):
	workspace.frappe.list_ends["VET"] = date(2026, 12, 30)
	workspace.frappe.rows = lambda kwargs: [{"company": "VET"}] if kwargs["fields"] == ["company"] else []
	for month, year in ((12, 2027), (11, 2026)):
		assert workspace._holiday_year(date(2026, month, 1)) == year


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


def test_only_hr_manager_reads_who_of_the_joiners_has_no_account(workspace):
	people = [
		_employee("new", date_of_joining=date(2026, 12, 20)),
		_employee("linked", date_of_joining=date(2026, 12, 21), user_id="linked@example.test"),
	]
	assert all("no_account" not in row for row in _upcoming(workspace, people)["joiners"])
	workspace.frappe.roles = ["HR Manager"]
	rows = _upcoming(workspace, people)["joiners"]
	assert [(row["name"], row["no_account"]) for row in rows] == [("new", True), ("linked", False)]
	assert all("user_id" not in row for row in rows)


def test_who_has_worked_since_before_this_month_without_an_account_is_listed_for_hr_manager(workspace):
	people = [
		_employee("old", date_of_joining=date(2026, 11, 30)),
		_employee("older", date_of_joining=date(2024, 3, 1)),
		_employee("this month", date_of_joining=date(2026, 12, 1)),
		_employee("linked", date_of_joining=date(2024, 3, 1), user_id="linked@example.test"),
		_employee("gone", date_of_joining=date(2024, 3, 1), relieving_date=date(2026, 12, 1)),
		_employee("left", date_of_joining=date(2024, 3, 1), status="Left"),
	]
	for role in ("HR User", "VET HR Viewer"):
		workspace.frappe.roles = [role]
		assert _upcoming(workspace, people)["no_account"] == []
	workspace.frappe.roles = ["HR Manager"]
	rows = _upcoming(workspace, people)["no_account"]
	assert [(row["name"], row["no_account"]) for row in rows] == [("older", True), ("old", True)]


def test_the_upcoming_lists_read_only_their_fields_and_are_capped(workspace):
	workspace.frappe.rows = []
	assert workspace.upcoming() == {
		"probation": [],
		"contract": [],
		"no_contract": [],
		"no_account": [],
		"left_active": [],
		"leave_check": [],
		"dependants": [],
		"joiners": [],
	}
	employees = [kwargs for doctype, kwargs in workspace.frappe.calls if doctype == "Employee"]
	for kwargs in employees:
		assert ["status", "=", "Active"] in kwargs["filters"]
		assert kwargs["limit_page_length"] == workspace.UPCOMING_LIMIT
	assert [kwargs["fields"] for kwargs in employees] == [
		list(workspace.PROBATION_FIELDS),
		list(workspace.LEFT_FIELDS),  # who `no_contract` leaves out
		list(workspace.JOINER_FIELDS),
		list(workspace.LEFT_FIELDS),
		list(workspace.JOINER_FIELDS),
	]
	*contracts, dependants = [call for call in workspace.frappe.calls if call[0] != "Employee"]
	assert (dependants[0], dependants[1]["fields"]) == (
		"VET Employee Dependant",
		["parent", "full_name", "registered_from", "registered_to"],
	)
	assert [(doctype, kwargs["fields"]) for doctype, kwargs in contracts] == [
		("VET Employment Contract", list(workspace.CONTRACT_FIELDS))
	] * 2
	assert not {"date_of_birth", "birthday"} & _listed(workspace)


def test_pending_requests_come_oldest_first_and_a_page_more_is_read_on_asking(workspace):
	workspace.request_list(status="Pending")
	kwargs = workspace.frappe.calls[-1][1]
	assert (kwargs["order_by"], kwargs["limit_page_length"]) == ("creation asc, name asc", 50)
	workspace.request_list(status="Approved", pages=3)
	kwargs = workspace.frappe.calls[-1][1]
	assert (kwargs["order_by"], kwargs["limit_page_length"]) == ("start_at desc, name desc", 150)
	workspace.request_list(pages=10**9)
	assert workspace.frappe.calls[-1][1]["limit_page_length"] == 50 * workspace.MAX_PAGES


def test_the_order_of_a_list_tells_nothing_of_the_hours_of_a_private_request(workspace):
	workspace.frappe.roles = ["HR Viewer"]

	def row(name, hour, health, day=19):
		return {
			"name": name,
			"status": "Approved",
			"creation": NOW,
			"request_type": "Any",
			"is_health": health,
			"start_at": datetime(2026, 12, day, hour),
			"end_at": datetime(2026, 12, day, hour + 1),
		}

	for hour in (7, 16):  # the private request is the first, then the last one of the day
		day = [row("A", 8, 0), row("B", hour, 1), row("C", 13, 0)]
		stored = sorted(
			[*day, row("D", 8, 0, day=18)], key=lambda r: (r["start_at"], r["name"]), reverse=True
		)

		def answer(kwargs, stored=stored):
			since = [value for field, sign, value in kwargs["filters"] if (field, sign) == ("start_at", ">=")]
			rows = [dict(r) for r in stored if not since or r["start_at"] >= since[0]]
			return rows[: kwargs["limit_page_length"] or None]

		workspace.frappe.rows = answer
		assert [r["name"] for r in workspace.request_list(limit=200)] == ["C", "B", "A", "D"], hour
		# A page that ends within the day holds the same requests whatever the hour is.
		assert [r["name"] for r in workspace.request_list(status="Approved", limit=2)] == ["C", "B"], hour
		# The day is read again with the same filters: no request of another status comes with it.
		again = workspace.frappe.calls[-1][1]
		assert again["limit_page_length"] == 0
		assert again["filters"] == [
			["status", "=", "Approved"],
			["start_at", ">=", datetime(2026, 12, 19)],
		]
		workspace.frappe.rows = [dict(r) for r in reversed(stored)]
		listed = workspace.absences()
		assert [r["name"] for r in [*listed["today"], *listed["upcoming"]]] == ["D", "A", "B", "C"], hour


def test_the_employee_list_says_how_many_match_with_the_same_filters(workspace):
	workspace.frappe.rows = lambda kwargs: [{"n": 230}] if kwargs["fields"][0] != "name" else []
	assert workspace.employee_list(search="Mau") == {"rows": [], "total": 230}
	(_, listed), (_, counted) = workspace.frappe.calls[-2:]
	assert counted["filters"] == listed["filters"]


def test_the_employee_list_names_the_direct_manager_and_not_the_record(workspace):
	def rows(kwargs):
		if kwargs["fields"][0] != "name":
			return [{"n": 2}]
		if kwargs["fields"] == ["name", "employee_name"]:
			assert kwargs["filters"] == [["name", "in", ["boss"]]]
			return [{"name": "boss", "employee_name": "Boss Mau"}]
		return [{"name": "a", "reports_to": "boss"}, {"name": "b", "reports_to": None}]

	workspace.frappe.rows = rows
	assert workspace.employee_list()["rows"] == [
		{"name": "a", "manager_name": "Boss Mau"},
		{"name": "b", "manager_name": None},
	]


def _dependant(employee, end, start=date(2026, 1, 1), name="Secret Child"):
	return {
		"parent": employee,
		"registered_from": start,
		"registered_to": end,
		"full_name": name,
		"birth_date": date(2020, 1, 1),
	}


def test_the_deductions_that_end_this_month_or_the_next_are_counted_by_person_and_day(workspace):
	workspace.frappe.dependants = [
		_dependant("a", date(2026, 12, 31)),
		_dependant("a", date(2026, 12, 31), name="Second Child"),
		_dependant("a", date(2027, 1, 31), name="Third Child"),
		_dependant("b", date(2026, 12, 1), name="Other Child"),
		_dependant("b", date(2026, 11, 30)),
		_dependant("b", date(2027, 2, 1)),
		_dependant("b", date(2026, 12, 31), start=None),  # counts in no month
		_dependant("b", None),
		_dependant("left", date(2026, 12, 31)),
	]
	rows = _upcoming(workspace, [_employee("a"), _employee("b"), _employee("left", status="Left")])[
		"dependants"
	]
	assert [(row["name"], row["date"], row["days"], row["count"]) for row in rows] == [
		("b", date(2026, 12, 1), -18, 1),
		("a", date(2026, 12, 31), 12, 2),
		("a", date(2027, 1, 31), 43, 1),
	]
	assert set(rows[0]) == {"name", "employee_name", "department", "date", "days", "count"}


@pytest.mark.parametrize(
	("start", "end", "name", "ends"),
	[
		(date(2027, 1, 1), None, " secret child ", 0),  # renewed without an end
		(date(2027, 1, 31), date(2027, 12, 31), "Secret Child", 0),  # the next month still counts
		(date(2027, 2, 1), None, "Secret Child", 1),  # January has no deduction
		(date(2027, 1, 1), None, "Second Child", 1),  # another dependant
		(date(2026, 1, 1), date(2026, 6, 30), "Secret Child", 1),  # an older row
	],
)
def test_a_deduction_that_a_next_row_goes_on_with_does_not_end(workspace, start, end, name, ends):
	workspace.frappe.dependants = [
		_dependant("a", date(2026, 12, 31)),
		_dependant("a", end, start=start, name=name),
	]
	assert len(_upcoming(workspace, [_employee("a")])["dependants"]) == ends


def test_only_hr_reads_that_a_deduction_ends(workspace):
	workspace.frappe.dependants = [_dependant("a", date(2026, 12, 31))]
	workspace.frappe.roles = ["VET HR Viewer"]
	assert _upcoming(workspace, [_employee("a")])["dependants"] is None
	assert "VET Employee Dependant" not in {doctype for doctype, _ in workspace.frappe.calls}


def _today(workspace, monkeypatch, **work):
	"""The answer of `today` for HR over made-up parts: name -> its entries, or the error it raises."""

	def part(found):
		def read(_day):
			if isinstance(found, Exception):
				raise found
			return found

		return read

	monkeypatch.setattr(workspace, "HR_WORK", {name: part(found) for name, found in work.items()})
	return workspace.today()


def test_the_work_of_today_puts_late_requests_then_the_urgent_then_the_rest_in_their_order(
	workspace, monkeypatch
):
	entry = workspace._work
	work = {
		"attendance": entry("attendance", 2),
		"left_active": entry("left_active", 1, True),
		"contract": entry("contract", 0, True),
		"probation": entry("probation", 3),
		"requests": entry("requests", 5, True),
		"advances": entry("advances", 1),
	}
	answer = _today(workspace, monkeypatch, **work)
	assert [row["key"] for row in answer["work"]] == [
		"requests",
		"left_active",
		"attendance",
		"probation",
		"advances",
	]
	work["requests"] = entry("requests", 5)
	answer = _today(workspace, monkeypatch, **work)
	assert [row["key"] for row in answer["work"]][-2:] == ["requests", "advances"]


@pytest.mark.parametrize(
	("kinds", "queued"),
	[
		([], None),
		(["blocked", "blocked"], None),  # the board holds those people alone: they are said once
		(["pending"], None),  # no person-day: the requests have their own entry
		(["blocked", "pending"], None),
		(["day", "day", "pending"], 0),
		(["blocked", "blocked", "day"], 2),
		(["absent"], 0),  # blank days have no entry of their own
		(["blocked", "absent"], 1),
	],
)
def test_the_queue_of_an_open_month_is_counted_as_the_board_counts_it(workspace, monkeypatch, kinds, queued):
	asked = []

	def queues_of(months):
		asked.extend(months)
		return {month: [{"kind": kind} for kind in kinds] for month in months}

	monkeypatch.setattr(
		importlib.import_module("vet_hrm.attendance"),
		"board",
		types.SimpleNamespace(queues_of=queues_of),
		raising=False,
	)
	blocked = kinds.count("blocked")
	month = NOW.date().isoformat()[:7]
	workspace.frappe.rows = [{"month": "2000-01", "n": blocked}, {"month": month, "n": blocked}]
	work = workspace._attendance_work(NOW.date())
	assert asked == ["2000-01", month]
	found = {(row["key"], row["month"]): row for row in work}
	for name, urgent in (("2000-01", True), (month, False)):
		assert found.get(("attendance", name), {}).get("count", 0) == blocked
		entry = found.get(("board_queue", name))
		if queued is None:
			assert entry is None
		else:
			assert (entry["count"], entry["unverified"], entry["urgent"]) == (len(kinds), queued, urgent)


def test_the_complaints_hr_has_not_closed_are_counted_alone(workspace):
	workspace.frappe.rows = [{"n": 3}]
	assert workspace._complaint_work(NOW.date()) == [{"key": "complaints", "count": 3, "urgent": False}]
	[(doctype, asked)] = workspace.frappe.calls
	assert doctype == "Employee Grievance"
	assert asked["filters"] == [["status", "in", ["Open", "Investigated"]]]
	assert asked["fields"] == [{"COUNT": "*", "as": "n"}]


def test_a_refused_part_is_left_out_and_a_broken_one_is_named_and_logged_without_its_message(
	workspace, monkeypatch
):
	answer = _today(
		workspace,
		monkeypatch,
		attendance=workspace.frappe.PermissionError("no"),
		pay=RuntimeError("net pay 12345678"),
		advances=workspace._work("advances", 1),
	)
	assert [row["key"] for row in answer["work"]] == ["advances"]
	assert answer["failed"] == ["pay"]
	[(title, message, deferred)] = workspace.frappe.logged
	assert title == "RuntimeError in the work of today: pay"
	assert "12345678" not in title + message
	assert deferred  # a GET request rolls back what it wrote


def test_a_viewer_is_told_of_the_requests_alone(workspace, monkeypatch):
	summary = {
		"by_status": {"Pending": 4},
		"pending_overdue": 1,
		"overdue_days": 3,
		"oldest_pending_days": 6,
	}
	monkeypatch.setattr(workspace, "request_summary", lambda: summary)
	workspace.frappe.roles = ["VET HR Viewer"]
	assert workspace.today() == {
		"work": [
			{
				"key": "requests",
				"count": 4,
				"urgent": True,
				"overdue": 1,
				"overdue_days": 3,
				"oldest_days": 6,
			}
		],
		"failed": [],
	}
	assert not workspace.frappe.calls
