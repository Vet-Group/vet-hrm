"""The monthly payroll run of `VET Payroll Month`, one step per whitelisted POST for HR Manager:

lock_workdays -> prepare_inputs -> draft_slips -> publish -> confirm -> submit_slips -> mark_paid -> close

and `download_bank_file` (GET) for the payment. `back_to_inputs` discards the draft slips. A step refuses a month no
reviewed policy covers, runs only in its status and can be run again. No step writes a hook on Salary Slip: the slips are
inserted here, with every slip field set before `insert()`, and submitted through the month's Payroll Entry.

A month of 2026 (`rules.is_past`) is the parallel run beside the Base (`payroll.parallel`): the steps are the same up to
`prepare_inputs`; `draft_slips` then makes and submits the slips at once, with no Payroll Entry, so nothing is posted to
the ledger, flagged as paid through Lark, and the month closes as `Closed by Lark`. There is no publish, confirm, bank
file or MISA export. Only `payroll.parallel` runs it (the policies of 2026 count inside `vn_payroll.past_policies()`).

Reports and errors carry counts, DocTypes and record ids only, never an amount.
"""

import json

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.utils import getdate

from vet_hrm import vn_payroll
from vet_hrm.access_fields import BANK, PAYER
from vet_hrm.attendance import calendar, workday
from vet_hrm.errors import VetHrmError, safe_error
from vet_hrm.patches.payroll_structure import covered_companies, make_structures
from vet_hrm.payroll import bank_file, dependants_run, design_overtime, overtime, rehearsal_rules, split
from vet_hrm.payroll import month as rules
from vet_hrm.payroll.misa_export import XLSX
from vet_hrm.requests import api as requests_api
from vet_hrm.setup import SALARY_COMPONENTS

DOCTYPE = "VET Payroll Month"
SLIP, ADDITIONAL, ENTRY = "Salary Slip", "Additional Salary", "Payroll Entry"
ASSIGNMENT = "Salary Structure Assignment"
WORKDAY, WORKDAY_DAY = "VET Monthly Workday", "VET Workday Day"
HR_MANAGER = "HR Manager"
COMPONENT = {abbr: name for name, abbr, _kind, _extra in SALARY_COMPONENTS}
STRUCTURE_PREFIXES = tuple(f"{label} " for label, _deductions in vn_payroll.STRUCTURES.values())

# The record the payment file reads, owned by the pay import. The right-hand names are the fields of that DocType that
# hold the bank, the account number and the holder; the DocType is level 9 (`access_fields.BANK`).
BANK_DOCTYPE = "VET Employee Bank"
BANK_FIELDS = {"bank": "bank", "account": "bank_account_no", "holder": "account_holder"}
# The unit prices of designer overtime: read here only (level 8), never by the request or its approvers.
PRICE = "VET Designer OT Price"


# ---------------------------------------------------------------- shared


def _month_text(month: str) -> str:
	"""A month as people read it: "01/2027" from "2027-01"."""
	return f"{month[5:]}/{month[:4]}"


def _refuse_unverified(doc) -> None:
	try:
		rules.require_verified(doc.month)
		if doc.company not in covered_companies():
			raise vn_payroll.UnverifiedPayrollPolicy("Company is not enrolled in reviewed payroll scope.")
	except vn_payroll.UnverifiedPayrollPolicy:
		frappe.throw(
			_(
				"Payroll for {0} cannot run: no reviewed payroll policy covers this month and company. Choose a month with a reviewed policy, or ask the administrator."
			).format(_month_text(doc.month)),
			title=_("Payroll not verified"),
		)


def _open(month: str, *allowed: str):
	"""The month's record for a step: HR Manager only, a month with a reviewed policy, and one of the `allowed` statuses."""
	frappe.only_for(HR_MANAGER)
	doc = frappe.get_doc(DOCTYPE, month, for_update=True)
	_refuse_unverified(doc)
	if doc.status not in allowed:
		frappe.throw(
			_(
				"The month {0} is no longer at the step this button is for. Reload the page and try again."
			).format(_month_text(doc.name))
		)
	return doc


def _move(doc, status: str, report: dict | None = None, **fields) -> None:
	doc.flags.payroll_run = rules.RUN_TOKEN
	doc.status = status
	doc.update(fields)
	if report is not None:
		doc.report = json.dumps(report, ensure_ascii=False, sort_keys=True)
	doc.save(ignore_permissions=True)
	doc.add_comment("Info", _("Moved to {0} by {1}.").format(status, frappe.session.user))


def _past_slips(doc) -> dict:
	"""The filters of a month of 2026's slips: it has no Payroll Entry, so they are found by the month and the flag."""
	return {"company": doc.company, "custom_vn_payroll_month": doc.month, "custom_vn_paid_via_lark": 1}


def _slip_counts(entry: str | None) -> dict:
	if not entry:
		return {"draft": 0, "submitted": 0}
	return {
		"draft": frappe.db.count(SLIP, {"payroll_entry": entry, "docstatus": 0}),
		"submitted": frappe.db.count(SLIP, {"payroll_entry": entry, "docstatus": 1}),
	}


