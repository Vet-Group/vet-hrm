import frappe

from vet_hrm.requests import approval, my_work
from vet_hrm.requests import rules as R


def execute():
	"""Give the requests and advances already waiting the ToDo of My Work: `my_work.sync` runs on each later decision
	only. Running it again changes nothing."""
	for doctype in (approval.REQUEST, approval.ADVANCE):
		for name in frappe.get_all(doctype, filters={"status": R.PENDING}, pluck="name"):
			my_work.sync(frappe.get_doc(doctype, name))
