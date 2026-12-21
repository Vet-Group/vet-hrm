import frappe
from frappe import _
from frappe.model.document import Document

from vet_hrm import vn_payroll
from vet_hrm.attendance import calendar
from vet_hrm.patches.payroll_structure import covered_companies
from vet_hrm.payroll import month

# Fields only a payroll step writes (the step sets `flags.payroll_run`).
RUN_FIELDS = ("status", "payroll_entry", "month_days", "report")


class VETPayrollMonth(Document):
	def validate(self):
		try:
			calendar.month_bounds(self.month)
		except ValueError:
			frappe.throw(_("The month is written YYYY-MM."))
		self.parallel = int(month.is_past(self.month))  # derived from the month: no form sets it
		if self.status == month.LARK_CLOSED and not self.parallel:
			frappe.throw(_("Only a month of 2026 closes by Lark."))
		before = self.get_doc_before_save()
		if before is None:
			if self.status != month.DRAFT or any(self.get(f) for f in RUN_FIELDS[1:]):
				frappe.throw(_("A payroll month starts empty, as {0}.").format(month.DRAFT))
			try:
				month.require_verified(self.month)
				if self.company not in covered_companies():
					raise vn_payroll.UnverifiedPayrollPolicy(
						"Company is not enrolled in reviewed payroll scope."
					)
			except vn_payroll.UnverifiedPayrollPolicy as refusal:
				frappe.throw(str(refusal), title=_("Payroll not verified"))
			return
		if before.status == month.CLOSED:
			frappe.throw(_("The payroll month {0} is closed.").format(self.name))
		if self.flags.get("payroll_run") is not month.RUN_TOKEN and any(
			self.get(f) != before.get(f) for f in RUN_FIELDS
		):
			frappe.throw(_("{0} changes only through the payroll steps.").format(", ".join(RUN_FIELDS)))
		if self.status != before.status and not month.can_move(before.status, self.status):
			frappe.throw(_("A payroll month cannot move from {0} to {1}.").format(before.status, self.status))
		if before.status != month.DRAFT and self.company != before.company:
			frappe.throw(_("The company of a payroll month cannot change after its first step."))

	def on_trash(self):
		if self.status != month.DRAFT:
			frappe.throw(_("Only a payroll month still in {0} can be deleted.").format(month.DRAFT))