def _day_finals(workdays: dict, month: str) -> dict[str, dict]:
	"""workday record -> {date: the day's credit}, for the records whose days a part of the month is counted from (`workdays`
	maps a record to its person). A paid holiday carries its credit on its own date: the engine keeps it apart from the
	days, so the part of the month it falls in must count it."""
	finals = {name: {} for name in workdays}
	for row in (
		frappe.get_all(
			WORKDAY_DAY,
			{"parent": ["in", list(workdays)], "parenttype": WORKDAY},
			["parent", "date", "day_final"],
		)
		if workdays
		else []
	):
		finals[row.parent][getdate(row.date)] = row.day_final or 0
	if workdays:
		start, end = calendar.month_bounds(month)
		half_from = workday.settings().saturday_cap_from
		for name, person in workdays.items():
			holidays = workday._holidays(person.employee, start, end)
			unpaid = workday.unpaid_holidays(person.employee, holidays)
			for day in holidays:
				if day in unpaid:
					continue
				if day.weekday() == 6 or day < person.joined or (person.relieving and day > person.relieving):
					continue
				credit = 0.5 if day.weekday() == 5 and day >= half_from else 1.0
				finals[name][day] = finals[name].get(day, 0) + credit
	return finals


def _dated_before_new_row(doc, split_staff: list, start) -> set[str]:
	"""Employees of a month with a salary change who have an Additional Salary of HR dated before the newest row starts: the
	slip starts that day, so hrms would leave the row out of it."""
	if not split_staff:
		return set()
	first = {person.employee: person.parts[-1].first for person in split_staff}
	rows = frappe.get_all(
		ADDITIONAL,
		{
			"employee": ["in", list(first)],
			"docstatus": 1,
			"disabled": 0,
			"payroll_date": ["between", [start, max(first.values())]],
		},
		["employee", "payroll_date", "ref_doctype", "ref_docname"],
	)
	return {
		row.employee
		for row in rows
		if getdate(row.payroll_date) < first[row.employee] and not _is_mine(doc, row)
	}


def _staff(doc) -> tuple[list, dict[str, list[str]]]:
	"""Who gets a slip: everyone employed on a day of the month in the company with a salary row of a VET structure in
	force when their pay starts. Each has `employee`, `joined`, `relieving`, `stage`, `assignment` (the newest salary row of
	the month), `parts` (the rows in force in the month with their days, `payroll.split`), `paid` (the days paid on each
	part), `joiner` and the `workday` record of the month (or None). A month with a salary change is paid in parts: the
	slip is the newest row's, the older rows' days are earnings of the run. Problems map a reason to employee ids:
	`no_salary_assignment` (no slip), `mid_month_without_day_rows` (a salary change but no day rows to split by: no slip),
	and in a month of 2026, which keeps one row per slip: `mid_month_structure_change` (no slip) and `mid_month_salary_row`
	(the slip uses the first row)."""
	start, end = calendar.month_bounds(doc.month)
	month_days = calendar.standard_days(doc.month)
	employed = {row.name: row for row in workday._employees(start, end)}
	people = (
		frappe.get_all(
			"Employee",
			{"name": ["in", list(employed)], "company": doc.company},
			["name", "employment_type"],
			order_by="name",
		)
		if employed
		else []
	)
	ids = [p.name for p in people]
	stages = dict(frappe.get_all("Employment Type", fields=["name", "custom_vn_stage_code"], as_list=True))
	rows = {}
	for row in (
		frappe.get_all(
			"Salary Structure Assignment",
			{"employee": ["in", ids], "company": doc.company, "docstatus": 1, "from_date": ["<=", end]},
			["employee", "salary_structure", "from_date", "base", "custom_vn_lunch", "custom_vn_full_cong"],
			order_by="from_date desc",
		)
		if ids
		else []
	):
		rows.setdefault(row.employee, []).append(row)
	workdays = {
		r.employee: r
		for r in frappe.get_all(
			WORKDAY, {"month": doc.month}, ["name", "employee", "month_total", "locked", "blocked"]
		)
	}
	staff = []
	problems = {
		"no_salary_assignment": [],
		"mid_month_structure_change": [],
		"mid_month_salary_row": [],
		"mid_month_without_day_rows": [],
		"new_salary_row_without_paid_days": [],
		"additional_salary_before_new_row": [],
	}
	for person in people:
		joined = getdate(employed[person.name].date_of_joining)
		relieving = employed[person.name].relieving_date
		anchor = max(start, joined)
		history = rows.get(person.name, [])
		current = next((r for r in history if r.from_date <= anchor), None)
		if current is None or not current.salary_structure.startswith(STRUCTURE_PREFIXES):
			problems["no_salary_assignment"].append(person.name)
			continue
		# A row that starts after the employee left pays nothing.
		later = [
			r
			for r in history
			if r.from_date > anchor and not (relieving and r.from_date > getdate(relieving))
		]
		chain = [current]
		if doc.parallel:
			if any(r.salary_structure != current.salary_structure for r in later):
				# hrms would pick the later structure for the slip and find no row of it at the pay start.
				problems["mid_month_structure_change"].append(person.name)
				continue
			if later:
				problems["mid_month_salary_row"].append(person.name)
		elif all(r.salary_structure.startswith(STRUCTURE_PREFIXES) for r in later):
			chain += reversed(later)
		else:
			problems["no_salary_assignment"].append(person.name)
			continue
		staff.append(
			frappe._dict(
				employee=person.name,
				joined=joined,
				relieving=getdate(relieving) if relieving else None,
				stage=stages.get(person.employment_type),
				assignment=chain[-1],
				parts=split.parts(chain, anchor, end),
				joiner=chain[0].from_date > start and chain[0].from_date == history[-1].from_date,
				workday=workdays.get(person.name),
			)
		)
	finals = _day_finals(
		{p.workday.name: p for p in staff if p.workday and (len(p.parts) > 1 or p.joiner)}, doc.month
	)
	early = _dated_before_new_row(doc, [p for p in staff if len(p.parts) > 1], start)
	kept = []
	for person in staff:
		days = finals.get(person.workday.name, {}) if person.workday else {}
		if len(person.parts) > 1 and not days:
			problems["mid_month_without_day_rows"].append(person.employee)
			continue
		standard = vn_payroll.standard_days(month_days, person.stage)
		total = person.workday.month_total if person.workday else 0
		person.paid = split.paid(person.parts, days, total, standard, person.joiner)
		if person.paid.new == 0:
			# The slip's pay and allowances follow the days of the newest row: none would pay the month on nothing.
			problems["new_salary_row_without_paid_days"].append(person.employee)
			continue
		if person.employee in early:
			problems["additional_salary_before_new_row"].append(person.employee)
			continue
		kept.append(person)
	return kept, {reason: ids for reason, ids in problems.items() if ids}


