import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import getseries

from vet_hrm.payroll import kpi_rules


class VETKPIPayment(Document):
	# No Version rows: they keep values without field levels, and the KPI is pay data.
	def autoname(self):
		# Counted within the month: a `format:` name shares one counter with every other DocType named so.
		series = f"KPI-{self.month}-"
		self.name = series + getseries(series, 2)

	def validate(self):
		if self.flags.kpi_step is not kpi_rules.STEP:
			frappe.throw(_("A KPI payment changes only through the steps of its screen."))

	def on_trash(self):
		if self.status not in (kpi_rules.DRAFT, kpi_rules.CANCELLED):
			frappe.throw(_("Only a draft or cancelled KPI payment can be deleted."))
