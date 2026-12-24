"""Pure checks of the employee portal (`vet_hrm.portal`): no method takes an Employee or a time, every read is filtered on
the session user's own Employee, an account without one (a left employee included) reads and punches nothing, and the
punch refuses what it must before it writes. `frappe` is replaced by a recorder, so these run without a site; the
refusals of the office (200 m) and the stored certificate are checked on a real site in `vet_hrm/tests/test_portal.py`."""

import ast
import importlib
import inspect
import sys
import types
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

OWN = "EMP-0001"
NOW = datetime(2027, 1, 4, 9, 30, 0)
SOURCE = Path(__file__).parents[1] / "vet_hrm"


class _Row(dict):
	__getattr__ = dict.get  # like frappe._dict: a missing key is None


_LEAVE_TYPE = types.SimpleNamespace(
	name="Nghỉ phép (≤ 3 ngày)",
	disabled=0,
	target_doctype="Leave Application",
	leave_type="Phép năm",
	counts_as_workday=0,
	cong_per_shift=None,
	may_use_annual_leave=0,
)


class _Frappe(types.ModuleType):
	class ValidationError(Exception):
		pass

	class PermissionError(Exception):
		pass

	def __init__(self):
		super().__init__("frappe")
		self.calls = []
		self.lookups = []
		self.locked = []
		self.types = {"Nghỉ phép (≤ 3 ngày)": _LEAVE_TYPE}
		self.rows = {}
		self.inserted = []
		self.at_office = False
		self.marked = []
		self.consent = "v1"
		self.status = "Active"
		self.relieving = None
		self.opened = True
		self.insert_error = None
		self.saturdays = lambda start, end: [
			day
			for day in (start + timedelta(days=n) for n in range((end - start).days + 1))
			if day.weekday() == 5
		]
		self.session = types.SimpleNamespace(user="own@example.test")
		self.local = types.SimpleNamespace(response_headers={})
		self.db = types.SimpleNamespace(
			get_value=self._get_value,
			set_value=lambda *args, **kwargs: self.marked.append(args),
			get_single_value=lambda doctype, field: int(self.opened),
			sql=self.sql,
		)

	def whitelist(self, **kwargs):
		def decorate(function):
			function.whitelisted_methods = kwargs["methods"]
			return function

		return decorate

	def _(self, text):
		return text

	def throw(self, message, exc=None):
		raise (exc or self.ValidationError)(message)

	def get_meta(self, doctype):
		return types.SimpleNamespace(has_field=lambda field: True)

	def _get_value(self, doctype, name, field=None, as_dict=False, for_update=False):
		self.lookups.append((doctype, name))
		if for_update:
			self.locked.append((doctype, name))
		if doctype == "VET Request Type":
			return self.types.get(name)
		if doctype == "VET Checkin Consent":
			return self.consent
		if doctype == "Employee":
			return (self.status, self.relieving) if isinstance(field, list) else self.status
		if doctype == "Employee Checkin":
			return _Row(time=NOW, log_type="IN", custom_vet_location_ok=1, custom_vet_distance_m=33)
		return None

	def _read(self, doctype, kwargs):
		self.calls.append((doctype, kwargs))
		rows = [_Row(row) for row in self.rows.get(doctype, [])]
		if kwargs.get("as_list"):
			return [tuple(row[field] for field in kwargs["fields"]) for row in rows]
		return [row[kwargs["pluck"]] for row in rows] if kwargs.get("pluck") else rows

	def sql(self, query, values, as_dict=False):
		assert query.rstrip().endswith("for update") and values[0] == OWN
		self.locked.append(("Employee Checkin", values[0]))
		rows = sorted(self.rows.get("Employee Checkin", []), key=lambda row: row["time"], reverse=True)
		return [_Row(row) for row in rows[:1]]

	def get_list(self, doctype, **kwargs):
		return self._read(doctype, kwargs)

	def get_all(self, doctype, **kwargs):
		return self._read(doctype, kwargs)

	def get_doc(self, values):
		fake = self

		class Doc(_Row):
			name = "CHK-1"

			def insert(self):
				if fake.insert_error:
					raise fake.insert_error
				fake.inserted.append(dict(self))
				return self

		return Doc(values)


