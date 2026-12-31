"""Monthly workday records (`VET Monthly Workday`): the engine run on each employee's punches, approved requests and
holidays of a month, the nightly recompute of the open months, the month lock, the rules seeded into `VET HR Settings`,
and who reads the records (HR every record, an employee their own).
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	add_months,
	cint,
	flt,
	get_datetime,
	get_system_timezone,
	getdate,
	nowdate,
)
from frappe.utils.scheduler import is_scheduler_inactive

from vet_hrm.attendance import base_rules, board_rows, calendar, engine
from vet_hrm.lark_map import CUTOVER
from vet_hrm.requests.rules import APPROVED, MATERNITY, MOTHERS_LEAVE

DOCTYPE = "VET Monthly Workday"
SETTINGS = "VET HR Settings"
HR_ROLES = frozenset({"HR Manager", "HR User"})
# The viewer reads every record, like HR; the permission rules of the DocType leave it read-only.
READER_ROLES = HR_ROLES | {"VET HR Viewer"}
DAY_FLOATS = ("morning", "afternoon", "punch_total", "request_cong", "day_cap", "day_final", "holiday_credit")
DAY_FLAGS = ("late", "early", "forgot_out", "wrong_location", "no_credit", "holiday")
TOTALS = ("punch_total", "day_total", "holiday_credit")
# A month with check-ins of unknown provenance is blocked for that employee, with the count of those rows.
BLOCK = ("blocked", "unverified_checkins")
TIMEZONE = "Asia/Ho_Chi_Minh"
# Employee Checkin fields owned by the check-in module (its save guard sets them server-side).
CHECKIN_SOURCE, CHECKIN_LOCATION_VALID = "custom_vet_source", "custom_vet_location_ok"
# The Base's "no credit" tick of a punch imported from Lark (`vet_hrm.attendance.lark_2026`); empty on every other.
CHECKIN_NO_CREDIT = "custom_vet_no_credit"
WORK_STATUS, ON_MATERNITY = "custom_vn_work_status", "Nghỉ thai sản"
# `VET Monthly Workday.lark`: "copy" is a month that is the Base's total, locked, with no day rows (no punches of it
# are kept); "compare" is a month the engine computed, with the Base's total beside it for the difference report.
LARK_COPY, LARK_COMPARE = "copy", "compare"


def install() -> None:
	"""Seed the schedule and the score matrix of the Lark Base once; rules HR has since edited are left alone."""
	doc = frappe.get_single(SETTINGS)
	if doc.schedule_rules or doc.score_rules:
		return
	for rule in base_rules.SCHEDULE:
		doc.append(
			"schedule_rules",
			{
				"effective_from": rule.effective_from,
				"session": rule.session,
				"check_type": rule.check,
				"on_time_hour": rule.on_time,
				"work_start_hour": rule.work_start,
				"work_end_hour": rule.work_end,
				"grace_hour": rule.grace,
				"out_max_hour": rule.out_max,
				"saturday_out_max_hour": rule.saturday_out_max,
				"session_cong": rule.session_cong,
				"saturday_factor": rule.saturday_factor,
			},
		)
	for rule in base_rules.SCORES:
		doc.append(
			"score_rules",
			{
				"effective_from": rule.effective_from,
				"in_factor": rule.in_factor,
				"out_factor": rule.out_factor,
				"late_early_request": rule.late_early_request,
				"forgot_out_ordinal": rule.forgot_out or 0,
				"annual_leave": rule.annual_leave,
				"no_credit": rule.no_credit,
				"cong": rule.cong,
				"deducts_beyond_missed_time": rule.deducts_beyond_missed_time,
			},
		)
	defaults = engine.Settings((), ())
	doc.missed_time_rule = doc.missed_time_rule or defaults.missed_time_rule
	doc.forgot_out_tolerance = doc.forgot_out_tolerance or defaults.forgot_out_tolerance
	doc.saturday_day_cap = doc.saturday_day_cap or defaults.saturday_day_cap
	doc.saturday_cap_from = doc.saturday_cap_from or defaults.saturday_cap_from
	doc.save(ignore_permissions=True)


def settings(doc=None) -> engine.Settings:
	doc = doc or frappe.get_single(SETTINGS)
	return engine.Settings(
		schedule=tuple(
			engine.ScheduleRule(
				getdate(r.effective_from),
				r.session,
				r.check_type or "",
				# An empty Float reads 0: an unset hour must stay unset (a 0 out-max would move every punch).
				r.on_time_hour or None,
				r.grace_hour or None,
				r.out_max_hour or None,
				r.saturday_out_max_hour or None,
				flt(r.session_cong),
				flt(r.saturday_factor),
				r.work_start_hour if r.check_type == engine.IN else None,
				r.work_end_hour if r.check_type == engine.OUT else None,
			)
			for r in doc.schedule_rules
		),
		scores=tuple(
			engine.ScoreRule(
				getdate(r.effective_from),
				flt(r.in_factor),
				flt(r.out_factor),
				bool(r.late_early_request),
				cint(r.forgot_out_ordinal) or None,
				bool(r.annual_leave),
				bool(r.no_credit),
				flt(r.cong),
				bool(r.deducts_beyond_missed_time),
			)
			for r in doc.score_rules
		),
		forgot_out_tolerance=cint(doc.forgot_out_tolerance),
		saturday_day_cap=flt(doc.saturday_day_cap),
		saturday_cap_from=getdate(doc.saturday_cap_from),
		missed_time_rule=doc.missed_time_rule,
	)


def _month_requests(employee: str, month: str) -> list:
	# The requests module is its own pull request: merge it before this one.
	try:
		from vet_hrm.requests.api import month_requests
	except ImportError:
		frappe.throw(_("The requests module is not installed; workday calculation is blocked."))
	return month_requests(employee, month)


def _holidays(employee: str, start, end) -> list:
	from vet_hrm.attendance import days_off

	return list(days_off.between(employee, start, end))


def holiday_gaps(
	people: dict[str, str | None], start, end, employed: dict[str, tuple] | None = None
) -> list[str]:
	"""Those of `people` (employee -> company, or a company -> None) with a day of `start`..`end` outside the dates of the
	Holiday List in force for them; `employed` (employee -> joining and relieving date, either may be empty) leaves out the
	days they do not work here. hrms keeps the last list assigned in force for the years after it, and uses the first one
	for the days before it, where it silently means no holiday at all; the list's own dates tell, not how many holidays it
	holds."""
	from hrms.utils.holiday_list import get_holiday_list_ranges_for_employees

	ranges = get_holiday_list_ranges_for_employees(people, start, end)
	names = {row["holiday_list"] for rows in ranges.values() for row in rows}
	dates = {
		row.name: (row.from_date, row.to_date)
		for row in frappe.get_all(
			"Holiday List", {"name": ["in", list(names) or [""]]}, ["name", "from_date", "to_date"]
		)
	}

	def covered(who: str, row) -> bool:
		first, last = dates[row["holiday_list"]]
		joined, left = (employed or {}).get(who, (None, None))
		since = max(getdate(row["from_date"]), getdate(joined or start))
		until = min(getdate(row["to_date"]), getdate(left or end))
		return since > until or first <= since <= until <= last

	return [who for who in people if not ranges.get(who) or not all(covered(who, row) for row in ranges[who])]


def holiday_problems(month: str) -> dict[str, list[str]]:
	"""What `lock` refuses the month for: the companies whose Holiday List does not cover it for somebody who has no list
	of their own, and the employees whose own list does not. Their holidays would not be paid, and a list assigned later
	recomputes nothing. Empty once the month is locked."""
	if is_locked(month):
		return {}
	start, end = calendar.month_bounds(month)
	copied = _copied(month)
	staff = {e.name: e for e in _employees(start, end) if e.name not in copied}
	employed = {name: (e.date_of_joining, e.relieving_date) for name, e in staff.items()}
	gaps = holiday_gaps({name: e.company for name, e in staff.items()}, start, end, employed)
	own = set(
		frappe.get_all(
			"Holiday List Assignment",
			{"assigned_to": ["in", gaps or [""]], "docstatus": 1, "from_date": ["<=", end]},
			pluck="assigned_to",
		)
	)
	problems = {
		"holiday_list_missing": sorted({staff[name].company for name in gaps if name not in own}),
		"employee_holiday_list_missing": sorted(own),
	}
	return {reason: names for reason, names in problems.items() if names}


def _maternity_leaves(employee: str, day) -> list:
	"""The approved maternity leaves of the employee that end on `day` or later."""
	return frappe.get_all(
		"Leave Application",
		{
			"employee": employee,
			"leave_type": MATERNITY,
			"docstatus": 1,
			"status": "Approved",
			"to_date": [">=", day],
		},
		["from_date", "to_date", "custom_request_type"],
	)


def unpaid_holidays(employee: str, holidays) -> frozenset:
	"""The holidays, from 2027 on, the company does not pay: the days it closes without pay (`days_off`), and those inside
	a mother's maternity leave, which social insurance pays. A profile that says maternity leave with no leave filed yet
	earns no holiday either, until HR files the leave (its dates then decide) or changes the profile. A father's leave
	changes nothing."""
	from vet_hrm.attendance import days_off

	days = [getdate(day) for day in holidays if getdate(day) >= CUTOVER]
	if not days:
		return frozenset()
	leaves = _maternity_leaves(
		employee, min(days).replace(day=1)
	)  # a leave that ended this month still decides
	if not leaves and frappe.db.get_value("Employee", employee, WORK_STATUS) == ON_MATERNITY:
		return frozenset(days)
	closed = days_off.without_pay(days_off.between(employee, min(days), max(days)))
	return frozenset(
		day
		for day in days
		if day in closed
		or any(
			leave.custom_request_type == MOTHERS_LEAVE
			and getdate(leave.from_date) <= day <= getdate(leave.to_date)
			for leave in leaves
		)
	)


def maternity_without_leave(month: str, company: str) -> list[str]:
	"""The employees of the company whose profile says maternity leave with no such leave filed for the month (from 2027)."""
	start, end = calendar.month_bounds(month)
	if start < CUTOVER:
		return []
	on_leave = set(frappe.get_all("Employee", {WORK_STATUS: ON_MATERNITY, "company": company}, pluck="name"))
	return [
		e.name for e in _employees(start, end) if e.name in on_leave and not _maternity_leaves(e.name, start)
	]


def _request(row) -> engine.RequestDay:
	get = row.get if isinstance(row, dict) else lambda name: getattr(row, name, None)
	return engine.RequestDay(
		date=getdate(get("date")),
		session=get("session"),
		type=get("type"),
		counts_as_workday=bool(get("counts_as_workday")),
		voids_punch=bool(get("voids_punch")),
		uses_annual_leave=bool(get("uses_annual_leave")),
		cong=flt(get("cong")),
	)


def _employees(start, end) -> list:
	"""Everyone employed on a day of the month."""
	rows = frappe.get_all(
		"Employee",
		filters={"date_of_joining": ["<=", end]},
		fields=["name", "company", "status", "date_of_joining", "relieving_date"],
		order_by="name",
	)
	return [
		r
		for r in rows
		if (r.relieving_date and getdate(r.relieving_date) >= start)
		or (not r.relieving_date and r.status == "Active")
	]


def employment_dates(employee: str) -> tuple:
	"""The first and last day of employment, for `engine.employed_on`; None where the Employee has no such date."""
	return frappe.db.get_value("Employee", employee, ["date_of_joining", "relieving_date"])


def employment_dates_of(employees: list[str]) -> dict[str, tuple]:
	"""The `employment_dates` of each of `employees`, in one read."""
	rows = frappe.get_all(
		"Employee",
		filters={"name": ["in", employees]},
		fields=["name", "date_of_joining", "relieving_date"],
	)
	return {row.name: (row.date_of_joining, row.relieving_date) for row in rows}


def assert_trusted_ingress() -> None:
	try:
		from vet_hrm.checkin import assert_trusted_ingress as check
	except ImportError:
		frappe.throw(_("Trusted check-in ingress is not installed; workday calculation is blocked."))
	check()


def assert_timezone() -> None:
	"""Punch times are stored in the site's time zone, which the schedule hours assume."""
	if get_system_timezone() != TIMEZONE:
		frappe.throw(_("The system time zone must be {0}; workday calculation is blocked.").format(TIMEZONE))


