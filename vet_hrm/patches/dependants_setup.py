from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm.payroll.fields import CUSTOM_FIELDS
from vet_hrm.setup import EMPLOYEE_FIELDS


def execute():
	"""The slip field of the dependants of its month, and the Employee count (now the Base's, read only), on a site that had
	the app before; a fresh install gets both from `payroll_structure.execute` and `setup.install`. Running it again changes
	nothing."""
	create_custom_fields({"Salary Slip": CUSTOM_FIELDS["Salary Slip"], **EMPLOYEE_FIELDS}, update=True)
