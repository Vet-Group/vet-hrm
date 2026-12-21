"""The payroll of 2026 beside the Base (owner decision 2026-12-21): for each month of 2026 ERP holds submitted Salary Slips
made by its own rules from its own data, flagged as paid through Lark. The Base pays the staff; the slips are a draft to
reconcile with it in 2027, and `VET Lark Payslip` is the other side of the comparison.

    bench --site <site> execute vet_hrm.payroll.parallel.run \\
        --kwargs '{"months": ["2026-01", "2026-02"], "apply": 0, "confirm": "<site>"}'
    bench --site <site> execute vet_hrm.payroll.parallel.clear_rehearsal --kwargs '{"confirm": "<site>"}'

- It is the run of `payroll.run` (workdays locked, inputs prepared, slips made) with the policies of 2026 turned on
  (`vn_payroll.past_policies`): only this module does, so a form or a request never makes a slip of 2026. The slips are
  submitted at once with no Payroll Entry: no accrual Journal Entry, GL Entry or Payment Entry, no notification, ToDo or
  e-mail, no bank file and no MISA export. The month ends as `Closed by Lark`.
- A dry-run is the default: the months are made and compared in one transaction, then rolled back. `apply=1` keeps them
  (bench commits after the call) and needs site config `vet_hrm_payroll_parallel_allowed`, a clean
  `vet_hrm.access.inventory` of the same day and `confirm` = the site name. A month run again has its slips of this run
  cancelled and made again; nothing else is touched. Both entries take one lock: a second run at the same time fails (`clear_rehearsal` also takes the rehearsal's own).
- The report holds counts, months, line names and employee ids, never an amount or a name: per month the slips, the
  problems of the run and the difference with the Base (`lark`), which is also kept in the month's report.
- `clear_rehearsal` deletes the records of the rehearsal (`payroll.rehearsal`) once every month it covers has its slips.
"""

import json
from collections import defaultdict

import frappe
from frappe.utils import cint, nowdate
from frappe.utils.synchronization import filelock

from vet_hrm import access, vn_payroll
from vet_hrm import access_fields as A
from vet_hrm.attendance import calendar
from vet_hrm.errors import VetHrmError, safe_error
from vet_hrm.patches.payroll_structure import covered_companies
from vet_hrm.payroll import month as rules
from vet_hrm.payroll import rehearsal
from vet_hrm.payroll import rehearsal_rules as R
from vet_hrm.payroll import run as payroll_run

DOCTYPE, SLIP, SSA = payroll_run.DOCTYPE, payroll_run.SLIP, payroll_run.ASSIGNMENT
FLAG = "vet_hrm_payroll_parallel_allowed"
LOCK = "vet_hrm_payroll_parallel"
NO_ERP_SLIP = "no_erp_slip"


def _flag_problems() -> list[str]:
	return [] if frappe.conf.get(FLAG) or frappe.in_test else [f"site config {FLAG} is not set"]


def _company(company: str | None) -> str:
	covered = covered_companies()
	company = company or (covered[0] if len(covered) == 1 else None)
	if company not in covered:
		raise frappe.ValidationError(
			"company must be one of the companies of config vet_hrm_payroll_companies"
		)
	return company


def _erp_lines(slips: list) -> dict[str, dict[str, float]]:
	"""slip -> {abbr: amount} of its earnings and deductions, a repeated abbreviation added up."""
	lines = defaultdict(lambda: defaultdict(float))
	for row in frappe.get_all(
		"Salary Detail",
		{
			"parent": ["in", [s.name for s in slips] or [""]],
			"parenttype": SLIP,
			"parentfield": ["in", ["earnings", "deductions"]],
		},
		["parent", "abbr", "amount"],
	):
		lines[row.parent][row.abbr] += row.amount or 0
	return lines


def _compare(month: str, company: str) -> dict:
	"""The submitted slips of the run for `month` against the Base's payslips of it: who differs on which line."""
	start, end = calendar.month_bounds(month)
	slips = frappe.get_all(
		SLIP,
		{"custom_vn_payroll_month": month, "custom_vn_paid_via_lark": 1, "docstatus": 1, "company": company},
		["name", "employee", "gross_pay"],
		order_by="employee",
	)
	payslips = frappe.get_all(
		A.PAYSLIP, {"month": start}, ["name", "employee", "ls_key"], order_by="employee"
	)
	lark = {}
	for row in frappe.get_all(
		A.PAYSLIP_LINE,
		{"parenttype": A.PAYSLIP, "parent": ["in", [p.name for p in payslips] or [""]]},
		["parent", "source", "line", "value"],
	):
		lark.setdefault(row.parent, {})[row.source, row.line] = row.value
	history = defaultdict(list)
	for row in frappe.get_all(
		SSA,
		{
			"employee": ["in", [p.employee for p in payslips] or [""]],
			"docstatus": 1,
			"from_date": ["<=", end],
		},
		["employee", "from_date", "custom_lark_legacy_key"],
		order_by="from_date desc",
	):
		history[row.employee].append(row)
	erp = _erp_lines(slips)
	by_employee = {s.employee: s for s in slips}
	summary = {
		"slips": len(slips),
		"lark_payslips": len(payslips),
		"compared": 0,
		"skipped": {},
		"erp_only": sorted(set(by_employee) - {p.employee for p in payslips}),
		"differing": 0,
		"lines": {},
	}
	for payslip in payslips:
		lines, slip, rows = (
			lark.get(payslip.name, {}),
			by_employee.get(payslip.employee),
			history[payslip.employee],
		)
		# The salary row in force at the start of the month, or for a joiner the first one, which starts inside it.
		current = next((r for r in rows if r.from_date <= start), rows[-1] if rows else None)
		reason = None
		if R.split_month(lines):
			reason = (
				"split_month"  # two salary rows in the Base's month: ERP makes no slip, HR settles it by hand
			)
		elif slip is None:
			reason = NO_ERP_SLIP
		elif payslip.ls_key and current and current.custom_lark_legacy_key not in (None, "", payslip.ls_key):
			reason = (
				"other_salary_row"  # the Base paid the month on another salary row than the one ERP found
			)
		if reason:
			summary["skipped"].setdefault(reason, []).append(payslip.employee)
			continue
		summary["compared"] += 1
		differing = [
			row["line"]
			for row in R.compare_slip(lines, erp[slip.name], slip.gross_pay or 0)
			if row["differs"]
		]
		summary["differing"] += bool(differing)
		for name in differing:
			summary["lines"].setdefault(name, []).append(payslip.employee)
	return summary


