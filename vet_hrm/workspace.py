"""Read methods of the HR space of the Workspace (ADR-14): the work and the dates of the overview and the lists of
requests, payroll months and employees.

Every list goes through `frappe.get_list`, so the permission rules and query conditions of vet_hrm apply as they do in
the Desk. The field lists below are the whole answer: no salary, pay, bank or personal field, no amount, and nothing of
a payroll month but its name, month, status and counts. The health notes are never read; of the pay DocTypes only who
has a slip and who has a bank record (`_pay_work`), and of the dependants only whose deduction ends when, for HR alone.
A test keeps the lists apart from `vet_hrm.access_fields.FIELDS`.
"""

import traceback
from collections import Counter
from datetime import date, timedelta

import frappe
from frappe import _

from vet_hrm import access_fields
from vet_hrm.requests import private, rules

REQUEST, REQUEST_TYPE, ADVANCE, PAYROLL_MONTH, EMPLOYEE, CONTRACT = (
	"VET HR Request",
	"VET Request Type",
	"VET Salary Advance",
	"VET Payroll Month",
	"Employee",
	"VET Employment Contract",
)
DEPENDANT, WORKDAY = "VET Employee Dependant", "VET Monthly Workday"

MAX_LIMIT = 200
# A page of "Đơn từ". "Tải thêm" asks for a page more; the ceiling on pages is far above what HR lists.
PAGE = 50
MAX_PAGES = 200
# The longest text of a name a list is searched for.
MAX_SEARCH = 80
PENDING = "Pending"
REQUEST_STATUSES = ("Draft", "Pending", "Approved", "Rejected", "Cancelled")
EMPLOYEE_STATUSES = ("Active", "Inactive", "Suspended", "Left")

REQUEST_FIELDS = (
	"name",
	"employee_name",
	"request_type",
	"start_at",
	"end_at",
	"session",
	"status",
	"creation",
)
# Read to tell which rows may be approved from the list (`_mark_bulk`); of these only the annual leave and the reason
# leave the method, on those rows alone.
BULK_FIELDS = (
	"employee",
	"waiting_on",
	"current_approver",
	"leave_application",
	"uses_annual_leave",
	"reason",
)
ABSENCE_FIELDS = ("name", "employee_name", "request_type", "start_at", "end_at")
PAYROLL_FIELDS = ("name", "month", "status")
EMPLOYEE_FIELDS = ("name", "employee_name", "department", "designation", "status", "date_of_joining")
# The roles behind erp's `hr.page` key: the methods refuse anyone else, not only hide the screens.
SPACE_ROLES = (*access_fields.HR, access_fields.VIEWER)
# The pay screens (erp's `hr.pay` key) also open to accounting, the payroll readers and the payer, who see nothing else
# of the space.
PAY_ROLES = (*SPACE_ROLES, "VET Payroll Reader", access_fields.PAYER)
# An absence is a request of a type with a Leave Type: the person is off the whole day. Remote work, trips and training
# count as workdays, and "Nghỉ việc" is a resignation, so none of them is "away".
ABSENCE_TYPES = tuple(t["request_type"] for t in rules.REQUEST_TYPES if t["leave_type"])
UPCOMING_DAYS = 7
ABSENCE_LIMIT = 100
# Dates the "Hạn sắp tới" panel looks ahead to: a probation review and a contract renewal need weeks of notice
# (they are decided with the manager), a new joiner only needs the next two weeks to prepare for.
PROBATION_DAYS = 30
CONTRACT_DAYS = 45
# A contract that ended this recently with no other after it is still shown: the person works on without one.
CONTRACT_ENDED_DAYS = 30
JOINER_DAYS = 14
UPCOMING_LIMIT = 100
UPCOMING_BASE = ("name", "employee_name", "department")
PROBATION_FIELDS = (*UPCOMING_BASE, "scheduled_confirmation_date")
LEFT_FIELDS = (*UPCOMING_BASE, "relieving_date")
CONTRACT_FIELDS = ("employee", "contract_type", "document_kind", "start_date", "end_date")
# Options of VET Employment Contract: what never ends, and the papers that change a contract and are none themselves.
FIXED_TERM, TRIAL, OPEN_ENDED = "Có thời hạn", "Thử việc", "Không thời hạn"
ADDENDUM, DECISION = "Phụ lục hợp đồng", "Quyết định"
CONTRACT_CHANGES = ("Thay đổi chức vụ", "Thay đổi mức đóng BHXH")
JOINER_FIELDS = (*UPCOMING_BASE, "date_of_joining")
# A pending request that has waited longer than this is flagged (owner, 2026-12-19).
OVERDUE = timedelta(days=3)


def _limit(limit: int) -> int:
	return max(1, min(int(limit), MAX_LIMIT))


