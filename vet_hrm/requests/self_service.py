"""The requests in the Workspace (the HR space of ADR-14): a person's own requests and advances, filing one, reading one,
deciding the step it waits on, and HR's leave to submit. Plus the punch card of the home page.

Who may do what stays in `approval` (the permission hooks, `send`, `approve`, `reject`, `cancel`): every read here
checks the record's read right first, every write goes through those actions. The answers carry fixed fields only:
no amount (an advance's amount is level 8 and never read here), no pay field, and for a health type no reason to
anyone but HR. These screens also leave a health type, and the notes of its decisions, out of what a decider reads;
the record itself, which names its type, is refused to those deciders everywhere else (`private.without_type`).
What tells a health type apart is left out with it (`_without_type`): its steps, who approved before, its hours.
"""

import json
from contextlib import contextmanager
from datetime import date
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, now_datetime, nowdate, strip_html

from vet_hrm import checkin, leave_ledger, workspace
from vet_hrm.attendance import workday
from vet_hrm.identity import employee_of
from vet_hrm.lark_map import CUTOVER
from vet_hrm.leave_rules import QUARTER_DAY
from vet_hrm.payroll import design_overtime
from vet_hrm.requests import approval, design_items, private
from vet_hrm.requests import rules as R
from vet_hrm.requests.guards import (
	NoAnnualLeave,
	WrongSession,
	annual_type,
	leave_kind,
	range_half_day,
	refuse_annual_leave,
)
from vet_hrm.requests.team_calendar import absences_between

REQUEST, ADVANCE = approval.REQUEST, approval.ADVANCE
LEAVE = R.LEAVE_APPLICATION
ADVANCE_KINDS = ("Ứng lương", "Ứng thưởng")
LARK_KEY = "lark38:"  # starts the note of an advance copied from Lark, before its record id
MAX_ROWS = 200
TEAM_AWAY_ROWS = 50
# The form offers the few types a person files most: read from this many of their last requests.
RECENT_REQUESTS, RECENT_TYPES = 20, 3
# Beside those, the types the company filed most since this many days ago.
COMMON_SINCE_DAYS, COMMON_TYPES = 365, 8
# Fewer requests or people than this would tell who filed one; that somebody leaves is told by no number.
COMMON_REQUESTS, COMMON_PEOPLE = 5, 3
NEVER_COMMON = frozenset({"Nghỉ việc", "Tạm hoãn Hợp đồng lao động"})
# What a person reads of their own request in the list; `approval_chain` and `current_approver` only shape the row.
MY_REQUEST_FIELDS = (
	"name",
	"request_type",
	"session",
	"start_at",
	"end_at",
	"status",
	"waiting_on",
	"current_approver",
	"approval_chain",
	"creation",
)
MY_ADVANCE_FIELDS = ("name", "kind", "advance_date", "status", "creation")
# The form of a type: what the screen asks for it, from `VET Request Type`.
TYPE_FIELDS = (
	"name",
	"request_group",
	"approval_chain",
	"chain_with_annual_leave",
	"target_doctype",
	"may_use_annual_leave",
	"is_health",
	"is_overtime",
	"cong_per_shift",
)
PRIVATE = None  # the type of a health request, for a reader who may not know it


def _route(name: str, mine: bool) -> str:
	return f"/hr/{'my/' if mine else ''}requests/{quote(name, safe='')}"


def request_route(name: str) -> str:
	"""Where the bell and My Work open a request (`NOTICE_SUBJECTS`): the requester's own page, else the decision page."""
	employee = frappe.db.get_value(REQUEST, name, "employee")
	return _route(name, bool(employee) and employee == employee_of(frappe.session.user))


def advance_route(name: str) -> str:
	employee = frappe.db.get_value(ADVANCE, name, "employee")
	return _route(name, bool(employee) and employee == employee_of(frappe.session.user))


def _full_name(user: str | None) -> str | None:
	# No login name in its place: it is an email address.
	return frappe.db.get_value("User", user, "full_name") if user else None


def _own_employee() -> str | None:
	return employee_of(frappe.session.user)


def _target_employee(employee: str | None) -> str:
	"""The Employee a filing is for: one's own, or any active one for HR ("Tạo thay")."""
	own = _own_employee()
	if employee and employee != own:
		if not approval.is_hr():
			frappe.throw(_("You can only file for yourself."), frappe.PermissionError)
		if frappe.db.get_value("Employee", employee, "status") != "Active":
			frappe.throw(_("Chỉ tạo đơn cho nhân viên đang làm."))
		return employee
	if not own:
		frappe.throw(_("Tài khoản chưa gắn với hồ sơ nhân viên."), frappe.PermissionError)
	return own


def _annual_period(employee: str, day=None) -> tuple | None:
	"""(first day, last day) of the annual leave allocation of the employee that covers `day`, today by default."""
	day = day or nowdate()
	return frappe.db.get_value(
		"Leave Allocation",
		{
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 1,
			"from_date": ["<=", day],
			"to_date": [">=", day],
		},
		["from_date", "to_date"],
	)


def annual_opened(employee: str, day=None) -> bool:
	"""Whether ERP holds an annual leave allocation of the employee that covers `day`, today by default. Without one the
	balance is not 0 days: it is not opened yet, and every screen says so the same way."""
	return bool(_annual_period(employee, day))


def not_opened(employee: str, day) -> bool:
	"""Whether the annual leave left on `day` is not known yet: ERP holds no allocation, or only the one the seniority day
	makes before its year is opened, which is nobody's balance."""
	year = getdate(day).year
	return (year >= CUTOVER.year and not leave_ledger.year_opened(year)) or not annual_opened(
		employee, str(day)
	)


def official_from(employee: str) -> date | None:
	"""The day of the official contract, which annual leave is earned from (`leave_month`)."""
	day = frappe.db.get_value("Employee", employee, "final_confirmation_date")
	return getdate(day) if day else None


def before_official(employee: str, day) -> bool:
	"""Whether `day`, in a year opened in ERP, comes before the official contract of the employee: nobody gives them annual
	leave for it, so none is left, where a missing allocation is otherwise a balance not known yet."""
	year = getdate(day).year
	if year < CUTOVER.year or not leave_ledger.year_opened(year) or annual_opened(employee, str(day)):
		return False
	official = official_from(employee)
	return not official or getdate(day) < official


def leave_figures(employee: str, day: str | None = None) -> dict:
	"""hrms's own figures of each leave type allocated on `day`, today by default (the ones of its leave form), by leave
	type. hrms takes off all posted leave of the year but adds the given days that have started by `day` only: the half
	Saturdays given back for a leave after it are added here."""
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	day = day or nowdate()
	figures = (get_leave_details(employee, day) or {}).get("leave_allocation") or {}
	if (annual := figures.get(R.ANNUAL_LEAVE)) and (period := _annual_period(employee, day)):
		given_back = leave_ledger.given_back(employee, getdate(day), getdate(period[1]))
		for field in ("total_leaves", "remaining_leaves"):
			annual[field] = flt(annual.get(field)) + given_back
	return figures