def assert_ready() -> None:
	assert_trusted_ingress()
	assert_timezone()


def serialize_month_write() -> None:
	# One installed, app-owned row serializes recompute, lock and manual edits until the transaction commits.
	if not frappe.db.get_value(
		"VET Schedule Rule",
		{"parent": SETTINGS, "parenttype": SETTINGS},
		"name",
		order_by="idx asc",
		for_update=True,
	):
		frappe.throw(_("Workday schedule is not installed."))


class BlockedMonth(Exception):
	"""An employee's month holds `count` check-ins of unknown provenance or location."""

	def __init__(self, count: int):
		super().__init__(count)
		self.count = count


def month_inputs(employee: str, month: str, employed_from, employed_to) -> dict:
	"""What `engine.compute` scores for one employee and month, aside from the settings: the punches, the approved request
	days, the holidays and the employment dates; raises BlockedMonth when a check-in lacks the fields the check-in guard
	sets."""
	start, end = calendar.month_bounds(month)
	rows = frappe.get_all(
		"Employee Checkin",
		filters=[
			["employee", "=", employee],
			["time", ">=", start],
			["time", "<", add_days(end, 1)],
		],
		# Fields the check-in guard sets on every check-in; a check-in without them does not count.
		fields=["time", "creation", CHECKIN_SOURCE, CHECKIN_LOCATION_VALID, CHECKIN_NO_CREDIT],
		order_by="time asc, creation asc",
	)
	punches, unverified = [], 0
	for r in rows:
		try:
			punches.append(
				engine.punch_from(
					{
						"time": r.time,
						"creation": r.creation,
						"source": r.get(CHECKIN_SOURCE),
						"location_valid": r.get(CHECKIN_LOCATION_VALID),
						"no_credit": r.get(CHECKIN_NO_CREDIT),
					}
				)
			)
		except engine.UnverifiedCheckin:
			unverified += 1
	if unverified:
		raise BlockedMonth(unverified)
	holidays = _holidays(employee, start, end)
	return {
		"punches": punches,
		"requests": [_request(r) for r in _month_requests(employee, month)],
		"holidays": holidays,
		"employed_from": getdate(employed_from) if employed_from else None,
		"employed_to": getdate(employed_to) if employed_to else None,
		"unpaid_holidays": unpaid_holidays(employee, holidays),
	}