def _status(value: str, allowed: tuple[str, ...]) -> list | None:
	"""A filter on `status`, or None for no status; a value outside `allowed` is refused."""
	if not value:
		return None
	if value not in allowed:
		frappe.throw(_("Unknown status"), frappe.ValidationError)
	return ["status", "=", value]


def _is_hr() -> bool:
	return bool(set(frappe.get_roles()) & set(access_fields.HR))


def _requests(**asked) -> list[dict]:
	"""`frappe.get_list` of the requests the session user reads or decides. A private one is among them, so whoever calls
	this keeps its type back (`_hide_health_types`). For anyone but HR it leaves out a pending request whose last step they
	decided: they still read it by its link, but here it would count as waiting on them, and as overdue."""
	if not _is_hr():
		asked["or_filters"] = [["status", "!=", PENDING], ["decided_by", "!=", frappe.session.user]]
	with private.without_type():
		return frappe.get_list(REQUEST, **asked)


def by_day(row: dict) -> tuple:
	"""The sort key of a list of requests: the day it starts on, then its name. Never the hour: the place of a private
	request among those of its day would tell what `_hide_health_types` keeps back."""
	return row["start_at"].date(), row["name"]


def _latest_requests(filters: list, fields: list[str], limit: int) -> list[dict]:
	"""The `limit` last requests by day (`by_day`). The database can only sort by the time, so the day the page ends in is
	read whole: which of its requests are on the page does not follow their hours either."""
	asked = {"fields": fields, "order_by": "start_at desc, name desc"}
	rows = _requests(filters=filters, limit_page_length=limit, **asked)
	if len(rows) == limit:
		last_day = rows[-1]["start_at"].replace(hour=0, minute=0, second=0, microsecond=0)
		rows = _requests(filters=[*filters, ["start_at", ">=", last_day]], limit_page_length=0, **asked)
	return sorted(rows, key=by_day, reverse=True)[:limit]


def _health_types() -> set[str]:
	"""The names of the health request types and of their Leave Types, for rows that carry no flag of their own: those the
	app comes with, whatever their record says today, and those HR added."""
	kinds = [
		*(kind for kind in rules.REQUEST_TYPES if kind["is_health"]),
		*frappe.get_all(REQUEST_TYPE, filters={"is_health": 1}, fields=["request_type", "leave_type"]),
	]
	return {name for kind in kinds for name in (kind["request_type"], kind["leave_type"]) if name}


def _hide_health_types(rows: list[dict]) -> list[dict]:
	"""Who is on sick or maternity leave is health data: only the HR roles see the type of such a request, and the hours
	that only a health check has.

	Drops `is_health` from every row, so it never leaves the method."""
	hr = _is_hr()
	for row in rows:
		if row.pop("is_health", 0) and not hr:
			row["request_type"] = None
			if row.get("start_at") and row.get("end_at"):
				row["start_at"], row["end_at"] = rules.whole_days(row["start_at"], row["end_at"])
	return rows


def _count(doctype: str, filters: list) -> int | None:
	"""The number of records the user may read, or None when the user may not read the DocType."""
	if not frappe.has_permission(doctype, "read"):
		return None
	rows = frappe.get_list(doctype, filters=filters, fields=[{"COUNT": "*", "as": "n"}], limit_page_length=1)
	return rows[0]["n"] if rows else 0


def _request_filters(request_type: str, department: str, search: str) -> list[list]:
	"""The filters of "Đơn từ" beside the status. Who is not told a health type cannot ask for one either: an answer, an
	empty one included, would tell whose private request it is. It is refused as a type that does not exist is."""
	filters = []
	if request_type:
		health = frappe.db.get_value(REQUEST_TYPE, request_type, "is_health")
		if health is None or (health and not _is_hr()):
			frappe.throw(_("Loại đơn không hợp lệ."), frappe.ValidationError)
		filters.append(["request_type", "=", request_type])
		if not _is_hr():
			# The request's own flag decides what is private (`_hide_health_types`), whatever its type says today.
			filters.append(["is_health", "=", 0])
	if department:
		filters.append(["department", "=", department])
	if text := search.strip()[:MAX_SEARCH]:
		for sign in ("\\", "%", "_"):  # typed signs are text, not the wildcards of LIKE
			text = text.replace(sign, f"\\{sign}")
		filters.append(["employee_name", "like", f"%{text}%"])
	return filters


