"""The reads and the one write of the pay-run screens of the HR space (the stepper "Kỳ lương", the sheet "Bảng lương" and
the statutory rules), beside the steps of `payroll.run`, which the screen calls itself: this module adds no pay logic.

- `month_steps` (the pay roles that may read the month): the eight steps of a month, what blocks the open one and what only warns, the
  milestone dates and the steps HR Manager may start (and `mark_paid` for the payroll payer). Counts, employee ids and names and, for HR, days of leave; never an amount.
- `sheet` (the roles that read pay, `SALARY_ROLES`): the month's slips with their lines, in the fields of `payroll.sheet`.
  One Access Log row a read; the answer is not cached.
- `statutory_rules` (the pay roles): the rows of `payroll.statutory`.
- `set_milestones`, `create_month` (HR Manager).
"""

import json

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.utils import getdate, nowdate

from vet_hrm import leave_payout, vn_payroll
from vet_hrm.attendance import board, calendar, workday
from vet_hrm.errors import VetHrmError, safe_error, without_values
from vet_hrm.notice_rules import previous_month
from vet_hrm.patches.payroll_structure import covered_companies
from vet_hrm.payroll import month as rules
from vet_hrm.payroll import run, sheet, statutory, stepper
from vet_hrm.requests import approval
from vet_hrm.workspace import PAY_ROLES

DOCTYPE, SLIP, DETAIL, BANK = run.DOCTYPE, run.SLIP, "Salary Detail", run.BANK_DOCTYPE
# Who reads the pay screens and the pay of a month: HR, the board and accounting (payroll readers and the payer). The ledger's own role
# (`ledger_totals.LEDGER_ROLE`) is not here: it reads totals only.
SALARY_ROLES = PAY_ROLES
SLIP_FIELDS = (
	"name",
	"employee",
	"employee_name",
	"department",
	"docstatus",
	"gross_pay",
	"total_deduction",
	"net_pay",
	"custom_vn_paid_days",
	"custom_vn_insured",
	"custom_vn_dependants",
)


def _month(month: str, permission: str = "read"):
	"""The month's record for a person who may read it."""
	try:
		calendar.month_bounds(month)
	except ValueError:
		raise VetHrmError(_("Choose a month from the list, then try again.")) from None
	doc = frappe.get_doc(DOCTYPE, month)
	doc.check_permission(permission)
	return doc


def slip_filters(doc) -> dict:
	"""The slips of a month, not cancelled."""
	return {**rules.month_slips(doc.company, doc.month), "docstatus": ["<", 2]}


def _people(ids) -> list[dict]:
	"""The employees as rows a problem opens: the id and the name."""
	names = dict(
		frappe.get_all(
			"Employee", {"name": ["in", list(ids) or [""]]}, ["name", "employee_name"], as_list=True
		)
	)
	return [{"id": employee, "name": names.get(employee) or employee} for employee in sorted(ids)]


def _unpaid(doc) -> list[dict] | None:
	facts = without_values(lambda: run.still_to_pay(doc), "the people still to be paid", DOCTYPE, doc.name)
	if facts is None:
		return None
	return [{**person, **facts[person["id"]]} for person in _people(facts)]


def _problems(by_reason: dict[str, list[str]]) -> list[dict]:
	return [stepper.item(reason, _people(ids)) for reason, ids in sorted(by_reason.items()) if ids]


def _report(doc) -> dict:
	try:
		report = json.loads(doc.report or "{}")
	except ValueError:
		return {}
	return report if isinstance(report, dict) else {}


def _reported(doc) -> dict[str, list[str]]:
	"""The problems the last step wrote to the month's report (reason -> employee ids)."""
	problems = _report(doc).get("problems") or {}
	return {reason: ids for reason, ids in problems.items() if isinstance(ids, list)}


def _policy_problem(doc) -> list[dict]:
	try:
		rules.require_verified(doc.month)
		if doc.company not in covered_companies():
			raise vn_payroll.UnverifiedPayrollPolicy("Company is not enrolled in reviewed payroll scope.")
	except vn_payroll.UnverifiedPayrollPolicy:
		return [stepper.item("policy_unverified", [{"id": doc.name, "name": doc.month}])]
	return []


