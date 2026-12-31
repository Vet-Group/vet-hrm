"""HR types the code of a new employee on the form. The setting that names an Employee by its number was written without
its form, which still hid the number and asked for a series, so a new employee would have become "HR-EMP-00001"."""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter


def execute():
	if frappe.db.get_single_value("HR Settings", "emp_created_by") != "Employee Number":
		return
	frappe.get_single("HR Settings").set_naming_series()  # what saving the settings does to the form
	# The number is the id: only a rename changes it, and the number follows.
	make_property_setter(
		"Employee", "employee_number", "set_only_once", 1, "Check", validate_fields_for_doctype=False
	)
	frappe.clear_cache(doctype="Employee")
