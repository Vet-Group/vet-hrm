import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, today

from vet_hrm.lark_map import CONTRACT_ACTIVE, CONTRACT_EXPIRED


class VETEmploymentContract(Document):
	def validate(self):
		if self.end_date and getdate(self.end_date) < getdate(self.start_date):
			frappe.throw(_("The end date is before the start date."))


def expire_ended() -> int:
	"""Daily: a contract past its end date, or of a person past their last day, is no longer in force. Nobody sets this
	by hand: the import only did it for the end date. Returns how many it changed."""
	day = today()
	active = {"status": CONTRACT_ACTIVE}
	left = frappe.get_all(
		"Employee",
		filters={"status": "Left", "relieving_date": ["<", day]},
		pluck="name",
		limit_page_length=0,
	)
	names = set(frappe.get_all("VET Employment Contract", {**active, "end_date": ["<", day]}, pluck="name"))
	if left:
		names |= set(
			frappe.get_all("VET Employment Contract", {**active, "employee": ["in", left]}, pluck="name")
		)
	for name in sorted(names):
		frappe.db.set_value("VET Employment Contract", name, "status", CONTRACT_EXPIRED)
	return len(names)