def annual_left(employee: str, figures: dict | None = None, day: str | None = None) -> float | None:
	"""Days of annual leave left in the allocation of `day` (today by default), the one figure of the home card and the leave
	screen, and what `_balance_for_decider` starts from: what hrms leaves after the days expired and all posted leave of
	the year, the days to come included. Leave that is not posted is not taken off. None while ERP has no allocation of
	the year (`annual_opened`)."""
	if not annual_opened(employee, day):
		return None
	figures = leave_figures(employee, day) if figures is None else figures
	return flt(figures.get(R.ANNUAL_LEAVE, {}).get("remaining_leaves"), 2)


def _health_types() -> set[str]:
	return set(frappe.get_all("VET Request Type", filters={"is_health": 1}, pluck="name"))


# ---------------------------------------------------------------- staff: own requests


@frappe.whitelist(methods=["GET"])
def my_requests(status: str | None = None) -> dict:
	"""All the session user's own requests and advances, newest first (those of one status when `status` is given). No
	amount."""
	employee = _own_employee()
	if not employee:
		return {"employee": False, "rows": []}
	# shortcut: no limit, one person files some dozens a year; page it when a list passes a thousand rows.
	filters = {"employee": employee, **({"status": status} if status else {})}
	requests = frappe.get_list(
		REQUEST,
		filters=filters,
		fields=list(MY_REQUEST_FIELDS),
		order_by="creation desc",
		limit_page_length=0,
	)
	advances = frappe.get_list(
		ADVANCE,
		filters=filters,
		fields=list(MY_ADVANCE_FIELDS),
		order_by="creation desc",
		limit_page_length=0,
	)
	rows = [
		{
			"doctype": REQUEST,
			"name": row.name,
			"label": row.request_type,
			"session": row.session,
			"start": row.start_at,
			"end": row.end_at,
			"status": row.status,
			"waiting_on": row.waiting_on,
			"approver_name": _full_name(row.current_approver) if row.waiting_on == R.QLTT else None,
			"progress": _progress(row),
			"creation": row.creation,
		}
		for row in requests
	] + [
		{
			"doctype": ADVANCE,
			"name": row.name,
			"label": row.kind,
			"session": None,
			"start": row.advance_date,
			"end": None,
			"status": row.status,
			"waiting_on": None,
			"approver_name": None,
			"progress": None,
			"creation": row.creation,
		}
		for row in advances
	]
	rows.sort(key=lambda row: row["creation"], reverse=True)
	return {"employee": True, "rows": rows}


def _progress(row) -> dict | None:
	"""Which step of its chain a pending request waits on: {"step": 1, "steps": 2}."""
	try:
		chain = R.steps(row.approval_chain)
		return {"step": chain.index(row.waiting_on) + 1, "steps": len(chain)}
	except ValueError:  # not pending, or an old request without a valid chain
		return None


@frappe.whitelist(methods=["GET"])
def request_types(employee: str | None = None) -> dict:
	"""The types a person may file, with the steps of each and the name of the direct manager the first step goes to."""
	employee = _target_employee(employee)
	# Leave without pay is the "Dùng phép năm" switch of the annual leave types; its own type stays for carried requests.
	types = frappe.get_all(
		"VET Request Type",
		filters={"disabled": 0, "name": ["!=", R.UNPAID_LEAVE]},
		fields=list(TYPE_FIELDS),
		order_by="request_group asc, name asc",
	)
	for row in types:
		row["steps"] = list(R.steps(row.pop("approval_chain")))
		longer = row.pop("chain_with_annual_leave")
		row["steps_with_annual_leave"] = list(R.steps(longer)) if longer else None
		row["at_one_time"] = row["name"] in R.ONE_DAY_TYPES
		# The most leave days a type takes, where it has a limit (half a day: one day, one session).
		row["max_days"] = R.MAX_LEAVE_DAYS.get(row["name"])
		row["has_items"] = row["name"] == R.DESIGN_OVERTIME
		cong = row.pop("cong_per_shift")
		row["part_day_cong"] = cong if R.counts_part_day(cong) else None
	manager = approval.first_approver(employee)
	return {
		"employee": employee,
		"employee_name": frappe.db.get_value("Employee", employee, "employee_name"),
		"manager_name": _full_name(manager),
		"types": types,
		"recent": _recent_types(employee, {row["name"] for row in types}),
		"common": _common_types({row["name"] for row in types if not row["is_health"]}),
		"advance_kinds": list(ADVANCE_KINDS),
		# Names only: the unit prices are another DocType that only HR reads.
		"design_items": frappe.get_all(
			design_items.RATE, filters={"disabled": 0}, pluck="name", order_by="name asc"
		),
	}


def _recent_types(employee: str, offered: set[str]) -> list[str]:
	"""The types of the last requests of the employee, newest first, that may still be filed. Of a person HR files for, no
	health type: whoever fills the form need not learn of it here."""
	filed = frappe.get_all(
		REQUEST,
		filters={"employee": employee},
		pluck="request_type",
		order_by="creation desc",
		limit_page_length=RECENT_REQUESTS,
	)
	hidden = set() if employee == _own_employee() else _health_types()
	return [name for name in dict.fromkeys(filed) if name in offered - hidden][:RECENT_TYPES]


def _common_types(offered: set[str]) -> list[str]:
	"""The types the company files most, the most filed first, of requests that were sent and not taken back. The caller
	leaves the health types out of `offered`: how often they are filed is nobody's to read here."""
	filed: dict[str, list[str]] = {}
	for row in frappe.get_all(
		REQUEST,
		filters={
			"start_at": [">=", add_days(nowdate(), -COMMON_SINCE_DAYS)],
			"request_type": ["in", offered - NEVER_COMMON],
			"status": ["not in", [R.DRAFT, R.CANCELLED]],
		},
		fields=["request_type", "employee"],
	):
		filed.setdefault(row.request_type, []).append(row.employee)
	common = [
		name
		for name, people in filed.items()
		if len(people) >= COMMON_REQUESTS and len(set(people)) >= COMMON_PEOPLE
	]
	return sorted(common, key=lambda name: (-len(filed[name]), name))[:COMMON_TYPES]


def _day(value) -> str:
	return str(getdate(value))