# ---------------------------------------------------------------- 1. workdays


@frappe.whitelist(methods=["POST"])
def lock_workdays(month: str) -> dict:
	"""Recompute the month's workday records if there are none, then lock them all: payroll reads the locked totals."""
	doc = _open(month, rules.DRAFT)
	if not frappe.db.exists(WORKDAY, {"month": doc.month}):
		workday.recompute(doc.month)
	workday.lock(doc.month)
	total = frappe.db.count(WORKDAY, {"month": doc.month})
	open_rows = frappe.db.count(WORKDAY, {"month": doc.month, "locked": 0})
	if open_rows:
		raise VetHrmError(
			_(
				"{0} of {1} workday records of {2} are not locked. Open the attendance board of that month, clear what waits there and run this step again."
			).format(open_rows, total, _month_text(doc.name))
		)
	report = {"workdays": total}
	_move(doc, rules.LOCKED, report, month_days=calendar.standard_days(doc.month))
	return report


# ---------------------------------------------------------------- 2. inputs


def _owned_rows(doc, start, end) -> list:
	"""Additional Salary rows (not cancelled) of the components the run owns that cover a day of the month."""
	components = [COMPONENT[abbr] for abbr in rules.owned_components(doc.parallel)]
	fields = ["name", "employee", "ref_doctype", "ref_docname", "docstatus"]
	return frappe.get_all(
		ADDITIONAL,
		{
			"company": doc.company,
			"salary_component": ["in", components],
			"payroll_date": ["between", [start, end]],
			"docstatus": ["<", 2],
		},
		fields,
	) + frappe.get_all(
		ADDITIONAL,
		{
			"company": doc.company,
			"salary_component": ["in", components],
			"is_recurring": 1,
			"disabled": 0,
			"from_date": ["<=", end],
			"to_date": [">=", start],
			"docstatus": ["<", 2],
		},
		fields,
	)


def _is_mine(doc, row) -> bool:
	return row.ref_doctype == DOCTYPE and row.ref_docname == doc.name


def _clear_inputs(doc, rows: list) -> None:
	"""Cancel and delete the Additional Salary rows an earlier run of this step made for the month."""
	for row in rows:
		if not _is_mine(doc, row):
			continue
		if row.docstatus == 1:
			frappe.get_doc(ADDITIONAL, row.name).cancel()
		frappe.delete_doc(ADDITIONAL, row.name, force=True, ignore_permissions=True)


def _additional_salary(doc, employee, abbr: str, amount: int, currency: str, payroll_date) -> None:
	row = frappe.get_doc(
		{
			"doctype": ADDITIONAL,
			"employee": employee,
			"salary_component": COMPONENT[abbr],
			"company": doc.company,
			"currency": currency,
			"payroll_date": payroll_date,
			"amount": amount,
			# None of the run's components is in a salary structure: a row is an extra line, never a replacement.
			"overwrite_salary_structure_amount": 0,
			"ref_doctype": DOCTYPE,
			"ref_docname": doc.name,
		}
	)
	try:
		row.insert(ignore_permissions=True)
		row.submit()
	except Exception as error:
		raise safe_error(error, ADDITIONAL, f"{employee} {abbr}") from None