def _month(month: str, company: str) -> dict:
	"""Make the slips of `month` (again, when it was run before) and compare them with the Base."""
	if not frappe.db.exists(DOCTYPE, month):
		frappe.get_doc({"doctype": DOCTYPE, "month": month, "company": company}).insert(
			ignore_permissions=True
		)
	status, month_company = frappe.db.get_value(DOCTYPE, month, ["status", "company"])
	if month_company != company:
		raise VetHrmError(f"{DOCTYPE} {month} belongs to another company")
	if status == rules.LARK_CLOSED:
		payroll_run.reopen(month)
		status = rules.LOCKED
	if status == rules.DRAFT:
		payroll_run.lock_workdays(month)
	elif status not in (rules.LOCKED, rules.INPUTS):
		raise VetHrmError(
			f"{DOCTYPE} {month} is in status {status}: the run of 2026 needs it new or closed by Lark"
		)
	payroll_run.prepare_inputs(month)
	payroll_run.draft_slips(month)
	report = json.loads(frappe.db.get_value(DOCTYPE, month, "report"))
	report["lark"] = _compare(month, company)
	# Direct write: the month is closed and its report is a counted summary, which `validate` guards for the steps only.
	frappe.db.set_value(DOCTYPE, month, "report", json.dumps(report, ensure_ascii=False, sort_keys=True))
	return report


def run(
	months: list[str] | str, apply: int = 0, confirm: str | None = None, company: str | None = None
) -> dict:
	"""Make the slips of `months` (`YYYY-MM` of 2026, a list or its JSON) and compare them; a dry-run unless `apply`."""
	months = json.loads(months) if isinstance(months, str) else months
	if (
		not months
		or not isinstance(months, list)
		or any(not R.MONTH.fullmatch(str(m)) or not rules.is_past(str(m)) for m in months)
	):
		raise frappe.ValidationError("months must be a list of months of 2026 as YYYY-MM")
	rehearsal._check(confirm)
	apply = bool(cint(apply))
	problems = _flag_problems()
	if access.clean_on() != nowdate():
		problems.append("the access inventory is not clean today: run vet_hrm.access.inventory")
	if apply and problems:
		raise frappe.ValidationError("Payroll parallel run refused: " + "; ".join(problems))
	company = _company(company)
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"apply_problems": problems,
		"months": {},
	}
	failure = None
	with filelock(LOCK, timeout=0), vn_payroll.past_policies():
		try:
			for month in sorted(set(months)):
				report["months"][month] = _month(month, company)
		except Exception as error:
			frappe.db.rollback()
			# A database error quotes the row it refused: only its class leaves here, raised outside this block so
			# the original is neither a frame local nor the context of what is raised.
			failure = error if isinstance(error, VetHrmError) else safe_error(error, DOCTYPE, "parallel run")
			del error
		if failure is not None:
			raise failure from None
		if not apply:
			frappe.db.rollback()
	print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
	return report


def clear_rehearsal(confirm: str | None = None) -> dict:
	"""Delete every rehearsal record (bench commits after the call), once each month it covers is `Closed by Lark` with
	submitted slips of the run: they replace it. Refused with the months that are not."""
	rehearsal._check(confirm)
	with filelock(LOCK, timeout=0):
		covered = {row.month.strftime("%Y-%m") for row in frappe.get_all(A.REHEARSAL, fields=["month"])}
		made = {
			month
			for month in covered
			if frappe.db.get_value(DOCTYPE, month, "status") == rules.LARK_CLOSED
			and frappe.db.exists(
				SLIP, {"custom_vn_payroll_month": month, "custom_vn_paid_via_lark": 1, "docstatus": 1}
			)
		}
		if missing := sorted(covered - made):
			raise frappe.ValidationError(
				"Rehearsal clear refused: no slips of the parallel run yet for " + ", ".join(missing)
			)
		return rehearsal.clear(confirm)