@frappe.whitelist(methods=["POST"])
def file_request(
	request_type: str,
	start_at: str,
	end_at: str,
	session: str | None = None,
	uses_annual_leave: int | None = None,
	reason: str | None = None,
	employee: str | None = None,
	items: list | str | None = None,
) -> dict:
	"""File and send a request of `request_type`: a Leave Application with its approval for a leave type, else a VET HR
	Request. `R.ANNUAL_CHOICE` files the annual leave type its days ask for. `uses_annual_leave` is the "Dùng phép năm"
	switch; a leave type that takes annual leave goes unpaid when it is off, and takes annual leave when it is left out.
	`items` are those of designer overtime. Answers the request's name: the page the screen opens next, and `names`, all of
	them: a leave that asks more annual leave than is left is filed in parts (`leave_split`)."""
	from vet_hrm.requests import leave_split  # it reaches this module on import

	employee = _target_employee(employee)
	approval.take_turn(employee)
	doc = _filing(employee, request_type, start_at, end_at, session, uses_annual_leave, reason, items)
	if doc.doctype == LEAVE:
		names = [
			approval.request_leave_approval_in_turn(leave.insert().name)
			for leave in leave_split.documents(doc, leave_split.parts(doc))
		]
	else:
		names = [doc.insert().name]
		approval.send_in_turn(REQUEST, doc.name)
	return {"name": names[0], "names": names}


def _filing(
	employee: str,
	request_type: str,
	start_at: str,
	end_at: str,
	session: str | None = None,
	uses_annual_leave: int | None = None,
	reason: str | None = None,
	items: list | str | None = None,
):
	"""The document that filing saves, not saved yet: a Leave Application or a VET HR Request."""
	choice = request_type == R.ANNUAL_CHOICE
	kind = frappe.get_doc("VET Request Type", R.OVER_3_DAYS if choice else request_type)
	if kind.disabled and not choice:
		frappe.throw(_("Loại đơn {0} đã ngừng dùng.").format(request_type))
	if session and session not in (R.MORNING, R.AFTERNOON, R.FULL_DAY):
		frappe.throw(_("Buổi không hợp lệ."), WrongSession)
	reason = (reason or "").strip() or None
	if kind.name in R.ONE_DAY_TYPES:
		# One day: the end is the start. A late arrival or an early leave also names one session.
		if kind.name in R.LATE_EARLY_TYPES and session not in R.POINT_SESSIONS:
			frappe.throw(_("Chọn buổi Sáng hoặc Chiều."), WrongSession)
		session = session or R.FULL_DAY
		end_at = start_at
	elif R.counts_part_day(kind.cong_per_shift) and not session and getdate(start_at) == getdate(end_at):
		# A blank session covers both halves: a fully punched day would fall to the công of the type.
		frappe.throw(
			_(
				"Chọn buổi Sáng hoặc Chiều. Chọn Cả ngày thì cả ngày chỉ tính {0} công và thay cho chấm công."
			).format(f"{kind.cong_per_shift:g}".replace(".", ",")),
			WrongSession,
		)
	if kind.is_health and reason:
		frappe.throw(_("A health request carries no reason: leave the reason empty."))
	if get_datetime(end_at) < get_datetime(start_at):
		frappe.throw(_("The end is before the start."))
	# Before the Leave Application or the request is built: both count the days one by one.
	if R.span_too_wide(get_datetime(start_at), get_datetime(end_at)):
		frappe.throw(_("A request spans at most {0} days.").format(R.MAX_SPAN_DAYS))
	if kind.target_doctype == LEAVE:
		annual = (
			kind.leave_type == R.ANNUAL_LEAVE if uses_annual_leave is None else bool(cint(uses_annual_leave))
		)
		leave = _leave(kind, employee, start_at, end_at, session, reason, annual)
		if choice:
			from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days

			# As the save of hrms counts them (`validate_balance_leaves`): the type follows the days.
			leave.total_leave_days = get_number_of_leave_days(
				employee,
				leave.leave_type,
				leave.from_date,
				leave.to_date,
				leave.half_day,
				leave.half_day_date,
			)
			leave.custom_request_type = annual_type(leave)
		return leave
	# The day the request starts sets the coefficient of the pay: the screen files one day, never a range.
	if kind.name == R.DESIGN_OVERTIME and getdate(start_at) != getdate(end_at):
		frappe.throw(_("Designer overtime is filed for one day."))
	return frappe.get_doc(
		{
			"doctype": REQUEST,
			"employee": employee,
			"request_type": kind.name,
			"session": session,
			"start_at": start_at,
			"end_at": end_at,
			"uses_annual_leave": cint(uses_annual_leave),
			"reason": reason,
			"design_items": _item_rows(items),
		}
	)


def if_filed(employee: str, request_type: str, *asked) -> dict:
	"""What `file_request` of the same values would do, saving and sending nothing: the type the request is stored as (None
	when it is not even built), the sentence and the field of its refusal, if any, and the `parts` a leave is filed in when
	it asks more annual leave than is left (`leave_split.parts`, else none). The checks are those of the
	filing itself, run on the same documents: their values, their save and their send."""
	from vet_hrm.requests import leave_split  # it reaches this module on import

	doc = refusal = None
	parts = []
	try:
		doc = _filing(employee, request_type, *asked)
		if doc.doctype == LEAVE:
			parts = leave_split.parts(doc)
		for filed in leave_split.documents(doc, parts):
			filed.set("__islocal", True)
			filed._set_defaults()  # as an insert does: the save checks the status of a new document
			filed.check_permission("create")
			filed.run_method("validate")
			sent = filed
			if filed.doctype == LEAVE:
				# `request_leave_approval` asks `leave_kind` once more
				sent = frappe._dict(approval.leave_request(filed, leave_kind(filed).name))
			approval.check_send(sent, lock=False)
	except (frappe.ValidationError, frappe.PermissionError) as error:
		field = {NoAnnualLeave: "annual", WrongSession: "session"}.get(type(error), "dates")
		# A refusal of a right may carry no words of its own.
		message = strip_html(str(error)) or _("Đơn này chưa gửi được. Hãy báo HR.")
		refusal = {"message": message, "field": field}
	finally:
		frappe.clear_messages()  # a refusal or a warning is an answer here, not a message for the person
	stored = doc and (doc.custom_request_type if doc.doctype == LEAVE else doc.request_type)
	return {"request_type": stored, "refusal": refusal, "parts": parts}


def _item_rows(items: list | str | None) -> list[dict]:
	"""The item rows the screen sent: an item name and a whole quantity each, and no other key. The request's save applies
	the rules (`design_items.check_save`)."""
	if not items:
		return []
	try:
		rows = json.loads(items) if isinstance(items, str) else items
		# No more rows than a list shows: each one costs a link check before the save rules run.
		if len(rows) > MAX_ROWS or not all(
			isinstance(row["item"], str) and type(row["quantity"]) is int for row in rows
		):
			raise ValueError
	except (ValueError, TypeError, KeyError, RecursionError):
		frappe.throw(_("The quantity of an item is between 1 and {0}.").format(design_overtime.MAX_QUANTITY))
	return [{"item": row["item"], "quantity": row["quantity"]} for row in rows]


