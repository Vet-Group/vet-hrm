"""Read methods of the HR space of the Workspace (ADR-14): the numbers of the overview and the lists of requests,
payroll months and employees.

Every read goes through `frappe.get_list`, so the permission rules and query conditions of vet_hrm apply as they do in
the Desk. The field lists below are the whole answer: no salary, pay, bank or personal field, no amount, and nothing of
a payroll month but its name, month, status and counts. Pay DocTypes and the health notes are never read. A test keeps
the lists apart from `vet_hrm.access_fields.FIELDS`.
"""

import frappe
from frappe import _

from vet_hrm import access_fields

REQUEST, ADVANCE, PAYROLL_MONTH, EMPLOYEE = (
	"VET HR Request",
	"VET Salary Advance",
	"VET Payroll Month",
	"Employee",
)

MAX_LIMIT = 200
PENDING = "Pending"
REQUEST_STATUSES = ("Draft", "Pending", "Approved", "Rejected", "Cancelled")
EMPLOYEE_STATUSES = ("Active", "Inactive", "Suspended", "Left")

REQUEST_FIELDS = ("name", "employee_name", "request_type", "start_at", "end_at", "status")
PAYROLL_FIELDS = ("name", "month", "status")
EMPLOYEE_FIELDS = ("name", "employee_name", "department", "designation", "status", "date_of_joining")
# The roles behind erp's `hr.page` key: the methods refuse anyone else, not only hide the screens.
SPACE_ROLES = (*access_fields.HR, access_fields.VIEWER)


def _limit(limit: int) -> int:
	return max(1, min(int(limit), MAX_LIMIT))


def _status(value: str, allowed: tuple[str, ...]) -> list | None:
	"""A filter on `status`, or None for no status; a value outside `allowed` is refused."""
	if not value:
		return None
	if value not in allowed:
		frappe.throw(_("Unknown status"), frappe.ValidationError)
	return ["status", "=", value]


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
def request_list(status: str = "", limit: int = 100) -> list[dict]:
	"""The latest VET HR Requests, newest first, optionally of one status."""
	frappe.only_for(SPACE_ROLES)
	status_filter = _status(status, REQUEST_STATUSES)
	rows = frappe.get_list(
		REQUEST,
		filters=[status_filter] if status_filter else [],
		fields=[*REQUEST_FIELDS, "is_health"],
		order_by="creation desc",
		limit_page_length=_limit(limit),
	)
	# Who is on sick or maternity leave is health data: only the HR roles see the type of such a request.
	hr = bool(set(frappe.get_roles()) & set(access_fields.HR))
	for row in rows:
		if row.pop("is_health", 0) and not hr:
			row["request_type"] = None
	return rows


@frappe.whitelist(methods=["GET"])
def payroll_list(limit: int = 36) -> dict:
	"""The VET Payroll Months, latest first, and how many there are in each status. Month, status and counts only."""
	frappe.only_for(SPACE_ROLES)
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
def employee_list(status: str = "Active", search: str = "", limit: int = MAX_LIMIT) -> list[dict]:
	"""Employees by name, optionally of one status (empty: any) and with a text in the name."""
	frappe.only_for(SPACE_ROLES)
	filters = []
	if status_filter := _status(status, EMPLOYEE_STATUSES):
		filters.append(status_filter)
	if search.strip():
		filters.append(["employee_name", "like", f"%{search.strip()}%"])
	return frappe.get_list(
		EMPLOYEE,
		filters=filters,
		fields=list(EMPLOYEE_FIELDS),
		order_by="employee_name asc",
		limit_page_length=_limit(limit),
	)