def _install(monkeypatch, name, module):
	monkeypatch.setitem(sys.modules, name, module)
	parent, _, child = name.rpartition(".")
	if parent.startswith("vet_hrm") and parent in sys.modules:
		monkeypatch.setattr(sys.modules[parent], child, module, raising=False)


@pytest.fixture
def portal(monkeypatch):
	fake = _Frappe()
	fake.employee = OWN
	utils = types.ModuleType("frappe.utils")
	utils.flt = lambda value, *_: float(value or 0)
	utils.cint = lambda value: int(value or 0)
	utils.nowdate = lambda: str(NOW.date())
	utils.now_datetime = lambda: NOW
	utils.getdate = lambda value: (
		value.date()
		if isinstance(value, datetime)
		else date.fromisoformat(value)
		if isinstance(value, str)
		else value
	)
	utils.get_datetime = lambda value: value if isinstance(value, datetime) else datetime.fromisoformat(value)
	fake.utils = utils
	logged = types.ModuleType("frappe.core.doctype.access_log.access_log")
	logged.make_access_log = lambda **kwargs: None
	identity = types.ModuleType("vet_hrm.identity")
	identity.employee_of = lambda user: fake.employee
	checkin = types.ModuleType("vet_hrm.checkin")
	checkin.CONSENT, checkin.NOTICE_VERSION, checkin.NOTICE, checkin.MOBILE = (
		"VET Checkin Consent",
		"v1",
		"notice",
		"allow_employee_checkin_from_mobile_app",
	)
	checkin.ingress_problems = lambda: []
	checkin.BY_NETWORK = "custom_vet_office_network"
	checkin.on_office_network = lambda: fake.at_office
	checkin.refuse_past_last_day = lambda: fake.throw("past the last day", fake.PermissionError)
	workday = types.ModuleType("vet_hrm.attendance.workday")
	workday.DOCTYPE = "VET Monthly Workday"
	workday.settings = lambda: (_ for _ in ()).throw(ValueError("no rule in force"))
	fake.employment = (date(2025, 1, 1), None)
	workday.employment_dates = lambda employee: fake.employment
	service = types.ModuleType("vet_hrm.requests.self_service")
	service.MAX_ROWS = 200
	service.leave_figures = lambda employee, day=None: {
		"Phép năm": {"remaining_leaves": 5.5},
		"Nghỉ bù": {
			"total_leaves": 3,
			"leaves_taken": 1,
			"leaves_pending_approval": 0.5,
			"remaining_leaves": 2,
		},
	}
	service.annual_left = lambda employee, figures=None: 5.5
	api = types.ModuleType("vet_hrm.requests.api")
	api._holidays = lambda employee, start, end: set()
	limiter = types.ModuleType("frappe.rate_limiter")

	def rate_limit(**kwargs):
		def decorate(function):
			function.rate_limited = kwargs
			return function

		return decorate

	limiter.rate_limit = rate_limit
	guards = types.ModuleType("vet_hrm.requests.guards")
	guards.work_saturdays = lambda employee, leave_type, start, end: fake.saturdays(start, end)
	guards.refuse_annual_leave = lambda *args, **kwargs: None  # tested on a bench
	late = types.ModuleType("vet_hrm.late_early_leave")
	late.DAY = 0.25
	stubs = {
		"frappe": fake,
		"frappe.utils": utils,
		"frappe.rate_limiter": limiter,
		"frappe.core": types.ModuleType("frappe.core"),
		"frappe.core.doctype": types.ModuleType("frappe.core.doctype"),
		"frappe.core.doctype.access_log": types.ModuleType("frappe.core.doctype.access_log"),
		"frappe.core.doctype.access_log.access_log": logged,
		"vet_hrm.identity": identity,
		"vet_hrm.checkin": checkin,
		"vet_hrm.attendance.workday": workday,
		"vet_hrm.requests.self_service": service,
		"vet_hrm.requests.api": api,
		"vet_hrm.requests.guards": guards,
		"vet_hrm.late_early_leave": late,
	}
	import vet_hrm

	for name, module in stubs.items():
		_install(monkeypatch, name, module)
	for name in ("vet_hrm.self_2026", "vet_hrm.errors", "vet_hrm.confirm", "vet_hrm.portal"):
		monkeypatch.delitem(sys.modules, name, raising=False)
	for name in ("self_2026", "errors", "confirm", "portal"):
		monkeypatch.delattr(vet_hrm, name, raising=False)
	module = importlib.import_module("vet_hrm.portal")
	fake.workday_settings = workday
	yield module, fake
	for name in ("vet_hrm.self_2026", "vet_hrm.errors", "vet_hrm.confirm", "vet_hrm.portal"):
		sys.modules.pop(name, None)


