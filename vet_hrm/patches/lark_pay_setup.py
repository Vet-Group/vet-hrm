from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm.payroll.fields import CUSTOM_FIELDS


def execute():
	create_custom_fields(CUSTOM_FIELDS, update=True)
