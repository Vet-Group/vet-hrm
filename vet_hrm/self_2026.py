"""A person's own HR data of 2026, for the screen "Dữ liệu 2026 của tôi" of the HR space: the monthly workdays, the
requests and the leave, and the payslips of 2026 twice: the Lark payslip that was paid, and ERP's trial computation.

None of these methods takes an Employee: each reads the Employee whose confirmed identity is the session user
(`identity.employee_of`) and filters every query on it, so a person never reads another's record, whatever the roles of
the account. An account without an Employee reads nothing. The pay DocTypes stay closed to staff in the Desk (the
Employee role has no rule on them): the amounts are read here, for that Employee only, and every read of them writes an
Access Log row. No bank account, no personal field and no note of a request is ever answered.
"""

import re

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.utils import flt, nowdate

from vet_hrm import payslip_labels
from vet_hrm.errors import safe_error
from vet_hrm.identity import employee_of

YEAR = 2026
WORKDAY, WORKDAY_DAY = "VET Monthly Workday", "VET Workday Day"
REQUEST, LEAVE = "VET HR Request", "Leave Application"
LARK_PAYSLIP, LARK_PAYSLIP_LINE = "VET Lark Payslip", "VET Lark Payslip Line"
SALARY_SLIP, SALARY_DETAIL = "Salary Slip", "Salary Detail"
# The flag of the slips of the 2026 parallel run (paid through Lark, nothing posted; `payroll.fields`). A site that does
# not have the field yet has no such slip: `payslips` then says ERP's side is not ready.
PAID_VIA_LARK = "custom_vn_paid_via_lark"

MONTH = re.compile(rf"{YEAR}-(0[1-9]|1[0-2])")
FIRST_DAY, LAST_DAY = f"{YEAR}-01-01", f"{YEAR}-12-31"
MAX_ROWS = 200

WORKDAY_FIELDS = (
	"name",
	"month",
	"month_total",
	"day_total",
	"punch_total",
	"holiday_credit",
	"locked",
	"blocked",
	"unverified_checkins",
	"employee_confirmed_on",
)
DAY_FLOATS = ("morning", "afternoon", "request_cong", "day_final")
DAY_FLAGS = ("late", "early", "forgot_out", "wrong_location", "no_credit", "holiday")
# No reason, no decision note, no approver: a request is read here for what it is and where it stands.
REQUEST_FIELDS = (
	"name",
	"request_type",
	"session",
	"start_at",
	"end_at",
	"status",
	"waiting_on",
	"leave_application",
)
LEAVE_FIELDS = ("name", "leave_type", "from_date", "to_date", "total_leave_days", "half_day", "status")
SLIP_FIELDS = ["name", "start_date", "end_date", "payment_days", "gross_pay", "total_deduction", "net_pay"]


def _own() -> str | None:
	"""The session user's Employee. Every answer of this module is one person's, so none is cached (as `run.py` does)."""
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return employee_of(frappe.session.user)


def _safe(compute, *args):
	"""`compute(*args)`, its failure reported without a message or locals: the pay and day rows are only in the frames
	of `compute`, and a traceback logged with its locals must never carry them."""
	try:
		return compute(*args)
	except Exception as error:
		raise safe_error(error) from None


def _day(value) -> str | None:
	return str(value)[:10] if value else None


def _month_row(row: dict, days: set[str]) -> dict:
	return {
		"month": row.month,
		"month_total": flt(row.month_total),
		"day_total": flt(row.day_total),
		"punch_total": flt(row.punch_total),
		"holiday_credit": flt(row.holiday_credit),
		"locked": bool(row.locked),
		"blocked": bool(row.blocked),
		"unverified_checkins": row.unverified_checkins or 0,
		"confirmed_on": str(row.employee_confirmed_on) if row.employee_confirmed_on else None,
		"has_days": row.name in days,
	}


def _workday_rows(employee: str, month: str | None = None) -> list[dict]:
	filters = {"employee": employee, "month": month or ["like", f"{YEAR}-%"]}
	rows = frappe.get_list(
		WORKDAY, filters=filters, fields=list(WORKDAY_FIELDS), order_by="month desc", limit_page_length=12
	)
	if not rows:
		return []
	with_days = set(
		frappe.get_all(
			WORKDAY_DAY,
			filters={"parent": ["in", [row.name for row in rows]], "parenttype": WORKDAY},
			pluck="parent",
		)
	)
	return [_month_row(row, with_days) for row in rows]