def _whitelisted(module) -> dict:
	return {
		name: function
		for name, function in vars(module).items()
		if inspect.isfunction(function) and hasattr(function, "whitelisted_methods")
	}


def test_no_my_method_of_any_module_takes_an_employee_or_a_time():
	"""Read from the source, so a method added to any module is checked without being imported."""
	found = []
	for path in SOURCE.rglob("*.py"):
		if "tests" in path.parts:
			continue
		for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
			if isinstance(node, ast.FunctionDef) and node.name.startswith("my_"):
				arguments = {arg.arg for arg in node.args.args + node.args.kwonlyargs}
				assert not arguments & {"employee", "employee_name", "user", "time", "log_type"}, (
					path,
					node.name,
				)
				found.append(node.name)
	assert {"my_home", "my_punch", "my_workday", "my_leave", "my_request_preview", "my_requests"} <= set(
		found
	)


def test_every_method_names_its_verb_and_only_the_punch_writes(portal):
	module, _ = portal
	methods = _whitelisted(module)
	assert set(methods) == {"my_home", "my_punch", "my_workday", "my_leave", "my_request_preview"}
	for name, method in methods.items():
		assert method.whitelisted_methods == (["POST"] if name == "my_punch" else ["GET"]), name


def test_the_punch_takes_a_position_and_nothing_else(portal):
	module, _ = portal
	assert list(inspect.signature(module.my_punch).parameters) == ["latitude", "longitude"]


def _call(module, name):
	arguments = {
		"my_workday": ["2027-01"],
		"my_punch": [10.0, 100.0],
		"my_request_preview": ["Nghỉ phép (≤ 3 ngày)", "2027-01-04 00:00:00", "2027-01-04 23:59:59"],
	}
	return getattr(module, name)(*arguments.get(name, []))


def test_no_answer_is_cached(portal):
	module, fake = portal
	fake.rows = {"Employee Checkin": []}
	for name in ("my_home", "my_workday", "my_leave", "my_request_preview"):
		fake.local.response_headers.clear()
		_call(module, name)
		assert fake.local.response_headers["Cache-Control"] == "private, no-store", name
	fake.employee = None
	for name in ("my_home", "my_workday", "my_leave", "my_request_preview", "my_punch"):
		fake.local.response_headers.clear()
		try:
			_call(module, name)
		except fake.PermissionError:
			pass
		assert fake.local.response_headers["Cache-Control"] == "private, no-store", name


def test_an_account_without_an_employee_reads_and_writes_nothing(portal):
	module, fake = portal
	fake.employee = None  # a left employee has none either (`identity.employee_of`)
	fake.rows = {"Employee Checkin": [{"time": NOW}], "VET Monthly Workday": [{"month": "2027-01"}]}
	for name in ("my_home", "my_workday", "my_leave", "my_request_preview"):
		assert _call(module, name)["employee"] is False, name
	with pytest.raises(fake.PermissionError):
		module.my_punch(10.0, 100.0)
	assert fake.calls == [] and fake.lookups == [] and fake.inserted == []