@frappe.whitelist(methods=["GET"])
def request_list(
	status: str = "",
	limit: int = PAGE,
	pages: int = 1,
	request_type: str = "",
	department: str = "",
	search: str = "",
) -> list[dict]:
	"""VET HR Requests, optionally of one status, type or department or with a text in the employee's name: the pending
	ones oldest first (the one that waited longest is decided first), the others by the day they start on, latest
	first. `pages` pages of `limit` rows. `session`: the half of the day, by the rule of what a colleague is told
	(`rules.absence_shown`), for a private request too. `can_bulk`: the reader may approve the row now, together with
	others (`self_service.approve_many`)."""
	frappe.only_for(SPACE_ROLES)
	status_filter = _status(status, REQUEST_STATUSES)
	filters = _request_filters(request_type, department, search)
	filters = [status_filter, *filters] if status_filter else filters
	fields = [*REQUEST_FIELDS, *BULK_FIELDS, "is_health"]
	limit = _limit(limit) * max(1, min(int(pages), MAX_PAGES))
	if status == PENDING:
		rows = _requests(
			filters=filters, fields=fields, order_by="creation asc, name asc", limit_page_length=limit
		)
	else:
		# By the day asked for: the requests of 2026 were loaded in batches, so `creation` does not follow the calendar.
		rows = _latest_requests(filters, fields, limit)
	return shown_requests(rows)


def shown_requests(rows: list[dict]) -> list[dict]:
	"""What a list of requests tells the reader of each of `rows` (read with `REQUEST_FIELDS`, `BULK_FIELDS` and
	`is_health`): "Đơn từ" here, and the requests that wait on the reader (`self_service.waiting_on_me`)."""
	for row in rows:
		# the field is not mandatory, and one row without a name must not break the list
		row["employee_name"] = row.get("employee_name") or row.get("employee")
	_mark_bulk(rows)
	now = frappe.utils.now_datetime()
	for row in _hide_health_types(rows):
		created = row.pop("creation")
		waited = now - created if row["status"] == PENDING else None
		row["waiting_days"] = waited.days if waited else None
		row["overdue"] = bool(waited and waited > OVERDUE)
		if row.get("start_at") and row.get("end_at"):
			first, last = row["start_at"].date(), row["end_at"].date()
			row["session"] = rules.absence_shown(first, last, row.get("session"), first, last)["session"]
	_add_design_items(rows)
	return rows


def _mark_bulk(rows: list[dict]) -> None:
	"""Put `can_bulk` on every row and take `BULK_FIELDS` off. A row that may be approved from the list tells, beside its
	type and days, what its page tells the same reader: whether it takes annual leave, and its reason. The annual leave left
	is not looked at here: hrms counts it with several queries for each person, so `approve_many` checks it when it
	approves."""
	simple = [
		row
		for row in rows
		if row["status"] == PENDING
		and rules.may_bulk(
			row.get("request_type"),
			row.get("is_health"),
			row.get("uses_annual_leave"),
			row.get("leave_application"),
		)
	]
	mine = set()
	if simple:
		from vet_hrm.requests import approval

		mine = approval.decided_by(simple)
	# A leave keeps its reason on its Leave Application (`self_service._reason`).
	leaves = [row["leave_application"] for row in simple if row["name"] in mine and row["leave_application"]]
	reasons = (
		{
			leave["name"]: leave["description"]
			for leave in frappe.get_all(
				"Leave Application",
				filters={"name": ["in", leaves]},
				fields=["name", "description"],
				limit_page_length=0,
			)
		}
		if leaves
		else {}
	)
	for row in rows:
		held = {field: row.pop(field, None) for field in BULK_FIELDS}
		row["can_bulk"] = row.get("name") in mine
		if row["can_bulk"]:
			row["uses_annual_leave"] = bool(held["uses_annual_leave"])
			row["reason"] = held["reason"] or reasons.get(held["leave_application"])


def _add_design_items(rows: list[dict]) -> None:
	"""Put the items and quantities on the designer overtime rows the reader was already given; no price."""
	design = {row["name"]: row for row in rows if row.get("request_type") == rules.DESIGN_OVERTIME}
	if not design:
		return
	for item in frappe.get_all(
		"VET Designer OT Item",
		filters={"parenttype": REQUEST, "parent": ["in", list(design)]},
		fields=["parent", "item", "quantity"],
		order_by="parent asc, idx asc",
	):
		design[item["parent"]].setdefault("items", []).append(
			{"item": item["item"], "quantity": item["quantity"]}
		)


@frappe.whitelist(methods=["GET"])
def request_filters() -> dict:
	"""What "Đơn từ" can be narrowed to: the request types (without the health ones for who is not told them) and the
	departments of the requests the reader may read."""
	frappe.only_for(SPACE_ROLES)
	departments = _requests(
		filters=[["department", "is", "set"]],
		fields=["department"],
		group_by="department",
		order_by="department asc",
		limit_page_length=MAX_LIMIT,
	)
	return {
		"types": frappe.get_all(
			REQUEST_TYPE, filters={} if _is_hr() else {"is_health": 0}, order_by="name asc", pluck="name"
		),
		"departments": [row["department"] for row in departments],
	}


