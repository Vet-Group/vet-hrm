"""Save guards of vet_hrm on records of other apps, declared in `SAVE_GUARDS` of `vet_contract.py`: each only checks
and raises."""

import json

import frappe
from frappe import _
from frappe.utils import flt, formatdate, getdate
from vet_erp.contract.guards import save_guard

from vet_hrm.access_fields import BANK, EMPLOYEE_IMPORT_ROLE, EMPLOYEE_NO_VALUE, IMPORT_REFUSED, PII
from vet_hrm.attendance.lark_attendance_map import employee_key
from vet_hrm.confirm_rules import confirmed
from vet_hrm.errors import PayrollCurrencyError, VetHrmError
from vet_hrm.lark_map import CUTOVER, staff_code
from vet_hrm.patches.payroll_structure import covered_companies
from vet_hrm.payroll import month as rules
from vet_hrm.payroll.rehearsal_rules import regime_of
from vet_hrm.vet_contract import RESTRICTED_HISTORY


@save_guard
def refuse_pay_import(doc, method=None):
	"""A Data Import keeps its file as a File (R2, then the B2 backups): never one of pay or bank data."""
	if doc.reference_doctype in IMPORT_REFUSED:
		raise VetHrmError(
			f"Data Import of {doc.reference_doctype} is refused: pay data never goes into a file"
		)


def _no_value(doctype: str, fieldname: str) -> bool:
	return doctype == "Employee" and fieldname in EMPLOYEE_NO_VALUE


def _restricted(doctype: str, fieldname: str) -> bool:
	"""A personal, pay or bank field (level 7 to 9 as the site has it), or a field Employee keeps empty."""
	field = frappe.get_meta(doctype).get_field(fieldname)
	level = field.permlevel if field else 0
	return PII <= level <= BANK or _no_value(doctype, fieldname)


def _plain(value) -> str | None:
	"""A value as text, empty as None: a date read from the database equals the same date typed in a file."""
	return str(value) if value not in (None, "", 0) else None


@save_guard
def refuse_personal_employee_import(doc, method=None):
	"""An Employee Data Import is HR Manager only when it can carry personal, pay or bank columns (its file is kept like
	any File): always for a Google Sheets URL, whose content can change after this check, and for a file with such a
	column. A file with a column Employee keeps empty (ctc, bank) is refused for HR Manager too: every row would be.
	Runs before the Data Import's own validate, which already fetches the sheet."""
	if doc.reference_doctype != "Employee":
		return
	manager = EMPLOYEE_IMPORT_ROLE in frappe.get_roles()
	if doc.google_sheets_url:
		if manager:
			return
		raise VetHrmError("Data Import of Employee from a Google Sheets URL is refused: HR Manager only")
	if not doc.import_file:
		return
	refused = _no_value if manager else _restricted
	found = set()
	for column in doc.get_importer().import_file.header.columns:
		df = column.df
		if not df or column.skip_import or not df.get("fieldname"):
			continue
		doctype = df.get("parent") or doc.reference_doctype
		if refused(doctype, df.fieldname):
			found.add(f"{doctype}.{df.fieldname}")
	if found:
		raise VetHrmError(
			f"Data Import of Employee with {', '.join(sorted(found))} is refused: "
			+ ("these columns stay empty" if manager else "HR Manager only")
		)


@save_guard
def refuse_personal_values_from_import(doc, method=None):
	"""While a Data Import runs (the start path saves no Data Import, so this is where its rows land), an Employee row
	that sets or changes a personal, pay or bank value is refused unless the importing user is an HR Manager: whatever
	file or sheet the import reads by then."""
	if not frappe.flags.in_import or EMPLOYEE_IMPORT_ROLE in frappe.get_roles():
		return
	before = doc.get_doc_before_save()
	changed = [
		df.fieldname
		for df in doc.meta.fields
		if df.fieldtype not in ("Table", "Table MultiSelect")
		and _restricted("Employee", df.fieldname)
		and _plain(doc.get(df.fieldname)) != _plain(before.get(df.fieldname) if before else None)
	]
	for table in doc.meta.get_table_fields():
		fields = [
			f.fieldname
			for f in frappe.get_meta(table.options).fields
			if _restricted(table.options, f.fieldname)
		]
		if _restricted("Employee", table.fieldname) or fields:

			def rows(record, table=table, fields=fields):
				return [
					[_plain(row.get(f)) for f in fields]
					for row in (record.get(table.fieldname) if record else [])
				]

			if rows(doc) != rows(before):
				changed.append(table.fieldname)
	if changed:
		raise VetHrmError(
			f"Employee {doc.name}: {', '.join(changed)} from a Data Import is refused: HR Manager only"
		)


