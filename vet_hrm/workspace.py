"""Read methods of the HR space of the Workspace (ADR-14): the numbers of the overview and the lists of requests,
payroll months and employees.

Every read goes through `frappe.get_list`, so the permission rules and query conditions of vet_hrm apply as they do in
the Desk. The field lists below are the whole answer: no salary, pay, bank or personal field, no amount, and nothing of
a payroll month but its name, month, status and counts. Pay DocTypes and the health notes are never read. A test keeps
the lists apart from `vet_hrm.access_fields.FIELDS`.
"""

from datetime import date, timedelta

import frappe
from frappe import _

from vet_hrm import access_fields
from vet_hrm.requests import rules

REQUEST, ADVANCE, PAYROLL_MONTH, EMPLOYEE, CONTRACT = (
	"VET HR Request",
	"VET Salary Advance",
	"VET Payroll Month",
	"Employee",
	"VET Employment Contract",
)

MAX_LIMIT = 200
# A page of "Đơn từ". "Tải thêm" asks for a page more; the ceiling on pages is far above what HR lists.
PAGE = 50
MAX_PAGES = 200
PENDING = "Pending"
REQUEST_STATUSES = ("Draft", "Pending", "Approved", "Rejected", "Cancelled")
EMPLOYEE_STATUSES = ("Active", "Inactive", "Suspended", "Left")

REQUEST_FIELDS = ("name", "employee_name", "request_type", "start_at", "end_at", "status", "creation")
ABSENCE_FIELDS = ("name", "employee_name", "request_type", "start_at", "end_at")
PAYROLL_FIELDS = ("name", "month", "status")
EMPLOYEE_FIELDS = ("name", "employee_name", "department", "designation", "status", "date_of_joining")
# The roles behind erp's `hr.page` key: the methods refuse anyone else, not only hide the screens.
SPACE_ROLES = (*access_fields.HR, access_fields.VIEWER)
# The pay screens (erp's `hr.pay` key) also open to the accounting payroll readers, who see nothing else of the space.
PAY_ROLES = (*SPACE_ROLES, "VET Payroll Reader")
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
FIXED_TERM, OPEN_ENDED = "Có thời hạn", "Không thời hạn"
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


def _hide_health_types(rows: list[dict]) -> list[dict]:
	"""Who is on sick or maternity leave is health data: only the HR roles see the type of such a request.

	Drops `is_health` from every row, so it never leaves the method."""
	hr = _is_hr()
	for row in rows:
		if row.pop("is_health", 0) and not hr:
			row["request_type"] = None
	return rows


def _count(doctype: str, filters: list) -> int | None:
	"""The number of records the user may read, or None when the user may not read the DocType."""
	if not frappe.has_permission(doctype, "read"):
		return None
	rows = frappe.get_list(doctype, filters=filters, fields=[{"COUNT": "*", "as": "n"}], limit_page_length=1)
	return rows[0]["n"] if rows else 0


@frappe.whitelist(methods=["GET"])
def overview() -> dict:
	"""Counts for the overview cards (None where the user may not read the DocType) and the latest payroll month."""
	frappe.only_for(SPACE_ROLES)
	latest = None
	if frappe.has_permission(PAYROLL_MONTH, "read"):
		rows = frappe.get_list(
			PAYROLL_MONTH,
			fields=["name", "month", "status"],
			order_by="month desc",
			limit_page_length=1,
		)
		latest = rows[0] if rows else None
	return {
		"requests_pending": _count(REQUEST, [["status", "=", PENDING]]),
		"advances_pending": _count(ADVANCE, [["status", "=", PENDING]]),
		"employees_active": _count(EMPLOYEE, [["status", "=", "Active"]]),
		"latest_payroll_month": latest,
	}


