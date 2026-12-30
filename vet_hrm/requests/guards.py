"""Save guards of the requests on hrms DocTypes (declared in `vet_contract.SAVE_GUARDS`): they only check and raise."""

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate
from hrms.utils.holiday_list import get_holiday_dates_between_range
from vet_erp.contract.guards import locked_read, save_guard

from vet_hrm import lark_map
from vet_hrm import leave_rules as L
from vet_hrm.requests import rules as R


def work_saturdays(employee: str, leave_type: str, start, end) -> list:
	"""The half-workday Saturdays of a leave range that hrms deducts: not the public holidays of the employee (a Leave Type that
	counts holidays deducts them all), none for leave without pay (it counts no day)."""
	if frappe.db.get_value("Leave Type", leave_type, "is_lwp"):
		return []
	holiday_dates = set()
	if not frappe.db.get_value("Leave Type", leave_type, "include_holiday"):
		holiday_dates = {getdate(d) for d in get_holiday_dates_between_range(employee, start, end)}
	return R.saturdays(getdate(start), getdate(end), holiday_dates)


def range_half_day(employee: str, leave_type: str, start, end):
	"""The Saturday that a full-day leave from `start` to `end` names as its half day, or None. Only annual leave may name
	none for a range that hrms splits (`leave_rules`): `leave_ledger` gives no other type its Saturdays back."""
	start, end = getdate(start), getdate(end)
	saturdays = work_saturdays(employee, leave_type, start, end)
	if leave_type != R.ANNUAL_LEAVE:
		return saturdays[0] if saturdays else None
	return L.named_saturday(saturdays, start, end)


class WrongSession(frappe.ValidationError):
	"""The morning, afternoon or whole day named is what is wrong: the form says it beside that field."""


@save_guard
def saturday_half_day(doc, method=None):
	"""From 2026-11-01 a Saturday is a half workday and its afternoon is off. A paid leave may span Saturdays, but it must not be a
	whole Saturday alone (hrms would deduct a whole day for it), and a Saturday half day is the morning. hrms deducts
	a whole day for every other Saturday of a range: name one as the half day to take half of it."""
	if not (doc.leave_type and doc.from_date and doc.to_date):
		return
	half = getdate(doc.half_day_date or doc.from_date) if doc.half_day else None
	saturdays = work_saturdays(doc.employee, doc.leave_type, doc.from_date, doc.to_date)
	whole = [d for d in saturdays if d != half]
	if whole and flt(doc.total_leave_days) <= 1:
		frappe.throw(
			_("Thứ Bảy là nửa ngày công: chọn nghỉ nửa ngày cho ngày {0}.").format(
				frappe.utils.formatdate(whole[0])
			),
			title=_("Nghỉ cả ngày thứ Bảy"),
		)
	# The Saturday afternoon is no workday, yet hrms would still deduct its half day.
	if half in saturdays and doc.custom_session == R.AFTERNOON:
		frappe.throw(
			_("Chiều thứ Bảy không phải giờ làm: nghỉ nửa ngày thứ Bảy là buổi sáng."),
			WrongSession,
			title=_("Nghỉ chiều thứ Bảy"),
		)


def _marked_without(employee: str, day) -> bool:
	"""Whether HR marked the employee as having no annual leave, for a day ERP is the master of."""
	return getdate(day) >= lark_map.CUTOVER and bool(
		frappe.db.get_value("Employee", employee, "custom_no_annual_leave")
	)


class NoAnnualLeave(frappe.ValidationError):
	"""The employee is marked as having no annual leave, and no days given before the mark cover this."""


def _days_taken(employee: str, start, end, half) -> float:
	"""The annual leave days of a range from 2027 on, as the Base counts them: half a day for a Saturday and for the half
	day, none for a day off."""
	off = {getdate(d) for d in get_holiday_dates_between_range(employee, start, end)}
	return sum(
		0.5 if day == half or day.weekday() == 5 else 1.0 for day in R.days(start, end) if day not in off
	)


