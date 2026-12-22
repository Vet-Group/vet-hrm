"""The payroll rehearsal of 2026 (owner decision 2026-12-20): for every closed Lark month (`VET Lark Payslip`) of the
months asked, ERP recomputes the employee's month with its own rules (`payroll.rehearsal_rules`) and stores the
side-by-side comparison as one `VET Payroll Rehearsal` per employee and month, for HR to see where ERP and the Base
differ before ERP runs real payroll.

    bench --site <site> execute vet_hrm.payroll.rehearsal.run \\
        --kwargs '{"months": ["2026-01", "2026-02"], "apply": 0, "confirm": "<site>"}'
    bench --site <site> execute vet_hrm.payroll.rehearsal.clear --kwargs '{"confirm": "<site>"}'

- A dry-run is the default: the months are computed and written in one transaction, then rolled back, and the report
  lists what an apply would still need (`apply_problems`). `apply=1` keeps them (bench commits after the call) and needs
  site config `vet_hrm_payroll_rehearsal_allowed` and a clean `vet_hrm.access.inventory` of the same day. A month run
  again replaces its records. `clear` deletes every rehearsal record and needs the same site config. Both take one lock: a
  second run at the same time fails at once.
- Writes nothing but `VET Payroll Rehearsal`: no Salary Slip, Additional Salary, Payroll Entry, ledger entry, `VET
  Payroll Month` status, bank file or MISA export, and no ToDo, notification or e-mail.
- Output: counts, months and line names only, never an amount, a name or an account.
"""

import json

import frappe
from frappe.utils import cint, getdate, nowdate
from frappe.utils.synchronization import filelock

from vet_hrm import access
from vet_hrm import access_fields as A
from vet_hrm.attendance import calendar
from vet_hrm.errors import safe_error
from vet_hrm.payroll import dependants_run
from vet_hrm.payroll import rehearsal_rules as R

DOCTYPE, LINE = A.REHEARSAL, A.REHEARSAL_LINE
SSA = "Salary Structure Assignment"
COMPARED, SKIPPED = "Đã so sánh", "Bỏ qua"
FLAG = "vet_hrm_payroll_rehearsal_allowed"
LOCK = "vet_hrm_payroll_rehearsal"


def _check(confirm: str | None) -> None:
	if confirm != frappe.local.site:
		raise frappe.ValidationError("confirm must be the site name")


def _flag_problems() -> list[str]:
	return [] if frappe.conf.get(FLAG) or frappe.in_test else [f"site config {FLAG} is not set"]


def _delete(filters: dict) -> int:
	names = frappe.get_all(DOCTYPE, filters, pluck="name")
	if names:
		frappe.db.delete(LINE, {"parenttype": DOCTYPE, "parent": ["in", names]})
		frappe.db.delete(DOCTYPE, {"name": ["in", names]})
	return len(names)


