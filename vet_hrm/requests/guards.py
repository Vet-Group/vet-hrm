"""Save guards of the requests on hrms DocTypes (declared in `vet_contract.SAVE_GUARDS`): they only check and raise."""

import frappe
from frappe import _
from frappe.utils import getdate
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
	if saturdays := R.full_saturdays(getdate(doc.from_date), getdate(doc.to_date), half):
		frappe.throw(
			_("Thứ Bảy là nửa ngày công: chọn nghỉ nửa ngày cho ngày {0}.").format(
				frappe.utils.formatdate(saturdays[0])
			),
			title=_("Nghỉ cả ngày thứ Bảy"),
		)
