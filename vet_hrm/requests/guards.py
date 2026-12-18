"""Save guards of the requests on hrms DocTypes (declared in `vet_contract.SAVE_GUARDS`): they only check and raise."""

import frappe
from frappe import _
from frappe.utils import getdate
from hrms.utils.holiday_list import get_holiday_dates_between_range
from vet_erp.contract.guards import save_guard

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
	leave_kind(doc)
	if not frappe.db.exists(
		"VET HR Request",
		{
			"leave_application": doc.name,
			"leave_fingerprint": leave_fingerprint(doc),
			"employee": doc.employee,
			"request_type": doc.custom_request_type,
			"status": R.APPROVED,
		},
	):
		frappe.throw(
			_(
				"This leave needs approval for its current employee, type, dates and duration before submission."
			)
		)