@frappe.whitelist(methods=["GET"])
def request_list(status: str = "", limit: int = PAGE, pages: int = 1) -> list[dict]:
	"""VET HR Requests, optionally of one status: the pending ones oldest first (the one that waited longest is decided
	first), the others newest first. `pages` pages of `limit` rows."""
	frappe.only_for(SPACE_ROLES)
	status_filter = _status(status, REQUEST_STATUSES)
	rows = frappe.get_list(
		REQUEST,
		filters=[status_filter] if status_filter else [],
		fields=[*REQUEST_FIELDS, "is_health"],
		order_by="creation asc, name asc" if status == PENDING else "creation desc, name desc",
		limit_page_length=_limit(limit) * max(1, min(int(pages), MAX_PAGES)),
	)
	now = frappe.utils.now_datetime()
	for row in _hide_health_types(rows):
		created = row.pop("creation")
		waited = now - created if row["status"] == PENDING else None
		row["waiting_days"] = waited.days if waited else None
		row["overdue"] = bool(waited and waited > OVERDUE)
	_add_design_items(rows)
	return rows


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
def request_summary() -> dict:
	"""How many requests are in each status, and what waits: pending ones by type, how many are overdue, the oldest."""
	frappe.only_for(SPACE_ROLES)
	by_status = frappe.get_list(
		REQUEST,
		fields=["status", {"COUNT": "*", "as": "n"}],
		group_by="status",
		limit_page_length=MAX_LIMIT,
	)
	by_type = frappe.get_list(
		REQUEST,
		filters=[["status", "=", PENDING]],
		fields=["request_type", "is_health", {"COUNT": "*", "as": "n"}],
		group_by="request_type, is_health",
		limit_page_length=MAX_LIMIT,
	)
	now = frappe.utils.now_datetime()
	overdue = frappe.get_list(
		REQUEST,
		filters=[["status", "=", PENDING], ["creation", "<", now - OVERDUE]],
		fields=[{"COUNT": "*", "as": "n"}],
		limit_page_length=1,
	)
	oldest = frappe.get_list(
		REQUEST,
		filters=[["status", "=", PENDING]],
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
	"""Approved absences that cover today, and those that start in the next 7 days, in the order they start."""
	frappe.only_for(SPACE_ROLES)
	today = frappe.utils.now_datetime().replace(hour=0, minute=0, second=0, microsecond=0)
	tomorrow = today + timedelta(days=1)
	rows = frappe.get_list(
		REQUEST,
		filters=[
			["status", "=", "Approved"],
			["request_type", "in", list(ABSENCE_TYPES)],
			["end_at", ">=", today],
			["start_at", "<", today + timedelta(days=UPCOMING_DAYS + 1)],
		],
		fields=[*ABSENCE_FIELDS, "is_health"],
		order_by="start_at asc",
		limit_page_length=ABSENCE_LIMIT,
	)
	rows = _hide_health_types(rows)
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
def employee_list(status: str = "Active", search: str = "", limit: int = MAX_LIMIT) -> dict:
	"""Employees by name, optionally of one status (empty: any) and with a text in the name, and how many match."""
	frappe.only_for(SPACE_ROLES)
	filters = []
	if status_filter := _status(status, EMPLOYEE_STATUSES):
		filters.append(status_filter)
	if search.strip():
		filters.append(["employee_name", "like", f"%{search.strip()}%"])
	rows = frappe.get_list(
		EMPLOYEE,
		filters=filters,
		fields=list(EMPLOYEE_FIELDS),
		order_by="employee_name asc",
		limit_page_length=_limit(limit),
	)
	return {"rows": rows, "total": _count(EMPLOYEE, filters)}


def _upcoming(fields: tuple[str, ...], filters: list, today) -> list[dict]:
	"""Active employees matching `filters`, soonest first, with the one date of `fields` as `date` and `days` from today."""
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


def _is_contract(row: dict) -> bool:
	"""Whether the paper is a contract: not an addendum, a change of one, or a decision that names no contract type."""
	if row["document_kind"] == ADDENDUM or row["contract_type"] in CONTRACT_CHANGES:
		return False
	return bool(row["contract_type"]) or row["document_kind"] != DECISION


def _contract_ends(today) -> list[dict] | None:
	"""Active employees whose newest contract by start date ends in the next days or ended in the last ones, soonest first,
	then those whose newest one is fixed-term without an end date (`date` and `days` None: the DocType allows it, and an
	import can leave it out). None for who may not read contracts."""
	if not frappe.has_permission(CONTRACT, "read"):
		return None
	newest: dict[str, tuple] = {}
	for row in frappe.get_list(CONTRACT, fields=list(CONTRACT_FIELDS), limit_page_length=0):
		if _is_contract(row):
			end = None if row["contract_type"] == OPEN_ENDED else row["end_date"]
			no_end = row["contract_type"] == FIXED_TERM and not end
			dates = (row["start_date"], end or date.max, no_end)
			newest[row["employee"]] = max(dates, newest.get(row["employee"], dates))
	first, last = today - timedelta(days=CONTRACT_ENDED_DAYS), today + timedelta(days=CONTRACT_DAYS)
	ends = {
		employee: None if no_end else end
		for employee, (_start, end, no_end) in newest.items()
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


@frappe.whitelist(methods=["GET"])
def upcoming() -> dict:
	"""Probation reviews that fall in the next days, contracts that end then or have just ended, who is past the last
	working day with a profile still Active, the joiners of this month and the next days, and the year that still needs a
	Holiday List."""
	frappe.only_for(SPACE_ROLES)
	today = frappe.utils.now_datetime().date()

	def between(field: str, start, days: int) -> list:
		return [[field, ">=", start], [field, "<=", today + timedelta(days=days)]]

	return {
		"probation": _upcoming(
			PROBATION_FIELDS,
			[
				*between("scheduled_confirmation_date", today, PROBATION_DAYS),
				["final_confirmation_date", "is", "not set"],
			],
			today,
		),
		"contract": _contract_ends(today),
		# `is set`: Frappe reads an empty date as earlier than any day.
		"left_active": _upcoming(
			LEFT_FIELDS, [["relieving_date", "is", "set"], ["relieving_date", "<", today]], today
		),
		"joiners": _upcoming(
			JOINER_FIELDS, between("date_of_joining", today.replace(day=1), JOINER_DAYS), today
		),
		"holiday_year": _holiday_year(today),
	}
