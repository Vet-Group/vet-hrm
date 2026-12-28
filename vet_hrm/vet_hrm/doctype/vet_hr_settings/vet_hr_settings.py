import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate

from vet_hrm.attendance import engine, workday


class VETHRSettings(Document):
	def validate(self):
		if not 0 <= cint(self.forgot_out_tolerance) <= 2:
			frappe.throw(_("Forgotten check-out tolerance must be between zero and two."))
		if (
			not 0 < flt(self.saturday_day_cap) <= 1
		):  # an emptied field is 0: every Saturday would earn nothing
			frappe.throw(_("Saturday credit cap must be above zero and at most one."))
		if self.missed_time_rule not in (engine.PROPORTIONAL, engine.BASE_MATRIX):
			frappe.throw(_("Select a supported missed-time policy."))
		dates = [getdate(row.date) for row in self.day_notes if row.date]
		if len(dates) != len(set(dates)):
			frappe.throw(_("Write one note per day."))
		try:
			engine.validate_settings(workday.settings(self))
		except ValueError as exc:
			frappe.throw(_(str(exc)))