def _holiday_problems(doc) -> list[dict]:
	"""What the lock of the workdays refuses the month for: each company without a Holiday List for it, and the employees
	whose own list does not cover it."""
	found = workday.holiday_problems(doc.month)
	companies = [{"id": name, "name": name} for name in found.pop("holiday_list_missing", [])]
	problems = [stepper.item("holiday_list_missing", companies)] if companies else []
	return problems + _problems(found)


def _leavers_with_leave(doc) -> list[dict]:
	"""Who leaves in the month with annual leave not taken by the last day, and how many days: the employer pays them
	(Labour Code 2019, article 113.3). Told to HR only, who read the leave balances, of the people the user may read, and
	until the month is paid: ERP does not know whether the pay of the month covered the days."""
	paid = doc.status in (rules.PAID, rules.CLOSED) or rules.is_past(doc.month)
	if paid or not workday.HR_ROLES & set(frappe.get_roles()):
		return []
	days = {}
	for person in frappe.get_list(
		"Employee",
		filters={"company": doc.company, "relieving_date": ["between", calendar.month_bounds(doc.month)]},
		fields=["name", "relieving_date"],
		limit_page_length=0,
	):
		if (left := leave_payout.left_on(person.name, person.relieving_date)) > 0:
			days[person.name] = left
	rows = [{**person, "days": days[person["id"]]} for person in _people(days)]
	return [stepper.item("leaver_with_leave_left", rows)] if rows else []


def _unfinished_requests(month: str) -> dict[str, list[str]]:
	"""What the attendance board and the HR home warn of, asked before the workdays are locked: approved leave HR has not
	submitted (the workdays do not count it) and requests of the month still waiting. For HR only."""
	start, end = calendar.month_bounds(month)
	leaves = [
		leave["name"]
		for leave in approval.leave_awaiting_submit()
		if leave["from_date"] <= end and leave["to_date"] >= start
	]
	return {
		"leave_not_submitted": list(
			set(frappe.get_all("Leave Application", {"name": ["in", leaves or [""]]}, pluck="employee"))
		),
		"requests_waiting": list({row["employee"] for row in board._pending([month])[month]}),
	}


def _blockers(doc) -> tuple[list[dict], list[dict]]:
	"""(what stops the next step of the month, what the run only lists) for the month's status."""
	status, blockers, warnings = doc.status, [], _reported(doc)
	if status in (rules.DRAFT, rules.LOCKED, rules.INPUTS):
		blockers += _policy_problem(doc)
	if status == rules.DRAFT:
		blockers += _holiday_problems(doc)
		blocked = frappe.get_all(run.WORKDAY, {"month": doc.month, "blocked": 1}, pluck="employee")
		blockers += _problems({"workday_blocked": blocked})
		# Before the workdays are locked: their holidays are not paid until HR files the leave with its dates.
		# The profile's status is HR's to read, not the other readers' of pay.
		if workday.HR_ROLES & set(frappe.get_roles()):
			warnings["maternity_without_leave"] = workday.maternity_without_leave(doc.month, doc.company)
			warnings |= _unfinished_requests(doc.month)
	if status in (rules.LOCKED, rules.INPUTS):
		staff, found = run._staff(doc)
		warnings |= found
		if status == rules.LOCKED:
			start, end = calendar.month_bounds(doc.month)
			foreign = {r.employee for r in run._owned_rows(doc, start, end) if not run._is_mine(doc, r)}
			blockers += _problems({"inputs_entered_outside_the_run": list(foreign)})
		else:
			open_days = [
				p.employee for p in staff if not (p.workday and p.workday.locked and not p.workday.blocked)
			]
			blockers += _problems({"workday_not_locked": open_days})
	if status in (rules.DRAFTED, rules.PUBLISHED) and not run._slip_counts(doc)["draft"]:
		blockers.append(stepper.item("no_draft_slips", [{"id": doc.name, "name": doc.month}]))
	if status in (rules.INPUTS, rules.DRAFTED, rules.PUBLISHED, rules.CONFIRMED):
		warnings |= run.late_approvals(doc)
	if status in (rules.DRAFTED, rules.PUBLISHED):
		warnings["workday_changed"] = run.changed_workdays(doc)
	if status == rules.CONFIRMED:
		blockers += _problems({"workday_changed": run.changed_workdays(doc)})
		drafts = frappe.get_all(SLIP, {**slip_filters(doc), "docstatus": 0}, pluck="employee")
		slipped = frappe.get_all(SLIP, slip_filters(doc), pluck="employee")
		banked = set(frappe.get_all(BANK, {"employee": ["in", slipped or [""]]}, pluck="employee"))
		blockers += _problems({"slips_not_submitted": drafts})
		# No bank record stops no step (the bank file lists them and may skip them): it is only reported.
		warnings["no_bank_account"] = [e for e in slipped if e not in banked]
	return blockers, _problems(warnings) + _leavers_with_leave(doc)


