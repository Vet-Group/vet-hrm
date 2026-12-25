import frappe


def execute():
	"""A stored day with its full credit is no longer marked "no credit" for a stray punch: closed months are not computed
	again, so their rows take the new meaning of the flag here. No credit changes. Safe to run again."""
	day = frappe.qb.DocType("VET Workday Day")
	(
		frappe.qb.update(day)
		.set(day.no_credit, 0)
		.where((day.no_credit == 1) & (day.day_cap > 0) & (day.day_final >= day.day_cap))
	).run()
