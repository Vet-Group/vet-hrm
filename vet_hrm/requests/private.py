"""The one reading right a health request leaves to who decides it. Beside `approval`, so the lists of the HR space take
it without loading the approval actions."""

from contextlib import contextmanager

import frappe

# Set by `without_type` alone: a request parameter never reaches `frappe.flags`.
FLAG = "vet_hrm_without_type"


@contextmanager
def without_type():
	"""Read a health request as who decides it, for code that leaves its type out of what it tells (the bell and the
	screens of the HR space). Everywhere else the record, which names the type, is refused to anyone but HR and the
	requester: the Desk, the REST API, a report, the history of versions."""
	before = frappe.flags.get(FLAG)
	frappe.flags[FLAG] = True
	try:
		yield
	finally:
		frappe.flags[FLAG] = before


def allowed() -> bool:
	return bool(frappe.flags.get(FLAG))
