"""The monthly payroll run of `VET Payroll Month`, one step per whitelisted POST for HR Manager:

lock_workdays -> prepare_inputs -> draft_slips -> publish -> confirm -> submit_slips -> mark_paid -> close

and two reads (GET) for the payment: `bank_file_check`, then `download_bank_file`. `back_to_inputs` discards the draft
slips. Pay HR withholds has a file and a step of its own once the month is paid: `download_withheld_bank_file` (POST, so
whose pay was held is in no URL a server logs), then `release_withheld`. A step refuses a month no reviewed policy covers, runs only in its status and can be run again. No step writes a
hook on Salary Slip: the slips are inserted here, with every slip field set before `insert()`, in VND, and `submit_slips`
submits each one itself. There is no Payroll Entry and nothing is posted to the ledger: accounting posts one total journal
entry a month. A month's slips are found by company, month and the flag of 2026 (`month.month_slips`).

A month of 2026 (`rules.is_past`) is the parallel run beside the Base (`payroll.parallel`): the steps are the same up to
`prepare_inputs`; `draft_slips` then makes and submits the slips at once, in the company's currency, flagged as paid
through Lark, and the month closes as `Closed by Lark`. There is no publish, confirm, bank file or MISA export. Only `payroll.parallel` runs it (the policies of 2026 count inside `vn_payroll.past_policies()`).

Reports and errors carry counts, DocTypes and record ids only, never an amount.
"""

import json
from datetime import date

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.utils import getdate, now, nowdate

from vet_hrm import vn_payroll
from vet_hrm.access_fields import BANK, PAYER
from vet_hrm.attendance import calendar, workday
from vet_hrm.errors import VetHrmError, safe_error, without_values
from vet_hrm.guards import slip_changed
from vet_hrm.notice_rules import previous_month
from vet_hrm.patches.payroll_structure import covered_companies, make_structures
from vet_hrm.payroll import (
	bank_file,
	dependants_run,
	design_overtime,
	overtime,
	rehearsal_rules,
	sheet,
	split,
	stepper,
	stray_slips,
)
from vet_hrm.payroll import month as rules
from vet_hrm.payroll.misa_export import XLSX
from vet_hrm.requests import api as requests_api
from vet_hrm.setup import SALARY_COMPONENTS

DOCTYPE = "VET Payroll Month"
SLIP, ADDITIONAL = "Salary Slip", "Additional Salary"
ASSIGNMENT = "Salary Structure Assignment"
WORKDAY, WORKDAY_DAY = "VET Monthly Workday", "VET Workday Day"
HR_MANAGER = "HR Manager"
COMPONENT = {abbr: name for name, abbr, _kind, _extra in SALARY_COMPONENTS}
STRUCTURE_PREFIXES = tuple(f"{label} " for label, _deductions in vn_payroll.STRUCTURES.values())

# The record the payment file reads, owned by the pay import. The right-hand names are the fields of that DocType that
# hold the bank, the account number and the holder; the DocType is level 9 (`access_fields.BANK`).
BANK_DOCTYPE = "VET Employee Bank"
BANK_FIELDS = {"bank": "bank", "account": "bank_account_no", "holder": "account_holder"}
# Who may have the payment file, and the statuses of a month that has one.
PAYMENT_ROLES = (HR_MANAGER, PAYER)
PAYMENT_STATUSES = (rules.CONFIRMED, rules.PAID)
# The statuses of a month whose withheld pay may be paid: the transfer of the month is done.
RELEASE_STATUSES = (rules.PAID, rules.CLOSED)
WITHHOLDING = "Salary Withholding"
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


def _input_problems(doc) -> dict[str, list[str]]:
	"""The problems only the inputs step finds, from the month's report: a later step keeps them listed."""
	try:
		problems = json.loads(doc.report or "{}")["problems"]
		return {reason: ids for reason, ids in problems.items() if reason in rules.INPUT_PROBLEMS}
	except (ValueError, KeyError, TypeError, AttributeError):  # no problems, or not a report of the run
		return {}


def _slip_counts(doc) -> dict:
	where = rules.month_slips(doc.company, doc.month)
	return {
		"draft": frappe.db.count(SLIP, {**where, "docstatus": 0}),
		"submitted": frappe.db.count(SLIP, {**where, "docstatus": 1}),
	}


def _day_finals(workdays) -> dict[str, dict]:
	"""workday record -> {date: the day's credit}, for the records whose days a part of the month is counted from. A paid
	holiday carries its credit on its own date, as the locked record holds it: a leave or profile changed since the lock
	moves nothing."""
	finals = {name: {} for name in workdays}
	for row in (
		frappe.get_all(
			WORKDAY_DAY,
			{"parent": ["in", list(workdays)], "parenttype": WORKDAY},
			["parent", "date", "day_final", "holiday_credit"],
		)
		if workdays
		else []
	):
		finals[row.parent][getdate(row.date)] = (row.day_final or 0) + (row.holiday_credit or 0)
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
	finals = _day_finals([p.workday.name for p in staff if p.workday and (len(p.parts) > 1 or p.joiner)])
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


