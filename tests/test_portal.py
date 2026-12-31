"""Pure checks of the employee portal (`vet_hrm.portal`): no method takes an Employee or a time, every read is filtered on
the session user's own Employee, an account without one (a left employee included) reads and punches nothing, and the
punch refuses what it must before it writes. `frappe` is replaced by a recorder, so these run without a site; the
refusals of the office (200 m) and the stored certificate are checked on a real site in `vet_hrm/tests/test_portal.py`."""

import ast
import importlib
import inspect
import re
import sys
import types
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from vet_hrm.attendance import base_rules, day_plan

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
	_dict = _Row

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
	utils.strip_html = lambda text: re.sub("<[^>]+>", "", text)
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
	workday.DOCTYPE, workday.SETTINGS = "VET Monthly Workday", "VET HR Settings"
	workday.settings = lambda: (_ for _ in ()).throw(ValueError("no rule in force"))
	workday.LARK_COPY = "copy"
	workday.BlockedMonth = type("BlockedMonth", (Exception,), {})
	workday.is_locked = lambda month: fake.month_locked
	workday.month_inputs = lambda employee, month, start, end: {
		"punches": [],
		"requests": [],
		"holidays": [],
		"employed_from": start,
		"employed_to": end,
		"unpaid_holidays": frozenset(),
		**fake.inputs[employee],
	}
	fake.inputs, fake.month_locked = {OWN: {}}, False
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
	service.annual_left = lambda employee, figures=None, day=None: (figures or {}).get(
		"Phép năm", {"remaining_leaves": 5.5}
	)["remaining_leaves"]
	fake.closed_years = set()
	service._closed = lambda employee, day: day.year in fake.closed_years
	service._approved_not_posted = lambda doc, day: 0.0
	service.to_decide_count = lambda: 3
	fake.refusal, fake.asked, fake.parts = None, [], []
	service.if_filed = lambda *asked: (
		fake.asked.append(asked)
		or {"request_type": asked[1], "refusal": fake.refusal, "parts": list(fake.parts)}
	)
	# Refuses nothing: the refusals of filing are tested on a bench.
	service.leave_days_if_filed = lambda kind, employee, day, session, annual: (
		0.0 if not annual else 0.25 if kind.name == "Đi trễ" else 1.0 if session == "Cả ngày" else 0.5
	)
	api = types.ModuleType("vet_hrm.requests.api")
	api._holidays = lambda employee, start, end: set()
	team = types.ModuleType("vet_hrm.requests.team_calendar")
	team.team_size = lambda employee: 2
	limiter = types.ModuleType("frappe.rate_limiter")

	def rate_limit(**kwargs):
		def decorate(function):
			function.rate_limited = kwargs
			return function

		return decorate

	limiter.rate_limit = rate_limit
	guards = types.ModuleType("vet_hrm.requests.guards")
	guards.work_saturdays = lambda employee, leave_type, start, end: fake.saturdays(start, end)

	guards.NoAnnualLeave = type("NoAnnualLeave", (Exception,), {})
	notices = types.ModuleType("vet_hrm.notices")
	notices.PUNCH, notices.is_on = "punch_reminders", lambda switch: fake.reminded
	reminders = types.ModuleType("vet_hrm.reminders")
	fake.reminded, fake.stands, fake.gap, fake.quiet, fake.told = True, [], None, {}, []
	reminders.day_of = lambda employee, now: fake.stands
	reminders.staff = lambda day, employee: [employee] if fake.stands else []
	reminders.gap_before = lambda employee, day: fake.gap
	reminders.is_quiet = lambda employee, day: fake.quiet.get((employee, day), False)
	reminders.set_quiet = lambda employee, day, quiet: fake.quiet.update({(employee, day): quiet})
	reminders.punched = lambda *punch: fake.told.append(punch)
	late = types.ModuleType("vet_hrm.late_early_leave")
	late.DAY = 0.25
	leave_ledger = types.ModuleType("vet_hrm.leave_ledger")
	leave_ledger.PERIOD = "Leave Period"
	leave_ledger.DAY_FIELDS, leave_ledger.days_taken = (), lambda leave, first, last: 0.0  # tested on a bench
	fake.opened_years = {2027}
	leave_ledger.year_opened = lambda year: year in fake.opened_years
	days_off = types.ModuleType("vet_hrm.attendance.days_off")
	days_off.between = lambda employee, start, end: {}
	days_off.without_pay = lambda days: frozenset()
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
		"vet_hrm.attendance.days_off": days_off,
		"vet_hrm.requests.self_service": service,
		"vet_hrm.requests.team_calendar": team,
		"vet_hrm.requests.api": api,
		"vet_hrm.requests.guards": guards,
		"vet_hrm.late_early_leave": late,
		"vet_hrm.notices": notices,
		"vet_hrm.reminders": reminders,
		"vet_hrm.leave_ledger": leave_ledger,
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
	assert {
		"my_home",
		"my_punch",
		"my_workday",
		"my_day",
		"my_leave",
		"my_calendar",
		"my_reminders",
		"my_request_preview",
		"my_requests",
	} <= set(found)


