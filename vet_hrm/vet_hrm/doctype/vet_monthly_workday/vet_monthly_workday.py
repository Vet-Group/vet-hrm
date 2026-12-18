import frappe
from frappe import _
from frappe.model.document import Document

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
			before is None or workday._stored(before) != workday._stored(self) or before.locked != self.locked
		):
			frappe.throw(_("Calculated workdays can only be changed by recomputing the month."))
		if before and before.locked:
			frappe.throw(_("The workdays of {0} are locked.").format(self.month))
		self.month_total = engine.month_total(
			self.day_total,
			self.holiday_credit,
			self.manual_extra,
			self.override_total if self.override else None,
		)
		# A confirmation is for the total the employee saw.
		if before and before.month_total != self.month_total:
			self.employee_confirmed_on = None

	def on_trash(self):
		workday.serialize_month_write()
		if frappe.db.get_value(self.doctype, self.name, "locked", for_update=True):
			frappe.throw(_("Locked workdays cannot be deleted."))
