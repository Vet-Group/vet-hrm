"""The save rules of the items of a designer overtime request (`VET Designer OT Item` rows of a `VET HR Request`): only that
request type has items, at least one, a quantity of 1 to 1000 each, an item once; and the items freeze when the request is
sent, like the rest of what the requester typed. No unit price here: only the payroll run reads those."""

import frappe
from frappe import _

from vet_hrm.payroll import design_overtime
from vet_hrm.requests import rules as R

TABLE, RATE = "design_items", "VET Designer OT Rate"


def _items(doc) -> list[tuple[str, int]]:
	return [(row.item, int(row.quantity or 0)) for row in doc.get(TABLE) or []]


def listed(rows) -> list[dict]:
	"""What a screen shows of the item rows: the item and the quantity."""
	return [{"item": row.item, "quantity": row.quantity} for row in rows]


def check_save(doc) -> None:
	items = _items(doc)
	if doc.request_type != R.DESIGN_OVERTIME:
		if items:
			frappe.throw(_("Only a designer overtime request has items."))
		return
	problem = design_overtime.items_problem(items)
	before = doc.get_doc_before_save()
	sent = before is not None and before.status != R.DRAFT
	if problem == "empty":
		frappe.throw(_("Add at least one item to a designer overtime request."))
	if problem == "quantity" and not sent:  # a request sent before the ceiling keeps its quantities
		frappe.throw(_("The quantity of an item is between 1 and {0}.").format(design_overtime.MAX_QUANTITY))
	if problem == "duplicate":
		frappe.throw(_("An item is listed once: add its quantities together."))
	if sent:
		if _items(before) != items:
			frappe.throw(_("The items cannot change after the request was sent."))
	elif frappe.db.exists(RATE, {"name": ["in", [item for item, _quantity in items]], "disabled": 1}):
		frappe.throw(_("An item of the request is no longer in use."))
