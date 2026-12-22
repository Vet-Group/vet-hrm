import frappe
from frappe import _
from frappe.model.document import Document


class VETDesignerOTRate(Document):
	def on_trash(self):
		# Requests and the price row keep pointing at the item: it is disabled, never deleted.
		frappe.throw(_("Disable the item instead of deleting it."))