def _reason(doc) -> str | None:
	"""The reason of a request; a leave keeps it on its Leave Application (the request's reader is checked already)."""
	if doc.reason or not doc.leave_application:
		return doc.reason
	return frappe.db.get_value(LEAVE, doc.leave_application, "description")


def _leave(
	kind, employee: str, start_at: str, end_at: str, session: str | None, reason: str | None, annual: bool
):
	"""The Leave Application that filing a request of `kind` makes, not saved yet."""
	leave_type = R.filing_leave_type(kind.leave_type, annual)
	start, end = _day(start_at), _day(end_at)
	half = session in (R.MORNING, R.AFTERNOON)
	if half and start != end:
		frappe.throw(_("Nghỉ nửa ngày chỉ trong một ngày: chọn Cả ngày hoặc cùng một ngày."))
	half_date, half_session = (start, session) if half else (None, None)
	# As the carry-over does: a Saturday is a half workday, so a full-day range names its first one as the half day
	# (hrms would deduct it whole). hrms takes one half day per leave: each further Saturday of a range is deducted
	# whole, and `leave_ledger` gives half a day back for it once HR posts the leave.
	if not half and (saturday := range_half_day(employee, leave_type, start, end)):
		half_date, half_session = saturday, R.MORNING
	return frappe.get_doc(
		{
			"doctype": LEAVE,
			"employee": employee,
			"leave_type": leave_type,
			"custom_request_type": kind.name,
			"from_date": start,
			"to_date": end,
			"half_day": int(bool(half_date)),
			"half_day_date": half_date,
			"custom_session": half_session,  # the field names a half day's session only
			"description": reason,
		}
	)


def leave_days_if_filed(kind, employee: str, day, session: str, annual: bool) -> float | None:
	"""The days of annual leave that a request of `kind` for one `session` of `day` would take, or None when filing it
	would be refused or no annual leave is left for it: the checks of the save and of the ask for approval, run on a leave
	that is not saved."""
	from vet_hrm.requests import leave_split  # it reaches this module on import

	try:
		if frappe.db.get_value("Employee", employee, "status") != "Active":  # `approval.send` refuses them
			return None
		if kind.target_doctype == LEAVE:
			leave = _leave(kind, employee, day, day, session, None, annual)
			leave.run_method("validate")
			leave_kind(leave)
			if leave_split.parts(leave):
				return None
			return flt(leave.total_leave_days) if annual else 0.0
		if annual:
			refuse_annual_leave(employee, day, day, take=QUARTER_DAY)
		return QUARTER_DAY if annual else 0.0
	except frappe.ValidationError:
		return None
	finally:
		frappe.clear_messages()  # a refusal or a warning is an answer here, not a message for the person


@frappe.whitelist(methods=["POST"])
def file_advance(kind: str, advance_date: str, amount: float, employee: str | None = None) -> dict:
	"""File and send a salary or bonus advance. The amount is written, never read back by any screen."""
	employee = _target_employee(employee)
	if kind not in ADVANCE_KINDS:
		frappe.throw(_("Loại tạm ứng không hợp lệ."))
	if flt(amount) <= 0:
		frappe.throw(_("Số tiền đề nghị phải lớn hơn 0."))
	approval.take_turn(employee)
	doc = frappe.get_doc(
		{
			"doctype": ADVANCE,
			"employee": employee,
			"kind": kind,
			"advance_date": advance_date,
			"amount": flt(amount),
		}
	).insert()
	approval.send_in_turn(ADVANCE, doc.name)
	return {"name": doc.name}


# ---------------------------------------------------------------- one request


def _doctype_of(name: str) -> str:
	for doctype in (REQUEST, ADVANCE):
		if frappe.db.exists(doctype, name):
			return doctype
	frappe.throw(_("Không tìm thấy đơn {0}.").format(name), frappe.DoesNotExistError)


def _advance_note(doc) -> str | None:
	"""The note of the person who decided an advance; None for one copied from Lark, whose note is the import's key."""
	return None if (doc.decision_note or "").startswith(LARK_KEY) else doc.decision_note


def _history(doc) -> list[dict]:
	"""What happened to `doc`, oldest first: filed, sent, each step approved, rejected or cancelled, from its Versions
	(the advance keeps none: its decision fields alone)."""
	events = [{"action": "created", "by": _full_name(doc.owner), "at": doc.creation}]
	if doc.doctype == ADVANCE:
		if doc.status != R.DRAFT:
			events.append({"action": "sent", "by": None, "at": None})
		if doc.status in (R.APPROVED, R.REJECTED):
			action = "approved" if doc.status == R.APPROVED else "rejected"
			events.append(
				{
					"action": action,
					"by": _full_name(doc.decided_by),
					"at": doc.decided_on,
					"note": _advance_note(doc),
				}
			)
		elif doc.status == R.CANCELLED:
			events.append({"action": "cancelled", "by": None, "at": None})
		return events
	for version in frappe.get_all(
		"Version",
		filters={"ref_doctype": REQUEST, "docname": doc.name},
		fields=["owner", "creation", "data"],
		order_by="creation asc",
	):
		try:
			changed = {
				row[0]: (row[1], row[2]) for row in json.loads(version.data or "{}").get("changed", [])
			}
		except (ValueError, TypeError, IndexError):
			continue
		status = changed.get("status")
		step = changed.get("waiting_on", (None, None))[0]
		note = changed.get("decision_note", (None, None))[1]
		by = _full_name(version.owner)
		if status and status[1] == R.PENDING:
			events.append({"action": "sent", "by": by, "at": version.creation})
		elif status and status[1] in (R.REJECTED, R.CANCELLED):
			action = "rejected" if status[1] == R.REJECTED else "cancelled"
			events.append({"action": action, "step": step, "by": by, "at": version.creation, "note": note})
		elif "decided_by" in changed or (step and "waiting_on" in changed):
			events.append(
				{"action": "approved", "step": step, "by": by, "at": version.creation, "note": note}
			)
	return events


def _steps(doc) -> list[dict]:
	"""The chain of a request, each step marked done, current or next (all next for a draft)."""
	try:
		chain = R.steps(
			doc.approval_chain or frappe.db.get_value("VET Request Type", doc.request_type, "approval_chain")
		)
	except ValueError:
		return []
	if doc.status == R.APPROVED:
		at = len(chain)
	elif doc.status == R.PENDING and doc.waiting_on in chain:
		at = chain.index(doc.waiting_on)
	else:
		at = None
	steps = []
	for index, step in enumerate(chain):
		state = "next" if at is None else ("done" if index < at else ("current" if index == at else "next"))
		steps.append({"step": step, "state": state})
	return steps