@frappe.whitelist(methods=["GET"])
def request_summary(request_type: str = "", department: str = "", search: str = "") -> dict:
	"""How many requests are in each status, and what waits: pending ones by type, how many are overdue, the oldest.
	Of the requests `request_list` gives for the same type, department and text."""
	frappe.only_for(SPACE_ROLES)
	filters = _request_filters(request_type, department, search)
	pending = [["status", "=", PENDING], *filters]
	by_status = _requests(
		filters=filters,
		fields=["status", {"COUNT": "*", "as": "n"}],
		group_by="status",
		limit_page_length=MAX_LIMIT,
	)
	by_type = _requests(
		filters=pending,
		fields=["request_type", "is_health", {"COUNT": "*", "as": "n"}],
		group_by="request_type, is_health",
		limit_page_length=MAX_LIMIT,
	)
	now = frappe.utils.now_datetime()
	overdue = _requests(
		filters=[*pending, ["creation", "<", now - OVERDUE]],
		fields=[{"COUNT": "*", "as": "n"}],
		limit_page_length=1,
	)
	oldest = _requests(
		filters=pending,
		fields=["creation"],
		order_by="creation asc",
		limit_page_length=1,
	)
	# The health types fold into one bucket (type None) for anyone but HR, as in `request_list`.
	counts: dict[str | None, int] = {}
	for row in _hide_health_types(by_type):
		counts[row["request_type"]] = counts.get(row["request_type"], 0) + row["n"]
	return {
		"by_status": {row["status"]: row["n"] for row in by_status},
		"pending_by_type": [
			{"request_type": name, "n": n}
			for name, n in sorted(counts.items(), key=lambda item: (-item[1], item[0] or ""))
		],
		"overdue_days": OVERDUE.days,
		"pending_overdue": overdue[0]["n"] if overdue else 0,
		"oldest_pending_days": (now - oldest[0]["creation"]).days if oldest else None,
	}


@frappe.whitelist(methods=["GET"])
def absences() -> dict:
	"""Approved absences that cover today, and those that start in the next 7 days, by the day they start on."""
	frappe.only_for(SPACE_ROLES)
	today = frappe.utils.now_datetime().replace(hour=0, minute=0, second=0, microsecond=0)
	tomorrow = today + timedelta(days=1)
	rows = _requests(
		filters=[
			["status", "=", "Approved"],
			["request_type", "in", list(ABSENCE_TYPES)],
			["end_at", ">=", today],
			["start_at", "<", today + timedelta(days=UPCOMING_DAYS + 1)],
		],
		fields=[*ABSENCE_FIELDS, "is_health"],
		limit_page_length=0,  # cut below, by day: a cut by time would follow the hours of a private request
	)
	rows = _hide_health_types(sorted(rows, key=by_day)[:ABSENCE_LIMIT])
	return {
		"today": [row for row in rows if row["start_at"] < tomorrow],
		"upcoming": [row for row in rows if row["start_at"] >= tomorrow],
	}


@frappe.whitelist(methods=["GET"])
def payroll_list(limit: int = 36) -> dict:
	"""The VET Payroll Months, latest first, and how many there are in each status. Month, status and counts only."""
	frappe.only_for(PAY_ROLES)
	rows = frappe.get_list(
		PAYROLL_MONTH,
		fields=list(PAYROLL_FIELDS),
		order_by="month desc",
		limit_page_length=_limit(limit),
	)
	by_status = frappe.get_list(
		PAYROLL_MONTH,
		fields=["status", {"COUNT": "*", "as": "n"}],
		group_by="status",
		limit_page_length=MAX_LIMIT,
	)
	return {"rows": rows, "by_status": {row["status"]: row["n"] for row in by_status}}


@frappe.whitelist(methods=["GET"])
def employee_list(
	status: str = "Active", search: str = "", limit: int = MAX_LIMIT, no_manager: bool = False
) -> dict:
	"""Employees by name with their direct manager, optionally of one status (empty: any), with a text in the name and
	without a manager, and how many match."""
	frappe.only_for(SPACE_ROLES)
	filters = []
	if status_filter := _status(status, EMPLOYEE_STATUSES):
		filters.append(status_filter)
	if search.strip():
		filters.append(["employee_name", "like", f"%{search.strip()}%"])
	if no_manager:
		filters.append(["name", "in", _without_manager(filters) or [""]])
	rows = frappe.get_list(
		EMPLOYEE,
		filters=filters,
		fields=[*EMPLOYEE_FIELDS, "reports_to"],
		order_by="employee_name asc",
		limit_page_length=_limit(limit),
	)
	managers = {row["reports_to"] for row in rows} - {None, ""}
	names = {}
	if managers:
		found = frappe.get_list(
			EMPLOYEE,
			filters=[["name", "in", sorted(managers)]],
			fields=["name", "employee_name"],
			limit_page_length=0,
		)
		names = {row["name"]: row["employee_name"] for row in found}
	for row in rows:
		row["manager_name"] = names.get(row.pop("reports_to"))
	return {"rows": rows, "total": _count(EMPLOYEE, filters)}


