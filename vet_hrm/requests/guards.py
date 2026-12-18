"""Save guards of the requests on hrms DocTypes (declared in `vet_contract.SAVE_GUARDS`): they only check and raise."""

import frappe
from frappe import _
from frappe.utils import flt, getdate
from hrms.utils.holiday_list import get_holiday_dates_between_range
from vet_erp.contract.guards import locked_read, save_guard

from vet_hrm.requests import rules as R


@save_guard
def saturday_half_day(doc, method=None):
	"""A Saturday is a half workday: a paid leave takes it only as its half day (hrms would count a whole day).
	Leave without pay counts no day, so it may span Saturdays."""
	if not (doc.leave_type and doc.from_date and doc.to_date):
		return
	if frappe.db.get_value("Leave Type", doc.leave_type, "is_lwp"):
		return
	half = getdate(doc.half_day_date or doc.from_date) if doc.half_day else None
	holiday_dates = set()
	if not frappe.db.get_value("Leave Type", doc.leave_type, "include_holiday"):
		holiday_dates = {
			getdate(d) for d in get_holiday_dates_between_range(doc.employee, doc.from_date, doc.to_date)
		}
	saturdays = [
		d
		for d in R.full_saturdays(getdate(doc.from_date), getdate(doc.to_date), half)
		if d not in holiday_dates
	]
	if saturdays:
		frappe.throw(
			_("Thứ Bảy là nửa ngày công: chọn nghỉ nửa ngày cho ngày {0}.").format(
				frappe.utils.formatdate(saturdays[0])
			),
			title=_("Nghỉ cả ngày thứ Bảy"),
		)


def leave_kind(doc):
	label = doc.custom_request_type
	if not label:
		frappe.throw(_("Choose a request type before saving leave."))
	kind = frappe.get_doc("VET Request Type", label)
	if kind.target_doctype != "Leave Application" or kind.leave_type != doc.leave_type or kind.disabled:
		frappe.throw(_("The request type does not match this Leave Type."))
	# The type decides the approval chain, so a leave longer than its type covers would skip steps.
	if R.too_long(kind.name, flt(doc.total_leave_days)):
		frappe.throw(
			_(
				"{0} covers at most {1} leave days; this leave counts {2}. Choose the longer leave type."
			).format(kind.name, R.MAX_LEAVE_DAYS[kind.name], flt(doc.total_leave_days)),
			title=_("Leave type too short"),
		)
	return kind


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
	if kind.is_health and doc.description:
		frappe.throw(_("Health leave carries no reason; keep medical notes with HR only."))


@save_guard
def approved_leave(doc, method=None):
	"""Submitting a leave posts its ledger: only with an approval of its current details, and never on a day the
	Base already counted as carried leave. The approval row is read under `FOR UPDATE`, so a cancel of it waits."""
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
	leave_kinds = set(
		frappe.get_all("VET Request Type", filters={"target_doctype": R.LEAVE_APPLICATION}, pluck="name")
	)
	for carried in frappe.get_all(
		"VET HR Request",
		filters={
			"employee": doc.employee,
			"lark_legacy_key": ["is", "set"],
			"status": ["!=", R.CANCELLED],
			"start_at": ["<=", f"{doc.to_date} 23:59:59"],
			"end_at": [">=", f"{doc.from_date} 00:00:00"],
		},
		fields=["name", "request_type", "uses_annual_leave"],
	):
		if carried.uses_annual_leave or carried.request_type in leave_kinds:
			frappe.throw(
				_("{0} already carries leave from Lark on these days; it was counted there.").format(
					carried.name
				),
				title=_("Leave already carried"),
			)
