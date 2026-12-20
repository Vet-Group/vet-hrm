from frappe.model.document import Document

from vet_hrm.requests import approval


class VETSalaryAdvance(Document):
	# No Version rows: they keep values without field levels, and the amount is pay data.
	def validate(self):
		approval.check_save(self)

	def on_trash(self):
		approval.check_delete(self)

	def onload(self):
		self.set_onload("vet_actions", approval.actions(self))