def _without_manager(filters: list) -> list[str]:
	"""Who of `filters` has no direct manager and should have one: the board (`VET HR Viewer`) answers to nobody."""
	rows = frappe.get_list(
		EMPLOYEE,
		filters=[*filters, ["reports_to", "is", "not set"]],
		fields=["name", "user_id"],
		limit_page_length=0,
	)
	users = [row["user_id"] for row in rows if row["user_id"]]
	board = frappe.get_all(
		"Has Role",
		filters={"role": access_fields.VIEWER, "parenttype": "User", "parent": ["in", users or [""]]},
		pluck="parent",
	)
	return [row["name"] for row in rows if row["user_id"] not in board]


def _upcoming(fields: tuple[str, ...], filters: list, today) -> list[dict] | None:
	"""Active employees matching `filters`, soonest first, with the one date of `fields` as `date` and `days` from today.
	None for who may not read employees (the role `VET HR Viewer` alone)."""
	if not frappe.has_permission(EMPLOYEE, "read"):
		return None
	rows = frappe.get_list(
		EMPLOYEE,
		filters=[["status", "=", "Active"], *filters],
		fields=list(fields),
		order_by=f"{fields[-1]} asc",
		limit_page_length=UPCOMING_LIMIT,
	)
	for row in rows:
		row["date"] = row.pop(fields[-1])
		row["days"] = (row["date"] - today).days
	return rows


def _joiners(filters: list, today) -> list[dict] | None:
	"""Who joins in the window of `filters`; for HR Manager, who of them has no account to link (`identity`)."""
	manager = "HR Manager" in frappe.get_roles()
	rows = _upcoming(("user_id", *JOINER_FIELDS) if manager else JOINER_FIELDS, filters, today)
	if manager:
		for row in rows or []:
			row["no_account"] = not row.pop("user_id")
	return rows


def _is_contract(row: dict) -> bool:
	"""Whether the paper is a contract: not an addendum, a change of one, or a decision that names no contract type."""
	if row["document_kind"] == ADDENDUM or row["contract_type"] in CONTRACT_CHANGES:
		return False
	return bool(row["contract_type"]) or row["document_kind"] != DECISION


def _contract_ends(today) -> list[dict] | None:
	"""Active employees whose newest contract by start date ends in the next days or ended in the last ones, soonest first,
	then those whose newest one is fixed-term or a trial without an end date (`date` and `days` None: the DocType allows
	it, and an import can leave it out). None for who may not read contracts or employees."""
	if not all(frappe.has_permission(doctype, "read") for doctype in (CONTRACT, EMPLOYEE)):
		return None
	newest: dict[str, tuple] = {}
	for row in frappe.get_list(CONTRACT, fields=list(CONTRACT_FIELDS), limit_page_length=0):
		if _is_contract(row):
			end = None if row["contract_type"] == OPEN_ENDED else row["end_date"]
			no_end = row["contract_type"] in (FIXED_TERM, TRIAL) and not end
			# A trial signed on the same day as the contract that follows it gives way to that contract.
			dates = (row["start_date"], row["contract_type"] != TRIAL, end or date.max, no_end)
			newest[row["employee"]] = max(dates, newest.get(row["employee"], dates))
	first, last = today - timedelta(days=CONTRACT_ENDED_DAYS), today + timedelta(days=CONTRACT_DAYS)
	ends = {
		employee: None if no_end else end
		for employee, (_start, _not_trial, end, no_end) in newest.items()
		if no_end or first <= end <= last
	}
	if not ends:
		return []
	rows = frappe.get_list(
		EMPLOYEE,
		filters=[["status", "=", "Active"], ["name", "in", list(ends)]],
		fields=list(UPCOMING_BASE),
		limit_page_length=0,
	)
	for row in rows:
		end = row["date"] = ends[row["name"]]
		row["days"] = (end - today).days if end else None
	return sorted(rows, key=lambda row: (row["date"] or date.max, row["name"]))[:UPCOMING_LIMIT]


def _no_contract(today) -> list[dict] | None:
	"""Who works already and has no paper that is a contract, the longest at work first (`date` is the joining date). Who is
	past the last working day has a group of their own. None for who may not read contracts or employees."""
	if not frappe.has_permission(CONTRACT, "read"):
		return None
	papers = frappe.get_list(CONTRACT, fields=list(CONTRACT_FIELDS), limit_page_length=0)
	have = {row["employee"] for row in papers if _is_contract(row)}
	out = sorted(have | {row["name"] for row in _left_active(today) or []})
	filters = [["date_of_joining", "is", "set"], ["date_of_joining", "<=", today]]
	if out:
		filters.append(["name", "not in", out])
	return _upcoming(JOINER_FIELDS, filters, today)