@save_guard
def refuse_money_on_employee(doc, method=None):
	"""Employee keeps no pay or bank value: pay lives on the Salary Structure Assignment, and Employee is read by many
	roles and by code that loads it whole; Version rows have no field levels."""
	if filled := [field for field in EMPLOYEE_NO_VALUE if doc.get(field)]:
		raise VetHrmError(f"Employee {doc.name}: {', '.join(filled)} must stay empty")


def property_refused_fields() -> set[str]:
	"""The Employee fields that never go into an Employee Property History row: personal, pay and bank ones (as the site
	has their levels) and every field `RESTRICTED_HISTORY` lists for Employee."""
	return {
		df.fieldname for df in frappe.get_meta("Employee").fields if _restricted("Employee", df.fieldname)
	} | set(RESTRICTED_HISTORY["Employee"])


@save_guard
def refuse_restricted_property(doc, method=None):
	"""A promotion or transfer keeps the old and the new value of an Employee field in its Employee Property History rows,
	at level 0, and Frappe returns them in the form history of the document: never a personal, pay or bank field, which the
	Employee itself keeps at a higher level or empty."""
	named = {
		row.fieldname
		for table in doc.meta.get_table_fields()
		if table.options == "Employee Property History"
		for row in doc.get(table.fieldname)
		if row.fieldname
	}
	if found := sorted(named & property_refused_fields()):
		raise VetHrmError(f"{doc.doctype} {doc.name}: {', '.join(found)} cannot be a property of this record")


@save_guard
def refuse_unlike_employee_code(doc, method=None):
	"""A new employee gets a code of one form, "VET" and three digits, and a number nobody had before, who left included:
	the code is the id of the Employee, and "VET59" beside "VET007" sorts wrong and is not found. Without a code, hrms
	would name the Employee by a series of its own. The message gives the next free code. A code of another scheme passes."""
	typed = (doc.employee_number or "").strip()
	if not typed and frappe.db.get_single_value("HR Settings", "emp_created_by") != "Employee Number":
		return
	code = staff_code(f"VET{typed}" if typed.isdecimal() else typed)
	key = employee_key(code)
	if typed and (not key or key[0] != "VET"):
		return
	rows = frappe.get_all("Employee", fields=["name", "employee_number"], as_list=True)
	known = [employee_key(value) for row in rows for value in row]
	numbers = {found[1] for found in known if found and found[0] == "VET"}
	if not typed or key[1] in numbers or code != doc.employee_number:
		frappe.throw(
			_(
				"Enter {0} as the employee code: a code is VET and three digits, and a number is used only once."
			).format(staff_code(f"VET{max(numbers, default=0) + 1}")),
			VetHrmError,
		)


@save_guard
def refuse_position_change_that_cannot_be_undone(doc, method=None):
	"""A transfer or promotion stays (`refuse_cancel_of_position_change`), so it never makes a second Employee of the person,
	changes the company or moves the joining date. Until the cutover the nightly import writes over the profile. hrms closes
	the row before a new position by its place in the table: never one that starts earlier, or before the person joined."""
	fields = {row.fieldname for row in doc.get("transfer_details") or doc.get("promotion_details") or []}
	new_company = doc.get("new_company")
	if (
		doc.get("create_new_employee_id")
		or "company" in fields
		or (new_company and new_company != doc.company)
	):
		raise VetHrmError(
			_(
				"This record keeps the employee number and the company. Clear the new employee number and the new company, and remove a company row."
			)
		)
	start = doc.get("transfer_date") or doc.get("promotion_date")
	if not start:
		return  # Mandatory: Frappe names the field.
	if getdate(start) < CUTOVER:
		raise VetHrmError(
			_(
				"A change that starts before {0} is not made here. Correct the employee profile, or the Lark Base until {0}; else choose {0} or a later day."
			).format(formatdate(CUTOVER))
		)
	if not fields & {"department", "designation", "branch"}:
		return
	newest = frappe.db.get_value(
		"Employee Internal Work History",
		{"parent": doc.employee, "parenttype": "Employee"},
		"from_date",
		order_by="from_date desc",
	) or frappe.db.get_value("Employee", doc.employee, "date_of_joining")
	if newest and getdate(start) < newest:
		raise VetHrmError(
			_(
				"This person already has a position from {0}. Choose that day or a later one, or correct the work history in the employee profile."
			).format(formatdate(newest))
		)


