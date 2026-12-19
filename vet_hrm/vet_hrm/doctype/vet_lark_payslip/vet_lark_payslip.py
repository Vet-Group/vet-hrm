from frappe.model.document import Document

from vet_hrm.errors import VetHrmError


class VETLarkPayslip(Document):
	# A closed month of the Base, kept as it was paid: written once by `vet_hrm.lark_pay_import`, never edited. No
	# Version rows (`track_changes` is off): they keep values without field levels.
	def validate(self):
		if not self.is_new():
			raise VetHrmError("VET Lark Payslip is read-only: a closed month is never edited")