def day_punches(day, employee: str | None = None) -> dict[str, list]:
	"""The punches of `day` by person (or of `employee` alone), the first one first; None in the place of one that does not
	count (typed by HR, made outside the office, or not verified)."""
	filters = [["time", ">=", f"{day} 00:00:00"], ["time", "<", f"{add_days(day, 1)} 00:00:00"]]
	if employee:
		filters.append(["employee", "=", employee])
	by_person = defaultdict(list)
	for row in frappe.get_all(
		"Employee Checkin",
		filters=filters,
		fields=["employee", "time", "creation", CHECKIN_SOURCE, CHECKIN_LOCATION_VALID],
		order_by="time asc, creation asc",
	):
		try:
			punch = engine.punch_from(
				{
					"time": row.time,
					"source": row.get(CHECKIN_SOURCE),
					"location_valid": row.get(CHECKIN_LOCATION_VALID),
				}
			)
		except engine.UnverifiedCheckin:
			punch = None
		counts = punch and punch.location_ok and not punch.no_credit
		by_person[row.employee].append(punch if counts else None)
	return by_person


def compute_for(employee, month: str, rules: engine.Settings) -> engine.Month:
	"""The engine's result for one employee (a row of `_employees`) and month; raises BlockedMonth as `month_inputs` does."""
	inputs = month_inputs(employee.name, month, employee.date_of_joining, employee.relieving_date)
	return engine.compute(**inputs, settings=rules)