def _workday_tonight(doc) -> bool:
	"""Whether an approved explanation of the punches still waits for the nightly recompute to reach the workdays."""
	return bool(
		doc.request_type == "Giải trình công"
		and doc.status == R.APPROVED
		and doc.decided_on  # a request carried over from Lark has none
		and workday.awaits_tonight(doc.employee, doc.start_at, doc.end_at, doc.decided_on)
	)


@frappe.whitelist(methods=["GET"])
def request_detail(name: str) -> dict:
	"""One request or advance for a reader of it: what it asks, where it waits, what happened, and what the reader may
	do now. Refused to anyone the record's read rule refuses."""
	doctype = _doctype_of(name)
	doc = frappe.get_doc(doctype, name)
	with private.without_type():
		doc.check_permission("read")
	user = frappe.session.user
	hr = approval.is_hr(user)
	own = approval.is_requester(doc, user)
	may_decide = approval.may_decide(doc, user)
	# HR cancels no approval whose Leave Application is submitted (`approval.cancel`): the screen links to it instead.
	leave_submitted = bool(
		hr
		and doctype == REQUEST
		and doc.leave_application
		and frappe.db.get_value(LEAVE, doc.leave_application, "docstatus") == 1
	)
	answer = {
		"doctype": doctype,
		"name": doc.name,
		"employee": doc.employee if hr else None,
		"employee_name": doc.employee_name,
		"status": doc.status,
		"history": _history(doc),
		"mine": own,
		# An advance is decided in the Desk, where its deciders read the amount; the screens never show it.
		"can_decide": may_decide and doctype == REQUEST,
		"decide_in_desk": may_decide and doctype == ADVANCE,
		"can_withdraw": own and doc.status in R.OPEN,
		"can_cancel": hr
		and doc.status != R.CANCELLED
		and not (own and doc.status in R.OPEN)
		and not leave_submitted,
		"leave_submitted": leave_submitted,
		"decision_note": doc.decision_note,
		"queue": None,
		"team": None,
	}
	if doctype == ADVANCE:
		return answer | {
			"label": doc.kind,
			"start": doc.advance_date,
			"is_advance": True,
			"decision_note": _advance_note(doc),
		}
	is_health = cint(doc.is_health)
	if may_decide:
		answer["queue"] = _queue(doc)
		# A health check is no leave, but a reader who is not told the type would know it by a missing strip.
		if doc.request_type in workspace.ABSENCE_TYPES or is_health:
			answer["team"] = _team(doc)
	answer |= {
		"label": doc.request_type,
		"is_health": bool(is_health),
		"group": doc.request_group,
		"session": doc.session,
		"start": doc.start_at,
		"end": doc.end_at,
		"uses_annual_leave": bool(doc.uses_annual_leave),
		# A health request has no reason (its save refuses one); the guard here keeps it so for any other reader too.
		"reason": _reason(doc) if (not is_health or hr) else None,
		"waiting_on": doc.waiting_on,
		"approver_name": _full_name(doc.current_approver) if doc.waiting_on == R.QLTT else None,
		"decided_by": _full_name(doc.decided_by),
		"decided_on": doc.decided_on,
		"steps": _steps(doc),
		"workday_tonight": _workday_tonight(doc),
		"leave_application": doc.leave_application if hr else None,
		"overtime": _overtime(doc),
		# Item and quantity alone, never a price.
		"items": design_items.listed(doc.design_items) if doc.request_type == R.DESIGN_OVERTIME else None,
		"annual_leave": _annual_leave(doc) if may_decide or hr else None,
	}
	return _without_type(answer, doc) if is_health and not (hr or own) else answer


def _without_type(answer: dict, doc) -> dict:
	"""`answer` for who decides a health request and is not told its type: who asks, for which days, that it waits on
	them. The rest would tell the type. Only a maternity leave goes HR then CEO, so no step, no earlier approval and
	nobody who made one; only a health check has hours, so whole days, and the half of a day as a colleague is told it."""
	start, end = R.whole_days(doc.start_at, doc.end_at)
	first, last = start.date(), end.date()
	return answer | {
		"label": PRIVATE,
		"is_health": False,
		"group": None,
		"session": R.absence_shown(first, last, doc.session, first, last)["session"],
		"start": start,
		"end": end,
		"uses_annual_leave": False,
		"reason": None,
		"steps": [],
		"waiting_on": None,
		"approver_name": None,
		"decided_by": None,
		"decided_on": None,
		"decision_note": None,
		"history": [event for event in answer["history"] if event["action"] in ("created", "sent")],
		"overtime": None,
		"annual_leave": None,
	}


def _waiting_on(user: str) -> list[tuple]:
	"""(creation, name) of the pending requests with an open ToDo of `user` (`my_work` keeps one for each request that
	waits on them), oldest first."""
	todo, request = frappe.qb.DocType("ToDo"), frappe.qb.DocType(REQUEST)
	rows = (
		frappe.qb.from_(todo)
		.join(request)
		.on(request.name == todo.reference_name)
		.select(request.creation, request.name)
		.distinct()
		.where(
			(todo.reference_type == REQUEST)
			& (todo.allocated_to == user)
			& (todo.status == "Open")
			& (request.status == R.PENDING)
		)
		.run()
	)
	return sorted(tuple(row) for row in rows)


def _to_decide() -> list[dict]:
	"""The requests the session user may decide now, oldest first, with the fields `workspace.shown_requests` takes. Read
	from the requests, not from the ToDo: one closed in the Desk hides nothing, one left behind costs nothing."""
	user = frappe.session.user
	rows = frappe.get_all(
		REQUEST,
		filters={"status": R.PENDING},
		# Without an HR role only these two can be theirs; `decided_by` says which are.
		or_filters=None if approval.is_hr(user) else {"current_approver": user, "waiting_on": R.CEO},
		fields=[*workspace.REQUEST_FIELDS, *workspace.BULK_FIELDS, "is_health"],
		order_by="creation asc, name asc",
	)
	mine = approval.decided_by(rows, user)
	if "HR Manager" in frappe.get_roles(user):
		# A step its requester alone could decide goes to the HR Managers, and only `waits_on` knows it: asked one by one,
		# so only for the requests with a ToDo of theirs.
		told = {name for _creation, name in _waiting_on(user)} - mine
		mine |= {row.name for row in rows if row.name in told and approval.waits_on(row, user)}
	return [row for row in rows if row.name in mine]


@frappe.whitelist(methods=["GET"])
def waiting_on_me() -> dict:
	"""The requests the session user may decide now, each told as in "Đơn từ", and whether there are more than these. No
	advance: its deciders open it from My Work, as it is decided in the Desk."""
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	rows = _to_decide()
	return {"rows": workspace.shown_requests(rows[:MAX_ROWS]), "more": len(rows) > MAX_ROWS}