def _overtime_minutes_before(doc, person, paid_on) -> int:
	"""Approved overtime minutes of the employee in the earlier months of the same year, on the days `paid_on` accepts
	or, for someone rehired on the same record, in a month before the joining date that has a submitted slip."""
	minutes = 0
	for number in range(1, int(doc.month[5:])):
		month = f"{doc.month[:4]}-{number:02d}"
		entries = requests_api.month_overtime(person.employee, month)
		worked_before = (
			entries
			and calendar.month_bounds(month)[1] < person.joined
			and frappe.db.exists(
				SLIP, {**rules.month_slips(doc.company, month), "employee": person.employee, "docstatus": 1}
			)
		)
		minutes += sum(
			day_minutes + night_minutes
			for day, day_minutes, night_minutes, _kind in entries
			if worked_before or paid_on(person, day)
		)
	return minutes


def _pay_date(person, end):
	"""The payroll date of an employee's rows: the month's last day, or the day a leaver leaves."""
	return min(end, person.relieving) if person.relieving else end


def _design_overtime(month: str, by_employee: dict, add, employed) -> dict[str, list[str]]:
	"""Pay the month's approved designer overtime as `TCTK`: items times unit price times the coefficient of the day the
	request starts. Returns the problems: employees with no slip, and employees with an item that has no unit price (no
	row is made for them; the unit prices are filled in and the step runs again)."""
	requests = {}
	for request in requests_api.month_design_overtime(month):
		person = by_employee.get(request["employee"])
		if person and not employed(person, request["day"]):
			continue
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
	currency = _currency(doc)
	month_days = calendar.standard_days(doc.month)
	counts = dict.fromkeys(rules.owned_components(doc.parallel), 0)

	def add(person, abbr: str, amount: int) -> None:
		if amount > 0:
			_additional_salary(doc, person.employee, abbr, amount, currency, _pay_date(person, end))
			counts[abbr] += 1

	outside = set()

	def paid_on(person, day) -> bool:
		"""A month of the 2026 parallel run pays what the Base paid, whatever the employment dates."""
		return doc.parallel or person.joined <= day <= (person.relieving or day)

	def employed(person, day) -> bool:
		"""Whether a request of `day` is paid: outside the employment dates it is listed for HR instead, as the workday
		engine gives it no credit."""
		if paid_on(person, day):
			return True
		outside.add(person.employee)
		return False

	by_employee = {person.employee: person for person in staff}
	for person in staff:
		entries = [
			e for e in requests_api.month_overtime(person.employee, doc.month) if employed(person, e[0])
		]
		if entries:
			# Each entry is paid on the salary row in force on its day.
			within, over = overtime.overtime_pay(
				entries,
				lambda day, parts=person.parts: split.row_on(parts, day).base,
				month_days,
				_overtime_minutes_before(doc, person, paid_on),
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
		if no_slip := requests_api.month_overtime_employees(doc.month) - by_employee.keys():
			problems["overtime_without_slip"] = sorted(no_slip)
		for reason, ids in _design_overtime(doc.month, by_employee, add, employed).items():
			problems[reason] = ids
		trips, unslipped_trips = {}, set()
		for trip in requests_api.month_sunday_trips(doc.month):
			person = by_employee.get(trip["employee"])
			if not person:
				unslipped_trips.add(trip["employee"])
			elif employed(person, trip["day"]):
				trips.setdefault(trip["employee"], []).append((trip["day"], trip["cong"]))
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
	if outside:
		problems["request_outside_employment"] = sorted(outside)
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


def _currency(doc) -> str:
	"""Pay is whole VND. A month of 2026 keeps the company's currency, as its slips already made do."""
	return frappe.get_cached_value("Company", doc.company, "default_currency") if doc.parallel else "VND"


def _check_dong_structures(staff: list) -> None:
	"""hrms takes a slip's currency from its structure, so a structure still in another currency would label VND pay as
	that currency."""
	names = sorted({person.assignment.salary_structure for person in staff})
	wrong = frappe.get_all(
		"Salary Structure",
		{"name": ["in", names], "currency": ["!=", "VND"]},
		pluck="name",
		order_by="name",
	)
	if wrong:
		raise VetHrmError(
			_(
				"The salary structures {0} are not in VND, so no slip was drafted. Ask the administrator to change their currency."
			).format(", ".join(wrong))
		)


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


def _submit_quietly(slip) -> None:
	"""Submit a slip on its own: no Payroll Entry, so no accrual entry. `via_payroll_entry` keeps hrms from e-mailing it."""
	flag = frappe.flags.via_payroll_entry
	frappe.flags.via_payroll_entry = True
	try:
		slip.submit()
	finally:
		frappe.flags.via_payroll_entry = flag


def _submit_past(slip, problems: dict) -> None:
	"""Submit a slip of 2026. A negative net pay cannot be submitted: the draft is dropped and the employee listed."""
	if slip.net_pay < 0:
		frappe.delete_doc(SLIP, slip.name, force=True, ignore_permissions=True)
		# The log of a deleted document keeps its whole JSON, pay included, past the pay level.
		frappe.db.delete("Deleted Document", {"deleted_doctype": SLIP, "deleted_name": slip.name})
		problems.setdefault("negative_net_pay", []).append(slip.employee)
		return
	_submit_quietly(slip)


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


def _check_pay_dates(doc, staff: list, end) -> None:
	"""The rows of the inputs step are dated by the relieving day (`_pay_date`). A row with another date was made before
	HR changed that day, so it may pay a request after it: the inputs step runs again."""
	dated = {person.employee: _pay_date(person, end) for person in staff}
	rows = frappe.get_all(
		ADDITIONAL,
		{"company": doc.company, "ref_doctype": DOCTYPE, "ref_docname": doc.name, "docstatus": 1},
		["employee", "payroll_date"],
	)
	# Someone relieved before the month is no longer among the staff: their rows are out of date too.
	stale = {r.employee for r in rows if getdate(r.payroll_date) != dated.get(r.employee)}
	if stale:
		raise VetHrmError(
			_(
				"The relieving date of employees {0} changed after the inputs were prepared. Unlock their workdays, recompute and lock them, then run the step that prepares the inputs again."
			).format(", ".join(sorted(stale)))
		)


def _on_leave_all_month(employees, month: str) -> set[str]:
	"""Who of `employees` has one approved leave without pay over the whole month: nothing to pay is right for them. A
	Sunday at either end of the month may stay out of it, as no Sunday is a working day."""
	days = [day for day in calendar.days_of(month) if day.weekday() != calendar.SUNDAY]
	unpaid = frappe.get_all("Leave Type", {"is_lwp": 1}, pluck="name")
	covers = {"from_date": ["<=", days[0]], "to_date": [">=", days[-1]], "status": "Approved", "docstatus": 1}
	people = {"employee": ["in", list(employees) or [""]], "leave_type": ["in", unpaid or [""]]}
	return set(frappe.get_all("Leave Application", people | covers, pluck="employee"))


def _no_net_pay(doc) -> list[str]:
	"""The employees of the month whose draft slip pays nothing without such a leave: told while the inputs can still be
	corrected, as the check before the bank file comes after the submit."""
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 0, "net_pay": 0}
	nothing = set(frappe.get_all(SLIP, where, pluck="employee"))
	return sorted(nothing - _on_leave_all_month(nothing, doc.month))


