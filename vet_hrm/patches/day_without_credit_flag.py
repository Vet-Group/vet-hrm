import frappe


def execute():
	"""A stored day that lost nothing (full credit, both sessions counted, a paid holiday) is no longer marked "no credit":
	closed months are not computed again. A closed day with one session off and a stray punch in the other keeps the mark,
	its row does not say which session the punch was in. No credit changes. Safe to run again."""
	day = frappe.qb.DocType("VET Workday Day")
	(
		frappe.qb.update(day)
		.set(day.no_credit, 0)
		.where(day.no_credit == 1)
		.where(
			((day.day_cap > 0) & (day.day_final >= day.day_cap))
			| ((day.morning > 0) & (day.afternoon > 0))
			| (day.holiday_credit > 0)
		)
	).run()