def to_decide_count() -> int:
	"""How many requests wait on the session user, for the card of the home. 0 for HR, who decides them in "Đơn từ"."""
	return 0 if approval.is_hr() else len(_to_decide())


def _queue(doc) -> dict:
	"""Where `doc` stands among the requests that wait on the session user (`_to_decide`, the rows of "Đơn chờ bạn duyệt"),
	and its neighbours."""
	names = [
		name for _creation, name in sorted({*map(_age, _to_decide()), (get_datetime(doc.creation), doc.name)})
	]
	at = names.index(doc.name)
	return {
		"position": at + 1,
		"total": len(names),
		"previous": names[at - 1] if at else None,
		"next": names[at + 1] if at + 1 < len(names) else None,
	}


def _age(row) -> tuple:
	return row.creation, row.name


def _next_waiting(decided: tuple) -> str | None:
	"""The request to decide after `decided` (its creation and name): the next younger one, else the oldest left."""
	waiting = [_age(row) for row in _to_decide()]
	ordered = [row for row in waiting if row > decided] + [row for row in waiting if row < decided]
	return ordered[0][1] if ordered else None


def _team(doc) -> dict | None:
	"""Who else of the requester's team is away in the weeks around an absence that waits for a decision: the active
	employees with the same direct manager (`reports_to`), or of the same department when none is named (None when
	neither is).

	Read as the system, after the read check of the request: a direct manager may not list the requests of their team.
	The reader is whoever decides the step now: often that manager, but also HR, the board, or a leave approver who is
	not the manager of these people. It tells them what the decision needs and no more: names and days of the
	requester's colleagues. Never a type, a reason or the name of a request, to HR neither: a sick or maternity leave is
	health data (`absences_between`)."""
	person = frappe.db.get_value("Employee", doc.employee, ["reports_to", "department"], as_dict=True)
	field = next((field for field in ("reports_to", "department") if person and person[field]), None)
	if not field:
		return None
	others = set(
		frappe.get_all("Employee", filters={"status": "Active", field: person[field]}, pluck="name")
	) - {doc.employee}
	start, end = R.team_window(getdate(doc.start_at), getdate(doc.end_at))
	away, more = absences_between(sorted(others), start, end, TEAM_AWAY_ROWS)
	return {
		"from": start,
		"to": end,
		"size": len(others) + 1,
		"more": more,
		"away": [absence for _employee, absence in away],
	}


def _overtime(doc) -> dict | None:
	if not frappe.db.get_value("VET Request Type", doc.request_type, "is_overtime"):
		return None
	minutes = R.overtime_minutes(get_datetime(doc.start_at), get_datetime(doc.end_at))
	return {"day": minutes[0], "night": minutes[1]} if minutes else {"day": 0, "night": 0}


def _annual_leave(doc) -> dict | None:
	"""{"balance", "asked", "over"} of a pending request that takes annual leave: the days left (`_years_for_decider`),
	the days asked, and whether they are more than is left (`leave_split.refuse_over_balance` then refuses the approval). A balance of
	None is not opened yet: nothing to take from, so it is over too. A leave that takes days of two years, or only of
	another than the one it starts in, and a request of a closed year, also have "years" (year, balance and days asked of
	each, "closed" for one whose balance is not to be compared: `_closed`): it is over when either year is short, and its
	balance is the one of the first year, None when either is not opened. None for any other request."""
	asked = _annual_days(doc) if doc.status == R.PENDING else None
	if asked is None:
		return None
	years = _years_for_decider(doc, asked)
	opened = all(year["balance"] is not None for year in years)
	answer = {"balance": years[0]["balance"] if opened else None, "asked": asked, "over": _short(years)}
	told = len(years) > 1 or "closed" in years[0] or years[0]["year"] != getdate(doc.start_at).year
	return answer | ({"years": years} if told else {})


def _short(years: list[dict]) -> bool:
	return any(R.over_balance(year["balance"] or 0.0, year["asked"]) for year in years)


def _stored_leave(doc):
	return frappe.db.get_value(LEAVE, doc.leave_application, leave_ledger.DAY_FIELDS, as_dict=True)


def _annual_days(doc, leave=None) -> float | None:
	"""The days of annual leave a request asks; None when it takes none. `leave`: its Leave Application while that is being
	saved, the stored one by default."""
	if not doc.uses_annual_leave:
		return None
	if doc.leave_application:
		return leave_ledger.days_taken(leave or _stored_leave(doc))
	if doc.request_type in R.LATE_EARLY_TYPES:
		from vet_hrm.late_early_leave import DAY

		return DAY
	return None


def _annual_parts(doc, asked: float, leave=None) -> list[tuple]:
	"""(first day, days) of each leave year a request takes days of. A leave past the end of the allocation it starts in is
	split there, as the ledger will post it."""
	first = getdate(doc.start_at)
	parts = [(first, asked)]
	period = _annual_period(doc.employee, str(first)) if doc.leave_application else None
	if period and getdate(doc.end_at) > getdate(period[1]):
		after = getdate(add_days(period[1], 1))
		with _as_system():  # hrms counts the days of a part only for who may read the leave
			leave = leave or _stored_leave(doc)
			split = (
				(first, leave_ledger.days_taken(leave, first, period[1])),
				(after, leave_ledger.days_taken(leave, after, leave.to_date)),
			)
		# a holiday alone takes nothing of its year
		parts = [(day, days) for day, days in split if days] or parts
	return parts


def _years_for_decider(doc, asked: float) -> list[dict]:
	"""{"year", "balance", "asked"} of each leave year a request takes days of, for who decides it: each part of it has the
	balance of its own year."""
	return [
		{"year": day.year, "balance": _balance_for_decider(doc, day), "asked": days}
		| ({"closed": True} if _closed(doc.employee, day) else {})
		for day, days in _annual_parts(doc, asked)
	]


def _closed(employee: str, day) -> bool:
	"""Whether the annual leave year of `day` is closed for the employee: the opening of the next one settled them, with days
	left, none or below zero (`leave_ledger.opened`). The balance hrms still gives for the last days of the year is then in
	the next one too. The opening marks nobody whose allocation HR made by hand, so days carried on by one are asked as well,
	as hrms's `validate_back_dated_application` does: a submitted allocation that carries forward starts after the year. The
	fields hrms marks on the old allocation are not asked: they stay when the new one is a draft that is deleted, or is
	cancelled. An allocation without carried days tells nothing: the monthly accrual may make it before the opening."""
	period = _annual_period(employee, str(day))
	if not period:
		return False
	return leave_ledger.opened(employee, getdate(period[1]).year + 1) or bool(
		frappe.db.exists(
			"Leave Allocation",
			{
				"employee": employee,
				"leave_type": R.ANNUAL_LEAVE,
				"docstatus": 1,
				"carry_forward": 1,
				"from_date": [">", period[1]],
			},
		)
	)