def refuse_annual_leave(employee: str, start, end, half=None, take: float | None = None) -> None:
	"""The annual Leave Type may go below zero, so without this a marked employee could still be paid for days nobody gave.
	Every day from the cutover on must lie in an allocation that still has the days: what was given before the mark can be
	used up. `take` is what a request takes when it is not the days of its range."""
	from vet_hrm.leave_ledger import _balance, _carry  # it reaches this module on import

	start, end = max(getdate(start), lark_map.CUTOVER), getdate(end)
	if start > end or not _marked_without(employee, end):
		return
	for held in frappe.get_all(
		"Leave Allocation",
		{
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 1,
			"from_date": ["<=", end],
			"to_date": [">=", start],
		},
		["from_date", "to_date"],
		order_by="from_date asc",
	):
		if getdate(held.from_date) > start:
			break
		last = min(end, getdate(held.to_date))
		firsts = [start]
		expiry = _carry(employee, held)[1]
		if expiry and start <= expiry < last:
			# the carried days have expired by then: only the new days cover the rest of the range
			firsts.append(getdate(add_days(expiry, 1)))
		needed = {day: _days_taken(employee, day, last, half) if take is None else take for day in firsts}
		if any(
			days and round(_balance(employee, day, taken_to=held.to_date), L.P) < days
			for day, days in needed.items()
		):
			break
		start = getdate(add_days(last, 1))  # the first day still without an allocation
	if start <= end:
		frappe.throw(
			_(
				"Nhân viên này không được cấp phép năm hoặc đã dùng hết: chọn không sử dụng phép năm để nghỉ không lương."
			),
			NoAnnualLeave,
			title=_("Không có phép năm"),
		)


@save_guard
def annual_leave_held(doc, method=None):
	if (
		doc.leave_type == R.ANNUAL_LEAVE
		and doc.from_date
		and doc.to_date
		and doc.status not in (R.REJECTED, R.CANCELLED)
	):
		half = getdate(doc.half_day_date or doc.from_date) if doc.half_day else None
		refuse_annual_leave(doc.employee, doc.from_date, doc.to_date, half)


def _refuse_given(doc) -> None:
	if doc.leave_type == R.ANNUAL_LEAVE and doc.to_date and _marked_without(doc.employee, doc.to_date):
		frappe.throw(
			_("Hồ sơ nhân viên đang đánh dấu Không cấp phép năm: bỏ đánh dấu trước khi cấp phép."),
			NoAnnualLeave,
			title=_("Không cấp phép năm"),
		)


@save_guard
def no_annual_allocation(doc, method=None):
	"""By hand, in bulk or by import: HR clears the mark before giving annual leave to a marked employee."""
	_refuse_given(doc)


@save_guard
def no_annual_days_added(doc, method=None):
	"""Every way hrms adds days ends in a ledger row, also those that do not validate the allocation: more days on a
	submitted allocation, or a Leave Adjustment. The app's own rows (half Saturdays given back) are not new days."""
	if (
		flt(doc.leaves) > 0
		and not doc.is_expired
		and doc.transaction_type in ("Leave Allocation", "Leave Adjustment")
		and not (doc.transaction_name or "").startswith("VETHRM:")
	):
		_refuse_given(doc)


def _is_carried(doc) -> bool:
	"""Whether the Lark carry-over is saving this leave (only it holds the token)."""
	from vet_hrm.requests.approval import _CARRY_TOKEN, CARRY_FLAG  # approval reaches this module on import

	return doc.flags.get(CARRY_FLAG) is _CARRY_TOKEN


def leave_kind(doc):
	label = doc.custom_request_type
	if not label:
		frappe.throw(_("Choose a request type before saving leave."))
	kind = frappe.get_doc("VET Request Type", label)
	if (
		kind.target_doctype != "Leave Application"
		or doc.leave_type not in R.leave_types_of(kind.leave_type)
		or kind.disabled
	):
		frappe.throw(_("The request type does not match this Leave Type."))
	# The type decides the approval chain, so a leave longer than its type covers would skip steps, and so would one
	# long leave filed as several short ones back to back. A leave carried from Lark was approved there as it is.
	if not _is_carried(doc) and kind.name in R.MAX_LEAVE_DAYS:
		days, beside = _run(doc)
		if R.too_long(kind.name, days) and not _chain_is_beside(doc, beside, days):
			frappe.throw(
				_(
					"{0} covers at most {1} leave days; this leave and the leave next to it count {2}. Choose the "
					"longer leave type."
				).format(kind.name, R.MAX_LEAVE_DAYS[kind.name], days),
				title=_("Leave type too short"),
			)
	return kind