def test_the_other_leave_types_are_listed_also_without_an_annual_allocation(portal):
	module, fake = portal
	fake.rows = {"Leave Allocation": []}
	answer = module.my_leave()
	assert answer["balance"] is None
	assert answer["others"] == [
		{"leave_type": "Nghỉ bù", "total": 3.0, "taken": 1.0, "pending": 0.5, "remaining": 2.0}
	]


def test_a_past_year_of_leave_is_read_as_of_its_last_day(portal, monkeypatch):
	module, fake = portal
	fake.rows = {"Leave Allocation": []}
	asked = []
	monkeypatch.setattr(
		module, "leave_figures", lambda employee, day=None: asked.append((employee, day)) or {}
	)
	answer = module.my_leave(year=2026)
	assert asked == [(OWN, "2026-12-31")]
	assert (answer["year"], answer["years"]) == (2026, [2026])
	allocations = [kwargs["filters"] for doctype, kwargs in fake.calls if doctype == "Leave Allocation"]
	assert allocations[-1]["to_date"] == [">=", date(2026, 12, 31)]
	assert module.my_leave()["year"] == NOW.year and asked[-1] == (OWN, str(NOW.date()))


def test_a_past_year_shows_its_own_balance_and_how_its_ledger_ended(portal, monkeypatch):
	module, fake = portal
	fake.status = "2020-01-01"  # the one Employee value the double returns: here the joining date
	row = {"from_date": "2026-12-31", "to_date": "2026-12-31", "transaction_type": "Leave Allocation"}
	fake.rows = {
		"Leave Allocation": [
			{
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"unused_leaves": 2,
				"new_leaves_allocated": 12,
				"total_leaves_allocated": 14,
			}
		],
		"Leave Ledger Entry": [
			{**row, "leaves": -3, "is_expired": 1, "is_carry_forward": 0},
			{**row, "leaves": -1, "is_expired": 1, "is_carry_forward": 1},
		],
	}
	monkeypatch.setattr(
		module, "leave_figures", lambda employee, day=None: {"Phép năm": {"remaining_leaves": 3}}
	)
	answer = module.my_leave(year=2026)
	assert answer["balance"]["left"] == 3  # not today's 5.5
	assert [entry["kind"] for entry in answer["ledger"]] == ["closed", "expired"]


def test_a_year_out_of_range_is_refused(portal):
	module, fake = portal
	for year in (1999, 2101):
		with pytest.raises(fake.ValidationError):
			module.my_leave(year=year)


def test_every_read_of_a_person_is_filtered_on_the_own_employee(portal):
	module, fake = portal
	fake.rows = {
		"Employee Checkin": [{"time": NOW, "log_type": "IN", "custom_vet_location_ok": 1}],
		"VET Monthly Workday": [{"month": "2027-01"}],
		"Leave Allocation": [],
	}
	for name in ("my_home", "my_workday", "my_leave"):
		_call(module, name)
	person_records = {"Employee Checkin", "VET Monthly Workday", "VET HR Request", "VET Salary Advance"}
	assert person_records <= {doctype for doctype, _ in fake.calls}
	for doctype, kwargs in fake.calls:
		if doctype not in person_records:
			continue
		filters = kwargs["filters"]
		if isinstance(filters, list):  # a list of triples: ["employee", "=", OWN] and the day's bounds
			assert ["employee", "=", OWN] in filters, doctype
		else:
			assert filters["employee"] == OWN, doctype
	# What is read by name or by a pair of keys: the own consent and status, the own month.
	for doctype, key in fake.lookups:
		assert key == OWN or (isinstance(key, dict) and key["employee"] == OWN), (doctype, key)


def test_the_month_is_year_month(portal):
	module, _ = portal
	for bad in ("2027-13", "2027", "20270101", "2027-1", "'; drop"):
		with pytest.raises(Exception, match="YYYY-MM"):
			module.my_workday(bad)


@pytest.mark.parametrize("consent", [None, "v0"], ids=["never agreed", "agreed to an earlier notice"])
def test_the_punch_is_refused_without_consent_before_anything_is_written(portal, consent):
	module, fake = portal
	fake.consent = consent
	with pytest.raises(fake.PermissionError):
		module.my_punch(10.0, 100.0)
	assert fake.inserted == []