def _negative_net_pay(doc) -> list[str]:
	"""The employees of the month whose draft slip has a net pay below zero: it cannot be submitted."""
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 0, "net_pay": ["<", 0]}
	return sorted(frappe.get_all(SLIP, where, pluck="employee"))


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
	else:
		_check_dong_structures(staff)
		stray_slips.refuse(doc.company, doc.month)
	where = rules.month_slips(doc.company, doc.month)
	structures = (
		dict(zip(vn_payroll.STRUCTURES, make_structures(doc.company, end), strict=True)) if past else {}
	)
	currency = _currency(doc)
	have = set(frappe.get_all(SLIP, {**where, "docstatus": ["<", 2]}, pluck="employee"))
	insurance = rules.insurance_flags((row.employee, row.mode) for row in doc.insurance_overrides)
	dependants = dependants_run.slip_counts([person.employee for person in staff], doc.month)
	if not past:
		_check_old_parts(doc, staff, month_days)
		_check_pay_dates(doc, staff, end)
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
			**({"custom_vn_paid_via_lark": 1} if past else {}),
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
	negative = _negative_net_pay(doc)
	if negative:
		problems["negative_net_pay"] = negative
	if nothing := _no_net_pay(doc):
		problems["no_net_pay"] = nothing
	report = {"slips": _slip_counts(doc), "problems": _input_problems(doc) | problems}
	_move(doc, rules.DRAFTED, report)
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
		failure = safe_error(error, DOCTYPE, month)
		doc.reload()  # the inputs may have run again since the job started
		report = {"failed": str(failure), "problems": _input_problems(doc)}
		frappe.db.set_value(DOCTYPE, month, "report", json.dumps(report, ensure_ascii=False))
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
	"""2026: cancel the month's slips of this run (flagged) and go back to `Công locked`, to make them
	again. Not whitelisted: only the parallel run calls it."""
	doc = _open(month, rules.LARK_CLOSED)
	cancelled = 0
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 1}
	for name in frappe.get_all(SLIP, where, pluck="name"):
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
	counts = _slip_counts(doc)
	if counts["submitted"]:
		raise VetHrmError(
			_(
				"{0} slips of {1} are already submitted, so the month cannot go back to the inputs. Ask the administrator to correct them."
			).format(counts["submitted"], _month_text(doc.name))
		)
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 0}
	for name in frappe.get_all(SLIP, where, pluck="name"):
		frappe.delete_doc(SLIP, name, force=True, ignore_permissions=True)
	report = {"discarded": counts["draft"]}
	_move(doc, rules.INPUTS, report | {"problems": _input_problems(doc)})
	doc.add_comment("Info", reason)
	return report


# ---------------------------------------------------------------- 4. publish, confirm, submit, pay, close