def annual_type(doc) -> str:
	"""The annual leave type `doc` is filed as when its filer names none: the first, so the one with the shortest chain,
	that `leave_kind` takes for these days. The save runs `leave_kind` on it all the same."""
	days = _run(doc)[0]
	disabled = frappe.get_all(
		"VET Request Type", filters={"name": ["in", R.ANNUAL_LEAVE_TYPES], "disabled": 1}, pluck="name"
	)
	fitting = (name for name in R.ANNUAL_LEAVE_TYPES if name not in disabled and not R.too_long(name, days))
	return next(fitting, R.OVER_3_DAYS)


# A Leave Application that stands: neither refused nor taken back.
_LIVE_LEAVE = {"docstatus": ["!=", 2], "status": ["not in", ["Cancelled", "Rejected"]]}


def _asked(leave) -> bool:
	"""Whether the approval of this leave, exactly as it stands, was asked for here and is not refused or taken back."""
	live = {"status": ["in", [R.DRAFT, R.PENDING, R.APPROVED]], "lark_legacy_key": ["is", "not set"]}
	details = {"leave_application": leave.name, "leave_fingerprint": leave_fingerprint(leave)}
	return bool(frappe.db.exists("VET HR Request", details | live))


def _chain_is_beside(doc, beside: list, days: float) -> bool:
	"""The rule: the type of a live annual leave covers the `days` of its whole run. The one exception is a leave that was
	live before and is the same now, while a leave `beside` it was asked for under a type that covers the whole run: the
	long chain is walked there, and nobody can change the type of a leave that waits. That leave may still be refused or
	taken back, so the exception holds only where the rule does without it too: whichever leaves go, no run is left that
	the types in it do not cover. Everything else counts in full: a leave that is new, reopened, changed, or without a
	live approval of its own, and leave carried over from Lark.
	What it was before is the row in the database, which a save has not written yet."""
	from vet_hrm.leave_ledger import DAY_FIELDS  # it reaches this module on import

	fields = ["name", "custom_request_type", "custom_session", *DAY_FIELDS]
	before = frappe.db.get_value(
		"Leave Application", _LIVE_LEAVE | {"name": doc.name or ""}, fields, as_dict=True
	)
	if not before or leave_fingerprint(before) != leave_fingerprint(doc) or not _asked(doc):
		return False
	gone = set()
	while R.too_long(doc.custom_request_type, days):
		covering = {
			other.name
			for other in beside
			if not R.too_long(other.custom_request_type, days) and _asked(other)
		}
		if not covering:
			return False
		gone |= covering
		days, beside = _run(doc, gone)
	return True


def _run(doc, without=()) -> tuple[float, list]:
	"""The leave days of `doc` plus those of the live Leave Applications of the same Leave Type that run on from it, and
	these applications: they touch it, or only Sundays and holidays lie between. A draft counts once it has a live
	approval, so a forgotten draft cannot push a new leave over the limit of its type. The leaves named in `without` are left
	out."""
	from vet_hrm.leave_ledger import DAY_FIELDS, leave_credit  # it reaches this module on import

	def workdays(leave) -> float:  # a Saturday is half a workday in leave without pay too
		return flt(leave.total_leave_days) - leave_credit(leave)

	start, end, total = getdate(doc.from_date), getdate(doc.to_date), workdays(doc)
	window = (add_days(start, -45), add_days(end, 45))
	others = frappe.get_all(
		"Leave Application",
		filters={
			"employee": doc.employee,
			# Annual-leave types only (this limit is theirs), whether the leave takes annual leave or goes unpaid.
			"custom_request_type": ["in", list(R.ANNUAL_LEAVE_TYPES)],
			**_LIVE_LEAVE,
			"name": ["not in", [doc.name or "", *without]],
			"from_date": ["<=", window[1]],
			"to_date": [">=", window[0]],
		},
		fields=["name", "docstatus", "custom_request_type", "custom_session", *DAY_FIELDS],
	)
	drafts = [other.name for other in others if other.docstatus == 0]
	asked = set()
	if drafts:
		asked = set(
			frappe.get_all(
				"VET HR Request",
				filters={
					"leave_application": ["in", drafts],
					"status": ["in", [R.DRAFT, R.PENDING, R.APPROVED]],
				},
				pluck="leave_application",
			)
		)
	others = [other for other in others if other.docstatus == 1 or other.name in asked]
	beside = []
	if not others:
		return total, beside
	off = {getdate(d) for d in get_holiday_dates_between_range(doc.employee, *window)}

	def bridged(
		last, first
	) -> bool:  # nothing but days off from the day after `last` to the day before `first`
		day = add_days(last, 1)
		while day < first:
			if day.weekday() != R.SUNDAY and day not in off:
				return False
			day = add_days(day, 1)
		return True

	joined = True
	while joined:
		joined = False
		for other in list(others):
			if bridged(getdate(other.to_date), start) and bridged(end, getdate(other.from_date)):
				start, end = min(start, getdate(other.from_date)), max(end, getdate(other.to_date))
				total += workdays(other)
				others.remove(other)
				beside.append(other)
				joined = True
	return total, beside