@save_guard
def refuse_cancel_of_position_change(doc, method=None):
	"""hrms (`delete_employee_work_history`) deletes the work history rows of a cancelled promotion or transfer by their
	values, not by employee: the rows of everybody who moved on the same date go too."""
	raise VetHrmError(
		_(
			"{0} cannot be cancelled: it would delete work history of other employees too. Correct the employee profile and its work history row, or make a new transfer."
		).format(doc.name)
	)


def _amounts(slip) -> tuple:
	"""The figures a person confirms on a slip: its totals and the amount of each component."""
	return (
		*(flt(slip.get(field), 2) for field in ("gross_pay", "total_deduction", "net_pay")),
		sorted(
			(row.salary_component, flt(row.amount, 2))
			for row in [*slip.get("earnings"), *slip.get("deductions")]
		),
	)


def slip_changed(employee: str) -> VetHrmError:
	"""What HR reads when a slip cannot be submitted as it was drafted."""
	return VetHrmError(
		_(
			"The inputs or amounts of the slip of employee {0} changed since it was drafted, so it was not submitted. Go back to the inputs and draft the slips again."
		).format(employee)
	)


@save_guard
def refuse_confirmed_slip_change(doc, method=None):
	"""Save guard of a Salary Slip: HR does not edit the figures of a draft slip the employee has confirmed (they would
	stay "accepted"); going back to the inputs discards the drafts, which makes new, unconfirmed ones. The submit is held
	to the same figures for every slip of a payroll month, confirmed or not: hrms computes the slip again there, and an
	Additional Salary added since the draft would change what the employee was shown."""
	before = doc.get_doc_before_save()
	if not before or _amounts(before) == _amounts(doc):
		return
	if doc.docstatus and doc.get("custom_vn_payroll_month"):
		raise slip_changed(doc.employee)
	if confirmed(before.get("custom_vn_confirmed_on"), before.get("creation")):
		frappe.throw(_("The employee confirmed this slip: go back to the inputs to change it."))


@save_guard
def refuse_deleting_the_only_slip(doc, method=None):
	"""Delete guard of the only slip an employee has in a month. A draft is kept from `Confirmed` on: who is still to be
	paid is computed from the slips, so without it the person would drop off that list. A cancelled one may be deleted (HR
	says so that there is no pay for the month; Frappe's Deleted Document keeps who and when), unless the month's payment
	record holds the person, as transferred or in the undecided file: the money may have gone to them, and the month's
	totals would leave them out."""
	month = doc.get("custom_vn_payroll_month")
	if not month:
		return
	row = frappe.db.get_value("VET Payroll Month", month, ["status", "payment_record"], as_dict=True)
	others = {"employee": doc.employee, "custom_vn_payroll_month": month, "name": ["!=", doc.name]}
	if not row or frappe.db.exists("Salary Slip", others):
		return
	if doc.docstatus == 2:
		record = json.loads(row.payment_record or "{}")
		payments = [*record.get("transfers", []), record.get("file") or {}]
		if any(doc.employee in payment.get("employees", []) for payment in payments):
			frappe.throw(
				_(
					"Salary slip {0} is kept: its employee was paid for this month, or is in a bank file not yet decided. Amend the slip instead of deleting it. If that file was not sent, first replace it, or say that it was not sent: in a confirmed month when you mark it as paid, in a paid month beside the file."
				).format(doc.name),
				VetHrmError,
			)
	elif row.status in (rules.CONFIRMED, rules.PAID, rules.CLOSED):
		frappe.throw(
			_(
				"Salary slip {0} is the only one of its employee in a confirmed or paid payroll month, so it is kept: who is still to be paid is read from it."
			).format(doc.name),
			VetHrmError,
		)


@save_guard
def refuse_dong_posted_as_company_currency(doc, method=None):
	"""Submit guard of a Salary Slip in payroll scope: none is submitted through a Payroll Entry, in any currency. That
	posts the accrual entry, and accounting already posts one total journal entry a month, so the pay would be counted
	twice (in a company with another currency, also with each dong as one of that currency). A slip of a VET structure is
	in scope by itself: a site whose company list is lost stays closed."""
	if doc.get("payroll_entry") and (
		regime_of(doc.get("salary_structure") or "") or doc.company in covered_companies()
	):
		frappe.throw(
			_(
				"Payroll Entry {0} cannot submit this slip: it would post the pay to the books a second time. Delete its draft slips and use the steps of the payroll month."
			).format(doc.payroll_entry),
			PayrollCurrencyError,
		)
