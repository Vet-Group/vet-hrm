import frappe
from frappe import _
from frappe.model.document import Document

from vet_hrm.requests import rules


class VETRequestType(Document):
	def validate(self):
		rules.steps(self.approval_chain)
		if self.target_doctype == rules.LEAVE_APPLICATION and not self.leave_type:
			frappe.throw(_("A request type filed as a Leave Application needs its Leave Type."))