def _no_account(today) -> list[dict]:
	"""Who joined before this month, still works and has no account, the longest at work first. For HR Manager, who can
	link one (`identity`); nothing for anyone else."""
	if "HR Manager" not in frappe.get_roles():
		return []
	filters = [
		["date_of_joining", "is", "set"],
		["date_of_joining", "<", today.replace(day=1)],
		["user_id", "is", "not set"],
	]
	if gone := [row["name"] for row in _left_active(today) or []]:
		filters.append(["name", "not in", gone])
	rows = _upcoming(JOINER_FIELDS, filters, today) or []
	for row in rows:
		row["no_account"] = True
	return rows


def _leave_check(today) -> list[dict] | None:
	"""Whose annual leave the last nightly run left to HR, the most pressing first: one row per person with why (`reason`,
	of `leave_month.TO_CHECK`), and whether a Leave Adjustment of theirs was submitted this year (`adjusted`: the day may be
	given already). Someone who left is among them. None for who is not HR or may not read employees."""
	from vet_hrm import leave_month

	if not _is_hr() or not frappe.has_permission(EMPLOYEE, "read"):
		return None
	reasons = {}
	for reason, employees in leave_month.to_check().items():
		for employee in employees:
			reasons.setdefault(employee, reason)
	if not reasons:
		return []
	people = {
		row["name"]: row
		for row in frappe.get_list(
			EMPLOYEE,
			filters=[["name", "in", list(reasons)]],
			fields=list(UPCOMING_BASE),
			limit_page_length=0,
		)
	}
	adjusted = set(
		frappe.get_all(
			"Leave Adjustment",
			filters=[
				["employee", "in", list(reasons)],
				["leave_type", "=", rules.ANNUAL_LEAVE],
				["docstatus", "=", 1],
				["creation", ">=", today.replace(month=1, day=1)],
			],
			pluck="employee",
		)
	)
	return [
		{**people[employee], "date": None, "days": None, "reason": reason, "adjusted": employee in adjusted}
		for employee, reason in reasons.items()
		if employee in people
	][:UPCOMING_LIMIT]


def _holiday_year(today) -> int | None:
	"""The year to make a Holiday List for, when the list in force for a company with active staff ends before the year does:
	from 1 December the next one first (a gap in the last days of this year must not hide it), then this one."""
	from vet_hrm.attendance import workday

	rows = frappe.get_list(
		EMPLOYEE,
		filters=[["status", "=", "Active"]],
		fields=["company"],
		group_by="company",
		limit_page_length=UPCOMING_LIMIT,
	)
	companies = {row["company"]: None for row in rows}
	for year in (today.year + 1, today.year) if today.month == 12 else (today.year,):
		if workday.holiday_gaps(companies, max(today, date(year, 1, 1)), date(year, 12, 31)):
			return year
	return None


def _between(field: str, start, end) -> list:
	return [[field, ">=", start], [field, "<=", end]]


def _probation(today) -> list[dict] | None:
	"""Whose probation ends in the next days and is not confirmed yet."""
	window = _between("scheduled_confirmation_date", today, today + timedelta(days=PROBATION_DAYS))
	return _upcoming(PROBATION_FIELDS, [*window, ["final_confirmation_date", "is", "not set"]], today)


def _left_active(today) -> list[dict] | None:
	"""Who is past the last working day with a profile still Active."""
	# `is set`: Frappe reads an empty date as earlier than any day.
	return _upcoming(LEFT_FIELDS, [["relieving_date", "is", "set"], ["relieving_date", "<", today]], today)


def _goes_on(row, other) -> bool:
	"""Whether `other` registers the same dependant past the end of `row`, with no month without a deduction between."""
	end = row["registered_to"]
	return (
		(other["parent"], other["full_name"].strip().casefold())
		== (row["parent"], row["full_name"].strip().casefold())
		and (not other["registered_to"] or other["registered_to"] > end)
		and other["registered_from"] < (end.replace(day=1) + timedelta(days=62)).replace(day=1)
	)


def _dependants(today) -> list[dict] | None:
	"""Active employees with a family deduction that ends this month or the next, soonest first: `count` dependants of a
	person end on `date`, without those whose next row goes on after it. Nothing else of a dependant leaves here. None
	for who may not read their field level."""
	may_read = set(frappe.get_roles()) & set(access_fields.LEVEL_ROLES[access_fields.PII])
	if not may_read or not frappe.has_permission(EMPLOYEE, "read"):
		return None
	first = today.replace(day=1)
	last = (first + timedelta(days=62)).replace(day=1) - timedelta(days=1)
	registered = frappe.get_all(
		DEPENDANT,
		filters=[
			["parenttype", "=", EMPLOYEE],
			["registered_from", "is", "set"],  # a row without a start counts in no month
		],
		fields=["parent", "full_name", "registered_from", "registered_to"],
	)
	ends = Counter(
		(row["parent"], row["registered_to"])
		for row in registered
		if row["registered_to"]
		and first <= row["registered_to"] <= last
		and not any(_goes_on(row, other) for other in registered)
	)
	if not ends:
		return []
	people = {
		row["name"]: row
		for row in frappe.get_list(
			EMPLOYEE,
			filters=[
				["status", "=", "Active"],
				["name", "in", sorted({employee for employee, _end in ends})],
			],
			fields=list(UPCOMING_BASE),
			limit_page_length=0,
		)
	}
	rows = [
		{**people[employee], "date": end, "days": (end - today).days, "count": count}
		for (employee, end), count in ends.items()
		if employee in people
	]
	return sorted(rows, key=lambda row: (row["date"], row["name"]))[:UPCOMING_LIMIT]