def test_every_method_names_its_verb_and_only_the_punch_and_the_quiet_day_write(portal):
	module, _ = portal
	methods = _whitelisted(module)
	assert set(methods) == {
		"my_home",
		"my_punch",
		"my_reminders",
		"my_workday",
		"my_day",
		"my_leave",
		"my_calendar",
		"my_request_preview",
	}
	for name, method in methods.items():
		assert method.whitelisted_methods == (
			["POST"] if name in ("my_punch", "my_reminders") else ["GET"]
		), name


def test_the_punch_takes_a_position_and_nothing_else(portal):
	module, _ = portal
	assert list(inspect.signature(module.my_punch).parameters) == ["latitude", "longitude"]


def _call(module, name):
	arguments = {
		"my_workday": ["2027-01"],
		"my_day": ["2027-01-02"],
		"my_calendar": ["2027-01-01", "2027-01-31"],
		"my_punch": [10.0, 100.0],
		"my_reminders": [True],
		"my_request_preview": ["Nghỉ phép (≤ 3 ngày)", "2027-01-04 00:00:00", "2027-01-04 23:59:59"],
	}
	return getattr(module, name)(*arguments.get(name, []))


def test_no_answer_is_cached(portal):
	module, fake = portal
	fake.rows = {"Employee Checkin": []}
	for name in ("my_home", "my_workday", "my_day", "my_leave", "my_calendar", "my_request_preview"):
		fake.local.response_headers.clear()
		_call(module, name)
		assert fake.local.response_headers["Cache-Control"] == "private, no-store", name
	fake.employee = None
	for name in (
		"my_home",
		"my_workday",
		"my_day",
		"my_leave",
		"my_calendar",
		"my_request_preview",
		"my_punch",
		"my_reminders",
	):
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
	for name in ("my_home", "my_workday", "my_day", "my_leave", "my_calendar", "my_request_preview"):
		assert _call(module, name)["employee"] is False, name
	assert module.my_home()["to_decide"] == 3  # the board decides requests and has no Employee
	for name in ("my_punch", "my_reminders"):
		with pytest.raises(fake.PermissionError):
			_call(module, name)
	assert fake.calls == [] and fake.lookups == [] and fake.inserted == [] and fake.quiet == {}


def test_the_home_carries_the_punches_of_the_day_and_asks_again_when_one_changes(portal):
	module, fake = portal
	fake.rows = {"Employee Checkin": []}
	card = module.my_home()["checkin"]
	assert (card["steps"], card["gap"], card["reminders"]) == ([], None, None)
	step = day_plan.Step("Sáng", "OUT", 690, 749)
	fake.stands = [
		day_plan.Stand(day_plan.Step("Sáng", "IN", 450, 480), "done", datetime(2027, 1, 4, 7, 21, 5)),
		day_plan.Stand(step, "next"),
	]
	fake.gap = (date(2027, 1, 2), [step])
	card = module.my_home()["checkin"]
	assert card["steps"] == [
		{
			"slot": "morning_in",
			"session": "Sáng",
			"way": "IN",
			"at": "07:30",
			"until": "08:00",
			"state": "done",
			"time": "2027-01-04 07:21:05",
		},
		{
			"slot": "morning_out",
			"session": "Sáng",
			"way": "OUT",
			"at": "11:30",
			"until": "12:29",
			"state": "next",
			"time": None,
		},
	]
	assert card["refresh_at"] == "2027-01-04 11:30:00"  # the check-out is due then
	assert card["gap"] == {"day": "2027-01-02", "slots": ["morning_out"]}
	assert card["reminders"] == {"quiet": False}
	fake.reminded = False  # the switch of HR is off: nobody is reminded, so there is nothing to turn off
	assert module.my_home()["checkin"]["reminders"] is None