@frappe.whitelist(methods=["GET"])
def workdays() -> dict:
	"""The session user's own workday totals of each month of 2026, newest first."""
	employee = _own()
	if not employee:
		return {"employee": False, "year": YEAR, "rows": []}
	return {"employee": True, "year": YEAR, "rows": _safe(_workday_rows, employee)}


@frappe.whitelist(methods=["GET"])
def workday_month(month: str) -> dict:
	"""The session user's own totals and day rows of one month `YYYY-MM` of 2026; `found` is false when ERP has none."""
	if not MONTH.fullmatch(month or ""):
		frappe.throw(_("The month is written YYYY-MM, in {0}.").format(YEAR), frappe.ValidationError)
	return _safe(_workday_month, _own(), month)


def _workday_month(employee: str | None, month: str) -> dict:
	rows = _workday_rows(employee, month) if employee else []
	if not rows:
		return {"employee": bool(employee), "found": False, "month": month, "totals": None, "days": []}
	days = frappe.get_all(
		WORKDAY_DAY,
		filters={
			"parent": frappe.db.get_value(WORKDAY, {"employee": employee, "month": month}),
			"parenttype": WORKDAY,
		},
		fields=["date", *DAY_FLOATS, *DAY_FLAGS],
		order_by="date asc",
		limit_page_length=40,
	)
	return {
		"employee": True,
		"found": True,
		"month": month,
		"totals": rows[0],
		"days": [
			{
				"date": _day(day.date),
				**{name: flt(day[name]) for name in DAY_FLOATS},
				**{name: bool(day[name]) for name in DAY_FLAGS},
			}
			for day in days
		],
	}


def _balance_date() -> str:
	"""Today, kept inside the year of the screen."""
	return min(max(nowdate(), FIRST_DAY), LAST_DAY)


def _leave_balances(employee: str) -> list[dict]:
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	allocation = (get_leave_details(employee, _balance_date()) or {}).get("leave_allocation") or {}
	return [
		{
			"leave_type": kind,
			"total": flt(row.get("total_leaves")),
			"taken": flt(row.get("leaves_taken")),
			"pending": flt(row.get("leaves_pending_approval")),
			"remaining": flt(row.get("remaining_leaves")),
		}
		for kind, row in sorted(allocation.items())
	]


@frappe.whitelist(methods=["GET"])
def requests_and_leave() -> dict:
	"""The session user's own requests that start in 2026, their leave applications that no request already shows, and
	the leave balance of each leave type."""
	employee = _own()
	if not employee:
		return {"employee": False, "year": YEAR, "balances": [], "requests": [], "leaves": []}
	return _safe(_requests_and_leave, employee)


def _requests_and_leave(employee: str) -> dict:
	requests = frappe.get_list(
		REQUEST,
		filters={"employee": employee, "start_at": ["between", [FIRST_DAY, f"{LAST_DAY} 23:59:59"]]},
		fields=list(REQUEST_FIELDS),
		order_by="start_at desc",
		limit_page_length=MAX_ROWS,
	)
	shown = {row.leave_application for row in requests if row.leave_application}
	leaves = frappe.get_list(
		LEAVE,
		filters={"employee": employee, "from_date": ["between", [FIRST_DAY, LAST_DAY]]},
		fields=list(LEAVE_FIELDS),
		order_by="from_date desc",
		limit_page_length=MAX_ROWS,
	)
	return {
		"employee": True,
		"year": YEAR,
		"balances": _leave_balances(employee),
		"requests": [
			{
				"name": row.name,
				"label": row.request_type,
				"session": row.session,
				"start": str(row.start_at),
				"end": str(row.end_at) if row.end_at else None,
				"status": row.status,
				"waiting_on": row.waiting_on,
			}
			for row in requests
		],
		"leaves": [
			{
				"leave_type": row.leave_type,
				"from_date": _day(row.from_date),
				"to_date": _day(row.to_date),
				"days": flt(row.total_leave_days),
				"half_day": bool(row.half_day),
				"status": row.status,
			}
			for row in leaves
			if row.name not in shown
		],
	}