def _overtime_minutes_before(employee: str, month: str) -> int:
	"""Approved overtime minutes of the employee in the earlier months of the same year."""
	year, number = month[:4], int(month[5:])
	return sum(
		day_minutes + night_minutes
		for earlier in range(1, number)
		for _day, day_minutes, night_minutes, _kind in requests_api.month_overtime(
			employee, f"{year}-{earlier:02d}"
		)
	)


def _pay_date(person, end):
	"""The payroll date of an employee's rows: the month's last day, or the day a leaver leaves."""
	return min(end, person.relieving) if person.relieving else end


def _design_overtime(month: str, by_employee: dict, add) -> dict[str, list[str]]:
	"""Pay the month's approved designer overtime as `TCTK`: items times unit price times the coefficient of the day the
	request starts. Returns the problems: employees with no slip, and employees with an item that has no unit price (no
	row is made for them; the unit prices are filled in and the step runs again)."""
	requests = {}
	for request in requests_api.month_design_overtime(month):
		requests.setdefault(request["employee"], []).append((request["day_type"], request["items"]))
	if not requests:
		return {}
	prices = {row.item: row.unit_price for row in frappe.get_all(PRICE, fields=["item", "unit_price"])}
	without_slip, without_price = [], []
	for employee, asked in sorted(requests.items()):
		if employee not in by_employee:
			without_slip.append(employee)
		elif design_overtime.unpriced(asked, prices):
			without_price.append(employee)
		else:
			add(by_employee[employee], rules.DESIGN_OVERTIME, design_overtime.month_pay(asked, prices))
	found = {"design_overtime_without_slip": without_slip, "design_overtime_without_price": without_price}
	return {reason: ids for reason, ids in found.items() if ids}


@frappe.whitelist(methods=["POST"])
def prepare_inputs(month: str) -> dict:
	"""Replace the month's Additional Salary rows that come from VET records: approved overtime (`TC` within the legal
	limits, `TCVG` above them) and approved salary advances (`TU`, `TUT`). Bonuses, one-offs and clawbacks are entered by
	HR as Additional Salary and stay as they are. Refused while HR's own rows hold a component this step owns."""
	doc = _open(month, rules.LOCKED, rules.INPUTS)
	start, end = calendar.month_bounds(doc.month)
	staff, problems = _staff(doc)
	rows = _owned_rows(doc, start, end)
	foreign = sorted({r.employee for r in rows if not _is_mine(doc, r)})
	if foreign:
		raise VetHrmError(
			_(
				"Additional Salary rows of {0} were entered outside this pay period for employees {1}. Cancel those rows in the Desk, then run this step again."
			).format(", ".join(rules.owned_components(doc.parallel)), ", ".join(foreign))
		)
	_clear_inputs(doc, rows)
	currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	month_days = calendar.standard_days(doc.month)
	counts = dict.fromkeys(rules.owned_components(doc.parallel), 0)

	def add(person, abbr: str, amount: int) -> None:
		if amount > 0:
			_additional_salary(doc, person.employee, abbr, amount, currency, _pay_date(person, end))
			counts[abbr] += 1

	by_employee = {person.employee: person for person in staff}
	for person in staff:
		entries = requests_api.month_overtime(person.employee, doc.month)
		if entries:
			# Each entry is paid on the salary row in force on its day.
			within, over = overtime.overtime_pay(
				entries,
				lambda day, parts=person.parts: split.row_on(parts, day).base,
				month_days,
				_overtime_minutes_before(person.employee, doc.month),
			)
			add(person, rules.OVERTIME_WITHIN, within)
			add(person, rules.OVERTIME_OVER, over)
		# The days paid on the rows older than the slip's own (a month with a salary change).
		salary, lunch = split.old_amounts(
			person.paid.old, vn_payroll.standard_days(month_days, person.stage), month_days
		)
		add(person, rules.OLD_SALARY, salary)
		add(person, rules.OLD_LUNCH, lunch)
	if not doc.parallel:
		for reason, ids in _design_overtime(doc.month, by_employee, add).items():
			problems[reason] = ids
		trips, unslipped_trips = {}, set()
		for trip in requests_api.month_sunday_trips(doc.month):
			if trip["employee"] in by_employee:
				trips.setdefault(trip["employee"], []).append((trip["day"], trip["cong"]))
			else:
				unslipped_trips.add(trip["employee"])
		for employee, asked in sorted(trips.items()):
			parts = by_employee[employee].parts
			add(
				by_employee[employee],
				rules.SUNDAY_TRIP,
				overtime.sunday_trip_pay(
					asked, lambda day, parts=parts: split.row_on(parts, day).base, month_days
				),
			)
		if unslipped_trips:
			problems["sunday_trip_without_slip"] = sorted(unslipped_trips)
	advances, unslipped = {}, set()
	for advance in requests_api.month_advance_amounts(doc.month):
		component = rules.ADVANCE_KINDS[advance.kind]
		if advance.employee in by_employee:
			key = (advance.employee, component)
			advances[key] = advances.get(key, 0) + advance.amount
		else:
			unslipped.add(advance.employee)
	for (employee, component), amount in sorted(advances.items()):
		add(by_employee[employee], component, round(amount))
	if unslipped:
		problems["advance_without_slip"] = sorted(unslipped)
	report = {"rows": counts, "problems": problems}
	_move(doc, rules.INPUTS, report)
	return report