def _closed_reason(year: int) -> str:
	return _(
		"The annual leave of {0} is closed, so this request takes no day of it. Reject or cancel the request; HR asks the "
		"administrator to take the days off the annual leave of the next year."
	).format(year)


def refuse_closed_year(doc, leave=None) -> None:
	"""The approval of a request, and the posting of its `leave`, take no annual leave of a closed year (`_closed`): the
	next year has those days too, so they would be taken twice. The Lark carry-over does not ask: its requests were
	approved in the Base, whose balance they are off already."""
	asked = _annual_days(doc, leave)
	if asked is None:
		return
	for day, _days in _annual_parts(doc, asked, leave):
		if _closed(doc.employee, day):
			frappe.throw(_closed_reason(day.year), title=_("Phép năm đã đóng"))


def _balance_for_decider(doc, day=None) -> float | None:
	"""The annual leave left for a request, read for who decides it: the balance of the portal, of the year of `day` (the
	first day of the request by default), less the leave approved already that HR has not posted yet. hrms refuses the number
	to anyone but the employee, their hrms leave approver and readers of the Employee, and the VET direct manager (a
	`reports_to` or department approver) is none of them, so it is read as the system; the caller has passed the read check
	of the request, and the Base shows the approver this number too."""
	day = str(day or getdate(doc.start_at))
	with _as_system():
		left = annual_left(doc.employee, day=day)
		return None if left is None else flt(left - _approved_not_posted(doc, day), 2)


@contextmanager
def _as_system():
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		yield
	finally:
		frappe.set_user(user)


def _approved_not_posted(doc, day: str, window: tuple | None = None, earlier: bool = False) -> float:
	"""The days of annual leave, in the allocation of `day` or in the `window` of it, of the other leaves of the employee whose request is approved
	and that have no ledger row before HR submits them; as the ledger will count them, half a day for each Saturday, and
	only the days inside that allocation. (The quarter day of a late or early request is in the ledger as soon as it is
	approved.) `earlier`: only the leaves asked for before `doc`."""
	period = window or _annual_period(doc.employee, day)
	if not period:
		return 0.0
	leave, request = frappe.qb.DocType(LEAVE), frappe.qb.DocType(REQUEST)
	rows = (
		frappe.qb.from_(leave)
		.join(request)
		.on(request.leave_application == leave.name)
		.select(
			leave.name,
			leave.employee,
			leave.leave_type,
			leave.from_date,
			leave.to_date,
			leave.half_day,
			leave.half_day_date,
			leave.total_leave_days,
			request.name.as_("request"),
			request.creation.as_("asked_on"),
		)
		.distinct()
		.where(
			(leave.employee == doc.employee)
			& (leave.leave_type == R.ANNUAL_LEAVE)
			& (leave.docstatus == 0)
			& (leave.from_date <= period[1])
			& (leave.to_date >= period[0])
			& (leave.name != (doc.leave_application or ""))
			& (request.status == R.APPROVED)
		)
		.run(as_dict=True)
	)
	return sum(
		leave_ledger.days_taken(row, *period)
		for row in rows
		if not earlier or (row.asked_on, row.request) < (get_datetime(doc.creation), doc.name)
	)


# ---------------------------------------------------------------- decisions


@frappe.whitelist(methods=["POST"])
def decide(name: str, action: str, note: str | None = None) -> dict:
	"""The decider of the step a request waits on approves or rejects it; a rejection needs a reason. Answers the new
	status (None for an approved health request whose type they are not told), the sentence the screen shows as it is, and the next request they may decide (None: none was found)."""
	if action not in ("approve", "reject"):
		frappe.throw(_("Unknown action."))
	before = frappe.db.get_value(
		REQUEST,
		name,
		["name", "creation", "employee_name", "waiting_on", "approval_chain", "is_health"],
		as_dict=True,
	)
	if not before:
		frappe.throw(_("Không tìm thấy đơn {0}.").format(name), frappe.DoesNotExistError)
	if action == "reject":
		status = approval.reject(REQUEST, name, note=note)
		message = _("Đã từ chối đơn của {0}.").format(before.employee_name or name)
	else:
		status = approval.approve(REQUEST, name)
		if before.is_health and not approval.is_hr():
			# Where it goes on to, or that it is done, would tell the type (`_without_type`).
			status, message = None, _("Đã duyệt đơn của {0}.").format(before.employee_name or name)
		else:
			message = _approved_message(name, before)
	following = _next_waiting((before.creation, before.name))
	return {"status": status, "message": message, "next": following}


def _approved_message(name: str, before) -> str:
	approved = _("Đã duyệt đơn của {0}.").format(before.employee_name or name)
	try:
		chain = R.steps(before.approval_chain)
		start = chain.index(before.waiting_on)
	except ValueError:
		return approved
	waiting_on = frappe.db.get_value(REQUEST, name, "waiting_on")
	end = chain.index(waiting_on) if waiting_on in chain else len(chain)
	label = {R.QLTT: _("Quản lý trực tiếp"), R.HCNS: _("HR"), R.CEO: _("Ban giám đốc")}
	if end - start > 1:
		done = ", ".join(label[step] for step in chain[start:end])
		steps = _("Đã duyệt {0} bước liền nhau ({1}) vì bạn là người duyệt của các bước này.").format(
			end - start, done
		)
		head = f"{approved} {steps}"
	else:
		head = approved
	if waiting_on in chain:
		return f"{head} {_('Đơn chuyển sang bước {0}.').format(label[waiting_on])}"
	return f"{head} {_('Đơn đã được duyệt xong.')}"


# The savepoint of one request of `approve_many`.
BULK_SAVEPOINT = "vet_hrm_approve_one"


@frappe.whitelist(methods=["POST"])
def approve_many(names: list[str] | str) -> dict:
	"""Approves the named requests one after the other, each as `approval.approve` does for one: its own checks, its own
	Version rows, bell and push. Only the kinds of `rules.BULK_KINDS`, and never beyond the annual leave left. One that
	cannot be approved is undone alone and stops none of the others.

	Answers, for each name, whether it was approved and a short reason when not, and the sentence of the whole. The
	reason is the same for a request that is not there, not theirs, their own or decided by another, and the same for every
	kind that has to be opened: it never tells what a request is. Only who approved a request last is told so, for a second
	call after an answer that never came."""
	names = _bulk_names(names)
	fields = ["name", "employee", "status", "waiting_on", "current_approver", "decided_by"]
	rows = frappe.get_all(REQUEST, filters={"name": ["in", names]}, fields=fields)
	seen = {row.name: row for row in rows}
	mine = sorted(approval.decided_by(rows))
	if mine:
		# Another person may be deciding the same ones: the turn of all their employees at once, before the first approval.
		approval.take_turn(*(seen[name].employee for name in mine))
	results, forwarded = [], 0
	for name in names:
		status, reason = _approve_one(name) if name in mine else (None, _not_waiting(seen.get(name)))
		forwarded += status == R.PENDING
		results.append({"name": name, "approved": status is not None, "reason": reason})
	approved = sum(row["approved"] for row in results)
	said = [_("Đã duyệt {0} đơn.").format(approved)] if approved else []
	if forwarded:
		said.append(_("{0} đơn chuyển sang bước duyệt tiếp theo.").format(forwarded))
	again = sum(row["reason"] == _approved_before() for row in results)
	if again:
		said.append(_("{0} đơn bạn đã duyệt trước đó.").format(again))
	if approved + again < len(results):
		said.append(_("{0} đơn chưa duyệt được.").format(len(results) - approved - again))
	return {"results": results, "message": " ".join(said)}


