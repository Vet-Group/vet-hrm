from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm.payroll.fields import CUSTOM_FIELDS


def execute():
	"""The slip field of the 2026 parallel run on a site that had the app before; a fresh install gets it from
	`payroll_structure.execute`. Running it again changes nothing."""
	create_custom_fields({"Salary Slip": CUSTOM_FIELDS["Salary Slip"]}, update=True)