def test_the_punch_is_refused_for_an_employee_who_is_not_active(portal):
	module, fake = portal
	fake.status = "Left"
	with pytest.raises(fake.PermissionError):
		module.my_punch(10.0, 100.0)
	assert fake.inserted == []


@pytest.mark.parametrize(
	("last_day", "allowed"),
	[(date(2027, 1, 3), False), (date(2027, 1, 4), True), (date(2027, 1, 5), True)],
	ids=["left yesterday", "last working day", "leaves tomorrow"],
)
def test_the_punch_ends_with_the_last_working_day_while_the_profile_is_still_active(
	portal, monkeypatch, last_day, allowed
):
	module, fake = portal
	monkeypatch.setattr(module, "now_datetime", lambda: datetime(2027, 1, 4, 8, 30))
	fake.relieving = last_day
	assert module.my_home()["checkin"]["active"] is allowed
	if allowed:
		module.my_punch(10.0, 100.0)
	else:
		with pytest.raises(fake.PermissionError, match="past the last day"):
			module.my_punch(10.0, 100.0)
	assert module.my_home()["checkin"]["past_last_day"] is not allowed
	assert bool(fake.inserted) is allowed


def test_the_punch_is_refused_while_punching_is_closed(portal, monkeypatch):
	module, fake = portal
	monkeypatch.setattr(sys.modules["vet_hrm.checkin"], "ingress_problems", lambda: ["no office"])
	with pytest.raises(fake.PermissionError):
		module.my_punch(10.0, 100.0)
	fake.opened = False
	monkeypatch.setattr(sys.modules["vet_hrm.checkin"], "ingress_problems", lambda: [])
	with pytest.raises(fake.PermissionError):
		module.my_punch(10.0, 100.0)
	assert fake.inserted == []


@pytest.mark.parametrize(
	"position", [(float("nan"), 100.0), (91.0, 100.0), (10.0, 181.0), (0.0, 0.0), (float("inf"), 1.0)]
)
def test_a_position_that_is_not_one_is_refused(portal, position):
	module, fake = portal
	with pytest.raises(fake.ValidationError):
		module.my_punch(*position)
	assert fake.inserted == []


def test_the_office_network_needs_no_position_and_marks_the_punch(portal):
	module, fake = portal
	fake.at_office = True
	[fence] = module.vet_contract.CHECKIN_LOCATION["geofences"]
	for sent in ((), (1.0, 1.0)):  # a position that was sent is not looked at
		answer = module.my_punch(*sent)
		assert (fake.inserted[-1]["latitude"], fake.inserted[-1]["longitude"]) == (fence["lat"], fence["lng"])
		assert fake.marked[-1] == ("Employee Checkin", "CHK-1", "custom_vet_office_network", 1)
		assert answer["office_network"] is True


def test_another_network_needs_a_position_and_marks_nothing(portal):
	module, fake = portal
	with pytest.raises(fake.ValidationError):
		module.my_punch()
	assert fake.inserted == []
	assert module.my_punch(10.0, 100.0)["office_network"] is False
	assert fake.marked == []


def test_the_office_network_opens_nothing_else(portal):
	module, fake = portal
	fake.at_office, fake.consent = True, None
	with pytest.raises(fake.PermissionError):
		module.my_punch()
	assert fake.inserted == [] and fake.marked == []


def test_a_double_tap_is_refused_and_the_way_follows_the_last_punch(portal):
	module, fake = portal
	fake.rows = {"Employee Checkin": [{"time": datetime(2027, 1, 4, 9, 29, 30), "log_type": "IN"}]}
	with pytest.raises(fake.ValidationError):
		module.my_punch(10.0, 100.0)
	assert fake.inserted == []
	fake.rows = {"Employee Checkin": [{"time": datetime(2027, 1, 4, 8, 0, 0), "log_type": "IN"}]}
	module.my_punch(10.0, 100.0)
	assert fake.inserted[-1]["log_type"] == "OUT"
	fake.rows = {"Employee Checkin": []}
	module.my_punch(10.0, 100.0)
	assert fake.inserted[-1]["log_type"] == "IN"


