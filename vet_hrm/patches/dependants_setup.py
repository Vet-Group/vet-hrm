import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm.payroll.fields import CUSTOM_FIELDS
from vet_hrm.setup import EMPLOYEE_FIELDS

FIELD = "custom_vn_dependants"


def execute():
	"""The slip field of the dependants of its month, and the Employee count (now the Base's, read only), on a site that had
	the app before; a fresh install gets both from `payroll_structure.execute` and `setup.install`. The slips made before
	the field were taxed on the Employee's count: the first run copies it onto them, so an amendment or an export reads the
	same number; once the field exists the patch changes nothing."""
	made = frappe.get_meta("Salary Slip").has_field(FIELD)
	create_custom_fields({"Salary Slip": CUSTOM_FIELDS["Salary Slip"], **EMPLOYEE_FIELDS}, update=True)
	if made:
		return
	counts = dict(frappe.get_all("Employee", {FIELD: [">", 0]}, ["name", FIELD], as_list=True))
	for name, employee in frappe.get_all(
		"Salary Slip", {"employee": ["in", list(counts)]}, ["name", "employee"], as_list=True
	):
		frappe.db.set_value("Salary Slip", name, FIELD, counts[employee], update_modified=False)