def test_a_person_turns_the_reminders_of_today_off_and_on_for_themselves_alone(portal):
	module, fake = portal
	fake.rows = {"Employee Checkin": []}
	fake.stands = [day_plan.Stand(day_plan.Step("Sáng", "OUT", 690, 749), "next")]
	assert module.my_reminders(True) == {"quiet": True}
	assert fake.quiet == {(OWN, NOW.date()): True}
	assert module.my_home()["checkin"]["reminders"] == {"quiet": True}
	assert module.my_reminders(0) == {"quiet": False}
	assert module.my_home()["checkin"]["reminders"] == {"quiet": False}


def test_a_punch_tells_the_reminders_and_a_refused_one_does_not(portal):
	module, fake = portal
	module.my_punch(10.0, 100.0)
	assert fake.told == [(OWN, "own@example.test", "IN", NOW)]
	fake.opened = False
	with pytest.raises(fake.PermissionError):
		module.my_punch(10.0, 100.0)
	assert len(fake.told) == 1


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
	for name in ("my_home", "my_workday", "my_day", "my_leave"):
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
		if doctype == "VET Day Note":  # what HR writes on a day for everyone: no person is in it
			assert set(key) == {"parent", "date"}
			continue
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


def test_a_press_after_a_lost_answer_gets_the_stored_punch_and_writes_nothing(portal, monkeypatch):
	module, fake = portal
	stored = {
		"time": datetime(2027, 1, 4, 9, 29, 30),
		"log_type": "IN",
		"custom_vet_source": "self",
		"custom_vet_location_ok": 1,
		"custom_vet_distance_m": 12,
		"custom_vet_office_network": 1,
	}
	fake.rows = {"Employee Checkin": [stored]}
	monkeypatch.setattr(module, "_way_of_punch", lambda now, last: "IN")
	monkeypatch.setattr(module.workday, "settings", lambda: module.engine.Settings((), ()))
	monkeypatch.setattr(module.engine, "check_of", lambda moment, ok, settings: ("Sáng", "on_time"))
	answer = module.my_punch(10.0, 100.0)
	assert (answer["time"], answer["log_type"]) == ("2027-01-04 09:29:30", "IN")
	assert (answer["location_ok"], answer["distance_m"], answer["office_network"]) == (True, 12, True)
	assert fake.inserted == [] and fake.marked == []
	# A check-in HR typed earns nothing: it never stands for the person's own.
	fake.rows = {"Employee Checkin": [{**stored, "custom_vet_source": "hr"}]}
	with pytest.raises(fake.ValidationError):
		module.my_punch(10.0, 100.0)
	# Nor does a leave that was early stand for one that is not.
	fake.rows = {"Employee Checkin": [stored]}
	read = lambda moment, ok, settings: ("Chiều", "early" if moment == stored["time"] else "on_time")  # noqa: E731
	monkeypatch.setattr(module.engine, "check_of", read)
	with pytest.raises(fake.ValidationError):
		module.my_punch(10.0, 100.0)


def test_the_other_way_within_a_minute_is_refused_and_the_way_follows_the_last_punch(portal):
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


def test_the_request_preview_counts_only_the_days_annual_leave_is_left_for(portal):
	module, fake = portal
	monday, tuesday = date(2027, 1, 4), date(2027, 1, 5)
	days = [(monday, 1.0, "Cả ngày"), (tuesday, 1.0, "Cả ngày")]
	fake.parts = module.R.leave_parts(module.R.cut_days(days, 0.5))
	answer = module.my_request_preview(
		"Nghỉ phép (≤ 3 ngày)", "2027-01-04 00:00:00", "2027-01-05 23:59:59", "Cả ngày"
	)
	assert (answer["cong"], answer["leave_days"]) == (0.5, 0.5)
	assert answer["parts"] == [
		{
			"annual": True,
			"from": "2027-01-04",
			"to": "2027-01-04",
			"half": "2027-01-04",
			"session": "Sáng",
			"days": 0.5,
		},
		{
			"annual": False,
			"from": "2027-01-04",
			"to": "2027-01-05",
			"half": "2027-01-04",
			"session": "Chiều",
			"days": 1.5,
		},
	]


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