def test_the_stored_punch_is_the_own_employee_at_the_server_time(portal):
	module, fake = portal
	module.my_punch(10.0, 100.0)
	[row] = fake.inserted
	assert (row["employee"], row["time"], row["latitude"], row["longitude"]) == (OWN, NOW, 10.0, 100.0)
	assert set(row) == {"doctype", "employee", "log_type", "time", "latitude", "longitude"}


def test_a_failure_of_the_save_carries_no_message_and_no_chained_error(portal):
	module, fake = portal

	fake.insert_error = RuntimeError("position 10.0, 100.0 of EMP-0001")
	with pytest.raises(Exception) as caught:
		module.my_punch(10.0, 100.0)
	assert "100.0" not in str(caught.value)
	assert caught.value.__suppress_context__ is True and type(caught.value).__name__ == "VetHrmError"


def test_the_request_preview_counts_the_workdays_and_the_leave_it_would_take(portal):
	module, _ = portal
	# Monday 2027-01-04 to Wednesday 2027-01-06: three working days.
	answer = module.my_request_preview(
		"Nghỉ phép (≤ 3 ngày)", "2027-01-04 00:00:00", "2027-01-06 23:59:59", "Cả ngày"
	)
	assert (answer["cong"], answer["leave_days"]) == (3.0, 3.0)
	# A Sunday adds nothing.
	answer = module.my_request_preview(
		"Nghỉ phép (≤ 3 ngày)", "2027-01-03 00:00:00", "2027-01-04 23:59:59", "Cả ngày"
	)
	assert (answer["cong"], answer["leave_days"]) == (1.0, 1.0)


def test_the_request_preview_adds_no_workday_outside_the_employment_dates_and_tells_the_leave_taken(portal):
	module, fake = portal
	fake.types["Giải trình công"] = types.SimpleNamespace(
		name="Giải trình công",
		disabled=0,
		target_doctype="VET HR Request",
		leave_type=None,
		counts_as_workday=1,
		cong_per_shift=None,
		may_use_annual_leave=0,
	)
	fake.types["Đi trễ"] = types.SimpleNamespace(
		name="Đi trễ",
		disabled=0,
		target_doctype="VET HR Request",
		leave_type=None,
		counts_as_workday=0,
		cong_per_shift=None,
		may_use_annual_leave=1,
	)

	def preview(kind, first=4, last=6, annual=None):
		answer = module.my_request_preview(
			kind, f"2027-01-{first:02d} 00:00:00", f"2027-01-{last:02d} 23:59:59", "Cả ngày", annual
		)
		return answer["cong"], answer["leave_days"], answer.get("outside_days")

	leave = "Nghỉ phép (≤ 3 ngày)"
	# Monday to Wednesday. The last day of employment counts, the day after it does not; the same for the first day.
	fake.employment = (date(2025, 1, 1), date(2027, 1, 5))
	assert preview(leave) == (2.0, 3.0, 1)
	assert preview("Giải trình công") == (2.0, 0.0, 1)
	fake.employment = (date(2027, 1, 5), None)
	assert preview(leave) == (2.0, 3.0, 1)
	assert preview("Đi trễ", 5, 5, 1) == (0.0, 0.25, 0)
	for dates in ((date(2025, 1, 1), date(2027, 1, 3)), (date(2027, 1, 7), None)):
		fake.employment = dates
		assert preview(leave) == (0.0, 3.0, 3)
		assert preview("Giải trình công") == (0.0, 0.0, 3)
		assert preview("Đi trễ", 5, 5, 1) == (0.0, 0.25, 1)
	# A Sunday of employment is a plain 0, not a request outside the dates.
	fake.employment = (date(2025, 1, 1), None)
	assert preview(leave, 3, 3) == (0.0, 0.0, 0)


