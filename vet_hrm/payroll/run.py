"""The monthly payroll run of `VET Payroll Month`, one step per whitelisted POST for HR Manager, and for the
steps that pay (`PAYMENT_ROLES`, accounting) for the payroll payer alone:

lock_workdays -> prepare_inputs -> draft_slips -> publish -> confirm -> submit_slips -> mark_paid -> close

and for the payment `bank_file_check` (GET), then `download_bank_file` (POST). The month's `payment_record` (level 9)
keeps the file that is not yet decided and every transfer the payer recorded (`mark_paid`, then `record_transfer` for anybody
left, or `record_statement_payment` for pay a leaver's statement paid); who is still to be paid is computed from that
(`unpaid`), never kept. `file_not_sent` drops the undecided file of a paid month. `release_hold` (HR Manager) lifts a salary hold, which every
record that pay went out waits for. `back_to_inputs` discards the draft slips.
A step refuses a month no reviewed policy covers, runs only in its status and can be run again. No step writes a
hook on Salary Slip: the slips are inserted here, with every slip field set before `insert()`, in VND, and `submit_slips`
submits each one itself. There is no Payroll Entry and nothing is posted to the ledger: accounting posts one total journal
entry a month. A month's slips are found by company, month and the flag of 2026 (`month.month_slips`).

A month of 2026 (`rules.is_past`) is the parallel run beside the Base (`payroll.parallel`): the steps are the same up to
`prepare_inputs`; `draft_slips` then makes and submits the slips at once, in the company's currency, flagged as paid
through Lark, and the month closes as `Closed by Lark`. There is no publish, confirm, bank file or MISA export. Only `payroll.parallel` runs it (the policies of 2026 count inside `vn_payroll.past_policies()`).

Reports and errors carry counts, DocTypes and record ids only, never an amount.
"""

import hashlib
import hmac
import json
from datetime import date

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.query_builder.functions import Abs
from frappe.utils import add_days, flt, format_datetime, get_datetime, getdate, now, nowdate
from frappe.utils.password import get_encryption_key

from vet_hrm import confirm_rules, vn_payroll
from vet_hrm.access_fields import BANK, PAYER
from vet_hrm.attendance import calendar, workday
from vet_hrm.errors import VetHrmError, safe_error, without_values
from vet_hrm.guards import slip_changed
from vet_hrm.notice_rules import previous_month
from vet_hrm.patches.payroll_structure import covered_companies, make_structures
from vet_hrm.payroll import (
	account_changes,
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
# Who pays: the payment file and every record that pay has gone out. Accounting pays all salaries.
PAYMENT_ROLES = (PAYER,)
# Who reads the bank level: HR, who keeps the accounts, follows a payment (the check of the file, who is still to be
# paid) without making it.
BANK_ROLES = (HR_MANAGER, PAYER)
# A month that records its transfers, and one that has a bank file: confirmed (the file of the month), then paid or closed
# (a file of chosen people who are still to be paid).
RECORD_STATUSES = (rules.PAID, rules.CLOSED)
FILE_STATUSES = (rules.CONFIRMED, *RECORD_STATUSES)
WITHHOLDING = "Salary Withholding"
STATEMENT, STATEMENT_ROW = "Full and Final Statement", "Full and Final Outstanding Statement"
# The unit prices of designer overtime: read here only (level 8), never by the request or its approvers.
PRICE = "VET Designer OT Price"
# What the last inputs and the last drafting of a month read, kept beside the month (`late_approvals`,
# `changed_workdays`). Not a time: a step reads the snapshot of its transaction, which may be older than the step.
INPUTS_SEEN, DRAFT_SEEN, MARKS = "vet_hrm_inputs_seen_{}", "vet_hrm_draft_seen_{}", "vet_hrm_payroll"
# The slip fields the workday record decides (`month.slip_fields`), compared by `changed_workdays`.
WORKDAY_FIELDS = (
	"custom_vn_month_days",
	"custom_vn_standard_days",
	"custom_vn_paid_days",
	"custom_vn_new_ls_days",
	"custom_vn_insured",
)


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


def _open(month: str, *allowed: str, roles: tuple = (HR_MANAGER,)):
	"""The month's record for a step: `roles` only (HR Manager, or `PAYMENT_ROLES` for a step that pays), a month with a
	reviewed policy, and one of the `allowed` statuses."""
	frappe.only_for(roles)
	doc = frappe.get_doc(DOCTYPE, month, for_update=True)
	_refuse_unverified(doc)
	if doc.status not in allowed:
		frappe.throw(
			_(
				"The month {0} is no longer at the step this button is for. Reload the page and try again."
			).format(_month_text(doc.name))
		)
	return doc


def _payments(doc) -> dict:
	"""The month's `payment_record`: the bank file not yet decided (`file`) and every recorded transfer (`transfers`)."""
	return json.loads(doc.get("payment_record") or "{}")


def _keep(doc, payments: dict) -> None:
	"""`db_set`: a closed month refuses a save, and no Version of the value is written."""
	doc.db_set("payment_record", json.dumps(payments, sort_keys=True))


def employee_renamed(doc, method, old, new, merge) -> None:
	"""`after_rename` of an Employee, another app's record: the payment records follow in a job of their own."""
	frappe.enqueue(
		"vet_hrm.payroll.run.rename_in_payments",
		queue="resolve",
		enqueue_after_commit=True,
		old=old,
		new=new,
		merge=merge,
	)


def rename_in_payments(old: str, new: str, merge: bool = False) -> None:
	"""Name the employee `old` as `new` in the payment record of every month, once in each payment after a merge. The slips
	follow a rename by their link; until this has run `_refuse_while_renamed` stops every payment of a month that names
	`old`. Every month is locked before it is read, also one without a record: a first file may be on its way into it. In
	the order of their names, and no other step locks two months. Safe to run again after a failure.

	The record is by person: after a merge a payment of one of the two hides an unpaid slip of the other. Every
	month with two slips gets the same note: whoever reads the month reads it, so it does not tell who was paid."""
	for month in frappe.get_all(DOCTYPE, pluck="name", order_by="name"):
		doc = frappe.get_doc(DOCTYPE, month, for_update=True)
		payments = _payments(doc)
		file = payments.get("file") or {"employees": []}
		if named := [e for e in [*payments.get("transfers", []), file] if old in e["employees"]]:
			for entry in named:
				entry["employees"] = sorted({*entry["employees"], new} - {old})
			_keep(doc, payments)
		slips = {**rules.month_slips(doc.company, doc.month), "employee": new, "docstatus": ["<", 2]}
		if merge and frappe.db.count(SLIP, slips) > 1:
			doc.add_comment(
				"Info",
				_(
					"Employees {0} and {1} were merged and both have a salary slip of this month. The payment record is by person: check by hand that each slip is paid once."
				).format(old, new),
			)


def _refuse_while_renamed(doc) -> None:
	"""For every step that pays, once the row of the month is locked: refuses while its payment record, or a slip as this
	request reads it, names somebody who is no longer an Employee, as the job of a rename has still to run. The employees
	are read as they are now and stay locked, so a rename waits for the payment and its job then finds what was written."""
	entries = [*_payments(doc).get("transfers", []), _payments(doc).get("file") or {}]
	named = {employee for entry in entries for employee in entry.get("employees", [])}
	named |= set(frappe.get_all(SLIP, rules.month_slips(doc.company, doc.month), pluck="employee"))
	where = {"name": ["in", [*named] or [""]]}
	known = frappe.db.get_values("Employee", where, "name", order_by="name", for_update=True, pluck=True)
	if gone := named - set(known):
		frappe.throw(
			_(
				"The id of employee {0} was changed, and the payments of {1} do not follow yet, so nobody can be paid. Try again in a minute. If this message stays, call support."
			).format(", ".join(sorted(gone)), _month_text(doc.name)),
			VetHrmError,
		)


def _move(doc, status: str, report: dict | None = None, **fields) -> None:
	doc.flags.payroll_run = rules.RUN_TOKEN
	doc.status = status
	doc.update(fields)
	if report is not None:
		doc.report = json.dumps(report, ensure_ascii=False, sort_keys=True)
	doc.save(ignore_permissions=True)
	doc.add_comment("Info", _("Moved to {0} by {1}.").format(status, frappe.session.user))


def _refuse_safely(failure: VetHrmError) -> None:
	"""Raise a `safe_error` so that its text reaches the page, which shows only what `frappe.throw` logged. What was logged
	before the failure is dropped, as it can quote pay. Not inside an `except`, which would chain the error."""
	frappe.clear_messages()
	frappe.throw(str(failure), VetHrmError)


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
	`no_employment_stage` (an employment type without a known stage code: a slip without insurance, for HR to check),
	`type_against_salary_row` and `type_changed_after_month` (the slip is made with the employment type of today: it does
	not fit the newest salary row of the month, or it was another one on the last day of the month; the slip is made),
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
			WORKDAY,
			{"month": doc.month},
			["name", "employee", "month_total", "locked", "blocked", "modified"],
		)
	}
	staff = []
	problems = {
		"no_salary_assignment": [],
		"no_employment_stage": [],
		"type_against_salary_row": [],
		"type_changed_after_month": [],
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
				parts=split.parts(chain, anchor, min(end, getdate(relieving)) if relieving else end),
				joiner=chain[0].from_date > start and chain[0].from_date == history[-1].from_date,
				workday=workdays.get(person.name),
			)
		)
	finals = _day_finals([p.workday.name for p in staff if p.workday and (len(p.parts) > 1 or p.joiner)])
	early = _dated_before_new_row(doc, [p for p in staff if len(p.parts) > 1], start)
	types_then = {} if doc.parallel else _types_changed_after([p.employee for p in staff], end)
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
		if person.stage not in vn_payroll.STAGES:
			# Paid as someone who is not official, so without insurance. The type may only lack its code.
			problems["no_employment_stage"].append(person.employee)
		elif not doc.parallel and (
			rehearsal_rules.regime_of(person.assignment.salary_structure)
			!= vn_payroll.regime_of_stage(person.stage)
		):
			problems["type_against_salary_row"].append(person.employee)
		if (then := types_then.get(person.employee)) and stages.get(then) != person.stage:
			problems["type_changed_after_month"].append(person.employee)
		kept.append(person)
	return kept, {reason: ids for reason, ids in problems.items() if ids}