# ---------------------------------------------------------------- 3. slips


def _ensure_entry(doc, start, end):
	"""The month's Payroll Entry, made and submitted without employees: it carries the slips (`payroll_entry`), submits
	them and posts the accrual entry. It is submitted before any slip exists because it refuses a submit over people who
	already have a slip of the period."""
	if doc.payroll_entry:
		entry = frappe.get_doc(ENTRY, doc.payroll_entry)
		if (entry.company, entry.start_date, entry.end_date, entry.docstatus) != (doc.company, start, end, 1):
			raise VetHrmError(
				_(
					"Payroll Entry {0} does not match the month {1}. Ask the administrator to check it."
				).format(entry.name, _month_text(doc.name))
			)
		return entry
	company = frappe.get_cached_doc("Company", doc.company)
	if not (company.default_payroll_payable_account and company.cost_center):
		raise VetHrmError(
			_(
				"Company {0} has no default payroll payable account or cost center. Set both on the company, then run this step again."
			).format(company.name)
		)
	entry = frappe.get_doc(
		{
			"doctype": ENTRY,
			"company": company.name,
			"posting_date": end,
			"payroll_frequency": "Monthly",
			"start_date": start,
			"end_date": end,
			"payroll_payable_account": company.default_payroll_payable_account,
			"cost_center": company.cost_center,
			"currency": company.default_currency,
			"exchange_rate": 1,
		}
	)
	try:
		entry.insert(ignore_permissions=True)
		entry.submit()
	except Exception as error:
		raise safe_error(error, ENTRY, doc.name) from None
	return entry


def _past_structure(slip, structure: str) -> None:
	"""Make hrms compute `slip` on `structure`, the structure of its own rule period. hrms takes a slip's structure from
	the latest salary row, and every row points at the structure of the first verified period (January 2027), whose
	formulas carry another period's caps and tax rules. shortcut: this replaces three methods of the slip object, pinned
	to hrms v16.61.0 (a bench test fails when they change); a salary row per rule period would need the import to split
	every row at 2026-07-01."""

	def check_sal_struct():
		slip.salary_structure = structure
		return structure

	def set_salary_structure_assignment():
		slip._salary_structure_assignment = frappe.db.get_value(
			ASSIGNMENT,
			{
				"employee": slip.employee,
				"company": slip.company,
				"from_date": ("<=", slip.actual_start_date),
				"docstatus": 1,
			},
			"*",
			order_by="from_date desc",
			as_dict=True,
		)
		if not slip._salary_structure_assignment:
			frappe.throw(
				_("No salary row of {0} applies from or before {1}.").format(
					slip.employee, slip.actual_start_date
				)
			)

	def get_ssa_doc():
		# The row's own structure drives the formulas hrms evaluates: lend it the period's structure, uncached and unsaved.
		if not getattr(slip, "_ssa_doc", None):
			if not hasattr(slip, "_salary_structure_assignment"):
				slip.set_salary_structure_assignment()
			slip._ssa_doc = frappe.get_doc(ASSIGNMENT, slip._salary_structure_assignment.name)
			slip._ssa_doc.salary_structure = structure
		return slip._ssa_doc

	slip.check_sal_struct = check_sal_struct
	slip.set_salary_structure_assignment = set_salary_structure_assignment
	slip._get_ssa_doc = get_ssa_doc


def _submit_past(slip, problems: dict) -> None:
	"""Submit a slip of 2026 on its own: no Payroll Entry, so no accrual entry. A negative net pay cannot be submitted:
	the draft is dropped and the employee listed. `via_payroll_entry` keeps hrms from e-mailing the slip."""
	if slip.net_pay < 0:
		frappe.delete_doc(SLIP, slip.name, force=True, ignore_permissions=True)
		# The log of a deleted document keeps its whole JSON, pay included, past the pay level.
		frappe.db.delete("Deleted Document", {"deleted_doctype": SLIP, "deleted_name": slip.name})
		problems.setdefault("negative_net_pay", []).append(slip.employee)
		return
	flag = frappe.flags.via_payroll_entry
	frappe.flags.via_payroll_entry = True
	try:
		slip.submit()
	finally:
		frappe.flags.via_payroll_entry = flag