def test_the_request_preview_reads_the_balance_on_the_first_day_of_the_request(portal, monkeypatch):
	module, fake = portal
	fake.types["Nghỉ phép (≤ 3 ngày)"] = types.SimpleNamespace(
		**{**vars(fake.types["Nghỉ phép (≤ 3 ngày)"]), "may_use_annual_leave": 1}
	)
	fake.status = "2020-01-01"  # the one Employee value the double returns: here the joining date
	allocation = {"from_date": "2027-01-01", "to_date": "2027-12-31"}
	fake.rows = {"Leave Allocation": [allocation], "Leave Ledger Entry": []}
	asked = []
	monkeypatch.setattr(module, "leave_figures", lambda employee, day=None: asked.append(day) or {})
	module.my_request_preview("Nghỉ phép (≤ 3 ngày)", "2027-05-10 00:00:00", "2027-05-11 23:59:59", "Cả ngày")
	assert asked == ["2027-05-10"]
	del asked[:]
	module.my_leave()
	assert asked == [str(NOW.date())]  # the leave screen goes on showing today


def test_the_request_preview_refuses_annual_leave_of_a_closed_year(portal):
	module, fake = portal
	fake.closed_years = {2027}
	days = ("Nghỉ phép (≤ 3 ngày)", "2027-01-04 00:00:00", "2027-01-04 23:59:59", "Cả ngày")
	answer = module.my_request_preview(*days)
	assert answer["refusal"]["field"] == "annual" and "2027" in answer["refusal"]["message"]
	assert answer["annual_years"] == [] and "closed_year" not in answer
	assert module.my_request_preview(*days, 0)["refusal"] is None  # leave without pay takes no day of it
	fake.refusal = {"message": "made up", "field": "dates"}
	assert module.my_request_preview(*days)["refusal"] == fake.refusal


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


def test_the_preview_says_the_refusal_of_filing_and_still_counts(portal):
	module, fake = portal
	fake.refusal = {"message": "Trùng ngày với một đơn khác.", "field": "dates"}
	asked = ("Nghỉ phép (≤ 3 ngày)", "2027-01-04 00:00:00", "2027-01-05 23:59:59", "Cả ngày", 0)
	answer = module.my_request_preview(*asked)
	assert (answer["refusal"], answer["request_type"]) == (fake.refusal, asked[0])
	assert answer["leave_days"] == 0.0 and "cong" in answer
	assert fake.asked == [
		(OWN, *asked)
	]  # the check of filing gets the very values, and the employee of the session


def test_the_one_choice_of_annual_leave_counts_like_its_types(portal):
	module, fake = portal
	fake.types["Nghỉ phép (trên 3 ngày)"] = fake.types["Nghỉ phép (≤ 3 ngày)"]
	days = ("2027-01-08 00:00:00", "2027-01-11 23:59:59", "Cả ngày")
	exact, chosen = (module.my_request_preview(kind, *days) for kind in ("Nghỉ phép (≤ 3 ngày)", "Nghỉ phép"))
	assert (chosen["cong"], chosen["leave_days"]) == (exact["cong"], exact["leave_days"]) == (2.5, 2.5)
	assert fake.asked[-1][1] == "Nghỉ phép"