def _types_changed_after(employees: list[str], end: date) -> dict[str, str | None]:
	"""The employment type on `end` of each of `employees` whose type was changed later, from the form history: a save in
	Desk or on a screen, a transfer and a promotion write it. shortcut: the Lark import and `db_set` do not, so their
	changes are not seen; keep a dated type on the employee when that matters."""
	types = {}
	for row in frappe.get_all(
		"Version",
		{
			"ref_doctype": "Employee",
			"docname": ["in", employees or [""]],
			"creation": [">=", add_days(end, 1)],
			"data": ["like", '%"employment_type"%'],
		},
		["docname", "data"],
		order_by="creation asc",
	):
		for field, old, _new in json.loads(row.data).get("changed") or []:
			if field == "employment_type":
				types.setdefault(row.docname, old)
	return types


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
		frappe.throw(
			_(
				"{0} of {1} workday records of {2} are not locked. Open the attendance board of that month, clear what waits there and run this step again."
			).format(open_rows, total, _month_text(doc.name)),
			VetHrmError,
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
	failure = None
	try:
		row.insert(ignore_permissions=True)
		row.submit()
	except Exception as error:
		failure = safe_error(error, ADDITIONAL, f"{employee} {abbr}")
	if failure:
		_refuse_safely(failure)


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
	if not doc.parallel:
		_keep_seen(INPUTS_SEEN, doc, _paid_requests(doc.month))
	start, end = calendar.month_bounds(doc.month)
	staff, problems = _staff(doc)
	rows = _owned_rows(doc, start, end)
	foreign = sorted({r.employee for r in rows if not _is_mine(doc, r)})
	if foreign:
		frappe.throw(
			_(
				"Additional Salary rows of {0} were entered outside this pay period for employees {1}. Cancel those rows in the Desk, then run this step again."
			).format(", ".join(rules.owned_components(doc.parallel)), ", ".join(foreign)),
			VetHrmError,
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


def _keep_seen(key: str, doc, seen: dict) -> None:
	frappe.db.set_default(key.format(doc.name), json.dumps(seen), MARKS)


def _seen(key: str, doc) -> dict | None:
	where = {"parent": MARKS, "defkey": key.format(doc.name)}
	value = frappe.db.get_value("DefaultValue", where, "defvalue")
	return json.loads(value) if value else None


def _paid_requests(month: str) -> dict[str, dict[str, str]]:
	"""Per kind and employee, a digest of what the inputs pay from the approved requests and advances of the month. Keyed
	by the site and the employee: a plain one of a round amount could be guessed from the database."""
	key, digests = get_encryption_key().encode(), {}
	for kind, rows in requests_api.month_paid_rows(month).items():
		by_employee = {}
		for employee, *values in rows:
			by_employee.setdefault(employee, []).append(str(values))
		digests[kind] = {
			employee: hmac.new(key, "".join([employee, *sorted(values)]).encode(), hashlib.sha256).hexdigest()
			for employee, values in by_employee.items()
		}
	return digests


def late_approvals(doc) -> dict[str, list[str]]:
	"""Whose requests or advances of the month would pay or deduct otherwise than when its inputs were last prepared:
	approved, withdrawn or changed since (problem -> employee ids). Empty for a month of 2026 and for one prepared before
	this was noted."""
	seen = _seen(INPUTS_SEEN, doc)
	if doc.parallel or seen is None:
		return {}
	return {
		f"{kind}_after_inputs": sorted(
			employee
			for employee in seen[kind].keys() | rows.keys()
			if seen[kind].get(employee) != rows.get(employee)
		)
		for kind, rows in _paid_requests(doc.month).items()
	}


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
		frappe.throw(
			_(
				"The salary structures {0} are not in VND, so no slip was drafted. Ask the administrator to change their currency."
			).format(", ".join(wrong)),
			VetHrmError,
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


def _stale_old_parts(doc, staff: list, month_days: float) -> set[str]:
	"""Who has inputs for the older parts of a split month that are not what would be made now."""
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
	return {*stale, *(employee for employee, _component in made)}


def _check_old_parts(doc, staff: list, month_days: float) -> None:
	"""The older parts of a split month were paid as inputs; a salary row added or cancelled since leaves them out of date
	(the part unpaid, or paid twice): the inputs step runs again."""
	if stale := _stale_old_parts(doc, staff, month_days):
		frappe.throw(
			_(
				"The inputs of the older salary rows are out of date for employees {0}. Run the step that prepares the inputs again."
			).format(", ".join(sorted(stale))),
			VetHrmError,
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
		frappe.throw(
			_(
				"The relieving date of employees {0} changed after the inputs were prepared. Unlock their workdays, recompute and lock them, then run the step that prepares the inputs again."
			).format(", ".join(sorted(stale))),
			VetHrmError,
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


def _insurance(doc) -> dict[str, bool]:
	return rules.insurance_flags((row.employee, row.mode) for row in doc.insurance_overrides)


def _slip_fields(doc, person, month_days: float, insurance: dict, stage: str | None) -> dict:
	"""The fields of a slip of the month that come from the workday record of `person`: drafting writes them and
	`changed_workdays` compares them."""
	return rules.slip_fields(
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


def changed_workdays(doc) -> list[str]:
	"""Who has a draft slip that may no longer say what their workday record does: the record is not locked now, or it was
	saved since the drafting read it and drafting would write other days. An amended draft carries the days of the slip it
	amends, so its own time tells nothing: without the mark of the drafting it is always compared. A record not saved since is left alone, so that a position changed for a later month
	does not send this one back."""
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 0}
	drafts = frappe.get_all(SLIP, where, ["employee", "creation", "amended_from", *WORKDAY_FIELDS])
	if doc.parallel or not drafts:
		return []
	records = {
		row.employee: row
		for row in frappe.get_all(
			WORKDAY,
			{"month": doc.month, "employee": ["in", [slip.employee for slip in drafts]]},
			["employee", "locked", "blocked", "modified"],
		)
	}
	read = _seen(DRAFT_SEEN, doc) or {}
	changed, compared = set(), []
	for slip in drafts:
		record = records.get(slip.employee)
		if not record or not record.locked or record.blocked:
			changed.add(slip.employee)
			continue
		stamp = read.get(slip.employee)
		saved = str(record.modified) != stamp if stamp else record.modified > slip.creation
		if saved or (slip.amended_from and not stamp):
			compared.append((slip, saved))
	if compared:
		staff, _problems = _staff(doc)
		people = {person.employee: person for person in staff}
		month_days, insurance = calendar.standard_days(doc.month), _insurance(doc)
		older = _stale_old_parts(doc, staff, month_days)
		for slip, saved in compared:
			person = people.get(slip.employee)
			if not person:
				# Out of the run now (moved company, a row added since): nothing to compare, so the record alone tells.
				if saved:
					changed.add(slip.employee)
				continue
			fields = _slip_fields(doc, person, month_days, insurance, person.stage)
			if slip.employee in older or any(flt(slip[f], 6) != flt(fields[f], 6) for f in WORKDAY_FIELDS):
				changed.add(slip.employee)
	return sorted(changed)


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
		frappe.throw(
			_(
				"Employees {0} have no locked workday record. Clear them on the attendance board and lock the month, then try again."
			).format(", ".join(unlocked)),
			VetHrmError,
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
	insurance = _insurance(doc)
	if not doc.parallel:
		# As `_staff` read them: a correction saved while the slips are made differs from this. A slip made before, by hand,
		# did not read them.
		read = {p.employee: str(p.workday.modified) for p in staff if p.employee not in have}
		_keep_seen(DRAFT_SEEN, doc, read)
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
		fields = _slip_fields(doc, person, month_days, insurance, stage)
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
		failure = None
		try:
			slip = frappe.get_doc(values)
			if past:
				_past_structure(slip, structures[regime])
			slip.insert(ignore_permissions=True)
			if past:
				_submit_past(slip, problems)
		except Exception as error:
			failure = safe_error(error, SLIP, person.employee)
		if failure:
			_refuse_safely(failure)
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
	"""Delete the draft slips and go back to `Inputs ready`, to change the inputs. Refused once a slip is submitted.
	Published slips and the confirmations on them go with the drafts, and publishing again tells the staff again."""
	doc = _open(month, rules.DRAFTED, rules.PUBLISHED, rules.CONFIRMED)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("A reason is required to go back to the inputs."))
	counts = _slip_counts(doc)
	if counts["submitted"]:
		frappe.throw(
			_(
				"{0} slips of {1} are already submitted, so the month cannot go back to the inputs. Ask the administrator to correct them."
			).format(counts["submitted"], _month_text(doc.name)),
			VetHrmError,
		)
	report = {"discarded": counts["draft"]}
	# Back first: from `Confirmed` on the only draft slip of a person is kept (`guards.refuse_deleting_the_only_slip`).
	_move(doc, rules.INPUTS, report | {"problems": _input_problems(doc)})
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 0}
	for name in frappe.get_all(SLIP, where, pluck="name"):
		frappe.delete_doc(SLIP, name, force=True, ignore_permissions=True)
	from vet_hrm import notices  # not at the top, as in `publish`

	notices.forget_payslip_notices(doc.month)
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
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": ["<", 2]}
	slips = frappe.get_all(SLIP, where, ["employee", "custom_vn_confirmed_on", "creation"])
	return sorted(confirm_rules.unconfirmed(slips))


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
		frappe.throw(
			_(
				"The net pay of employees {0} is below zero, so no slip was submitted. Go back to the inputs and correct it."
			).format(", ".join(negative)),
			VetHrmError,
		)
	if changed := without_values(lambda: changed_workdays(doc), "the draft slips", DOCTYPE, doc.name):
		if _slip_counts(doc)["submitted"]:  # an amended draft: going back to the inputs is refused now
			frappe.throw(
				_(
					"The draft slips of employees {0} no longer match their workdays, so no slip was submitted. Cancel the submitted slips of the month in the Desk, lock the workdays, then go back to the inputs and draft the slips again."
				).format(", ".join(changed)),
				VetHrmError,
			)
		frappe.throw(
			_(
				"The draft slips of employees {0} no longer match their workdays, so no slip was submitted. Lock the workdays of the month, then go back to the inputs and draft the slips again."
			).format(", ".join(changed)),
			VetHrmError,
		)
	drafts = frappe.get_all(
		SLIP,
		{**rules.month_slips(doc.company, doc.month), "docstatus": 0},
		["name", "employee"],
		order_by="employee",
	)
	frappe.db.savepoint("vet_hrm_submit_slips")
	failure = None
	for draft in drafts:
		try:
			_submit_quietly(frappe.get_doc(SLIP, draft.name))
		except Exception as error:
			frappe.db.rollback(save_point="vet_hrm_submit_slips")
			if isinstance(
				error, frappe.CancelledLinkError
			):  # an input cancelled since the draft: Frappe refuses it
				error = slip_changed(draft.employee)
			failure = safe_error(error, SLIP, draft.employee)
			break
	if failure:
		_refuse_safely(failure)
	return _slip_counts(doc)


def _throw_undecided(opened: dict) -> None:
	frappe.throw(
		_(
			"The bank file made on {0} by {1} is not decided yet. If it was sent to the bank, record that first. If it was not, reload the page and replace it."
		).format(format_datetime(opened["on"], "dd/MM/yyyy HH:mm"), opened["by"]),
		VetHrmError,
	)


def _file_read(doc, file: str) -> dict | None:
	"""The bank file that is not yet decided, refused unless its id is `file`, the one the page showed (empty for none)."""
	opened = _payments(doc).get("file")
	if file != (opened or {}).get("id", ""):
		frappe.throw(
			_(
				"The bank file of {0} changed since this page was read. Reload the page and look again."
			).format(_month_text(doc.name)),
			VetHrmError,
		)
	return opened


@frappe.whitelist(methods=["POST"])
def mark_paid(month: str, file: str = "", sent: int | None = None) -> dict:
	"""The payer marks the month as paid: every slip must be submitted. `file` is the id of the bank file that is not yet decided
	(`download_bank_file`), empty when there is none, and `sent` says whether it was sent to the bank (1) or not (0). Only
	the people of a file that was sent are recorded as paid, today; refused while a Full and Final Statement holds the slip
	of one of them, as it would pay them again, and for a payer who is not HR Manager while HR withholds the pay of one of
	them (`release_hold`). Everybody else stays listed as still to be paid.
	`wider` in the answer: who was recorded while a hold that also covers another month stays on them."""
	doc = _open(month, rules.CONFIRMED, roles=PAYMENT_ROLES)
	_refuse_while_renamed(doc)
	stray_slips.refuse(doc.company, doc.month)
	counts = _slip_counts(doc)
	if counts["draft"] or not counts["submitted"]:
		frappe.throw(
			_(
				"{0} slips of {1} are not submitted yet. Submit the slips first, then mark the month as paid."
			).format(counts["draft"], _month_text(doc.name)),
			VetHrmError,
		)
	opened = _file_read(doc, file)
	if opened and sent is None:
		frappe.throw(_("Say whether the bank file was sent to the bank."), VetHrmError)
	people, holds, wider = set(), [], set()
	if opened and sent:
		people = set(opened["employees"])
		where = {**rules.month_slips(doc.company, doc.month), "employee": ["in", [*people]]}
		_refuse_in_statement(doc, frappe.get_all(SLIP, {**where, "docstatus": 1}, pluck="name"), sent=True)
		# A hold that also covers another month stays as it is, and stops nothing here: hrms releases a cycle whole.
		holds, wider = _holds(doc, people, for_update=True)
		_refuse_held(doc, {withholding.employee for withholding, _cycle in holds})
	problems = _input_problems(doc)
	_move(doc, rules.PAID, {"slips": counts, **({"problems": problems} if problems else {})})
	payments = {"transfers": [], **_payments(doc)}
	if not (opened and sent):  # a sent file is taken off by `_record`, which keeps when it was made
		payments.pop("file", None)
	if opened and sent:
		_record(doc, payments, people, nowdate(), holds)
	_keep(doc, payments)
	return counts | ({"wider": sorted(wider)} if wider else {})


@frappe.whitelist(methods=["POST"])
def close(month: str) -> None:
	doc = _open(month, rules.PAID)
	_move(doc, rules.CLOSED)


@frappe.whitelist(methods=["POST"])
def release_hold(month: str, employees: str) -> dict:
	"""HR Manager lifts the salary hold on the pay of the month for the employees of the JSON list `employees`, in a
	confirmed, paid or closed month: the cycle is released as `_record` does and the slip leaves "Withheld". No transfer is
	recorded: the payer pays them afterwards. A slip submitted after the hold was made links to it, so that Salary
	Withholding can no longer be cancelled. Refused: a hold that also covers another month."""
	frappe.form_dict.pop("employees", None)  # as in `download_bank_file`: not into an Error Log
	doc = _open(month, *FILE_STATUSES)
	_refuse_while_renamed(doc)
	chosen = _chosen(employees)
	if free := chosen - set(_withheld(doc)):
		frappe.throw(
			_("Employees {0} have no pay of {1} on hold. Reload the page and choose again.").format(
				", ".join(sorted(free)), _month_text(doc.name)
			),
			VetHrmError,
		)
	holds, wider = _holds(doc, chosen, for_update=True)
	_refuse_wider(doc, wider)
	_release(doc, chosen, holds)
	# Who was held is HR's alone: named on the Salary Withholding, only counted on the month, which more people read.
	for withholding in {hold.name: hold for hold, _cycle in holds}.values():
		withholding.add_comment(
			"Info",
			_("The salary hold of {0} was released by {1}.").format(
				_month_text(doc.name), frappe.session.user
			),
		)
	doc.add_comment(
		"Info",
		_("The salary hold of {0} employees was released by {1}.").format(len(chosen), frappe.session.user),
	)
	return {"released": len(chosen)}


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


def _recorded(doc) -> tuple[set[str], set[str]]:
	"""(who the recorded transfers paid, who a statement paid that is not submitted any more). A transfer by a Full and Final
	Statement counts only while that statement is submitted: asked at each read, so nothing has to follow its cancellation."""
	transfers = _payments(doc).get("transfers", [])
	named = [transfer["statement"] for transfer in transfers if "statement" in transfer]
	live = {None, *frappe.get_all(STATEMENT, {"name": ["in", named or [""]], "docstatus": 1}, pluck="name")}
	paid, undone = set(), set()
	for transfer in transfers:
		(paid if transfer.get("statement") in live else undone).update(transfer["employees"])
	return paid, undone


def unpaid(doc) -> list[str] | None:
	"""Who of the month is still to be paid: everybody with a slip of it, of any status, whom no recorded transfer paid
	(`_recorded`), unless the net pay of the submitted slip is zero or less. None for a paid month that recorded no
	transfers (marked before they were): nobody can say who was paid."""
	if doc.status in RECORD_STATUSES and "transfers" not in _payments(doc):
		return None
	paid, _undone = _recorded(doc)
	slipped = frappe.get_all(SLIP, rules.month_slips(doc.company, doc.month), pluck="employee")
	# As the bank file counts it: nothing to pay only when no submitted slip of the person is above zero. Asked of the
	# database, so that no frame here holds a net pay.
	submitted = {**rules.month_slips(doc.company, doc.month), "docstatus": 1}
	payable = frappe.get_all(SLIP, {**submitted, "net_pay": [">", 0]}, pluck="employee")
	nothing = set(frappe.get_all(SLIP, submitted, pluck="employee")) - set(payable)
	return sorted(set(slipped) - nothing - paid)


def raised_after_transfer(doc) -> list[str]:
	"""Who has a submitted slip of the month newer than the figures of the last recorded transfer that paid them (an
	amended or a second slip made since): the difference is paid to nobody, and `unpaid` does not list them."""
	sent = {}
	for transfer in _payments(doc).get("transfers", []):
		# Recorded on a later day than the payer says the money went: a slip made after that day was not in it. Only the day is
		# known, so a slip made between a transfer and its record of the same day is not named.
		at = get_datetime(
			transfer.get("as_of") or min(transfer["on"], f"{transfer['paid_on']} 23:59:59.999999")
		)
		for employee in transfer["employees"]:
			sent[employee] = max(at, sent.get(employee, at))
	paid, _undone = _recorded(doc)
	where = {
		**rules.month_slips(doc.company, doc.month),
		"docstatus": 1,
		"employee": ["in", [*paid] or [""]],
	}
	slips = frappe.get_all(SLIP, where, ["employee", "creation"])
	return sorted({slip.employee for slip in slips if slip.creation > sent[slip.employee]})


def still_to_pay(doc) -> dict[str, dict] | None:
	"""`unpaid`, each with the `reason` known now: "in_statement", "withheld", "slip_not_submitted", "no_bank" or "" for none.
	Who is on a statement stays listed when hrms calls it "Paid": any journal entry that names the statement does that, and
	the entry hrms drafts leaves the salary slips out. The payer records it (`record_statement_payment`); `statement` names the one
	submitted statement that would be recorded, for `BANK_ROLES` only. `statement_cancelled`: a statement recorded so was
	cancelled since, whatever the reason is now, and the money may have gone out. `account_changed`: `account_changes`."""
	if (people := unpaid(doc)) is None:
		return None
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": 1}
	statements, held = _on_statements(doc), set(_withheld(doc))
	# One statement can hold two slips of a person, after a merge.
	single = {
		employee: rows[0]["name"]
		for employee, rows in statements.items()
		if rows[0]["docstatus"] and len({row["name"] for row in rows}) == 1
	}
	named = single if set(BANK_ROLES) & set(frappe.get_roles()) else {}
	_paid, undone = _recorded(doc)
	submitted = set(frappe.get_all(SLIP, where, pluck="employee"))
	banked = set(frappe.get_all(BANK_DOCTYPE, {"employee": ["in", people or [""]]}, pluck="employee"))
	moved = account_changes.since_last_pay(people)
	reasons = {
		employee: "in_statement"
		if employee in statements
		else "withheld"
		if employee in held
		else "slip_not_submitted"
		if employee not in submitted
		else "no_bank"
		if employee not in banked
		else ""
		for employee in people
	}
	return {
		employee: {
			"reason": reason,
			# A statement is the reason shown before a hold: HR Manager still has to release it (`release_hold`).
			"withheld": employee in held,
			"statement": named.get(employee),
			"statement_cancelled": employee in undone,
			"account_changed": moved.get(employee),
		}
		for employee, reason in reasons.items()
	}


def waiting_file(doc) -> dict | None:
	"""The bank file that is not yet decided, with `changed`: who of it no longer has the slip the file was made from,
	as it was cancelled or amended since."""
	if not (file := _payments(doc).get("file")):
		return None
	where = {
		**rules.month_slips(doc.company, doc.month),
		"docstatus": 1,
		"employee": ["in", file["employees"]],
		"creation": ["<=", file["on"]],
	}
	same = set(frappe.get_all(SLIP, where, pluck="employee"))
	return {**file, "changed": sorted(set(file["employees"]) - same)}


def _payment_month(
	month: str, statuses: tuple = (rules.CONFIRMED,), for_update: bool = False, roles: tuple = PAYMENT_ROLES
):
	"""The month whose payment the session user may handle: `roles` only, for a month of a reviewed policy in one of the
	`statuses`."""
	frappe.only_for(roles)
	doc = frappe.get_doc(DOCTYPE, month, for_update=for_update)
	_refuse_unverified(doc)
	if doc.status not in statuses:
		frappe.throw(_("The bank file needs the month in {0}.").format(", ".join(statuses)))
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


def _bank_transfers(slips: list[dict], for_file: bool = False) -> tuple[list[dict], dict[str, list[str]]]:
	"""`bank_file.transfers` of the slips, with the bank records of today. `for_file`: the latest saved records, held until
	the file is recorded. A change is then in the file, or its time is after the file's (`account_changes`)."""
	fields = ["name", "employee", *BANK_FIELDS.values()]
	records = frappe.get_list(BANK_DOCTYPE, {"employee": ["in", [s.employee for s in slips]]}, fields)
	if for_file and records:
		names = [record.name for record in records]
		records = frappe.db.get_values(
			BANK_DOCTYPE, {"name": ["in", names]}, fields, as_dict=True, for_update=True
		)
	return bank_file.transfers(
		slips, [(r.employee, {part: r.get(field) for part, field in BANK_FIELDS.items()}) for r in records]
	)


def _transfers(doc, slips: list[dict], for_file: bool = False) -> tuple[list[dict], dict[str, list[str]]]:
	"""The rows of the payment file and the problems of the submitted slips of a month, with the bank records of today. A
	withheld pay has no row, nor has one that a Full and Final Statement holds."""
	left_out = {"withheld": _withheld(doc), "in_statement": _in_statement(doc)}
	without = {employee for ids in left_out.values() for employee in ids}
	rows, problems = _bank_transfers([slip for slip in slips if slip.employee not in without], for_file)
	return rows, problems | {reason: ids for reason, ids in left_out.items() if ids}


def bank_rows(doc) -> tuple[list[dict], dict[str, list[str]]]:
	"""The rows of the payment file and the problems, from the submitted slips and the bank records. The session user
	reads the bank level of the bank DocType."""
	_refuse_unpayable(doc)
	return _transfers(doc, _submitted(doc), for_file=True)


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
	had_file = frappe.db.get_value(DOCTYPE, month_before, "status") in FILE_STATUSES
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
	moved = account_changes.since_last_pay({row[bank_file.COLUMNS[0]] for row in rows})
	found |= {
		"account_changed": sorted(moved),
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
			stepper.item(
				reason,
				[
					{"id": e, "name": people[e].employee_name}
					| ({"account_changed": moved[e]} if reason == "account_changed" else {})
					for e in dict.fromkeys(ids)
				],
			)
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
	"""What to look at before `download_bank_file`, for `BANK_ROLES` and the same months: how many people the
	file pays (`people`, of the `with_slip` who have a submitted slip) and how much in all, beside the month before, who has
	no row until HR fixes it (`blockers`) and what needs no fix (`warnings`), each with the employee ids and names, and who changed a bank account when (`account_changes`). Never an
	account, a bank or the pay of one person as such: two totals can still give one person's pay by difference, so who may
	pay without being HR Manager compares only with a month that had a file for them. One Access Log row a read, which
	names both months, never cached."""
	doc = _payment_month(month, roles=BANK_ROLES)
	_refuse_unpayable(doc)
	before = previous_month(calendar.month_bounds(doc.month)[0])
	# Logged first: a read that cannot be audited does not happen, and no frame holds the amounts while another call fails.
	read = f"Bank file check, with the net pay of {before}"
	make_access_log(doctype=DOCTYPE, document=doc.name, file_type="json", method=read)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return without_values(lambda: _bank_check(doc, before), "the bank file check", DOCTYPE, doc.name)


def _bank_workbook(
	doc, named: set[str], chosen: set[str] | None, not_paid: set[str]
) -> tuple[bytes, list[str]]:
	"""(the file of `download_bank_file`, who it pays), with its Access Log row: nothing of it is read outside this
	function. `chosen` is None for the file of the month."""
	if chosen is None:
		rows, problems = bank_rows(doc)
		withheld = problems.get("withheld", [])
		missing = {employee for ids in problems.values() for employee in ids}
		paid = {row[bank_file.COLUMNS[0]] for row in rows}
		# Whose slip was cancelled since the list was read has no slip to be a problem of.
		new, gone = (missing | _staff_ids(doc)) - paid - named, named & paid
		if new or gone:
			unnamed = _(
				"Employees {0} have no row in the bank file, and the list of people left out does not name them."
			)
			listed = _("Employees {0} are on the list of people left out, but no longer belong on it.")
			told = [
				text.format(", ".join(sorted(ids))) for text, ids in ((unnamed, new), (listed, gone)) if ids
			]
			frappe.throw(" ".join([*told, _("Look at the list again, then download the file.")]), VetHrmError)
		if not rows:
			frappe.throw(
				_(
					"The bank file of {0} has nothing to transfer yet. Complete the bank accounts or lift the salary withholding, then try again."
				).format(_month_text(doc.name)),
				VetHrmError,
			)
		what = ", with people left out" if missing.difference(withheld) else ""
		what += ", without withheld pay" if withheld else ""
	else:
		_refuse_unpayable(doc)
		_check_payable(doc, chosen, not_paid=not_paid)
		rows, _problems = _bank_transfers(
			[slip for slip in _submitted(doc) if slip.employee in chosen], for_file=True
		)
		if missing := chosen - {row[bank_file.COLUMNS[0]] for row in rows}:
			frappe.throw(
				_(
					"Employees {0} would have no row in the bank file. Check their bank account and their submitted slip, or leave them out."
				).format(", ".join(sorted(missing))),
				VetHrmError,
			)
		withheld, what = [], ", of people still to be paid"
	people = [row[bank_file.COLUMNS[0]] for row in rows]
	waiting = [employee for employee in unconfirmed(doc) if chosen is None or employee in chosen]
	content = bank_file.workbook_bytes(rows, waiting, withheld)
	make_access_log(
		doctype=DOCTYPE,
		document=doc.name,
		file_type="xlsx",
		method="Export bank file" + what + (", with unconfirmed slips" if waiting else ""),
	)
	return content, people


@frappe.whitelist(methods=["POST"])
def download_bank_file(
	month: str, left_out: str = "[]", employees: str = "[]", replaces: str = "", not_paid: str = "[]"
) -> None:
	"""The bank transfer sheet as an .xlsx, for the payroll payer only, kept in the payment record as the file that
	is not yet decided. While one is, another is refused unless `replaces` is its id, which says it was not sent to the
	bank. A POST: it writes, and no URL holds an employee id.

	A confirmed month has the file of the month. An employee without a complete bank record, with nothing to transfer,
	whose pay HR withholds or whose slip is on a Full and Final Statement has no row. `left_out` is the JSON list of the
	employee ids the reader was told have none (`blockers`, `no_slip`, `on_leave`, `withheld` and `in_statement` of
	`bank_file_check`): refused, with the ids, when somebody who works in the month has no row and is not on the list, or
	somebody on it has a row by now. A sheet of its own names the withheld pay.

	A paid or closed month has a file for the employees of the JSON list `employees` only, each of them still to be paid.
	A payer who is not also HR Manager is refused for somebody whose pay is withheld now (`release_hold`). For somebody a
	cancelled Full and Final Statement was recorded as paying, `not_paid` is the JSON list of those the payer confirms it
	did not pay. After the transfer: `record_transfer`."""
	# Frappe writes the form of a request into every Error Log: the ids of people must not be in it.
	for key in ("employees", "left_out", "not_paid"):
		frappe.form_dict.pop(key, None)
	doc = _payment_month(month, FILE_STATUSES, for_update=True)
	_refuse_while_renamed(doc)
	named, unpaid_by_statement = _ids(left_out), _ids(not_paid)
	chosen = _chosen(employees) if doc.status in RECORD_STATUSES else None
	payments = _payments(doc)
	if (opened := payments.get("file")) and replaces != opened["id"]:
		_throw_undecided(opened)

	def make() -> bytes:
		read_at = now()  # before the accounts are read
		content, people = _bank_workbook(doc, named, chosen, unpaid_by_statement)
		payments["file"] = {
			"id": frappe.generate_hash(length=10),
			"on": read_at,
			"by": frappe.session.user,
			"employees": sorted(set(people)),  # one row per slip
		}
		# In here: a write that fails must not leave the file, which holds the pay, in a frame of a traceback.
		_keep(doc, payments)
		return content

	content = without_values(make, "the bank file", DOCTYPE, doc.name)
	_send(content, f"bank-transfer-{doc.name}{'-remaining' if chosen else ''}.xlsx")


def _send(content: bytes, filename: str) -> None:
	frappe.local.response.update(
		type="download",
		filename=filename,
		filecontent=content,
		content_type=XLSX,
		display_content_as="attachment",
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"


# ---------------------------------------------------------------- who is still to be paid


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


def _statements(slips: list[str]) -> list[dict]:
	"""The `name` and `docstatus` of each Full and Final Statement, draft or submitted, that holds one of the slips, the
	`slip` and the `row` that names it: hrms puts a withheld slip into the statement of a leaver at its net pay, so it is paid there."""
	rows = frappe.get_all(
		STATEMENT_ROW,
		{
			"parenttype": STATEMENT,
			"reference_document_type": SLIP,
			"reference_document": ["in", slips or [""]],
		},
		["parent as name", "reference_document as slip", "name as row"],
	)
	# By the statement's own docstatus: discarding a draft leaves its rows as they were.
	live = {"name": ["in", [row.name for row in rows] or [""]], "docstatus": ["<", 2]}
	docstatus = dict(frappe.get_all(STATEMENT, live, ["name", "docstatus"], as_list=True))
	return [row | {"docstatus": docstatus[row.name]} for row in rows if row.name in docstatus]


def _on_statements(doc) -> dict[str, list[dict]]:
	"""employee -> the `_statements` that hold a slip of theirs of the month."""
	where = {**rules.month_slips(doc.company, doc.month), "docstatus": ["<", 2]}
	slips = dict(frappe.get_all(SLIP, where, ["name", "employee"], as_list=True))
	held = {}
	for statement in _statements([*slips]):
		held.setdefault(slips[statement["slip"]], []).append(statement)
	return held


def _in_statement(doc) -> list[str]:
	"""The employees of the month whose slip a Full and Final Statement holds."""
	return sorted(_on_statements(doc))


def _refuse_in_statement(doc, slips: list[str], sent: bool = False) -> None:
	"""Refuses a payment of slips that a Full and Final Statement holds. `sent`: the bank has paid them already, so it is the
	statement that must let go of them, submitted or not."""
	statements = _statements(slips)
	submitted = sorted({s["name"] for s in statements if s["docstatus"]})
	if submitted and not sent:
		frappe.throw(
			_(
				"Full and Final Statement {0} is submitted with a salary slip of {1} of a chosen employee, so the statement pays it. Choose again without them."
			).format(", ".join(submitted), _month_text(doc.name)),
			VetHrmError,
		)
	if statements:
		frappe.throw(
			_(
				"Full and Final Statement {0} holds a salary slip of {1} of an employee of this payment. Take the slip out of it or cancel it, then try again."
			).format(", ".join(sorted({s["name"] for s in statements})), _month_text(doc.name)),
			VetHrmError,
		)


def _paying_statements(doc, chosen: set[str]) -> dict[str, set[str]]:
	"""Full and Final Statement -> who of `chosen` it pays the month to. Refused: somebody with a submitted slip that is not on
	one submitted statement, the same for all their slips, and on no other, not even a draft, which would pay it again; or
	whose statement does not pay it: the row is a receivable, or its amount is not the net pay of the slip."""
	where = {**rules.month_slips(doc.company, doc.month), "employee": ["in", [*chosen]], "docstatus": 1}
	held = {slip.name: (slip.employee, []) for slip in frappe.get_all(SLIP, where, ["name", "employee"])}
	for statement in _statements([*held]):
		held[statement["slip"]][1].append(statement)
	paying, wrong = {}, set()
	for employee, statements in held.values():
		if [statement["docstatus"] for statement in statements] != [1] or (
			paying.setdefault(employee, statements[0]["name"]) != statements[0]["name"]
		):
			wrong.add(employee)
	if wrong:
		frappe.throw(
			_(
				"The salary slip of {1} of employees {0} is not on exactly one Full and Final Statement that is submitted. Submit the statement that paid it, take the slip out of any other or cancel that one, then try again."
			).format(", ".join(sorted(wrong)), _month_text(doc.name)),
			VetHrmError,
		)
	# Compared by the database, so that no frame here holds a net pay.
	row, slip = frappe.qb.DocType(STATEMENT_ROW), frappe.qb.DocType(SLIP)
	exact = set(
		frappe.qb.from_(row)
		.join(slip)
		.on(row.reference_document == slip.name)
		.where(row.name.isin([statements[0]["row"] for _employee, statements in held.values()]))
		.where(row.parentfield == "payables")
		.where(Abs(row.amount - slip.net_pay) < 0.01)
		.select(row.name)
		.run(pluck=True)
	)
	if odd := {employee for employee, statements in held.values() if statements[0]["row"] not in exact}:
		frappe.throw(
			_(
				"The Full and Final Statement of employees {0} does not pay their salary slip of {1}: the slip is not among the payables, or the amount differs from its net pay. Cancel the statement and correct it, then try again."
			).format(", ".join(sorted(odd)), _month_text(doc.name)),
			VetHrmError,
		)
	return {
		name: {employee for employee, by in paying.items() if by == name}
		for name in sorted({*paying.values()})
	}


def _holds(doc, people: set[str], for_update: bool = False) -> tuple[list[tuple], set[str]]:
	"""(Salary Withholding, cycle) of every hold on the pay of the month of `people`, and whose hold also covers days of
	another month: hrms releases a cycle whole, so such a one is not among the first."""
	start, end = calendar.month_bounds(doc.month)
	names = frappe.get_all(
		WITHHOLDING,
		{"employee": ["in", [*people]], "docstatus": 1, "from_date": ["<=", end], "to_date": [">=", start]},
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
		else:
			holds += [(withholding, cycle) for cycle in cycles]
	return holds, wider


def _check_payable(
	doc,
	chosen: set[str],
	sent: bool = False,
	by_statement: bool = False,
	not_paid: set[str] = frozenset(),
) -> list[tuple]:
	"""The holds to release once the `chosen` employees of a paid or closed month are paid. Refused: a month that does not
	say who was paid, an employee who is not still to be paid or has no submitted slip, a slip a Full and Final Statement
	pays, and a hold that reaches into another month, as hrms releases a cycle whole and so would release that month's pay
	too; for a payer who is not HR Manager, pay still withheld (`_refuse_held`). Asked before the file as well, so nobody is
	sent money that cannot be recorded. `sent`: the money has gone out and
	is being recorded, so the holds are locked. `by_statement`: a statement paid it (`_paying_statements`). Somebody whose
	recorded statement was cancelled may have the money: the payer names them in `not_paid` to confirm they were not paid."""
	if (people := unpaid(doc)) is None:
		frappe.throw(
			_(
				"{0} was marked as paid before ERP recorded who was paid, so nobody can be paid from here. Ask the administrator."
			).format(_month_text(doc.name)),
			VetHrmError,
		)
	if not_owed := chosen - set(people):
		frappe.throw(
			_("Employees {0} have no pay of {1} left to pay. Reload the page and choose again.").format(
				", ".join(sorted(not_owed)), _month_text(doc.name)
			),
			VetHrmError,
		)
	where = {**rules.month_slips(doc.company, doc.month), "employee": ["in", [*chosen]], "docstatus": 1}
	slips = frappe.get_all(SLIP, where, ["name", "employee"])
	# A slip cancelled to be corrected: recorded as paid now, its amended slip could never be paid.
	if unslipped := chosen - {slip.employee for slip in slips}:
		frappe.throw(
			_("Employees {0} have no submitted salary slip of {1}. Submit the slip, then try again.").format(
				", ".join(sorted(unslipped)), _month_text(doc.name)
			),
			VetHrmError,
		)
	_refuse_held(doc, chosen)
	if not by_statement:
		_refuse_in_statement(doc, [slip.name for slip in slips], sent)
		undone = chosen & _recorded(doc)[1]
		if undone - not_paid:
			frappe.throw(
				_(
					"The Full and Final Statement recorded as paying employees {0} was cancelled, so they may have the money already. Reload the page and check it. If it paid them, ask HR Manager to amend it, then record the payment on the new one. If not, confirm that they were not paid."
				).format(", ".join(sorted(undone - not_paid))),
				VetHrmError,
			)
	holds, wider = _holds(doc, chosen, for_update=sent)
	_refuse_wider(doc, wider)
	return holds


def _refuse_held(doc, people: set[str]) -> None:
	"""Lifting a hold is HR Manager's step (`release_hold`): a payer who is not HR Manager pays nobody whose pay is still
	withheld, by a file, a transfer, a statement or a sent file of `mark_paid`."""
	if HR_MANAGER not in frappe.get_roles() and (held := people & set(_withheld(doc))):
		frappe.throw(
			_(
				"Employees {0} have their pay withheld. HR Manager has to release the salary hold on the pay month screen first."
			).format(", ".join(sorted(held))),
			VetHrmError,
		)


def _refuse_wider(doc, wider: set[str]) -> None:
	"""`wider`: whose hold also covers another month (`_holds`)."""
	if wider:
		frappe.throw(
			_(
				"The salary withholding of employees {0} also covers days outside {1}. Cancel it, then try again. If pay of another month is still to be held, make a new withholding for that month."
			).format(", ".join(sorted(wider)), _month_text(doc.name)),
			VetHrmError,
		)


def _release(doc, people: set[str], holds: list[tuple]) -> None:
	"""Release the `holds` (`_holds`) as the bank entry of hrms would, and take the slips of `people` off "Withheld"."""
	for withholding, cycle in holds:
		cycle.db_set("is_salary_released", 1)
		withholding.set_status(update=True)
	# By month and person, not by cycle: the slip of a hold cancelled since must not stay "Withheld".
	where = {**rules.month_slips(doc.company, doc.month), "employee": ["in", [*people]]}
	frappe.db.set_value(SLIP, {**where, "docstatus": 1, "status": "Withheld"}, "status", "Submitted")


def _record(
	doc, payments: dict, people: set[str], day: str, holds: list[tuple], statement: str | None = None
) -> None:
	"""Keep in `payments` that `people` were transferred the pay of the month on `day`, by the Full and Final Statement
	`statement` if there is one, and no longer wait for them with the undecided file. Their `holds` are released as the bank
	entry of hrms would, and their slips leave "Withheld", so that no (other) statement pays them again. No ledger entry."""
	_release(doc, people, holds)
	entry = {"paid_on": day, "by": frappe.session.user, "on": now()}
	if statement:
		entry["statement"] = statement
	file = payments.pop("file", None)
	filed = people & set(file["employees"]) if file else set()
	# Money sent with a bank file has the figures of the day the file was made (`raised_after_transfer`): those it covers
	# are an entry of their own.
	groups = [(filed, {"as_of": file["on"]} if filed else {}), (people - filed, {})]
	payments["transfers"] = [
		*payments.get("transfers", []),
		*({**entry, "employees": sorted(group), **extra} for group, extra in groups if group),
	]
	if file:
		if left := [employee for employee in file["employees"] if employee not in people]:
			payments["file"] = file | {"employees": left}


def _paid_day(doc, paid_on: str) -> str:
	"""The day of a payment as the payer entered it: from the first day of the month to today."""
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
	return day.isoformat()


@frappe.whitelist(methods=["POST"])
def record_transfer(month: str, employees: str, paid_on: str, not_paid: str = "[]") -> dict:
	"""The payer has transferred, on `paid_on` (YYYY-MM-DD), the pay of a paid or closed month to the employees of the JSON list
	`employees`, each of them still to be paid, withheld or not (`_record`). The month's record is locked, so a second
	call finds nothing left to pay. `not_paid`: as in `download_bank_file`."""
	for key in ("employees", "not_paid"):  # as in `download_bank_file`: not into an Error Log
		frappe.form_dict.pop(key, None)
	doc = _open(month, *RECORD_STATUSES, roles=PAYMENT_ROLES)
	_refuse_while_renamed(doc)
	chosen = _chosen(employees)
	day = _paid_day(doc, paid_on)
	holds = _check_payable(doc, chosen, sent=True, not_paid=_ids(not_paid))
	if (
		confirmed := chosen & _recorded(doc)[1]
	):  # the payer's word that a cancelled statement had not paid them
		doc.add_comment(
			"Info",
			_("{0} confirmed that the cancelled Full and Final Statement had not paid {1} employees.").format(
				frappe.session.user, len(confirmed)
			),
		)
	payments = _payments(doc)
	_record(doc, payments, chosen, day, holds)
	_keep(doc, payments)
	return {"recorded": len(chosen)}


@frappe.whitelist(methods=["POST"])
def record_statement_payment(month: str, employees: str, paid_on: str, statements: str) -> dict:
	"""The payer says that the submitted Full and Final Statement of each employee of the JSON list `employees` paid their slip of a
	paid or closed month on `paid_on` (YYYY-MM-DD): kept as `record_transfer` keeps a transfer, with the statement.
	`statements` is the JSON list of the statements the page named. It cannot be read from hrms (`still_to_pay`). Refused while the undecided bank file has one of them, as it may have paid them too.
	Once the statement is cancelled the person is still to be paid again (`_recorded`)."""
	frappe.form_dict.pop("employees", None)  # as in `download_bank_file`: not into an Error Log
	doc = _open(month, *RECORD_STATUSES, roles=PAYMENT_ROLES)
	_refuse_while_renamed(doc)
	chosen = _chosen(employees)
	day = _paid_day(doc, paid_on)
	holds = _check_payable(doc, chosen, sent=True, by_statement=True)
	paying = _paying_statements(doc, chosen)
	if _ids(statements) != {*paying}:
		frappe.throw(
			_(
				"The Full and Final Statements of the chosen employees changed since this page was read. Reload the page and look again."
			),
			VetHrmError,
		)
	payments = _payments(doc)
	if (opened := payments.get("file")) and chosen & set(opened["employees"]):
		_throw_undecided(opened)
	for statement, people in paying.items():
		theirs = [hold for hold in holds if hold[0].employee in people]
		_record(doc, payments, people, day, theirs, statement)
	_keep(doc, payments)
	return {"recorded": len(chosen)}


@frappe.whitelist(methods=["POST"])
def file_not_sent(month: str, file: str) -> None:
	"""The payer says that the bank file `file` of a paid or closed month, the one not yet decided, was not sent to the bank: it is
	dropped without another in its place, and its people stay listed as still to be paid. A confirmed month says so in
	`mark_paid`."""
	doc = _open(month, *RECORD_STATUSES, roles=PAYMENT_ROLES)
	if opened := _file_read(doc, file):
		payments = _payments(doc)
		payments.pop("file")
		_keep(doc, payments)
		doc.add_comment(
			"Info",
			_("The bank file made on {0} by {1} was not sent to the bank, says {2}.").format(
				format_datetime(opened["on"], "dd/MM/yyyy HH:mm"), opened["by"], frappe.session.user
			),
		)