@frappe.whitelist(methods=["GET"])
def upcoming() -> dict:
	"""Probation reviews that fall in the next days, contracts that end then or have just ended, who works without one or
	without an account, who
	is past the last working day with a profile still Active, whose annual leave the last night left to HR, the family
	deductions that end this month or the next, and the joiners of this month and the next days; for HR Manager a joiner
	says whether an account is still missing. A part is None for who may not read it."""
	frappe.only_for(SPACE_ROLES)
	today = frappe.utils.now_datetime().date()
	joined = _between("date_of_joining", today.replace(day=1), today + timedelta(days=JOINER_DAYS))
	return {
		"probation": _probation(today),
		"contract": _contract_ends(today),
		"no_contract": _no_contract(today),
		"no_account": _no_account(today),
		"left_active": _left_active(today),
		"leave_check": _leave_check(today),
		"dependants": _dependants(today),
		"joiners": _joiners(joined, today),
	}


# ---------------------------------------------------------------- "Việc hôm nay"


def _work(key: str, count: int, urgent: bool = False, **facts) -> list[dict]:
	"""One piece of work with how many wait, or none when nobody does."""
	return [{"key": key, "count": count, "urgent": urgent, **facts}] if count else []


def _requests_work(_today) -> list[dict]:
	# One entry, not one more for the late ones: the count is the rows of the list it opens, which has no such filter.
	waiting = request_summary()
	return _work(
		"requests",
		waiting["by_status"].get(PENDING, 0),
		waiting["pending_overdue"] > 0,
		overdue=waiting["pending_overdue"],
		overdue_days=waiting["overdue_days"],
		oldest_days=waiting["oldest_pending_days"],
	)


def _attendance_work(today) -> list[dict]:
	"""For each open month, one with an unlocked record (a month with no records yet is not listed): the people whose
	unverified punches keep it from being locked, and the board's queue when it holds a person-day or blank days to look
	at, counted as the board counts it (so `unverified` of its rows are those people again). Without either the queue is
	those people and pending requests, which have entries of their own."""
	from vet_hrm.attendance import board

	rows = frappe.get_list(
		WORKDAY,
		filters=[["locked", "=", 0]],
		fields=["month", {"SUM": "blocked", "as": "n"}],
		group_by="month",
		order_by="month asc",
		limit_page_length=MAX_LIMIT,
	)
	queues = board.queues_of([row["month"] for row in rows])
	this_month = today.isoformat()[:7]
	work = []
	for row in rows:
		month = row["month"]
		urgent = month < this_month
		work += _work("attendance", int(row["n"]), urgent, month=month)
		kinds = Counter(item["kind"] for item in queues[month])
		if kinds["day"] or kinds["absent"]:
			work += _work("board_queue", kinds.total(), urgent, month=month, unverified=kinds["blocked"])
	return work


def _left_active_work(today) -> list[dict]:
	rows = _left_active(today) or []
	return _work("left_active", len(rows), True, days=-rows[0]["days"] if rows else None)


def _contract_work(today) -> list[dict]:
	days = [row["days"] for row in _contract_ends(today) or []]
	ended, no_end = sum(d is not None and d < 0 for d in days), days.count(None)
	ahead = [d for d in days if d is not None and d >= 0]
	return _work(
		"contract",
		len(days),
		bool(ended or no_end),
		ended=ended,
		no_end=no_end,
		days=min(ahead, default=None),
	)


def _no_contract_work(today) -> list[dict]:
	return _work("no_contract", len(_no_contract(today) or []))


def _leave_check_work(today) -> list[dict]:
	return _work("leave_check", len(_leave_check(today) or []))


def _no_manager_work(_today) -> list[dict]:
	return _work("no_manager", len(_without_manager([["status", "=", "Active"]])))


def _probation_work(today) -> list[dict]:
	rows = _probation(today) or []
	days = rows[0]["days"] if rows else None
	return _work("probation", len(rows), days == 0, days=days)