def _values(result: engine.Month) -> tuple[dict, list[dict]]:
	totals = {name: getattr(result, name) for name in TOTALS} | {"blocked": 0, "unverified_checkins": 0}
	days = [
		{
			"date": day.date,
			"morning": day.morning,
			"afternoon": day.afternoon,
			"punch_total": day.punch_total,
			"request_cong": day.request_cong,
			"day_cap": day.cap,
			"day_final": day.final,
			"holiday_credit": day.holiday_credit,
			**{flag: int(getattr(day, flag)) for flag in DAY_FLAGS},
		}
		for day in result.days
	]
	return totals, days


def _stored(doc) -> tuple[dict, list[dict]]:
	totals = {name: flt(doc.get(name), engine.PLACES) for name in TOTALS} | {
		name: cint(doc.get(name)) for name in BLOCK
	}
	days = [
		{
			"date": getdate(row.date),
			**{name: flt(row.get(name), engine.PLACES) for name in DAY_FLOATS},
			**{flag: cint(row.get(flag)) for flag in DAY_FLAGS},
		}
		for row in doc.days
	]
	return totals, days


def is_locked(month: str) -> bool:
	return bool(frappe.db.exists(DOCTYPE, {"month": month, "locked": 1}))


# Per month, the latest approval the last committed recompute read: what was approved after it still waits. Not a clock:
# a run reads the snapshot of its transaction, which may be older than the run. A parent of its own: a `set_global`
# clears the whole site cache, the RECOMPUTED marks with it.
# shortcut: two approvals that commit out of `decided_on` order around a run's snapshot count the earlier one as read;
# that only hides the "after tonight's run" note until the run.
SEEN_APPROVAL, MARKS = "vet_hrm_seen_approval_{}", "vet_hrm_workday"
# Per month, the day of the latest committed recompute (the RECOMPUTED mark is a cache key: it expires).
RUN_DAY = "vet_hrm_run_day_{}"