def test_the_days_left_are_the_leave_screens_and_none_while_the_year_is_not_opened(portal, monkeypatch):
	module, fake = portal
	fake.types["Nghỉ phép (≤ 3 ngày)"] = types.SimpleNamespace(
		**{**vars(fake.types["Nghỉ phép (≤ 3 ngày)"]), "may_use_annual_leave": 1}
	)
	read = []
	# A year not opened yet may hold the one day of five years of service: it is not read as a balance.
	monkeypatch.setattr(
		module,
		"_leave",
		lambda employee, year, day: (
			read.append((employee, year, str(day)))
			or {"balance": {"from": f"{year}-01-01", "to": f"{year}-12-31", "left": 6.5, "pending": 9.0}}
		),
	)
	# the form's own figure, without the approved leaves the screen still shows as open
	monkeypatch.setattr(
		module, "_open_days", lambda employee, first, last, waiting_only: 1.0 if waiting_only else 9.0
	)

	def years(start, end):
		return module.my_request_preview(
			"Nghỉ phép (≤ 3 ngày)", f"{start} 00:00:00", f"{end} 23:59:59", "Cả ngày", 1
		)["annual_years"]

	opened = {"year": 2027, "asked": 3.0, "opening": False, "left": 6.5, "pending": 1.0}
	assert years("2027-01-04", "2027-01-06") == [opened]
	fake.opened_years, read[:] = set(), []
	waiting = {"year": 2027, "asked": 3.0, "opening": True, "left": None, "pending": 0.0}
	assert years("2027-01-04", "2027-01-06") == [waiting]
	assert read == []
	# Each year answers for its own days; 2026 was carried over from Lark and has no opening of its own.
	old, new = years("2026-12-30", "2027-01-04")
	assert (old["year"], old["asked"], old["opening"], old["left"]) == (2026, 2.0, False, 6.5)
	assert (new["year"], new["opening"], new["left"]) == (2027, True, None)
	assert read == [(OWN, 2026, "2026-12-30")]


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
	fake.workday_settings.settings = lambda: module.engine.Settings((), ())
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
	fake.workday_settings.settings = lambda: module.engine.Settings(base_rules.SCHEDULE, base_rules.SCORES)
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
	# Nor does a public holiday, whose credit comes without a punch.
	monkeypatch.setattr(module, "now_datetime", lambda: datetime(2027, 1, 1, 8, 30))
	assert module.my_home()["checkin"]["no_credit"]["session"] == "Sáng"
	monkeypatch.setattr(module.requests_api, "_holidays", lambda *_: {date(2027, 1, 1)})
	assert module.my_home()["checkin"]["no_credit"] is None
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


# ---------------------------------------------------------------- the days of a month, and one of them


def _rules(fake):
	from vet_hrm.attendance import base_rules, engine

	fake.workday_settings.settings = lambda: engine.Settings(base_rules.SCHEDULE, base_rules.SCORES)
	return engine


def _stored_day(day: str, final: float, **flags) -> dict:
	names = ("late", "early", "forgot_out", "wrong_location", "no_credit", "holiday")
	return {
		"date": day,
		"morning": final,
		"afternoon": 0,
		"request_cong": 0,
		"day_final": final,
		**dict.fromkeys(names, 0),
		**flags,
	}


def _month_of(fake, monkeypatch, module, today: str, days: list, record: dict | None = None):
	fake.rows = {
		"VET Monthly Workday": [{"month": today[:7], **(record or {})}],
		"VET Workday Day": days,
	}
	monkeypatch.setattr(module, "nowdate", lambda: today)


def test_a_past_working_day_nobody_punched_gets_a_row(portal, monkeypatch):
	"""1 January 2027 is a holiday, the 3rd a Sunday, the 6th today; the person joined on the 2nd, a Saturday."""
	module, fake = portal
	_rules(fake)
	fake.employment = (date(2027, 1, 2), None)
	fake.inputs[OWN] = {"holidays": [date(2027, 1, 1)]}
	_month_of(fake, monkeypatch, module, "2027-01-06", [_stored_day("2027-01-04", 1.0)])
	days = module.my_workday("2027-01")["days"]
	assert [day["date"] for day in days] == ["2027-01-02", "2027-01-04", "2027-01-05"]
	assert [bool(day.get("no_punch")) for day in days] == [True, False, True]
	assert [day["short"] for day in days] == [True, False, True]
	assert (days[0]["day_final"], days[0]["late"], days[0]["holiday"]) == (0.0, False, False)


def test_a_day_the_last_run_has_not_read_yet_is_not_called_empty(portal, monkeypatch):
	module, fake = portal
	engine = _rules(fake)
	fake.inputs[OWN] = {"punches": [engine.Punch(datetime(2027, 1, 5, 7, 20))]}
	_month_of(fake, monkeypatch, module, "2027-01-06", [])
	last = module.my_workday("2027-01")["days"][-1]
	assert (last["date"], last["no_punch"], last["uncounted"], last["short"]) == (
		"2027-01-05",
		False,
		True,
		False,
	)