def _need_draft_slips(doc) -> None:
	if not _slip_counts(doc)["draft"]:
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
					**rules.month_slips(doc.company, doc.month),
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
	"""Submit every draft slip of the month in this request, all of them or none. No Payroll Entry and no ledger entry:
	accounting posts one total journal entry a month."""
	doc = _open(month, rules.CONFIRMED)
	stray_slips.refuse(doc.company, doc.month)
	if negative := _negative_net_pay(doc):
		raise VetHrmError(
			_(
				"The net pay of employees {0} is below zero, so no slip was submitted. Go back to the inputs and correct it."
			).format(", ".join(negative))
		)
	drafts = frappe.get_all(
		SLIP,
		{**rules.month_slips(doc.company, doc.month), "docstatus": 0},
		["name", "employee"],
		order_by="employee",
	)
	frappe.db.savepoint("vet_hrm_submit_slips")
	for draft in drafts:
		try:
			_submit_quietly(frappe.get_doc(SLIP, draft.name))
		except Exception as error:
			frappe.db.rollback(save_point="vet_hrm_submit_slips")
			if isinstance(
				error, frappe.CancelledLinkError
			):  # an input cancelled since the draft: Frappe refuses it
				error = slip_changed(draft.employee)
			raise safe_error(error, SLIP, draft.employee) from None
	return _slip_counts(doc)


@frappe.whitelist(methods=["POST"])
def mark_paid(month: str, not_transferred: str = "[]", cancelled_checked: str = "[]") -> dict:
	"""HR has paid the bank file: every slip must be submitted. The two JSON lists of employee ids are what HR was shown to
	check: `not_transferred`, who had no transfer because the pay is withheld, and `cancelled_checked`, whose Salary
	Withholding of the month was cancelled and whose transfer HR checked (`cancelled_holds`). Each is compared with what is
	so now, under the lock of the month, and refused with the ids on any difference. The report keeps both: from here on
	it says who is still to be paid, not the Salary Withholding."""
	doc = _open(month, rules.CONFIRMED)
	named, checked = _ids(not_transferred), _ids(cancelled_checked)
	stray_slips.refuse(doc.company, doc.month)
	counts = _slip_counts(doc)
	if counts["draft"] or not counts["submitted"]:
		raise VetHrmError(
			_(
				"{0} slips of {1} are not submitted yet. Submit the slips first, then mark the month as paid."
			).format(counts["draft"], _month_text(doc.name))
		)
	withheld, cancelled = _withheld(doc), cancelled_holds(doc)
	differences = (
		(
			_("Employees {0} have their pay withheld now and are not confirmed as not transferred."),
			set(withheld) - named,
		),
		(
			_("Employees {0} are confirmed as not transferred, but their pay is not withheld now."),
			named - set(withheld),
		),
		(
			_(
				"The salary withholding of employees {0} was cancelled and their transfer is not confirmed as checked."
			),
			set(cancelled) - checked,
		),
		(
			_(
				"Employees {0} are confirmed as checked for a cancelled salary withholding, but are not on that list now."
			),
			checked - set(cancelled),
		),
	)
	if told := [text.format(", ".join(sorted(ids))) for text, ids in differences if ids]:
		frappe.throw(
			" ".join([*told, _("Check the transfer and the list, then mark the month again.")]), VetHrmError
		)
	problems = _input_problems(doc)
	if withheld:
		problems["withheld"] = withheld
	report = {"slips": counts, **({"problems": problems} if problems else {})}
	if cancelled:
		report["cancelled_checked"] = cancelled
	_move(doc, rules.PAID, report)
	return counts


@frappe.whitelist(methods=["POST"])
def close(month: str) -> None:
	doc = _open(month, rules.PAID)
	_move(doc, rules.CLOSED)


# ---------------------------------------------------------------- payment file


def _withheld(doc) -> list[str]:
	"""The employees of the month's slips whose pay HR withholds. Asked of the Salary Withholding itself (a slip submitted
	before it does not carry the status) and by overlap: a cycle that starts within a month fits no month exactly, and
	hrms would then hold nothing."""
	start, end = calendar.month_bounds(doc.month)
	held = frappe.get_all(
		"Salary Withholding",
		[
			["docstatus", "=", 1],
			[
				"employee",
				"in",
				frappe.get_all(SLIP, rules.month_slips(doc.company, doc.month), pluck="employee"),
			],
			["Salary Withholding Cycle", "from_date", "<=", end],
			["Salary Withholding Cycle", "to_date", ">=", start],
			["Salary Withholding Cycle", "is_salary_released", "=", 0],
		],
		pluck="employee",
	)
	return sorted(set(held))


def cancelled_holds(doc) -> list[str]:
	"""The employees of the month's slips whose Salary Withholding of the month was cancelled and whose pay is not withheld
	now: the bank file may have been made while it was, so HR checks their transfer before `mark_paid`."""
	start, end = calendar.month_bounds(doc.month)
	slipped = frappe.get_all(SLIP, rules.month_slips(doc.company, doc.month), pluck="employee")
	cancelled = frappe.get_all(
		WITHHOLDING,
		{"employee": ["in", slipped], "docstatus": 2, "from_date": ["<=", end], "to_date": [">=", start]},
		pluck="employee",
	)
	return sorted(set(cancelled).difference(_withheld(doc)))


