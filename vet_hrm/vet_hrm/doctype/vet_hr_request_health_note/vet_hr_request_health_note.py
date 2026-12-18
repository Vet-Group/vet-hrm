import frappe
from frappe import _
from frappe.model.document import Document


class VETHRRequestHealthNote(Document):
	# HR only and no Version rows: the request it belongs to keeps its history, readable by its requester and approver.
	def validate(self):
		kind = frappe.db.get_value("VET HR Request", self.request, "request_type")
		if not frappe.db.get_value("VET Request Type", kind, "is_health"):
			frappe.throw(_("A health note belongs to a request of a health type."))
