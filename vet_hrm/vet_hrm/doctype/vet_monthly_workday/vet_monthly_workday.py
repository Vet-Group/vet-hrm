import frappe
from frappe import _
from frappe.model.document import Document

from vet_hrm.attendance import calendar, engine


class VETMonthlyWorkday(Document):
	def validate(self):
		try:
			calendar.month_bounds(self.month)
		except ValueError:
			frappe.throw(_("The month is written YYYY-MM."))
		before = self.get_doc_before_save()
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