def test_a_month_of_the_lark_copy_and_a_month_hr_reviews_keep_their_rows(portal, monkeypatch):
	module, fake = portal
	_rules(fake)
	stored = [_stored_day("2026-10-05", 0.5)]
	_month_of(fake, monkeypatch, module, "2026-11-10", stored, {"blocked": 1})
	assert [day["date"] for day in module.my_workday("2026-10")["days"]] == ["2026-10-05"]
	_month_of(fake, monkeypatch, module, "2027-01-20", [_stored_day("2027-01-05", 0.5)], {"blocked": 1})
	assert [day["date"] for day in module.my_workday("2027-01")["days"]] == ["2027-01-05"]


@pytest.mark.parametrize("lark", ["", "copy", "compare"])
def test_no_day_before_the_cutover_is_called_short(portal, monkeypatch, lark):
	"""`my_day` explains none of them, so the list must not send anybody there."""
	module, fake = portal
	_rules(fake)
	_month_of(fake, monkeypatch, module, "2027-01-20", [_stored_day("2026-12-07", 0.5)])
	monkeypatch.setattr(fake.db, "get_value", lambda *args, **kwargs: _Row(lark=lark, lark_total=24))
	[day] = module.my_workday("2026-12")["days"]
	assert (day["date"], "short" in day) == ("2026-12-07", False)


def test_without_a_rule_in_force_the_rows_are_the_stored_ones(portal, monkeypatch):
	module, fake = portal
	_month_of(fake, monkeypatch, module, "2027-01-06", [_stored_day("2027-01-04", 0.5)])
	[day] = module.my_workday("2027-01")["days"]
	assert "short" not in day


def test_the_day_is_year_month_day(portal):
	module, _ = portal
	for bad in ("2027-01", "2027-02-30", "20270104", "2027-1-4", "2027-01-04 ", "0001-01-01", "'; drop"):
		with pytest.raises(Exception, match="YYYY-MM-DD"):
			module.my_day(bad)
	assert list(inspect.signature(module.my_day).parameters) == ["date"]


KINDS = [
	{"name": "Giải trình công", "target_doctype": "VET HR Request", "counts_as_workday": 1, "voids_punch": 1},
	{"name": "Đi trễ", "target_doctype": "VET HR Request", "may_use_annual_leave": 1},
	{"name": "Nghỉ phép (≤ 3 ngày)", "target_doctype": "Leave Application", "may_use_annual_leave": 1},
	{"name": "Tăng ca", "target_doctype": "VET HR Request"},
]


def _asked(kind: str, status: str = "Pending", session: str | None = "Cả ngày", **more) -> dict:
	return {"name": "VHR-1", "request_type": kind, "session": session, "status": status, **more}


def test_a_day_without_a_punch_offers_the_explanation_and_the_leave(portal, monkeypatch):
	module, fake = portal
	_rules(fake)
	fake.rows = {"VET Request Type": KINDS}
	answer = module.my_day("2027-01-02")  # the Saturday before "now"
	assert (answer["explained"], answer["closed"], answer["final"], answer["off"]) == (True, False, 0.0, None)
	[session] = answer["sessions"]
	assert session["session"] == "Sáng"
	assert [(o["type"], o["leave_days"], o["day_final"]) for o in session["offers"]] == [
		("Giải trình công", 0.0, 0.5),
		("Nghỉ phép (≤ 3 ngày)", 0.5, 0.5),
	]
	monkeypatch.setattr(module, "nowdate", lambda: "2027-01-05")
	[session] = module.my_day("2027-01-04")["sessions"]
	assert [(o["type"], o["annual"], o["leave_days"], o["day_final"]) for o in session["offers"]] == [
		("Giải trình công", False, 0.0, 1.0),
		("Nghỉ phép (≤ 3 ngày)", True, 1.0, 1.0),
	]