def test_the_punch_reads_the_last_punch_under_a_lock_on_the_own_employee(portal):
	module, fake = portal
	module.my_punch(10.0, 100.0)
	assert ("Employee", OWN) in fake.locked
	assert any(doctype == "Employee Checkin" for doctype, _ in fake.locked)


def test_the_leave_a_range_takes_follows_the_filing_not_the_workday_credit(portal):
	module, _ = portal
	# Saturday 2027-01-09 to Saturday 2027-01-16: six working days and two Saturdays. Filing makes the first Saturday a
	# half day and hrms takes the second whole (6.5 days), then the ledger gives half a day back for it: 6.0 days, the
	# Base's count (a Saturday is half a day).
	answer = module.my_request_preview(
		"Nghỉ phép (≤ 3 ngày)", "2027-01-09 00:00:00", "2027-01-16 23:59:59", "Cả ngày"
	)
	assert (answer["cong"], answer["leave_days"]) == (6.0, 6.0)


def test_the_preview_refuses_what_filing_refuses(portal):
	module, fake = portal
	with pytest.raises(fake.ValidationError, match="nửa ngày"):
		module.my_request_preview(
			"Nghỉ phép (≤ 3 ngày)", "2027-01-04 00:00:00", "2027-01-05 23:59:59", "Sáng"
		)
	with pytest.raises(fake.ValidationError, match="phép năm"):
		module.my_request_preview(
			"Nghỉ phép (≤ 3 ngày)",
			"2027-01-04 00:00:00",
			"2027-01-04 23:59:59",
			"Cả ngày",
			uses_annual_leave=1,
		)
	with pytest.raises(fake.ValidationError, match="không hợp lệ"):
		module.my_request_preview("Nghỉ phép (≤ 3 ngày)", "not a time", "2027-01-04 23:59:59")


def test_the_punch_is_rate_limited_per_user_and_nothing_else_is(portal):
	module, _ = portal
	assert module.my_punch.rate_limited == {
		"limit": module.PUNCHES_PER_MINUTE,
		"seconds": 60,
		"ip_based": False,
		"user_based": True,
	}
	assert module.PUNCHES_PER_MINUTE <= 10
	for name, function in _whitelisted(module).items():
		assert hasattr(function, "rate_limited") == (name == "my_punch"), name


def test_the_way_of_a_punch_is_the_engines_and_the_card_asks_again_when_it_changes(portal, monkeypatch):
	module, fake = portal
	engine_way = lambda moment, settings: "OUT" if moment.hour >= 11 else "IN"  # noqa: E731
	monkeypatch.setattr(module.engine, "way_of", engine_way)
	monkeypatch.setattr(module.engine, "check_of", lambda moment, location_ok, settings: ("Sáng", "on_time"))
	monkeypatch.setattr(module.engine, "no_credit_window", lambda moment, settings: None)
	fake.workday_settings.settings = lambda: object()
	# At 09:30 the engine reads a punch as in until 11:00; the day's last punch (an in) does not decide the way.
	fake.rows = {"Employee Checkin": [{"time": datetime(2027, 1, 4, 8, 0, 0), "log_type": "IN"}]}
	card = module.my_home()["checkin"]
	assert (card["way"], card["refresh_at"]) == ("IN", "2027-01-04 11:00:00")
	module.my_punch(10.0, 100.0)
	assert fake.inserted[-1]["log_type"] == "IN"
	# The day ends the way: no change before midnight means the card asks again at midnight, for the next day.
	monkeypatch.setattr(module.engine, "way_of", lambda moment, settings: "IN")
	assert module.my_home()["checkin"]["refresh_at"] == "2027-01-05 00:00:00"


