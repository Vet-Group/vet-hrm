"""The dependants of a payroll month read from `VET Employee Dependant` rows, and the one-off command that turns the counts of
the Base (`Employee.custom_vn_dependants`) into rows from a start month (`dependants.START`, 2026-01, unless told).

The slip of every payroll month, the 2026 parallel run and the rehearsal included, takes its number from the dated rows.
The command is not a migration patch: HR runs it once, after a backup,

    bench --site <site> execute vet_hrm.payroll.dependants_run.convert              # dry run
    bench --site <site> execute vet_hrm.payroll.dependants_run.convert --kwargs "{'apply': 1}"
    bench --site <site> execute vet_hrm.payroll.dependants_run.convert --kwargs "{'apply': 1, 'month': '2027-01'}"

and again changes nothing. Run it after the last Lark import (that import adds its own dated rows by their Lark key, which
a placeholder would double) and read `employees_over_base` and `rows_without_start` first: rows the Base never ended
count from their start for good, and a row without a start counts in no month. Its answer holds counts only, never a name.
"""

import frappe
from frappe import _
from frappe.utils import cint, getdate
from vet_erp.contract.guards import save_guard

from vet_hrm.attendance import calendar
from vet_hrm.patches.payroll_structure import covered_companies
from vet_hrm.payroll import dependants
from vet_hrm.setup import DEPENDANT_TABLE

DEPENDANT, EMPLOYEE = "VET Employee Dependant", "Employee"
# The name of a row the command makes: HR types the real name and the tax number, and the row stays a dated registration.
PLACEHOLDER = "Người phụ thuộc (chưa nhập tên)"


def _rows(employees: list[str]) -> dict[str, list[tuple]]:
	"""employee -> (registered_from, registered_to) of every dependant row."""
	rows = {employee: [] for employee in employees}
	for row in (
		frappe.get_all(
			DEPENDANT,
			{"parenttype": EMPLOYEE, "parentfield": DEPENDANT_TABLE, "parent": ["in", employees]},
			["parent", "registered_from", "registered_to"],
		)
		if employees
		else []
	):
		rows[row.parent].append(
			(
				getdate(row.registered_from) if row.registered_from else None,
				getdate(row.registered_to) if row.registered_to else None,
			)
		)
	return rows


def slip_counts(employees: list[str], month: str) -> dict[str, int]:
	"""employee -> the dependants the slip of `month` is taxed on."""
	return {employee: dependants.count(rows, month) for employee, rows in _rows(employees).items()}


@save_guard
def refuse_wrong_dependants(doc, method=None):
	"""A slip of a payroll company, saved as a draft or being submitted (a submit runs `validate` too), carries the number
	the dated dependant rows of its employee give for the month it starts in: 0 for an employee without rows. The run sets
	it; a slip made by hand is refused with the number it needs. The number is never changed in the call that submits the
	slip: it is saved, and so checked, as a draft first."""
	if cint(doc.get("docstatus")) > 1 or doc.get("company") not in covered_companies():
		return
	if not (doc.get("employee") and doc.get("start_date")):
		frappe.throw(_("A slip needs its employee and its start date."))
	before = doc.get_doc_before_save()
	if (
		cint(doc.get("docstatus"))
		and before is not None
		and cint(before.get("custom_vn_dependants")) != cint(doc.get("custom_vn_dependants"))
	):
		frappe.throw(
			_("The dependants of a slip cannot change in the call that submits it: save the slip first.")
		)
	month = calendar.month_of(getdate(doc.start_date))
	needed = dependants.count(_rows([doc.employee])[doc.employee], month)
	if cint(doc.get("custom_vn_dependants")) != needed:
		frappe.throw(
			_("The dependants of this slip must be {0}, the number of the dated rows for {1}.").format(
				needed, month
			)
		)


def convert(apply: int = 0, month: str = "") -> dict:
	"""Give each employee employed since `month` (default `dependants.START`, written YYYY-MM) who has a Base count a row for
	each of those dependants, registered from the first day of `month`, unless the employee already has that many rows
	counted in that month. Dry run unless `apply` is 1;
	the answer is counts: employees with a Base count, the rows they have, the rows to add (or added) and, after an apply,
	the total read back from the table."""
	month = month or calendar.month_of(dependants.START)
	first = calendar.month_bounds(month)[0]
	people = frappe.get_all(
		EMPLOYEE,
		{"custom_vn_dependants": [">", 0]},
		["name", "custom_vn_dependants"],
		or_filters=[["status", "!=", "Left"], ["relieving_date", ">=", first]],
		order_by="name",
	)
	rows = _rows([person.name for person in people])
	have = {person.name: dependants.count(rows[person.name], month) for person in people}
	add = {
		person.name: dependants.placeholder_rows(person.custom_vn_dependants, have[person.name])
		for person in people
	}
	if cint(apply):
		for employee, number in add.items():
			existing = len(rows[employee])
			for position in range(number):
				frappe.get_doc(
					{
						"doctype": DEPENDANT,
						"parent": employee,
						"parenttype": EMPLOYEE,
						"parentfield": DEPENDANT_TABLE,
						"idx": existing + position + 1,
						"full_name": PLACEHOLDER,
						"registered_from": first,
					}
				).insert(ignore_permissions=True)
		rows = _rows(list(add))
	return {
		"month": month,
		"applied": cint(apply),
		"employees": len(people),
		"base_total": sum(person.custom_vn_dependants for person in people),
		"rows_counted": sum(have.values()),
		"employees_over_base": sum(have[person.name] > person.custom_vn_dependants for person in people),
		"rows_without_start": sum(
			registered_from is None for rows_of in rows.values() for registered_from, _ in rows_of
		),
		"rows_to_add": 0 if cint(apply) else sum(add.values()),
		"rows_added": sum(add.values()) if cint(apply) else 0,
		"read_back_total": sum(dependants.count(rows[employee], month) for employee in rows)
		if cint(apply)
		else None,
	}
