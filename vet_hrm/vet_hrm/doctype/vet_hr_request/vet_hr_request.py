import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime

from vet_hrm import leave_ledger
from vet_hrm.attendance.engine import LATE_EARLY_TYPES
from vet_hrm.leave_rules import QUARTER_DAY
from vet_hrm.requests import approval, design_items, rules


class VETHRRequest(Document):
	def validate(self):
		# First, before anything walks the request's days.
		if not self.lark_legacy_key and rules.span_too_wide(
			get_datetime(self.start_at), get_datetime(self.end_at)
		):
			frappe.throw(_("A request spans at most {0} days.").format(rules.MAX_SPAN_DAYS))
		approval.check_save(self)
		design_items.check_save(self)
		kind = frappe.get_cached_doc("VET Request Type", self.request_type)
		carried = bool(self.lark_legacy_key)
		if (
			not carried
			and not self.leave_application
			and (kind.target_doctype != rules.HR_REQUEST or (kind.disabled and self.is_new()))
		):
			frappe.throw(_("{0} is not filed as a VET HR Request.").format(self.request_type))
		if self.leave_application and self.status not in (rules.CANCELLED, rules.REJECTED):
			from vet_hrm.requests.guards import leave_fingerprint, leave_kind

			leave = frappe.get_doc("Leave Application", self.leave_application)
			# Read again from the database, the leave no longer knows that the carry-over is saving it.
			leave.flags[approval.CARRY_FLAG] = self.flags.get(approval.CARRY_FLAG)
			if (
				leave_kind(leave).name != self.request_type
				or leave_fingerprint(leave) != self.leave_fingerprint
			):
				frappe.throw(_("Leave details changed; request approval again."))
		if self.uses_annual_leave and not kind.may_use_annual_leave:
			frappe.throw(_("{0} cannot use annual leave.").format(self.request_type))
		if self.uses_annual_leave and self.status not in (rules.CANCELLED, rules.REJECTED):
			from vet_hrm.requests.guards import refuse_annual_leave

			# A leave's days are checked on its Leave Application; an approved late or early request has taken its own.
			before = self.get_doc_before_save()
			quarter = self.request_type in LATE_EARLY_TYPES and not (
				before and before.status == rules.APPROVED
			)
			refuse_annual_leave(self.employee, self.start_at, self.end_at, take=QUARTER_DAY if quarter else 0)
		if kind.is_health and self.reason:
			frappe.throw(_("A health request carries no reason: leave the reason empty."))
		if get_datetime(self.end_at) < get_datetime(self.start_at):
			frappe.throw(_("The end is before the start."))

	def on_update(self):
		# A late or early request on annual leave takes a quarter day of the balance once approved, and gives it back.
		leave_ledger.sync_request(self)

	def on_trash(self):
		approval.check_delete(self)

	def onload(self):
		self.set_onload("vet_actions", approval.actions(self))