def test_what_filing_refuses_is_not_offered(portal, monkeypatch):
	module, fake = portal
	engine = _rules(fake)
	fake.rows = {"VET Request Type": KINDS}
	clocks = ((7, 45), (11, 35), (12, 55), (16, 35))
	fake.inputs[OWN] = {"punches": [engine.Punch(datetime(2027, 1, 4, *clock)) for clock in clocks]}
	monkeypatch.setattr(module, "nowdate", lambda: "2027-01-05")
	[session] = module.my_day("2027-01-04")["sessions"]
	assert [(o["type"], o["leave_days"], o["day_final"]) for o in session["offers"]] == [
		("Đi trễ", 0.25, 1.0)
	]

	asked = []

	def refuse(kind, *args):
		asked.append((kind.name, *args))

	monkeypatch.setattr(module, "leave_days_if_filed", refuse)
	[session] = module.my_day("2027-01-04")["sessions"]
	assert [reason["code"] for reason in session["reasons"]] == ["late"] and session["offers"] == []
	assert asked == [("Đi trễ", OWN, date(2027, 1, 4), "Sáng", True)]


def test_a_locked_month_offers_nothing_and_says_so(portal):
	module, fake = portal
	_rules(fake)
	fake.rows, fake.month_locked = {"VET Request Type": KINDS}, True
	answer = module.my_day("2027-01-02")
	assert answer["closed"] is True and answer["sessions"][0]["offers"] == []


def test_a_request_that_waits_replaces_the_offers_and_an_overtime_one_does_not(portal):
	module, fake = portal
	_rules(fake)
	fake.rows = {"VET Request Type": KINDS, "VET HR Request": [_asked("Giải trình công")]}
	answer = module.my_day("2027-01-02")
	assert answer["requests"] == [
		{"name": "VHR-1", "type": "Giải trình công", "session": "Cả ngày", "state": "waiting"}
	]
	[session] = answer["sessions"]
	assert (session["waiting"], session["offers"]) == (["Giải trình công"], [])
	fake.rows["VET HR Request"] = [_asked("Tăng ca", session=None)]
	[session] = module.my_day("2027-01-02")["sessions"]
	assert session["waiting"] == [] and session["offers"]


def test_an_approved_leave_hr_has_not_posted_still_waits(portal):
	module, fake = portal
	_rules(fake)
	fake.rows = {
		"VET Request Type": KINDS,
		"VET HR Request": [_asked("Nghỉ phép (≤ 3 ngày)", "Approved", leave_application="HR-LAP-1")],
		"Leave Application": [{"name": "HR-LAP-1", "docstatus": 0}],
	}
	answer = module.my_day("2027-01-02")
	assert answer["requests"][0]["state"] == "posting"
	assert answer["sessions"][0]["waiting"] == ["Nghỉ phép (≤ 3 ngày)"]
	fake.rows["Leave Application"] = [
		{"name": "HR-LAP-1", "docstatus": 2}
	]  # HR cancelled it: the day is open again
	answer = module.my_day("2027-01-02")
	assert answer["requests"] == [] and answer["sessions"][0]["offers"]


def test_a_leave_of_several_days_is_a_half_day_only_on_the_day_it_names(portal, monkeypatch):
	"""Thursday to Saturday: filing names the Saturday as the half day, the other days are away as a whole."""
	module, fake = portal
	_rules(fake)
	monkeypatch.setattr(module, "nowdate", lambda: "2027-01-11")
	fake.rows = {
		"VET Request Type": KINDS,
		"VET HR Request": [_asked("Nghỉ phép (≤ 3 ngày)", session="Sáng", leave_application="HR-LAP-1")],
		"Leave Application": [
			{"name": "HR-LAP-1", "docstatus": 0, "half_day": 1, "half_day_date": date(2027, 1, 9)}
		],
	}
	for day, session in (("2027-01-07", "Cả ngày"), ("2027-01-08", "Cả ngày"), ("2027-01-09", "Sáng")):
		answer = module.my_day(day)
		assert answer["requests"][0]["session"] == session
		[short] = answer["sessions"]
		assert (short["waiting"], short["offers"]) == (["Nghỉ phép (≤ 3 ngày)"], [])


def test_a_day_before_the_cutover_is_explained_and_offers_nothing(portal):
	module, fake = portal
	_rules(fake)
	fake.rows = {"VET Request Type": KINDS}
	answer = module.my_day("2026-12-30")
	assert (answer["explained"], answer["lark"]) == (True, True)
	assert [(s["reasons"], s["offers"]) for s in answer["sessions"]] == [([{"code": "no_punch"}], [])]
	assert module.my_day("2026-08-14")["explained"] is False  # a month Lark kept no punch of


