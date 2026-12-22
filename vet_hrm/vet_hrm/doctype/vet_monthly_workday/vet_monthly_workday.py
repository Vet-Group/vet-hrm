import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from vet_hrm.attendance import calendar, engine, workday


class VETMonthlyWorkday(Document):
	def validate(self):
		try:
			calendar.month_bounds(self.month)
		except ValueError:
			frappe.throw(_("The month is written YYYY-MM."))
		workday.serialize_month_write()
		if not self.is_new() and frappe.db.get_value(self.doctype, self.name, "locked", for_update=True):
			frappe.throw(_("The workday month is locked."))
		before = self.get_doc_before_save()
		if before and (before.employee != self.employee or before.month != self.month):
			frappe.throw(_("The employee and month cannot be changed."))
		if not self.flags.workday_calculation and (
			before is None
			or workday._stored(before) != workday._stored(self)
			or before.locked != self.locked
			or (before.lark or None) != (self.lark or None)  # the import writes these two, never a save
			or flt(before.lark_total) != flt(self.lark_total)
		):
			frappe.throw(_("Calculated workdays can only be changed by recomputing the month."))
		if before and before.locked:
			frappe.throw(_("The workdays of {0} are locked.").format(self.month))
		limit = calendar.standard_days(self.month)
		if not 0 <= flt(self.manual_extra) <= limit or (
			self.override and not 0 <= flt(self.override_total) <= limit
		):
			frappe.throw(
				_(
					"HR's extra credit and total must lie between 0 and the standard days of the month ({0})."
				).format(limit)
			)
		if (flt(self.manual_extra) or self.override) and not (self.adjustment_reason or "").strip():
			frappe.throw(_("A reason is required for HR's extra credit or total."))
		self.month_total = (
			flt(self.lark_total, engine.PLACES)  # a month of the Base: its total, whatever the parts say
			if self.lark == workday.LARK_COPY
			else engine.month_total(
				self.day_total,
				self.holiday_credit,
				self.manual_extra,
				self.override_total if self.override else None,
			)
		)
		# A confirmation is for the total the employee saw: another total voids it, and HR's own edit of a confirmed
		# month needs a new reason (a recompute is not HR's edit).
		if before and before.month_total != self.month_total:
			if (
				before.employee_confirmed_on
				and not self.flags.workday_calculation
				and (self.adjustment_reason or "").strip() == (before.adjustment_reason or "").strip()
			):
				frappe.throw(
					_("The employee confirmed {0}: give a new reason for the change.").format(self.month)
				)
			self.employee_confirmed_on = None

	def on_trash(self):
		workday.serialize_month_write()
		if frappe.db.get_value(self.doctype, self.name, "locked", for_update=True):
			frappe.throw(_("Locked workdays cannot be deleted."))