def _payment_month(month: str, statuses: tuple = PAYMENT_STATUSES):
	"""The month whose payment file the session user may have: HR Manager and the payroll payer only, for a month of a
	reviewed policy in one of the `statuses` (of the file of the month: confirmed or paid)."""
	frappe.only_for(PAYMENT_ROLES)
	doc = frappe.get_doc(DOCTYPE, month)
	_refuse_unverified(doc)
	if doc.status not in statuses:
		frappe.throw(_("The bank file needs the month in {0} or {1}.").format(*statuses))
	return doc


def _refuse_unpayable(doc) -> None:
	"""Refuses a session user who does not read the bank level of the bank DocType, and a month whose slips are not all
	submitted by its own run."""
	if not frappe.db.exists("DocType", BANK_DOCTYPE):
		frappe.throw(
			_("The bank records of employees are not installed. Ask the administrator to update the app."),
			VetHrmError,
		)
	meta = frappe.get_meta(BANK_DOCTYPE)
	missing = [field for field in ("employee", *BANK_FIELDS.values()) if not meta.has_field(field)]
	if missing:
		frappe.throw(
			_(
				"The bank records of employees lack the fields {0}. Ask the administrator to update the app."
			).format(", ".join(missing)),
			VetHrmError,
		)
	if BANK not in meta.get_permlevel_access("read", user=frappe.session.user):
		frappe.throw(_("No permission to read bank accounts."), frappe.PermissionError)
	stray_slips.refuse(doc.company, doc.month)
	counts = _slip_counts(doc)
	if counts["draft"]:
		frappe.throw(
			_("{0} slips of {1} are not submitted yet. Submit them, then export the file.").format(
				counts["draft"], _month_text(doc.name)
			),
			VetHrmError,
		)
	if not counts["submitted"]:
		frappe.throw(
			_(
				"{0} has no submitted slip, so there is no bank file. Submit the slips, then try again."
			).format(_month_text(doc.name)),
			VetHrmError,
		)
	frappe.has_permission(BANK_DOCTYPE, "read", throw=True)


def _submitted(doc) -> list[dict]:
	"""The employee and the net pay of each submitted slip of a month. The payer gets the whole month's transfer by
	design, so they are read without the slip permission."""
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 1}
	return frappe.get_all(SLIP, where, ["employee", "net_pay"])


def _bank_transfers(slips: list[dict]) -> tuple[list[dict], dict[str, list[str]]]:
	"""`bank_file.transfers` of the slips, with the bank records of today."""
	records = frappe.get_list(
		BANK_DOCTYPE, {"employee": ["in", [s.employee for s in slips]]}, ["employee", *BANK_FIELDS.values()]
	)
	return bank_file.transfers(
		slips, [(r.employee, {part: r.get(field) for part, field in BANK_FIELDS.items()}) for r in records]
	)


def _released(doc) -> set[str]:
	"""Whose withheld pay of the month was transferred by a file of its own (`release_withheld`): never again in the file
	of the month. A month given only as company and month (the one before, to compare with) keeps them."""
	entries = json.loads(doc.get("report") or "{}").get("released", [])
	return {employee for entry in entries for employee in entry["employees"]}


def _transfers(doc, slips: list[dict]) -> tuple[list[dict], dict[str, list[str]]]:
	"""The rows of the payment file and the problems of the submitted slips of a month, with the bank records of today. A
	withheld pay has no row: by the live holds until the month is paid, then by what `mark_paid` recorded."""
	withheld = sorted(held_back(doc)) if doc.get("status") in RELEASE_STATUSES else _withheld(doc)
	released = sorted(_released(doc).intersection(slip.employee for slip in slips))
	rows, problems = _bank_transfers(
		[slip for slip in slips if slip.employee not in withheld and slip.employee not in released]
	)
	if withheld:
		problems["withheld"] = withheld
	if released:
		problems["released"] = released
	return rows, problems


def bank_rows(doc) -> tuple[list[dict], dict[str, list[str]]]:
	"""The rows of the payment file and the problems, from the submitted slips and the bank records. The session user
	reads the bank level of the bank DocType."""
	_refuse_unpayable(doc)
	return _transfers(doc, _submitted(doc))


def slip_flags(people: dict, start, end) -> dict[str, list[str]]:
	"""employee -> the flags of their slip on the pay sheet, for the sheet and for the check before the bank file. `people`:
	employee -> the fields of the Employee that `sheet.flags` reads."""
	ids = list(people) or [""]
	history: dict[str, list] = {}
	for row in frappe.get_all(
		ASSIGNMENT,
		{"employee": ["in", ids], "docstatus": 1, "from_date": ["<=", end]},
		["employee", "from_date", "base"],
		order_by="from_date desc",
	):
		history.setdefault(row.employee, []).append((row.from_date, row.base))
	banked = set(frappe.get_all(BANK_DOCTYPE, {"employee": ["in", ids]}, pluck="employee"))
	return {
		employee: sheet.flags(person, start, end, history.get(employee, []), employee in banked)
		for employee, person in people.items()
	}