def _check_old_parts(doc, staff: list, month_days: float) -> None:
	"""The older parts of a split month were paid as inputs; a salary row added or cancelled since leaves them out of date
	(the part unpaid, or paid twice): the inputs step runs again."""
	made = {}
	for row in frappe.get_all(
		ADDITIONAL,
		{
			"company": doc.company,
			"salary_component": ["in", [COMPONENT[rules.OLD_SALARY], COMPONENT[rules.OLD_LUNCH]]],
			"ref_doctype": DOCTYPE,
			"ref_docname": doc.name,
			"docstatus": 1,
		},
		["employee", "salary_component", "amount"],
	):
		key = row.employee, row.salary_component
		made[key] = made.get(key, 0) + row.amount
	stale = []
	for person in staff:
		salary, lunch = split.old_amounts(
			person.paid.old, vn_payroll.standard_days(month_days, person.stage), month_days
		)
		if (salary, lunch) != (
			made.pop((person.employee, COMPONENT[rules.OLD_SALARY]), 0),
			made.pop((person.employee, COMPONENT[rules.OLD_LUNCH]), 0),
		):
			stale.append(person.employee)
	stale += [employee for employee, _component in made]
	if stale:
		raise VetHrmError(
			_(
				"The inputs of the older salary rows are out of date for employees {0}. Run the step that prepares the inputs again."
			).format(", ".join(sorted(set(stale))))
		)


def _draft(doc) -> dict:
	start, end = calendar.month_bounds(doc.month)
	month_days = calendar.standard_days(doc.month)
	staff, problems = _staff(doc)
	unlocked = sorted(
		person.employee
		for person in staff
		if not (person.workday and person.workday.locked and not person.workday.blocked)
	)
	if unlocked:
		raise VetHrmError(
			_(
				"Employees {0} have no locked workday record. Clear them on the attendance board and lock the month, then try again."
			).format(", ".join(unlocked))
		)
	past = bool(doc.parallel)
	skipped = set()
	if past:
		skipped, listed = rules.past_skips(
			[
				(
					person.employee,
					person.assignment.from_date,
					bool(
						frappe.db.exists(WORKDAY_DAY, {"parent": person.workday.name, "parenttype": WORKDAY})
					),
				)
				for person in staff
			],
			start,
			problems.get("mid_month_salary_row", []),
		)
		problems |= listed
	entry = None if past else _ensure_entry(doc, start, end)
	where = _past_slips(doc) if past else {"payroll_entry": entry.name}
	structures = (
		dict(zip(vn_payroll.STRUCTURES, make_structures(doc.company, end), strict=True)) if past else {}
	)
	currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	have = set(frappe.get_all(SLIP, {**where, "docstatus": ["<", 2]}, pluck="employee"))
	insurance = rules.insurance_flags((row.employee, row.mode) for row in doc.insurance_overrides)
	dependants = dependants_run.slip_counts([person.employee for person in staff], doc.month)
	if not past:
		_check_old_parts(doc, staff, month_days)
	for person in staff:
		if person.employee in have or person.employee in skipped:
			continue
		stage, regime = person.stage, None
		if past:
			regime = rehearsal_rules.regime_of(person.assignment.salary_structure)
			stage = rehearsal_rules.stage_in_month(regime, person.stage)
		fields = rules.slip_fields(
			doc.month,
			month_days,
			stage,
			person.workday.month_total,
			bool(person.assignment.custom_vn_full_cong),
			person.paid.ls_days,
			person.joiner,
			hr_flag=insurance.get(person.employee),
			split=None
			if person.paid.new is None
			else (sum(days for _row, days in person.paid.old), person.paid.new),
		)
		values = {
			"doctype": SLIP,
			"employee": person.employee,
			"salary_slip_based_on_timesheet": 0,
			"payroll_frequency": "Monthly",
			# A month with a salary change: the slip is the newest row's, so it starts the day that row does.
			"start_date": person.parts[-1].first if len(person.parts) > 1 else start,
			"end_date": end,
			"company": doc.company,
			"posting_date": end,
			"exchange_rate": 1,
			"currency": currency,
			**fields,
			"custom_vn_dependants": dependants[person.employee],
			**({"custom_vn_paid_via_lark": 1} if past else {"payroll_entry": entry.name}),
		}
		try:
			slip = frappe.get_doc(values)
			if past:
				_past_structure(slip, structures[regime])
			slip.insert(ignore_permissions=True)
			if past:
				_submit_past(slip, problems)
		except Exception as error:
			raise safe_error(error, SLIP, person.employee) from None
	if past:
		report = {"slips": {"draft": 0, "submitted": frappe.db.count(SLIP, {**where, "docstatus": 1})}}
		report["problems"] = problems
		_move(doc, rules.LARK_CLOSED, report)
		return report
	negative = frappe.get_all(
		SLIP, {"payroll_entry": entry.name, "docstatus": 0, "net_pay": ["<", 0]}, pluck="employee"
	)
	if negative:
		problems["negative_net_pay"] = sorted(negative)
	report = {"slips": _slip_counts(entry.name), "problems": problems}
	_move(doc, rules.DRAFTED, report, payroll_entry=entry.name)
	return report


def draft_slips_job(month: str, lang: str | None = None) -> None:
	"""The background body of `draft_slips`: one transaction, so a failure leaves no slip behind."""
	frappe.only_for(HR_MANAGER)
	if lang:
		frappe.local.lang = lang  # a failure is shown to the person who started the step
	doc = frappe.get_doc(DOCTYPE, month)
	if doc.status != rules.INPUTS:
		return
	try:
		_refuse_unverified(doc)
		_draft(doc)
	except Exception as error:
		frappe.db.rollback()
		failure = error if isinstance(error, VetHrmError) else safe_error(error, DOCTYPE, month)
		frappe.db.set_value(
			DOCTYPE, month, "report", json.dumps({"failed": str(failure)}, ensure_ascii=False)
		)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the failure note must outlive the rolled-back job
		raise failure from None