@frappe.whitelist(methods=["GET"])
def month_steps(month: str) -> dict:
	"""The stepper of one month: the eight steps, the blockers of the open one, the warnings of the last step, the four
	milestone dates, the number of slips, the run steps the reader may start now (`mark_paid` for `run.PAYMENT_ROLES` once
	no slip is a draft, the others for HR Manager: `submit_slips` while a slip is a draft, `back_to_inputs` until one is
	submitted), whether the reader may have the payment file (`run.download_bank_file`), and, for
	`run.BANK_ROLES` from `Confirmed` on, the file that is not yet decided (`run.waiting_file`) and who is still to be paid
	with the reason known now (`run.still_to_pay`; null for a paid month that did not record who was)."""
	frappe.only_for(PAY_ROLES)
	doc = _month(month)
	try:
		blockers, warnings = _blockers(doc)
	except Exception as error:
		# `_blockers` reads the staff with their pay: no traceback of it, logged with its locals, may carry an amount.
		raise safe_error(error, DOCTYPE, month) from None
	slips = frappe.db.count(SLIP, slip_filters(doc))
	roles = frappe.get_roles()
	can_run = run.HR_MANAGER in roles
	can_pay = bool(set(run.PAYMENT_ROLES) & set(roles))
	# Names of who was not paid: for who pays them and who keeps their accounts only.
	follows = doc.status in run.FILE_STATUSES and bool(set(run.BANK_ROLES) & set(roles))
	if follows and doc.status in run.RECORD_STATUSES:
		warnings += _problems({"slip_after_transfer": run.raised_after_transfer(doc)})
	dates = {key: doc.get(key) and getdate(doc.get(key)) for key, _step in stepper.MILESTONES}
	# `mark_paid` refuses a month with a draft slip.
	can_mark = can_pay and all(problem["code"] != "slips_not_submitted" for problem in blockers)
	counts = run._slip_counts(doc)
	may_start = {
		"mark_paid": can_mark and bool(counts["submitted"]),
		"submit_slips": can_run and bool(counts["draft"]),
		"back_to_inputs": can_run and not counts["submitted"],
	}
	return {
		"month": doc.month,
		"status": doc.status,
		"parallel": int(doc.parallel),
		"company": doc.company,
		"slips": slips,
		"steps": stepper.steps(doc.status, blockers),
		"warnings": warnings,
		"failed": _report(doc).get("failed"),
		"milestones": [
			{**m, "date": m["date"].isoformat() if m["date"] else None}
			for m in stepper.milestones(dates, doc.status, getdate(nowdate()))
		],
		"can_run": can_run,
		"actions": [step for step in stepper.ACTIONS.get(doc.status, ()) if may_start.get(step, can_run)],
		"can_download_bank_file": follows and can_pay,
		"unpaid": _unpaid(doc) if follows else [],
		"file": run.waiting_file(doc) if follows else None,
	}


@frappe.whitelist(methods=["POST"])
def set_milestones(
	month: str,
	workday_notice_on: str = "",
	payslip_notice_on: str = "",
	cutoff_on: str = "",
	pay_on: str = "",
) -> dict:
	"""Set the four milestone dates of a month (an empty one clears it). HR Manager only."""
	frappe.only_for(run.HR_MANAGER)
	doc = _month(month, "write")
	values = {
		"workday_notice_on": workday_notice_on,
		"payslip_notice_on": payslip_notice_on,
		"cutoff_on": cutoff_on,
		"pay_on": pay_on,
	}
	for key, value in values.items():
		doc.set(key, getdate(value) if value else None)
	doc.save()
	return {key: doc.get(key) and getdate(doc.get(key)).isoformat() for key in values}