def test_the_card_names_the_no_credit_window_and_asks_again_when_it_opens_and_ends(portal, monkeypatch):
	module, fake = portal
	monkeypatch.setattr(module.engine, "way_of", lambda moment, settings: "IN")  # an arrival all morning
	in_window = lambda moment, settings: (  # noqa: E731
		("Sáng", 480, 570) if (8, 1) <= (moment.hour, moment.minute) < (9, 30) else None
	)
	monkeypatch.setattr(module.engine, "no_credit_window", in_window)
	monkeypatch.setattr(
		module.engine, "check_of", lambda moment, location_ok, settings: ("Sáng", "no_credit")
	)
	fake.workday_settings.settings = lambda: object()
	monkeypatch.setattr(module, "now_datetime", lambda: datetime(2027, 1, 4, 8, 30))
	card = module.my_home()["checkin"]
	assert card["no_credit"] == {"session": "Sáng", "last_in": "08:00", "out_from": "09:30"}
	assert (card["way"], card["refresh_at"]) == ("IN", "2027-01-04 09:30:00")
	monkeypatch.setattr(module, "now_datetime", lambda: datetime(2027, 1, 4, 7, 45))
	card = module.my_home()["checkin"]
	assert (card["no_credit"], card["refresh_at"]) == (None, "2027-01-04 08:01:00")
	# A Sunday earns nothing whatever the punch: no warning.
	monkeypatch.setattr(module, "now_datetime", lambda: datetime(2027, 1, 3, 8, 30))
	assert module.my_home()["checkin"]["no_credit"] is None
	monkeypatch.setattr(module, "now_datetime", lambda: datetime(2027, 1, 4, 8, 30))
	# Someone who already punched on time in the session loses nothing by a later tap: no warning for them.
	monkeypatch.setattr(module, "now_datetime", lambda: datetime(2027, 1, 4, 8, 30))
	fake.rows = {"Employee Checkin": [{"time": datetime(2027, 1, 4, 7, 20), "log_type": "IN"}]}
	monkeypatch.setattr(module.engine, "check_of", lambda moment, location_ok, settings: ("Sáng", "on_time"))
	assert module.my_home()["checkin"]["no_credit"] is None
	# A first punch that was itself in the window does not save it.
	monkeypatch.setattr(
		module.engine, "check_of", lambda moment, location_ok, settings: ("Sáng", "no_credit")
	)
	assert module.my_home()["checkin"]["no_credit"]["session"] == "Sáng"
	# A punch is told the same verdict.
	assert module.my_punch(10.0, 100.0)["verdict"] == "no_credit"


def test_the_card_says_when_the_employee_is_not_active(portal):
	module, fake = portal
	assert module.my_home()["checkin"]["active"] is True
	fake.status = "Suspended"
	card = module.my_home()["checkin"]
	assert (card["active"], card["past_last_day"]) == (False, False)


def test_the_payslip_card_keeps_the_2026_history_until_the_erp_payroll_publishes_a_slip(portal):
	module, fake = portal
	fake.rows = {"VET Lark Payslip": [{"month": "2026-11-01"}]}
	cards = module.my_home()["cards"]
	assert cards["payslip"] == {"count": 1, "latest": "2026-11"}
	assert cards["workdays"]["total"] is None  # no record yet, which is not 0 workdays
	# A slip of a month that is not published changes nothing (the double applies no filter, so it starts in 2026).
	fake.rows["Salary Slip"] = [{"custom_vn_payroll_month": "2027-01", "start_date": "2026-11-01"}]
	assert module.my_home()["cards"]["payslip"] == {"count": 1, "latest": "2026-11"}


def test_the_payslip_card_counts_the_published_erp_slips(portal):
	module, fake = portal
	fake.rows = {
		"VET Lark Payslip": [{"month": "2026-11-01"}],
		"Salary Slip": [{"custom_vn_payroll_month": "2027-01", "start_date": "2027-01-01"}],
	}
	fake.rows["VET Payroll Month"] = [{"name": "2027-01", "status": "Published"}]
	assert module.my_home()["cards"]["payslip"] == {"count": 1, "latest": "2027-01"}
	slips = [kwargs for doctype, kwargs in fake.calls if doctype == "Salary Slip" and "fields" in kwargs]
	# Months only: the card reads no amount.
	assert all(kwargs["fields"] == ["custom_vn_payroll_month"] for kwargs in slips)
	assert all(kwargs["filters"]["employee"] == OWN for kwargs in slips)