@frappe.whitelist(methods=["POST"])
def draft_slips(month: str) -> dict:
	"""Queue the drafting of one Salary Slip per employee, every slip field set before the slip is inserted. The step
	moves the month to `Slips drafted` when the job ends; a failure is written to the month's report."""
	doc = _open(month, rules.INPUTS)
	if doc.parallel:
		return _draft(doc)  # 2026: made and submitted here, in the run's own transaction
	frappe.enqueue(
		"vet_hrm.payroll.run.draft_slips_job",
		queue="resolve",
		timeout=300,
		job_id=f"vet_hrm:payroll_month:{doc.name}:slips",
		deduplicate=True,
		month=doc.name,
		lang=getattr(frappe.local, "lang", None),
	)
	return {"queued": 1}


def reopen(month: str) -> dict:
	"""2026: cancel the month's slips of this run (flagged, no Payroll Entry) and go back to `Công locked`, to make them
	again. Not whitelisted: only the parallel run calls it."""
	doc = _open(month, rules.LARK_CLOSED)
	cancelled = 0
	for name in frappe.get_all(SLIP, {**_past_slips(doc), "docstatus": 1}, pluck="name"):
		frappe.get_doc(SLIP, name).cancel()
		cancelled += 1
	report = {"cancelled": cancelled}
	_move(doc, rules.LOCKED, report)
	return report


@frappe.whitelist(methods=["POST"])
def back_to_inputs(month: str, reason: str) -> dict:
	"""Delete the draft slips and go back to `Inputs ready`, to change the inputs. Refused once a slip is submitted."""
	doc = _open(month, rules.DRAFTED, rules.PUBLISHED, rules.CONFIRMED)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("A reason is required to go back to the inputs."))
	counts = _slip_counts(doc.payroll_entry)
	if counts["submitted"]:
		raise VetHrmError(
			_(
				"{0} slips of {1} are already posted to the books, so the month cannot go back to the inputs. Ask accounting to correct them."
			).format(counts["submitted"], _month_text(doc.name))
		)
	if frappe.db.get_value(ENTRY, doc.payroll_entry, "status") == "Queued":
		raise VetHrmError(
			_("The slips of {0} are being posted. Wait a few minutes, then reload.").format(
				_month_text(doc.name)
			)
		)
	for name in frappe.get_all(SLIP, {"payroll_entry": doc.payroll_entry, "docstatus": 0}, pluck="name"):
		frappe.delete_doc(SLIP, name, force=True, ignore_permissions=True)
	report = {"discarded": counts["draft"]}
	_move(doc, rules.INPUTS, report)
	doc.add_comment("Info", reason)
	return report


# ---------------------------------------------------------------- 4. publish, confirm, submit, pay, close


def _need_draft_slips(doc) -> None:
	if not _slip_counts(doc.payroll_entry)["draft"]:
		frappe.throw(
			_("The month {0} has no draft slip. Go back to the inputs and draft the slips again.").format(
				_month_text(doc.name)
			)
		)


@frappe.whitelist(methods=["POST"])
def publish(month: str) -> None:
	doc = _open(month, rules.DRAFTED)
	_need_draft_slips(doc)
	_move(doc, rules.PUBLISHED)
	# The staff card of the new slips, behind its switch (`notices`); named by string: notices imports the request modules.
	frappe.enqueue(
		"vet_hrm.notices.send_payslip_notice",
		queue="notify",
		month=month,
		kind="published",
		enqueue_after_commit=True,
	)


def unconfirmed(doc) -> list[str]:
	"""The employees of the month whose slip they have not confirmed. HR decides what to do with them: nothing blocks."""
	return sorted(
		set(
			frappe.get_all(
				SLIP,
				{
					"payroll_entry": doc.payroll_entry,
					"docstatus": ["<", 2],
					"custom_vn_confirmed_on": ["is", "not set"],
				},
				pluck="employee",
			)
		)
	)


@frappe.whitelist(methods=["POST"])
def confirm(month: str) -> dict:
	"""The month's own confirmation by HR; answers the employees who have not confirmed their slip (they do not block it)."""
	doc = _open(month, rules.PUBLISHED)
	_need_draft_slips(doc)
	_move(doc, rules.CONFIRMED)
	return {"unconfirmed": unconfirmed(doc)}


@frappe.whitelist(methods=["POST"])
def submit_slips(month: str) -> dict:
	"""Submit every draft slip through the month's Payroll Entry, which posts the accrual entry. With more than 30 slips
	hrms queues it: run `mark_paid` once none is a draft."""
	doc = _open(month, rules.CONFIRMED)
	entry = frappe.get_doc(ENTRY, doc.payroll_entry)
	if entry.status == "Queued":
		frappe.throw(
			_("The slips of {0} are being posted. Wait a few minutes, then reload.").format(
				_month_text(doc.name)
			)
		)
	try:
		entry.submit_salary_slips()
	except Exception as error:
		raise safe_error(error, ENTRY, entry.name) from None
	entry.reload()
	if entry.status == "Failed":
		raise VetHrmError(
			_(
				"Posting the slips failed. Open Payroll Entry {0} in the Desk, read its error message, fix it and post again."
			).format(entry.name)
		)
	return _slip_counts(entry.name)