@frappe.whitelist(methods=["POST"])
def create_month(month: str, company: str = "") -> dict:
	"""Make the payroll month `month` (empty, in Draft) for `company`, or for the one company payroll runs for. HR Manager
	only; the month's own validation refuses a month no reviewed policy covers."""
	frappe.only_for(run.HR_MANAGER)
	try:
		calendar.month_bounds(month)
	except ValueError:
		raise VetHrmError(_("Choose a month from the list, then try again.")) from None
	covered = list(covered_companies())
	company = company or (covered[0] if len(covered) == 1 else "")
	if not company:
		frappe.throw(_("Say the company the month is made for."))
	doc = frappe.get_doc({"doctype": DOCTYPE, "month": month, "company": company}).insert()
	return {"month": doc.month}


# ---------------------------------------------------------------- the sheet


def _sheet(month: str) -> dict:
	"""The sheet of a month and the change of each net pay from the submitted slips of the month before, with the people who
	had one then and have none now (`missing`); the only frames that hold its amounts. Read without the permission rules of
	the slips and the pay DocTypes: the caller passed `only_for(SALARY_ROLES)` and gets the fields of `payroll.sheet` only."""
	doc = frappe.get_doc(DOCTYPE, month)
	start, end = calendar.month_bounds(month)
	slips = frappe.get_all(SLIP, slip_filters(doc), list(SLIP_FIELDS), order_by="employee_name, name")
	names, ids = [s.name for s in slips], [s.employee for s in slips]
	lines: dict[str, list[dict]] = {name: [] for name in names}
	for detail in frappe.get_all(
		DETAIL,
		{"parenttype": SLIP, "parent": ["in", names or [""]]},
		["parent", "parentfield", "abbr", "salary_component", "amount"],
		order_by="parent, idx",
	):
		lines[detail.parent].append(sheet.line(detail))
	now = sheet.net_by_person(slips)
	before = sheet.net_by_person(
		frappe.get_all(
			SLIP,
			{**rules.month_slips(doc.company, previous_month(start)), "docstatus": 1},
			["employee", "net_pay"],
		)
	)
	people = {
		p.name: p
		for p in frappe.get_all(
			"Employee",
			{"name": ["in", [*{*ids, *before}] or [""]]},
			["name", "date_of_joining", "relieving_date", "status", "custom_misa_code"],
		)
	}
	flags = run.slip_flags(people, start, end)
	rows = [
		sheet.row(slip, lines[slip.name], flags[slip.employee], before.get(slip.employee), now[slip.employee])
		for slip in slips
	]
	# Before the slips of the month are made everyone would be missing.
	missing = [e for e in before if now and e not in now and sheet.employed_through(people[e], end)]
	return {
		"month": month,
		"status": doc.status,
		"rows": rows,
		"totals": sheet.totals(rows),
		"missing": _people(missing),
	}


@frappe.whitelist(methods=["GET"])
def sheet_of(month: str) -> dict:
	"""The month's slips with their lines in groups, the totals, the flags of the unusual ones and the comparison with the
	month before. Only the roles of `SALARY_ROLES` (checked before any pay is read), one Access Log row a read, which names
	both months, never cached."""
	frappe.only_for(SALARY_ROLES)
	try:
		start, _end = calendar.month_bounds(month)
	except ValueError:
		raise VetHrmError(_("Choose a month from the list, then try again.")) from None
	if not frappe.db.exists(DOCTYPE, month):
		frappe.throw(_("{0} {1} does not exist.").format(DOCTYPE, month), frappe.DoesNotExistError)
	# Logged first: a read that cannot be audited does not happen, and no frame holds the amounts while another call fails.
	read = f"Payroll sheet read, with the net pay of {previous_month(start)}"
	make_access_log(doctype=DOCTYPE, document=month, file_type="json", method=read)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return without_values(lambda: _sheet(month), "the payroll sheet", DOCTYPE, month)


@frappe.whitelist(methods=["GET"])
def statutory_rules() -> list[dict]:
	"""The dated statutory rows payroll runs on, each with its legal source."""
	frappe.only_for(PAY_ROLES)
	return statutory.rows()
