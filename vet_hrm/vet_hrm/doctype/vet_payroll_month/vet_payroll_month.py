import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from vet_hrm import vn_payroll
from vet_hrm.attendance import calendar
from vet_hrm.patches.payroll_structure import covered_companies
from vet_hrm.payroll import month, stepper

# Fields only a payroll step writes (the step sets `flags.payroll_run`).
RUN_FIELDS = ("status", "payroll_entry", "month_days", "report", "payment_record")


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
		self.check_insurance_overrides(before)
		late = stepper.out_of_order(
			{key: getdate(self.get(key)) if self.get(key) else None for key, _ in stepper.MILESTONES}
		)
		if late:
			frappe.throw(
				_("The milestone dates follow the order: workday notice, payslip notice, cut-off, pay date.")
			)
		if before is None:
			if self.status != month.DRAFT or any(self.get(f) for f in RUN_FIELDS[1:]):
				frappe.throw(_("A payroll month starts empty, as {0}.").format(month.DRAFT))
			try:
				month.require_verified(self.month)
				if self.company not in covered_companies():
					raise vn_payroll.UnverifiedPayrollPolicy(
						"Company is not enrolled in reviewed payroll scope."
					)
			except vn_payroll.UnverifiedPayrollPolicy:
				frappe.throw(
					_(
						"Payroll for {0} cannot run: no reviewed payroll policy covers this month and company. Choose a month with a reviewed policy, or ask the administrator."
					).format(f"{self.month[5:]}/{self.month[:4]}"),
					title=_("Payroll not verified"),
				)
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

	def check_insurance_overrides(self, before) -> None:
		"""One row per employee, each with a reason, changed only while the slips are not drafted; a new or changed row is
		stamped with the user and the time (the Version history keeps the rest)."""
		rows = self.get("insurance_overrides") or []

		def key(row) -> tuple:
			return row.employee, row.mode, (row.reason or "").strip()

		if len({row.employee for row in rows}) != len(rows):
			frappe.throw(_("An employee has one insurance override a month."))
		if any(not (row.reason or "").strip() for row in rows):
			frappe.throw(_("A reason is required for each insurance override."))
		stamps = {
			key(row): (row.set_by, row.set_on)
			for row in (before.get("insurance_overrides") if before else [])
		}
		if {key(row) for row in rows} != set(stamps) and (before or self).status not in month.OVERRIDES_OPEN:
			frappe.throw(_("The insurance overrides change only before the slips are drafted."))
		for row in rows:
			row.set_by, row.set_on = stamps.get(key(row)) or (
				frappe.session.user,
				frappe.utils.now_datetime(),
			)

	def on_trash(self):
		if self.status != month.DRAFT:
			frappe.throw(_("Only a payroll month still in {0} can be deleted.").format(month.DRAFT))