def test_what_the_engine_cannot_read_is_not_explained(portal, monkeypatch):
	module, fake = portal
	answer = module.my_day("2027-01-02")
	assert (answer["explained"], answer["review"]) == (False, False)  # no rule in force
	_rules(fake)

	def blocked(*args):
		raise sys.modules["vet_hrm.attendance.workday"].BlockedMonth(1)

	monkeypatch.setattr(sys.modules["vet_hrm.attendance.workday"], "month_inputs", blocked)
	answer = module.my_day("2027-01-02")
	assert (answer["explained"], answer["review"]) == (False, True)


# ---------------------------------------------------------------- the hours of today and what a calendar marks


@pytest.mark.parametrize(
	("today", "shift"),
	[
		(
			datetime(2027, 1, 4, 9, 30),  # a Monday
			{"morning": {"start": "07:30", "end": "11:30"}, "afternoon": {"start": "13:00", "end": "16:30"}},
		),
		(datetime(2027, 1, 9, 9, 30), {"morning": {"start": "07:30", "end": "11:30"}, "afternoon": None}),
		(datetime(2027, 1, 10, 9, 30), None),  # a Sunday
		(datetime(2027, 1, 1, 9, 30), None),  # a public holiday
	],
)
def test_the_card_has_the_hours_of_the_day(portal, monkeypatch, today, shift):
	module, fake = portal
	_rules(fake)
	monkeypatch.setattr(module.requests_api, "_holidays", lambda *_: {date(2027, 1, 1)})
	monkeypatch.setattr(module, "now_datetime", lambda: today)
	assert module.my_home()["checkin"]["shift"] == shift


def test_the_card_has_no_hours_without_a_rule_in_force(portal):
	module, _ = portal
	assert module.my_home()["checkin"]["shift"] is None


def test_a_calendar_marks_holidays_half_saturdays_and_own_requests(portal, monkeypatch):
	module, fake = portal
	monkeypatch.setattr(
		module.requests_api, "_holidays", lambda *_: {date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 5)}
	)
	leave = {
		"start_at": datetime(2027, 1, 6),
		"end_at": datetime(2027, 1, 7, 23, 59, 59),
		"request_type": "Nghỉ phép (≤ 3 ngày)",
		"session": "Cả ngày",
	}
	fake.rows = {
		"Holiday": [
			{"holiday_date": date(2027, 1, 1), "description": "<p>Tết Dương lịch</p>"},
			{"holiday_date": date(2027, 1, 2), "description": None},
		],
		"VET HR Request": [
			{**leave, "name": "YC-1", "status": "Pending"},
			{**leave, "name": "YC-2", "status": "Approved", "leave_application": "LAP-1"},
			{**leave, "name": "YC-3", "status": "Approved", "leave_application": "LAP-2"},
		],
		"Leave Application": [{"name": "LAP-1", "docstatus": 0}, {"name": "LAP-2", "docstatus": 2}],
	}
	answer = module.my_calendar("2027-01-01", "2027-01-16")
	assert answer["holidays"] == [
		{"date": "2027-01-01", "label": "Tết Dương lịch"},
		{"date": "2027-01-02", "label": "Ngày lễ"},
		{"date": "2027-01-05", "label": "Ngày lễ"},
	]
	assert answer["half_saturdays"] == ["2027-01-09", "2027-01-16"]  # the 2nd is a holiday
	assert [(row["from"], row["to"], row["state"]) for row in answer["mine"]] == [
		("2027-01-06", "2027-01-07", "waiting"),
		("2027-01-06", "2027-01-07", "posting"),  # the leave HR cancelled is on no day
	]
	[asked] = [kwargs for doctype, kwargs in fake.calls if doctype == "VET HR Request"]
	assert asked["filters"]["employee"] == OWN


@pytest.mark.parametrize(
	("first", "last"),
	[("2027-01-31", "2027-01-01"), ("2027-01-01", "2027-06-30"), ("2027-02-30", "2027-03-01"), ("x", "y")],
)
def test_a_calendar_refuses_days_it_cannot_show(portal, first, last):
	module, fake = portal
	with pytest.raises(fake.ValidationError):
		module.my_calendar(first, last)
	assert fake.calls == []