def _copied(month: str) -> set[str]:
	"""The employees whose record of the month is the Base's total: never computed here."""
	return set(frappe.get_all(DOCTYPE, filters={"month": month, "lark": LARK_COPY}, pluck="employee"))


def _recompute(month: str) -> dict:
	"""The body of `recompute`, for a caller that already holds the month write lock."""
	# Read before the data, in the same transaction: the run sees every approval up to this one.
	seen = frappe.db.get_value(
		"VET HR Request", {"status": APPROVED}, "decided_on", order_by="decided_on desc"
	)
	start, end = calendar.month_bounds(month)
	rules = settings()
	counts = {"created": 0, "updated": 0, "unchanged": 0, "blocked": 0}
	copied = _copied(month)
	for employee in _employees(start, end):
		if employee.name in copied:
			counts["unchanged"] += 1
			continue
		try:
			totals, days = _values(compute_for(employee, month, rules))
		except BlockedMonth as blocked:
			totals = dict.fromkeys(TOTALS, 0.0) | {"blocked": 1, "unverified_checkins": blocked.count}
			days = []
			counts["blocked"] += 1
		name = frappe.db.get_value(DOCTYPE, {"employee": employee.name, "month": month})
		if not name:
			doc = frappe.get_doc(
				{"doctype": DOCTYPE, "employee": employee.name, "month": month, **totals, "days": days}
			)
			doc.flags.workday_calculation = True
			doc.insert(ignore_permissions=True)
			counts["created"] += 1
			continue
		doc = frappe.get_doc(DOCTYPE, name)
		if _stored(doc) == (totals, days):
			counts["unchanged"] += 1
			continue
		doc.flags.workday_calculation = True
		doc.update(totals)
		doc.set("days", days)
		doc.save(ignore_permissions=True)
		counts["updated"] += 1
	frappe.db.set_default(SEEN_APPROVAL.format(month), str(seen or ""), MARKS)
	frappe.db.set_default(RUN_DAY.format(month), nowdate(), MARKS)
	return counts


RECOMPUTED = "vet_hrm:recomputed:{}"


