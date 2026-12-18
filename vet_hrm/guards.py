"""Save guards of vet_hrm on records of other apps, declared in `SAVE_GUARDS` of `vet_contract.py`: each only checks
and raises."""

from vet_erp.contract.guards import save_guard

from vet_hrm.access_fields import EMPLOYEE_NO_VALUE, IMPORT_REFUSED
from vet_hrm.errors import VetHrmError


@save_guard
def refuse_pay_import(doc, method=None):
	"""A Data Import keeps its file as a File (R2, then the B2 backups): never one of pay or bank data."""
	if doc.reference_doctype in IMPORT_REFUSED:
		raise VetHrmError(
			f"Data Import of {doc.reference_doctype} is refused: pay data never goes into a file"
		)


@save_guard
def refuse_money_on_employee(doc, method=None):
	"""Employee keeps no pay or bank value: pay lives on the Salary Structure Assignment, and Employee is read by many
	roles and by code that loads it whole; Version rows have no field levels."""
	if filled := [field for field in EMPLOYEE_NO_VALUE if doc.get(field)]:
		raise VetHrmError(f"Employee {doc.name}: {', '.join(filled)} must stay empty")