@frappe.whitelist(methods=["POST"])
def mark_paid(month: str) -> dict:
	"""HR has paid the bank file: every slip must be submitted."""
	doc = _open(month, rules.CONFIRMED)
	counts = _slip_counts(doc.payroll_entry)
	if counts["draft"] or not counts["submitted"]:
		raise VetHrmError(
			_(
				"{0} slips of {1} are not posted to the books yet. Post the slips first, then mark the month as paid."
			).format(counts["draft"], _month_text(doc.name))
		)
	_move(doc, rules.PAID, {"slips": counts})
	return counts


@frappe.whitelist(methods=["POST"])
def close(month: str) -> None:
	doc = _open(month, rules.PAID)
	_move(doc, rules.CLOSED)


# ---------------------------------------------------------------- payment file


def bank_rows(doc) -> tuple[list[dict], dict[str, list[str]]]:
	"""The rows of the payment file and the problems, from the submitted slips and the bank records. The session user
	reads the bank level of the bank DocType."""
	if not frappe.db.exists("DocType", BANK_DOCTYPE):
		raise VetHrmError(f"{BANK_DOCTYPE} is not installed")
	meta = frappe.get_meta(BANK_DOCTYPE)
	missing = [field for field in ("employee", *BANK_FIELDS.values()) if not meta.has_field(field)]
	if missing:
		raise VetHrmError(f"{BANK_DOCTYPE} has no field {', '.join(missing)}")
	if BANK not in meta.get_permlevel_access("read", user=frappe.session.user):
		frappe.throw(_("No permission to read bank accounts."), frappe.PermissionError)
	counts = _slip_counts(doc.payroll_entry)
	if counts["draft"] or not counts["submitted"]:
		raise VetHrmError(f"{DOCTYPE} {doc.name}: {counts['draft']} slips are not submitted")
	frappe.has_permission(BANK_DOCTYPE, "read", throw=True)
	# The payer gets the whole month's transfer by design, so the slips are read without the slip permission.
	slips = frappe.get_all(
		SLIP, {"payroll_entry": doc.payroll_entry, "docstatus": 1}, ["employee", "net_pay"]
	)
	records = frappe.get_list(
		BANK_DOCTYPE, {"employee": ["in", [s.employee for s in slips]]}, ["employee", *BANK_FIELDS.values()]
	)
	banks, duplicate = {}, set()
	for record in records:
		if record.employee in banks:
			duplicate.add(record.employee)
		banks[record.employee] = {part: record.get(field) for part, field in BANK_FIELDS.items()}
	# Two records of one employee: no row, HR picks the account.
	rows, problems = bank_file.rows(slips, {e: b for e, b in banks.items() if e not in duplicate})
	if duplicate:
		problems["no_bank"] = [e for e in problems.get("no_bank", []) if e not in duplicate]
		problems = {reason: ids for reason, ids in problems.items() if ids}
		problems["duplicate_bank"] = sorted(duplicate)
	return rows, problems


@frappe.whitelist(methods=["GET"])
def download_bank_file(month: str, allow_missing: int = 0) -> None:
	"""The bank transfer sheet of a confirmed or paid month as an .xlsx: HR Manager and the payroll payer only. Refused,
	with the employee ids, while an employee has no complete bank record or nothing to transfer, unless `allow_missing` is
	1 (those employees then have no row). GET because a plain link must download it: it writes one Access Log row."""
	frappe.only_for((HR_MANAGER, PAYER))
	doc = frappe.get_doc(DOCTYPE, month)
	_refuse_unverified(doc)
	if doc.status not in (rules.CONFIRMED, rules.PAID):
		frappe.throw(_("The bank file needs the month in {0} or {1}.").format(rules.CONFIRMED, rules.PAID))
	rows, problems = bank_rows(doc)
	if problems and not int(allow_missing):
		raise VetHrmError(
			f"{DOCTYPE} {doc.name}: "
			+ "; ".join(f"{reason}: {', '.join(ids)}" for reason, ids in problems.items())
		)
	if not rows:
		raise VetHrmError(f"{DOCTYPE} {doc.name} has nothing to transfer")
	waiting = unconfirmed(doc)
	content = bank_file.workbook_bytes(rows, waiting)
	make_access_log(
		doctype=DOCTYPE,
		document=doc.name,
		file_type="xlsx",
		method="Export bank file"
		+ (", missing allowed" if problems else "")
		+ (", with unconfirmed slips" if waiting else ""),
	)
	frappe.local.response.update(
		type="download",
		filename=f"bank-transfer-{doc.name}.xlsx",
		filecontent=content,
		content_type=XLSX,
		display_content_as="attachment",
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