def is_recomputed(month: str, day) -> bool:
	"""Whether `month` has been recomputed on `day` (the nightly run of that day is done), or is locked and needs no
	run. The mark is a cache key: a lost one only delays what waits for it (the notice of the 1st goes by noon anyway)."""
	return is_locked(month) or frappe.cache.get_value(RECOMPUTED.format(month)) == str(getdate(day))


def covered_before(months: list[str]) -> dict:
	"""Per month from the cutover on that a recompute has read, the day of the latest one: every earlier day of it has
	its row if anything was on it then (a punch, an approved request or a holiday)."""
	keys = {RUN_DAY.format(month): month for month in months if month >= calendar.month_of(CUTOVER)}
	if not keys:
		return {}
	rows = frappe.get_all(
		"DefaultValue", {"parent": MARKS, "defkey": ["in", list(keys)]}, ["defkey", "defvalue"]
	)
	return {keys[row.defkey]: getdate(row.defvalue) for row in rows}


def full_cong(employees: list[str], months: list[str]) -> list[set[str]]:
	"""Per month, those of `employees` paid its full standard days (`board_rows.full_cong`): they need not punch. One
	read for all the months."""
	rows = frappe.get_all(
		"Salary Structure Assignment",
		filters={
			"employee": ["in", employees],
			"docstatus": 1,
			"from_date": ["<=", calendar.month_bounds(max(months))[1]],
		},
		fields=["employee", "from_date", "custom_vn_full_cong"],
		order_by="from_date desc, creation desc",
	)
	return [board_rows.full_cong(rows, calendar.month_bounds(month)[1]) for month in months]


def recompute(month: str) -> dict:
	"""Recompute every employee's record of `month` from today's data; a record whose result did not change is not
	saved. HR's extra công and override stay. An employee with unverified check-ins gets a blocked record and the
	others go on. Refused once the month is locked."""
	calendar.month_bounds(month)
	assert_ready()
	serialize_month_write()
	if is_locked(month):
		frappe.throw(_("The workdays of {0} are locked.").format(month))
	counts = _recompute(month)
	frappe.cache.set_value(RECOMPUTED.format(month), nowdate(), expires_in_sec=3 * 86400)
	return counts


def enqueue_recompute(month: str) -> None:
	frappe.enqueue(
		"vet_hrm.attendance.workday.recompute",
		queue="resolve",
		job_id=f"vet_hrm:workday:{month}",
		deduplicate=True,
		month=month,
	)


def _open_months(today) -> list[str]:
	"""What the nightly run of `today` recomputes: the current month, and the previous one while it has records; never
	a locked month."""
	current, previous = calendar.month_of(today), calendar.month_of(getdate(add_months(today, -1)))
	months = [previous] if frappe.db.exists(DOCTYPE, {"month": previous}) else []
	return [month for month in [*months, current] if not is_locked(month)]


def nightly() -> None:
	"""Queue the recompute of the open months."""
	for month in _open_months(getdate(nowdate())):
		enqueue_recompute(month)


def is_recomputed_tonight(month: str) -> bool:
	"""Whether the coming nightly run, just after midnight, recomputes `month`."""
	return month in _open_months(getdate(add_days(nowdate(), 1)))


def awaits_tonight(employee: str, start, end, since) -> bool:
	"""Whether what was approved at `since` for the days `start` to `end` still reaches the employee's workdays with the
	coming nightly run: a month that run takes, not yet recomputed with that approval, whose record a run can change."""
	if is_scheduler_inactive(verbose=False):
		return False
	day, last = getdate(start), getdate(end)
	for month in dict.fromkeys(calendar.month_of(add_days(day, n)) for n in range((last - day).days + 1)):
		if not is_recomputed_tonight(month):
			continue
		# The row itself, not the cached defaults: a read during the run would keep the old value cached.
		seen = frappe.db.get_value(
			"DefaultValue", {"parent": MARKS, "defkey": SEEN_APPROVAL.format(month)}, "defvalue"
		)
		if seen and get_datetime(seen) >= get_datetime(since):
			continue
		record = frappe.db.get_value(
			DOCTYPE, {"employee": employee, "month": month}, ["lark", "blocked"], as_dict=True
		)
		if not record or (record.lark != LARK_COPY and not record.blocked):
			return True
	return False