def _pay_work(_today) -> list[dict]:
	"""The slips of the payroll month in progress whose person has no bank record or no MISA code: the slips and the two
	flags of the pay sheet (`payrun._sheet`), so the counts are the rows its filter shows. Employee ids only."""
	from vet_hrm.payroll import month as pay
	from vet_hrm.payroll import payrun

	months = frappe.get_list(
		PAYROLL_MONTH,
		filters=[
			["status", "in", [pay.DRAFTED, pay.PUBLISHED, pay.CONFIRMED, pay.PAID]],
			["parallel", "=", 0],
		],
		fields=["name", "month", "status", "company"],
		order_by="month desc",
		limit_page_length=1,
	)
	if not months:
		return []
	[doc] = months
	slips = frappe.get_all(payrun.SLIP, payrun.slip_filters(doc), pluck="employee")
	people = ["in", slips or [""]]
	banked = set(frappe.get_all(payrun.BANK, {"employee": people}, pluck="employee"))
	coded = set(frappe.get_all(EMPLOYEE, {"name": people, "custom_misa_code": ["is", "set"]}, pluck="name"))
	# Once the month is paid a missing account holds nothing up; the MISA file is made after the payment.
	no_bank = 0 if doc["status"] == pay.PAID else sum(employee not in banked for employee in slips)
	return [
		*_work("no_bank", no_bank, doc["status"] == pay.CONFIRMED, month=doc["month"]),
		*_work("no_misa_code", sum(employee not in coded for employee in slips), month=doc["month"]),
	]


def _holiday_work(today) -> list[dict]:
	year = _holiday_year(today)
	return _work("holiday_list", int(year is not None), year == today.year, year=year)


def _leave_work(_today) -> list[dict]:
	from vet_hrm.requests import approval

	rows = approval.leave_awaiting_submit()  # the rows of `leave_to_submit`, the earliest leave first
	return _work("leave_to_submit", len(rows), from_date=rows[0]["from_date"] if rows else None)


def _checkin_work(_today) -> list[dict]:
	from vet_hrm import portal

	return _work("checkin_closed", int(not portal._is_open()), urgent=True)


# So many people punched today and none through the office network: it is down, or its address is no longer the listed one.
NETWORK_UNSEEN_FROM = 10


def _office_network_work(today) -> list[dict]:
	from vet_hrm import checkin

	if not frappe.conf.get(checkin.NETWORKS):
		return []
	punches = frappe.get_all(
		"Employee Checkin",
		filters={"time": [">=", today], "custom_vet_source": "self"},
		fields=["employee", checkin.BY_NETWORK],
	)
	if any(punch[checkin.BY_NETWORK] for punch in punches):
		return []
	people = len({punch.employee for punch in punches})
	return _work("office_network", people if people >= NETWORK_UNSEEN_FROM else 0)


def _complaint_work(_today) -> list[dict]:
	"""The complaints (of workdays or a payslip, `confirm.py`) HR has not closed: the count alone."""
	return _work(
		"complaints", _count(access_fields.GRIEVANCE, [["status", "in", ["Open", "Investigated"]]]) or 0
	)


def _advances_work(_today) -> list[dict]:
	return _work("advances", _count(ADVANCE, [["status", "=", PENDING]]) or 0)


# The most urgent first. A viewer decides requests (the board's step) and only reads the rest, which is HR's work.
REQUESTS_WORK = {"requests": _requests_work}
HR_WORK = {
	"checkin_closed": _checkin_work,
	"office_network": _office_network_work,
	"attendance": _attendance_work,
	"left_active": _left_active_work,
	"contract": _contract_work,
	"no_contract": _no_contract_work,
	"leave_check": _leave_check_work,
	"no_manager": _no_manager_work,
	"probation": _probation_work,
	"pay": _pay_work,
	"holiday_list": _holiday_work,
	"leave_to_submit": _leave_work,
	"complaints": _complaint_work,
	**REQUESTS_WORK,
	"advances": _advances_work,
}


@frappe.whitelist(methods=["GET"])
def today() -> dict:
	"""What waits for the reader today: `work`, one entry per piece of work with something in it, the urgent ones first,
	each with the count of the screen or panel it opens; `failed`, the parts that could not be read (an Error Log each),
	so one broken part neither takes the page away nor passes for "nothing waits"."""
	frappe.only_for(SPACE_ROLES)
	day = frappe.utils.now_datetime().date()
	work, failed = [], []
	for name, waiting in (HR_WORK if _is_hr() else REQUESTS_WORK).items():
		try:
			work += waiting(day)
		except frappe.PermissionError:
			continue  # not this reader's
		except Exception as error:
			failed.append(name)
			# The frames alone: a message or a local of the pay part could name a person or an amount.
			frames = "".join(traceback.format_tb(error.__traceback__))
			frappe.log_error(
				title=f"{type(error).__name__} in the work of today: {name}",
				message=frames,
				defer_insert=True,
			)
	# Late requests come before everything else, the others keep their place.
	work.sort(key=lambda entry: (not entry["urgent"], entry["urgent"] and entry["key"] != "requests"))
	return {"work": work, "failed": failed}