def _month(month: str) -> dict:
	"""Replace the rehearsal records of `month`; its summary of counts and line names."""
	start, end = calendar.month_bounds(month)
	_delete({"month": start})
	slips = frappe.get_all(A.PAYSLIP, {"month": start}, ["name", "employee", "ls_key"], order_by="employee")
	lark = {}
	for row in frappe.get_all(
		A.PAYSLIP_LINE,
		{"parenttype": A.PAYSLIP, "parent": ["in", [s.name for s in slips] or [""]]},
		["parent", "source", "line", "value"],
	):
		lark.setdefault(row.parent, {})[row.source, row.line] = row.value
	ids = [s.employee for s in slips] or [""]
	people = {
		p.name: p
		for p in frappe.get_all(
			"Employee",
			{"name": ["in", ids]},
			["name", "employment_type", "custom_vn_pit_commitment"],
		)
	}
	dependants = dependants_run.slip_counts(ids, month)
	stages = dict(frappe.get_all("Employment Type", fields=["name", "custom_vn_stage_code"], as_list=True))
	history = {}
	for row in frappe.get_all(
		SSA,
		{"employee": ["in", ids], "docstatus": 1, "from_date": ["<=", end]},
		["employee", "salary_structure", "from_date", "custom_lark_legacy_key", *R.SSA_VALUES],
		order_by="from_date desc",
	):
		history.setdefault(row.employee, []).append(row)

	summary = {"payslips": len(slips), "compared": 0, "skipped": {}, "differing": 0, "lines": {}}
	for slip in slips:
		lines, rows, person = lark.get(slip.name, {}), history.get(slip.employee, []), people[slip.employee]
		# The salary row in force at the start of the month, or for a joiner the first one, which starts inside it.
		inside = [r for r in rows if getdate(r.from_date) > start]
		current = next((r for r in rows if getdate(r.from_date) <= start), inside[-1] if inside else None)
		joiner = current is not None and getdate(current.from_date) > start
		regime = R.regime_of(current.salary_structure or "") if current else None
		reason = None
		if regime is None:
			reason = "no_salary_assignment"
		elif len(inside) > joiner or R.split_month(lines):
			reason = "split_month"  # two salary rows in the month: HR settles it by hand, as in a real run
		elif slip.ls_key and current.custom_lark_legacy_key and slip.ls_key != current.custom_lark_legacy_key:
			reason = "other_salary_row"  # the Base paid the month on another salary row than the one ERP finds in force
		elif R.WORKDAYS not in lines:
			reason = "no_workdays"
		compared = []
		if reason:
			summary["skipped"][reason] = summary["skipped"].get(reason, 0) + 1
		else:
			compared = R.rehearse(
				month,
				lines,
				{field: current.get(field) or 0 for field in R.SSA_VALUES},
				regime,
				R.stage_in_month(regime, stages.get(person.employment_type)),
				joiner,
				{
					"custom_vn_dependants": dependants[slip.employee],
					"custom_vn_pit_commitment": cint(person.custom_vn_pit_commitment),
				},
			)
			summary["compared"] += 1
		differing = [row["line"] for row in compared if row["differs"]]
		summary["differing"] += bool(differing)
		for name in differing:
			summary["lines"][name] = summary["lines"].get(name, 0) + 1
		frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"employee": slip.employee,
				"month": start,
				"lark_payslip": slip.name,
				"status": SKIPPED if reason else COMPARED,
				"skip_reason": reason,
				"differing_lines": len(differing),
				"lines": compared,
			}
		).insert(ignore_permissions=True)
	return summary


def run(months: list[str] | str, apply: int = 0, confirm: str | None = None) -> dict:
	"""Rehearse `months` (`YYYY-MM` of 2026, a list or its JSON); a dry-run unless `apply`."""
	months = json.loads(months) if isinstance(months, str) else months
	if not months or not isinstance(months, list) or any(not R.MONTH.fullmatch(str(m)) for m in months):
		raise frappe.ValidationError("months must be a list of months of 2026 as YYYY-MM")
	_check(confirm)
	apply = bool(cint(apply))
	problems = _flag_problems()
	if access.clean_on() != nowdate():
		problems.append("the access inventory is not clean today: run vet_hrm.access.inventory")
	if apply and problems:
		raise frappe.ValidationError("Payroll rehearsal refused: " + "; ".join(problems))
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"apply_problems": problems,
		"months": {},
	}
	failure = None
	with filelock(LOCK, timeout=0):
		try:
			for month in sorted(set(months)):
				report["months"][month] = _month(month)
		except Exception as error:
			frappe.db.rollback()
			# A database error quotes the row it refused: only its class leaves here, raised outside this block so
			# the original is neither a frame local nor the context of what is raised.
			failure = safe_error(error, DOCTYPE, "rehearsal")
			del error
		if failure is not None:
			raise failure from None
		if not apply:
			frappe.db.rollback()
	print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
	return report


def clear(confirm: str | None = None) -> dict:
	"""Delete every rehearsal record (bench commits after the call)."""
	_check(confirm)
	if problems := _flag_problems():
		raise frappe.ValidationError("Payroll rehearsal clear refused: " + "; ".join(problems))
	with filelock(LOCK, timeout=0):
		report = {"site": frappe.local.site, "deleted": _delete({})}
	print(json.dumps(report, indent=1))
	return report