def _staff_ids(doc) -> set[str]:
	"""Everybody who works in the month, also who the run could make no slip for."""
	kept, skipped = _staff(doc)
	return {person.employee for person in kept} | {employee for ids in skipped.values() for employee in ids}


def _bank_check(doc, month_before: str) -> dict:
	"""The answer of `bank_file_check`, and the only frames that hold its amounts and accounts."""
	start, end = calendar.month_bounds(doc.month)
	before = frappe._dict(company=doc.company, month=month_before)
	had_file = frappe.db.get_value(DOCTYPE, month_before, "status") in (*PAYMENT_STATUSES, rules.CLOSED)
	slips = _submitted(doc)
	slips_before = _submitted(before) if had_file or HR_MANAGER in frappe.get_roles() else []
	rows, found = _transfers(doc, slips)
	rows_before = _transfers(before, slips_before)[0] if slips_before else None
	nothing = found.pop("no_net_pay", [])
	away = _on_leave_all_month(nothing, doc.month)
	found["no_net_pay"] = [employee for employee in nothing if employee not in away]
	found["on_leave"] = [employee for employee in nothing if employee in away]
	net, net_before = sheet.net_by_person(slips), sheet.net_by_person(slips_before)
	staff = _staff_ids(doc)
	people = {
		person.name: person
		for person in frappe.get_all(
			"Employee",
			{"name": ["in", [*{*net, *net_before, *staff, *found.get("withheld", [])}]]},
			["name", "employee_name", "date_of_joining", "relieving_date", "status", "custom_misa_code"],
		)
	}
	earlier = {"employee": ["in", [*net]], "docstatus": 1, "end_date": ["<", start]}
	found |= bank_file.changes(
		rows,
		net,
		net_before,
		slip_flags(people, start, end),
		paid_earlier=set(frappe.get_all(SLIP, earlier, pluck="employee")),
	)
	employed = {name for name, person in people.items() if sheet.employed_through(person, end)}
	found |= {
		"odd_account": bank_file.odd_accounts(rows),
		"no_slip": bank_file.without_slip(net, net_before, staff, employed),
		"unconfirmed": unconfirmed(doc),
	}
	# A shared account is an entry of its own, so that two couples stay apart.
	groups = {reason: [ids] for reason, ids in found.items() if ids}
	groups["shared_account"] = bank_file.shared_accounts(rows)

	def listed(reasons: tuple) -> list[dict]:
		# An employee with two slips is one person of a reason.
		return [
			stepper.item(reason, [{"id": e, "name": people[e].employee_name} for e in dict.fromkeys(ids)])
			for reason in reasons
			for ids in groups.get(reason, [])
		]

	return {
		**bank_file.summary(rows, rows_before),
		"with_slip": len(net),
		"change_percent": sheet.NET_CHANGE_PERCENT,
		"blockers": listed(bank_file.BLOCKERS),
		"warnings": listed(bank_file.WARNINGS),
	}


@frappe.whitelist(methods=["GET"])
def bank_file_check(month: str) -> dict:
	"""What to look at before `download_bank_file`, for the same readers and the same months: how many people the
	file pays (`people`, of the `with_slip` who have a submitted slip) and how much in all, beside the month before, who has
	no row until HR fixes it (`blockers`) and what needs no fix (`warnings`), each with the employee ids and names. Never an
	account, a bank or the pay of one person as such: two totals can still give one person's pay by difference, so who may
	pay without being HR Manager compares only with a month that had a file for them. One Access Log row a read, which
	names both months, never cached."""
	doc = _payment_month(month)
	_refuse_unpayable(doc)
	before = previous_month(calendar.month_bounds(doc.month)[0])
	# Logged first: a read that cannot be audited does not happen, and no frame holds the amounts while another call fails.
	read = f"Bank file check, with the net pay of {before}"
	make_access_log(doctype=DOCTYPE, document=doc.name, file_type="json", method=read)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return without_values(lambda: _bank_check(doc, before), "the bank file check", DOCTYPE, doc.name)


def _bank_workbook(doc, named: set[str]) -> bytes:
	"""The bank file of `download_bank_file`, with its Access Log row: nothing of it is read outside this function."""
	rows, problems = bank_rows(doc)
	withheld, released = problems.get("withheld", []), problems.get("released", [])
	missing = {employee for ids in problems.values() for employee in ids}
	paid = {row[bank_file.COLUMNS[0]] for row in rows}
	# Whose slip was cancelled since the list was read has no slip to be a problem of.
	new, gone = (missing | _staff_ids(doc)) - paid - named, named & paid
	if new or gone:
		unnamed = _(
			"Employees {0} have no row in the bank file, and the list of people left out does not name them."
		)
		listed = _("Employees {0} are on the list of people left out, but no longer belong on it.")
		told = [text.format(", ".join(sorted(ids))) for text, ids in ((unnamed, new), (listed, gone)) if ids]
		frappe.throw(" ".join([*told, _("Look at the list again, then download the file.")]), VetHrmError)
	if not rows:
		frappe.throw(
			_(
				"The bank file of {0} has nothing to transfer yet. Complete the bank accounts or release the withheld pay, then try again."
			).format(_month_text(doc.name)),
			VetHrmError,
		)
	waiting = unconfirmed(doc)
	content = bank_file.workbook_bytes(rows, waiting, withheld)
	make_access_log(
		doctype=DOCTYPE,
		document=doc.name,
		file_type="xlsx",
		method="Export bank file"
		+ (", with people left out" if missing.difference(withheld, released) else "")
		+ (", with unconfirmed slips" if waiting else "")
		+ (", without withheld pay" if withheld else ""),
	)
	return content


