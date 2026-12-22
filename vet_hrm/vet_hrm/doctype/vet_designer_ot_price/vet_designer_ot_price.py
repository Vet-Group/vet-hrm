import frappe
from frappe import _
from frappe.model.document import Document


class VETDesignerOTPrice(Document):
	def on_trash(self):
		# A deleted record is copied whole, unit price included, into Deleted Document, which HR does not own.
		frappe.throw(_("Disable the item instead of deleting it."))
