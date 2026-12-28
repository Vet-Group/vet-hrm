import frappe
from frappe import _
from frappe.model.document import Document

from vet_hrm.payroll import kpi_rules


class VETKPIPayment(Document):
	# No Version rows: they keep values without field levels, and the KPI is pay data.
	def validate(self):
		if self.flags.kpi_step is not kpi_rules.STEP:
			frappe.throw(_("A KPI payment changes only through the steps of its screen."))

	def on_trash(self):
		if self.status not in (kpi_rules.DRAFT, kpi_rules.CANCELLED):
			frappe.throw(_("Only a draft or cancelled KPI payment can be deleted."))