@frappe.whitelist(methods=["GET"])
def download_bank_file(month: str, left_out: str = "[]") -> None:
	"""The bank transfer sheet of a confirmed or paid month as an .xlsx: HR Manager and the payroll payer only. An employee
	without a complete bank record, with nothing to transfer, whose pay HR withholds or whose withheld pay of the month
	had a file of its own has no row. `left_out` is the JSON
	list of the employee ids the reader was told have none (`blockers`, `no_slip`, `on_leave` and `withheld` of `bank_file_check`):
	refused, with the ids, when somebody who works in the month has no row and is not on the list, or somebody on it has a row
	by now, so a file never misses or pays somebody against what its reader saw. A sheet of its own names the withheld pay.
	One Access Log row a file."""
	doc = _payment_month(month)
	named = {str(employee) for employee in json.loads(left_out)}
	content = without_values(lambda: _bank_workbook(doc, named), "the bank file", DOCTYPE, doc.name)
	_send(content, f"bank-transfer-{doc.name}.xlsx")


def _send(content: bytes, filename: str) -> None:
	frappe.local.response.update(
		type="download",
		filename=filename,
		filecontent=content,
		content_type=XLSX,
		display_content_as="attachment",
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"


# ---------------------------------------------------------------- withheld pay of a paid month


def held_back(doc) -> set[str]:
	"""Who was recorded as withheld when the month was marked as paid (`mark_paid`) and has not been released since: the
	ones still to be paid, whatever became of the Salary Withholding. A pay withheld only after that was paid with the
	month."""
	return set(json.loads(doc.get("report") or "{}").get("problems", {}).get("withheld", []))


def _ids(text: str) -> set[str]:
	"""The employee ids of a JSON list of strings; anything else is refused."""
	try:
		ids = json.loads(text)
	except ValueError:
		ids = None
	if not isinstance(ids, list) or not all(isinstance(one, str) for one in ids):
		frappe.throw(_("Send the employees as a list of their ids."), VetHrmError)
	return set(ids)


def _chosen(employees: str) -> set[str]:
	if not (chosen := _ids(employees)):
		frappe.throw(_("Choose at least one employee."), VetHrmError)
	return chosen


def _refuse_in_statement(doc, slips: list[str]) -> None:
	"""hrms puts a withheld slip into the Full and Final Statement of a leaver at its net pay: it is paid there."""
	rows = frappe.get_all(
		"Full and Final Outstanding Statement",
		{
			"parenttype": "Full and Final Statement",
			"reference_document_type": SLIP,
			"reference_document": ["in", slips],
		},
		pluck="parent",
	)
	# By the statement's own docstatus: discarding a draft leaves its rows as they were.
	statements = rows and frappe.get_all(
		"Full and Final Statement", {"name": ["in", rows], "docstatus": ["<", 2]}, pluck="name"
	)
	if statements:
		raise VetHrmError(
			_(
				"Full and Final Statement {0} holds a salary slip of {1} of a chosen employee. Take the slip out of it or cancel it, then try again."
			).format(", ".join(sorted(statements)), _month_text(doc.name))
		)


def _holds(doc, chosen: set[str], for_update: bool = False) -> list[tuple]:
	"""(Salary Withholding, cycle) of every hold still on the pay of the `chosen` employees in a paid month; none for one
	whose Salary Withholding was cancelled since `mark_paid`. Refused: an employee not recorded as still to be paid or
	without a submitted slip of the month, a slip a Full and Final Statement pays, and a cycle that reaches into another month, as hrms releases a cycle whole and so
	would release that month's pay too, paid or not."""
	if not_held := chosen - held_back(doc):
		raise VetHrmError(
			_(
				"Employees {0} have no withheld pay of {1} left to pay. Reload the page and choose again."
			).format(", ".join(sorted(not_held)), _month_text(doc.name))
		)
	where = {**rules.month_slips(doc.company, doc.month), "employee": ["in", [*chosen]], "docstatus": 1}
	slips = frappe.get_all(SLIP, where, ["name", "employee"])
	# A slip cancelled to be corrected: released now, its amended slip could never be paid.
	if unslipped := chosen - {slip.employee for slip in slips}:
		raise VetHrmError(
			_("Employees {0} have no submitted salary slip of {1}. Submit the slip, then try again.").format(
				", ".join(sorted(unslipped)), _month_text(doc.name)
			)
		)
	_refuse_in_statement(doc, [slip.name for slip in slips])
	start, end = calendar.month_bounds(doc.month)
	names = frappe.get_all(
		WITHHOLDING,
		{"employee": ["in", [*chosen]], "docstatus": 1, "from_date": ["<=", end], "to_date": [">=", start]},
		pluck="name",
		order_by="name",
	)
	holds, wider = [], set()
	for name in names:
		withholding = frappe.get_doc(WITHHOLDING, name, for_update=for_update)
		if withholding.docstatus != 1:  # cancelled since it was listed
			continue
		cycles, outside = rules.held_cycles(withholding.cycles, start, end)
		if outside:
			wider.add(withholding.employee)
		holds += [(withholding, cycle) for cycle in cycles]
	if wider:
		raise VetHrmError(
			_(
				"The salary withholding of employees {0} also covers days outside {1}. Cancel it, then try again. If pay of another month is still to be held, make a new withholding for that month."
			).format(", ".join(sorted(wider)), _month_text(doc.name))
		)
	return holds


def _withheld_workbook(doc, chosen: set[str]) -> bytes:
	"""The bank file of `download_withheld_bank_file`, with its Access Log row: nothing of it is read outside this
	function."""
	_refuse_unpayable(doc)
	_holds(doc, chosen)
	rows, _problems = _bank_transfers([slip for slip in _submitted(doc) if slip.employee in chosen])
	if missing := chosen - {row[bank_file.COLUMNS[0]] for row in rows}:
		frappe.throw(
			_(
				"Employees {0} would have no row in the bank file. Check their bank account and their submitted slip, or leave them out."
			).format(", ".join(sorted(missing))),
			VetHrmError,
		)
	waiting = [employee for employee in unconfirmed(doc) if employee in chosen]
	content = bank_file.workbook_bytes(rows, waiting)
	make_access_log(
		doctype=DOCTYPE,
		document=doc.name,
		file_type="xlsx",
		# No ids: who reads the Access Log need not be someone who may know whose pay was held.
		method="Export bank file, withheld pay" + (", with unconfirmed slips" if waiting else ""),
	)
	return content


@frappe.whitelist(methods=["POST"])
def download_withheld_bank_file(month: str, employees: str) -> None:
	"""The bank transfer sheet of the withheld pay of a paid or closed month, for the employees of the JSON list
	`employees` only: the same readers and checks as `download_bank_file`. Refused as a whole when one of them has no
	withheld pay left or would have no row. After the transfer: `release_withheld`."""
	doc = _payment_month(month, RELEASE_STATUSES)
	chosen = _chosen(employees)
	content = without_values(
		lambda: _withheld_workbook(doc, chosen), "the bank file of withheld pay", DOCTYPE, doc.name
	)
	_send(content, f"bank-transfer-{doc.name}-withheld.xlsx")


@frappe.whitelist(methods=["POST"])
def release_withheld(month: str, employees: str, paid_on: str) -> dict:
	"""HR has transferred, on `paid_on` (YYYY-MM-DD), the withheld pay of the month to the employees of the JSON list
	`employees`: keep that in the month's report and mark their cycles as released as the bank entry of hrms would (the
	cycle, the status of the Salary Withholding and of the slip). No ledger entry. The month's record
	is locked, so a second call finds nothing left to pay."""
	doc = _open(month, *RELEASE_STATUSES)
	chosen = _chosen(employees)
	try:
		day = date.fromisoformat(paid_on)
	except ValueError:
		day = None
	if not day or not calendar.month_bounds(doc.month)[0] <= day <= getdate(nowdate()):
		frappe.throw(
			_("Enter the day of the transfer: from the first day of {0} to today.").format(
				_month_text(doc.name)
			),
			VetHrmError,
		)
	holds = _holds(doc, chosen, for_update=True)
	for withholding, cycle in holds:
		cycle.db_set("is_salary_released", 1)
		withholding.set_status(update=True)
		withholding.add_comment(
			"Info",
			_("Withheld pay of {0} transferred on {1}, marked by {2}.").format(
				_month_text(doc.name), day.strftime("%d/%m/%Y"), frappe.session.user
			),
		)
	# By month and person, not by cycle: the slip of a hold cancelled since must not stay "Withheld", or a Full and Final
	# Statement would pay it again.
	where = {**rules.month_slips(doc.company, doc.month), "employee": ["in", [*chosen]]}
	frappe.db.set_value(SLIP, {**where, "docstatus": 1, "status": "Withheld"}, "status", "Submitted")
	report = json.loads(doc.report)
	problems = report.pop("problems") | {"withheld": sorted(held_back(doc) - chosen)}
	if problems := {reason: ids for reason, ids in problems.items() if ids}:  # as `mark_paid` leaves it
		report["problems"] = problems
	entry = {"employees": sorted(chosen), "paid_on": day.isoformat(), "by": frappe.session.user, "on": now()}
	report["released"] = [*report.get("released", []), entry]
	# Not a save: a closed month refuses one.
	doc.db_set("report", json.dumps(report, ensure_ascii=False, sort_keys=True))
	return {"released": len(chosen)}