def _lark_slips(employee: str) -> dict[str, dict]:
	"""The paid Lark payslips of 2026 by month `YYYY-MM`. Read through `get_all`: the Employee role has no rule on the
	DocType and the line values are level 8, so the Employee filter here is the whole check."""
	slips = frappe.get_all(
		LARK_PAYSLIP,
		filters={"employee": employee, "month": ["between", [FIRST_DAY, LAST_DAY]]},
		fields=["name", "month"],
		order_by="month asc, creation asc",
		limit_page_length=12,
	)
	if not slips:
		return {}
	lines: dict[str, list[dict]] = {}
	for line in frappe.get_all(
		LARK_PAYSLIP_LINE,
		filters={"parent": ["in", [slip.name for slip in slips]], "parenttype": LARK_PAYSLIP},
		fields=["parent", "source", "line", "value"],
		order_by="idx asc",
		limit_page_length=0,
	):
		lines.setdefault(line.parent, []).append(
			{"source": line.source, "line": line.line, "value": flt(line.value)}
		)
	return {
		_day(slip.month)[:7]: {
			"paid": payslip_labels.paid(lines.get(slip.name, [])),
			"sections": payslip_labels.sections(lines.get(slip.name, [])),
		}
		for slip in slips
	}


def _components(details: list, slip: str, table: str | None) -> list[dict]:
	"""The rows of one table of a slip; `table` None: its memo rows (shown on the slip, out of its totals)."""
	return [
		{
			"label": payslip_labels.COMPONENTS.get(row.salary_component, row.salary_component),
			"amount": flt(row.amount),
		}
		for row in details
		if row.parent == slip
		and bool(row.do_not_include_in_total or row.statistical_component) == (table is None)
		and (table is None or row.parentfield == table)
	]


def _erp_slips(employee: str) -> list[dict] | None:
	"""The employee's submitted slips of the 2026 parallel run, or None while the site has no such slips yet (the field of
	the run is not installed)."""
	if not frappe.get_meta(SALARY_SLIP).has_field(PAID_VIA_LARK):
		return None
	return _slip_rows(
		frappe.get_all(
			SALARY_SLIP,
			filters={
				"employee": employee,
				"docstatus": 1,
				PAID_VIA_LARK: 1,
				"start_date": [">=", FIRST_DAY],
				"end_date": ["<=", LAST_DAY],
			},
			fields=SLIP_FIELDS,
			order_by="start_date asc",
			limit_page_length=MAX_ROWS,
		)
	)


def _slip_rows(slips: list) -> list[dict]:
	"""`slips` (rows with `SLIP_FIELDS`) as the answer shows them, with the rows of their earnings, deductions and memo
	tables. The caller has filtered them on one Employee."""
	details = (
		frappe.get_all(
			SALARY_DETAIL,
			filters={"parent": ["in", [slip.name for slip in slips]], "parenttype": SALARY_SLIP},
			fields=[
				"parent",
				"parentfield",
				"salary_component",
				"amount",
				"do_not_include_in_total",
				"statistical_component",
			],
			order_by="idx asc",
			limit_page_length=0,
		)
		if slips
		else []
	)
	return [
		{
			"month": _day(slip.start_date)[:7],
			"from": _day(slip.start_date),
			"to": _day(slip.end_date),
			"payment_days": flt(slip.payment_days),
			"gross": flt(slip.gross_pay),
			"deduction": flt(slip.total_deduction),
			"net": flt(slip.net_pay),
			"earnings": _components(details, slip.name, "earnings"),
			"deductions": _components(details, slip.name, "deductions"),
			"memo": _components(details, slip.name, None),
		}
		for slip in slips
	]


@frappe.whitelist(methods=["GET"])
def payslips() -> dict:
	"""The session user's own payslips of 2026 by month, newest first: `lark` is the payslip that was paid, `erp` the slips
	of ERP's trial computation of the month. Writes an Access Log row for each side that has pay to show."""
	employee = _own()
	if not employee:
		return {"employee": False, "year": YEAR, "erp_ready": False, "months": []}
	return _safe(_payslips, employee)


def _payslips(employee: str) -> dict:
	lark = _lark_slips(employee)
	erp = _erp_slips(employee)
	if lark:
		make_access_log(doctype=LARK_PAYSLIP, document=employee, file_type="json", method="Own payslips read")
	if erp:
		make_access_log(doctype=SALARY_SLIP, document=employee, file_type="json", method="Own payslips read")
	months: dict[str, dict] = {
		month: {"month": month, "lark": slip, "erp": []} for month, slip in lark.items()
	}
	for slip in erp or []:
		months.setdefault(slip["month"], {"month": slip["month"], "lark": None, "erp": []})["erp"].append(
			slip
		)
	return {
		"employee": True,
		"year": YEAR,
		"erp_ready": erp is not None,
		"months": sorted(months.values(), key=lambda row: row["month"], reverse=True),
	}