def _month(month: str) -> str:
	try:
		calendar.month_bounds(month)
	except ValueError:
		frappe.throw(_("The month is written YYYY-MM."))
	return month


@frappe.whitelist(methods=["POST"])
def recompute_month(month: str) -> None:
	"""HR: queue the recompute of a month that is not locked."""
	frappe.only_for(("HR Manager", "HR User"))
	assert_ready()
	if is_locked(_month(month)):
		frappe.throw(_("The workdays of {0} are locked.").format(month))
	enqueue_recompute(month)


@frappe.whitelist(methods=["POST"])
def lock(month: str, reason: str = "") -> int:
	"""HR Manager: recompute the month from today's data and lock every record of it in one transaction (payroll reads
	it from then on); returns how many were locked. Refused while an employee's month is blocked or a Holiday List is missing
	(`holiday_problems`). The reason, when given (the attendance board asks for it), is noted with the lock on every
	record."""
	frappe.only_for("HR Manager")
	assert_ready()
	serialize_month_write()
	if is_locked(_month(month)):
		return 0
	if not frappe.db.exists(DOCTYPE, {"month": month}):
		frappe.throw(_("Recompute the month before locking it."))
	if problems := holiday_problems(month):
		frappe.throw(
			_(
				"The workdays of {0} cannot be locked: no Holiday List covers the month for {1}, so their holidays would not be paid. Make a Holiday List for these dates, assign it (Holiday List Assignment), then lock again."
			).format(month, ", ".join(name for names in problems.values() for name in names))
		)
	_recompute(month)
	if blocked := frappe.db.count(DOCTYPE, {"month": month, "blocked": 1}):
		frappe.throw(
			_("{0} workday records of {1} are blocked by unverified check-ins.").format(blocked, month)
		)
	names = frappe.get_all(DOCTYPE, filters={"month": month, "locked": 0}, pluck="name")
	for name in names:
		# Not a save: a locked record refuses saves, this is the one way in. `modified` stays the time the figures were
		# saved, which the draft slips are checked against (`payroll.run.changed_workdays`).
		frappe.db.set_value(DOCTYPE, name, "locked", 1, update_modified=False)
		note = (
			_("Locked by {0}: {1}").format(frappe.session.user, reason)
			if reason
			else _("Locked by {0}.").format(frappe.session.user)
		)
		frappe.get_doc(DOCTYPE, name).add_comment("Info", note)
	return len(names)


@frappe.whitelist(methods=["POST"])
def unlock(month: str, reason: str) -> int:
	"""HR Manager: reopen a locked month, with the reason recorded on every record; returns how many were opened."""
	frappe.only_for("HR Manager")
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("A reason is required to unlock a month."))
	serialize_month_write()
	names = frappe.get_all(DOCTYPE, filters={"month": _month(month), "locked": 1}, pluck="name")
	for name in names:
		frappe.db.set_value(DOCTYPE, name, "locked", 0, update_modified=False)
		frappe.get_doc(DOCTYPE, name).add_comment(
			"Info", _("Unlocked by {0}: {1}").format(frappe.session.user, reason)
		)
	return len(names)


def _is_hr(user: str) -> bool:
	return user == "Administrator" or bool(READER_ROLES & set(frappe.get_roles(user)))


def has_permission(doc, ptype=None, user=None) -> bool:
	"""HR and the viewer: every record. Anyone else: only the record of the Employee whose confirmed identity they are."""
	from vet_hrm.identity import (
		employee_of,
	)  # here: identity imports lark_import, which imports setup, which imports this

	user = user or frappe.session.user
	if not _is_hr(user) and (not doc.get("employee") or employee_of(user) != doc.get("employee")):
		return False
	return True


def query_conditions(user=None) -> str:
	from vet_hrm.identity import employee_of

	user = user or frappe.session.user
	if _is_hr(user):
		return ""
	employee = employee_of(user)
	if not employee:
		return "1=0"
	return f"`tab{DOCTYPE}`.employee = {frappe.db.escape(employee)}"