def leave_fingerprint(doc) -> str:
	import hashlib
	import json

	values = [
		doc.employee,
		doc.leave_type,
		doc.custom_request_type,
		str(doc.from_date),
		str(doc.to_date),
		int(doc.half_day or 0),
		str(doc.half_day_date or ""),
		doc.custom_session or "",
		float(doc.total_leave_days or 0),
	]
	return hashlib.sha256(json.dumps(values, ensure_ascii=True).encode()).hexdigest()


@save_guard
def leave_privacy(doc, method=None):
	kind = leave_kind(doc)
	if not kind.is_health:
		return
	if doc.description:
		frappe.throw(_("Health leave carries no reason; keep medical notes with HR only."))
	# hrms shares a leave with the approver it names and sends them its type. The request of the leave is what the
	# manager decides, and it takes its approver from the Employee.
	if doc.leave_approver:
		frappe.throw(
			_(
				"Đơn nghỉ này là riêng tư: để trống ô Người phê duyệt nghỉ phép, hoặc gửi đơn ở trang Đơn từ của tôi."
			),
			title=_("Đơn nghỉ riêng tư"),
		)


@save_guard
def approved_leave(doc, method=None):
	"""Submitting a leave posts its ledger: only with an approval of its current details (a carried Lark request is the
	approval of the Leave Application the carry-over made for it), never on a day another carried request already
	takes as leave, never into a closed year and never beyond the annual leave left. The approval row is read under `FOR UPDATE`, so a cancel of it waits."""
	leave_kind(doc)
	approval = locked_read(
		"VET HR Request",
		{
			"leave_application": doc.name,
			"leave_fingerprint": leave_fingerprint(doc),
			"employee": doc.employee,
			"request_type": doc.custom_request_type,
			"status": R.APPROVED,
		},
		"name",
		shared=False,
	)
	if not approval:
		frappe.throw(
			_(
				"This leave needs approval for its current employee, type, dates and duration before submission."
			)
		)
	if doc.status == R.APPROVED and not _is_carried(doc):
		# they reach this module on import
		from vet_hrm.requests.leave_split import refuse_over_balance
		from vet_hrm.requests.self_service import refuse_closed_year

		request = frappe.get_doc("VET HR Request", approval)
		refuse_closed_year(request, doc)
		refuse_over_balance(request, doc)
	# Day level on purpose (stricter than sessions): a carried half day still blocks a native half day on that date. Two
	# carried half days of one date, a morning and an afternoon, are both what Lark approved.
	leave_kinds = set(
		frappe.get_all("VET Request Type", filters={"target_doctype": R.LEAVE_APPLICATION}, pluck="name")
	)
	for carried in frappe.get_all(
		"VET HR Request",
		filters={
			"employee": doc.employee,
			"lark_legacy_key": ["is", "set"],
			"status": ["not in", [R.CANCELLED, R.REJECTED]],
			"start_at": ["<=", f"{doc.to_date} 23:59:59"],
			"end_at": [">=", f"{doc.from_date} 00:00:00"],
		},
		fields=["name", "request_type", "uses_annual_leave", "session", "start_at", "end_at"],
	):
		if (
			_is_carried(doc)
			and doc.half_day
			and {doc.custom_session, carried.session} == {R.MORNING, R.AFTERNOON}
			# Both are that one day: a range beside a half day of another date still takes the day twice.
			and len({getdate(d) for d in (doc.from_date, doc.to_date, carried.start_at, carried.end_at)}) == 1
		):
			continue
		if carried.name != approval and (carried.uses_annual_leave or carried.request_type in leave_kinds):
			frappe.throw(
				_("{0} already carries leave from Lark on these days.").format(carried.name),
				title=_("Leave already carried"),
			)
