from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm.setup import EMPLOYEE_FIELDS


def execute():
	create_custom_fields(EMPLOYEE_FIELDS, update=True)
