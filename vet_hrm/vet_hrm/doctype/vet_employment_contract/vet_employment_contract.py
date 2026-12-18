import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


class VETEmploymentContract(Document):
	def validate(self):
		if self.end_date and getdate(self.end_date) < getdate(self.start_date):
			frappe.throw(_("The end date is before the start date."))