def _bulk_names(names: list[str] | str) -> list[str]:
	"""The names `approve_many` was given (a list, or its JSON text), each once and in order."""
	try:
		names = json.loads(names) if isinstance(names, str) else names
	except ValueError:
		names = None
	if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
		frappe.throw(_("Chưa chọn đơn nào."))
	names = sorted(set(names))
	if len(names) > R.BULK_LIMIT:
		frappe.throw(_("Mỗi lần duyệt tối đa {0} đơn.").format(R.BULK_LIMIT))
	return names


def _approved_before() -> str:
	return _("Bạn đã duyệt đơn này rồi.")


def _not_waiting(request=None) -> str:
	"""Why a request that does not wait on the user is not approved. It names an approval only to who gave it."""
	if (
		request
		and request.decided_by == frappe.session.user
		and request.status in (R.PENDING, R.APPROVED)
		and not approval.is_requester(request, frappe.session.user)
	):
		return _approved_before()
	return _("Đơn không còn chờ bạn duyệt.")


def _approve_one(name: str) -> tuple[str | None, str | None]:
	"""(the new status, None) of an approved request, or (None, why it was not). The annual leave left is read again for
	each: what this call approved before is off it."""
	frappe.db.savepoint(BULK_SAVEPOINT)
	try:
		doc = frappe.get_doc(REQUEST, name)
		if not approval.may_decide(doc):
			return None, _not_waiting(doc)
		days = _annual_days(doc)
		if not R.may_bulk(
			doc.request_type, doc.is_health, doc.uses_annual_leave, doc.leave_application
		) or R.too_long(doc.request_type, days or 0):
			return None, _("Cần mở đơn để duyệt riêng.")
		if days is not None:
			years = _years_for_decider(doc, days)
			missing = next((year["year"] for year in years if year["balance"] is None), None)
			if missing:
				return None, _not_opened(missing)
			closed = next((year["year"] for year in years if "closed" in year), None)
			if closed:
				return None, _closed_reason(closed)
			if _short(years):
				return None, _("Vượt phép năm còn lại.")
		return approval.approve_in_turn(name), None
	except approval.SameRequest as error:
		frappe.db.rollback(save_point=BULK_SAVEPOINT)
		frappe.clear_messages()
		return None, str(error)
	except (frappe.ValidationError, frappe.PermissionError):
		# A deadlock or a lock that timed out is neither: MariaDB may have undone more than this one, so it ends the call.
		frappe.db.rollback(save_point=BULK_SAVEPOINT)
		frappe.clear_messages()
		return None, _("Chưa duyệt được, mở đơn để xem.")


def _not_opened(year: int) -> str:
	if year >= CUTOVER.year and not leave_ledger.year_opened(year):
		return _(
			"The annual leave of {0} of this person is not opened yet: it opens after the pay of December is paid."
		).format(year)
	return _("The annual leave of {0} of this person is not opened in ERP yet.").format(year)


# ---------------------------------------------------------------- HR: leave to submit


@frappe.whitelist(methods=["GET"])
def leave_to_submit() -> list[dict]:
	"""`approval.leave_awaiting_submit` with who and which type, for the HR tab "Phép chờ ghi sổ"."""
	rows = approval.leave_awaiting_submit()  # refuses anyone but HR
	if not rows:
		return []
	extra = {
		row.name: row
		for row in frappe.get_all(
			LEAVE,
			filters={"name": ["in", [row["name"] for row in rows]]},
			fields=["name", "employee_name", "custom_request_type", *leave_ledger.DAY_FIELDS],
		)
	}
	return [
		row
		| {
			"employee_name": extra[row["name"]].employee_name,
			"request_type": extra[row["name"]].custom_request_type,
			"days": leave_ledger.days_taken(extra[row["name"]]),
		}
		for row in rows
	]


@frappe.whitelist(methods=["POST"])
def submit_leave(name: str) -> dict:
	"""HR posts an approved leave to the ledger: the Leave Application is marked approved and submitted. The submit
	guard (`guards.approved_leave`) still checks that its approval matches its current details."""
	if not approval.is_hr():
		frappe.throw(_("Only HR posts leave."), frappe.PermissionError)
	if employee := frappe.db.get_value(LEAVE, name, "employee"):
		approval.take_turn(employee)
	leave = frappe.get_doc(LEAVE, name, for_update=True)
	leave.check_permission("submit")
	if leave.docstatus != 0:
		frappe.throw(_("Phép này đã được ghi sổ hoặc đã huỷ."))
	leave.status = "Approved"
	leave.submit()
	leave_ledger.sync_leave(leave.employee)  # the Saturdays of its range give half a day each back
	return {"name": leave.name, "message": _("Đã ghi sổ phép {0}.").format(leave.name)}


# ---------------------------------------------------------------- home card


@frappe.whitelist(methods=["GET"])
def checkin_today() -> dict:
	"""The home card "Chấm công" of the session user: whether they agreed to the location notice, and their punches
	of today (count and the last time). Their own Employee only; no position is read."""
	employee = _own_employee()
	pages = {"punch_page": checkin.PUNCH_PAGE, "consent_page": checkin.CONSENT_PAGE}
	if not employee:
		return {"employee": False, "consent": False, "punches": 0, "last_punch": None, **pages}
	consent = frappe.db.get_value(checkin.CONSENT, employee, "notice_version") == checkin.NOTICE_VERSION
	today = getdate(now_datetime())
	times = frappe.get_all(
		"Employee Checkin",
		filters=[
			["employee", "=", employee],
			["time", ">=", f"{today} 00:00:00"],
			["time", "<", f"{add_days(today, 1)} 00:00:00"],
		],
		fields=["time"],
		order_by="time desc",
		limit_page_length=MAX_ROWS,
	)
	return {
		"employee": True,
		"consent": bool(consent),
		"punches": len(times),
		"last_punch": times[0].time if times else None,
		**pages,
	}
