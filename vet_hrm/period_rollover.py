"""Roll payroll to a new verified rule period.

A slip is computed on the salary structure its assignment points at, and a structure carries one rule period's
formulas (`payroll_structure.check_structure`), so each verified period after the first needs its own structures and
assignments. `run` makes the structures (`make_structures`) and, per active employee of the company:

- no assignment starts on `period_start`: one is made from that day with the pay values and the cost-center split of
  the assignment in force the day before, on the structure of the same regime (values are copied, never typed). Its
  Lark key is `rollover:<period_start>:<employee>`, which marks it as generated;
- a generated assignment whose source row changed since (the pay import amended it): it is made again from the
  source, unless a Salary Slip exists since its start (listed, left alone). Run it again after each pay import until
  the period's payroll runs; the pay import itself replaces a generated assignment by a real Lark row of the same day;
- an assignment that starts inside the period on another period's structure (a Lark salary row the pay import made
  before the period was verified): it is cancelled and made again on this period's structure, keeping its Lark key.

A dry run (the default) only counts. An apply needs `apply` equal to the whole number 1, `confirm` equal to the site
name, the site config of the pay import set to 1, the access inventory of the day and the company in the payroll scope.
It is one transaction: a failed write rolls all of it back and is reported by its class and employee only. Just before a
cancel the "slip since" decision is made again with a locking read, so a slip made meanwhile keeps its assignment. A second run changes
nothing. The report holds counts and employee ids, never an amount.
"""

import frappe
from frappe.utils import getdate, nowdate
from frappe.utils.synchronization import filelock

from vet_hrm import access, lark_import, lark_pay_import, vn_payroll
from vet_hrm.attendance import workday
from vet_hrm.errors import safe_error
from vet_hrm.patches.payroll_structure import covered_companies, make_structures
from vet_hrm.payroll import rehearsal_rules

SSA = lark_pay_import.SSA
KEY = lark_pay_import.KEY
CARRY_PREFIX = lark_pay_import.CARRY_PREFIX
# What a made assignment copies from the one in force before it (and its `payroll_cost_centers` rows).
COPIED = lark_pay_import.SSA_VALUES
COUNTED = ("carried_over", "refreshed", "repointed", "unchanged")
WRITES = ("carried_over", "refreshed", "repointed")
SAVEPOINT = "period_rollover"


def run(
	company: str, period_start: str, apply: int = 0, confirm: str | None = None, region: int | None = None
) -> dict:
	"""Roll `company` to the verified rule period starting `period_start` (`YYYY-MM-DD`) in `region` (default: the
	payroll region); returns the counts. A dry run when `apply` is 0, a write when it is 1, anything else is refused.
	Raises `LockTimeoutError` at once while an import holds the lock."""
	region = vn_payroll.PAYROLL_REGION if region is None else region
	if type(apply) is not int or apply not in (0, 1) or type(region) is not int:
		raise frappe.ValidationError("apply is the whole number 0 or 1 and region is a whole number.")
	with filelock(lark_import.LOCK, timeout=0), lark_import.quiet():
		return _run(company, getdate(period_start), bool(apply), confirm, region)


def _period(start, region: int) -> dict:
	"""The verified policy that starts on `start`: only a later period than the first one can be rolled to."""
	policies = sorted(vn_payroll.VERIFIED_POLICIES, key=lambda policy: policy["from"])
	found = next((p for p in policies if p["from"] == start and region in p["caps"]), None)
	if found is None or found is policies[0]:
		frappe.throw(
			f"{start} is not the start of a verified period after the first one, in region {region}.",
			title="Payroll not verified",
		)
	return found


def _problems(company: str, confirm: str | None) -> list[str]:
	"""What an apply needs besides a verified period; a dry run reports them and goes on."""
	problems = []
	if type(confirm) is not str or not frappe.local.site or confirm != frappe.local.site:
		problems.append("confirm must be the site name")
	if company not in covered_companies():
		problems.append("company is not in the payroll scope (site config vet_hrm_payroll_companies)")
	flag = frappe.conf.get(lark_pay_import.FLAG)
	if not (type(flag) is int and flag == 1) and not frappe.in_test:
		problems.append(f"site config {lark_pay_import.FLAG} is not set to 1")
	if access.clean_on() != nowdate():
		problems.append("the access inventory is not clean today: run vet_hrm.access.inventory")
	return problems


def _run(company: str, start, apply: bool, confirm: str | None, region: int) -> dict:
	period = _period(start, region)
	problems = _problems(company, confirm)
	if apply and problems:
		raise frappe.ValidationError("Period rollover refused: " + "; ".join(problems))
	abbr = frappe.db.get_value("Company", company, "abbr")
	if not abbr:
		raise frappe.ValidationError(f"Company {company} is not on this site.")
	targets = {
		regime: vn_payroll.structure_name(regime, start, abbr, region) for regime in vn_payroll.STRUCTURES
	}
	missing = [
		name
		for name in targets.values()
		if not frappe.db.exists("Salary Structure", {"name": name, "docstatus": 1})
	]
	plan = _plan(company, start, period["through"], targets)
	if apply:
		plan = _write(company, start, region, plan)
	counts = dict.fromkeys(COUNTED, 0)
	skipped: dict[str, list[str]] = {}
	for action, employee, *_ in plan:
		if action in counts:
			counts[action] += 1
		else:
			skipped.setdefault(action, []).append(employee)
	return {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"company": company,
		"period_start": str(start),
		"region": region,
		"structures_to_make": 0 if apply else len(missing),
		**counts,
		"skipped": {reason: sorted(ids) for reason, ids in skipped.items()},
		"apply_problems": problems,
	}


def _write(company: str, start, region: int, plan: list[tuple]) -> list[tuple]:
	"""Make the structures and the assignments of `plan` in one transaction, all or nothing; returns the plan with the
	rows a new slip holds back marked `slip_since_start`. A failure is reported by its class, DocType and employee only
	(a message can quote a value, and `from None` drops it)."""
	frappe.db.savepoint(SAVEPOINT)
	where = ("Salary Structure", None)
	written = []
	try:
		# Refuses an unverified period or company again; creates only what is missing.
		make_structures(company, start, region)
		for step in plan:
			action, employee, old, source, structure = step
			where = (SSA, employee)
			# A slip made since the plan was read keeps its assignment: decided again right before the write.
			if action in WRITES and old and _slip_locked(employee, old.from_date):
				step = ("slip_since_start", employee, None, None, None)
			elif action in WRITES:
				key = old[KEY] if action == "repointed" else f"{CARRY_PREFIX}{start}:{employee}"
				if old:
					_cancel(old)
				_make(
					employee,
					company,
					structure,
					old.from_date if action == "repointed" else start,
					source,
					key,
				)
			written.append(step)
		lark_import._commit()  # inside the lock, as the imports commit
	except Exception as error:
		try:
			frappe.db.rollback(save_point=SAVEPOINT)
		except Exception:  # the database ended the transaction itself (a deadlock): nothing is left to keep
			frappe.db.rollback()
		frappe.local.message_log = []
		raise safe_error(error, *where) from None
	return written


def _slip_locked(employee: str, from_date) -> bool:
	"""`lark_pay_import._slip_since` as a locking read: a plain read of a transaction sees the snapshot of its first read, so
	it would never find a slip another session committed since the plan was made."""
	return bool(
		frappe.db.get_value(
			"Salary Slip",
			{"employee": employee, "docstatus": ["<", 2], "start_date": [">=", from_date]},
			"name",
			for_update=True,
		)
	)


def _centers(name: str) -> list[dict]:
	"""The cost-center split of an assignment."""
	return frappe.get_all(
		"Employee Cost Center",
		{"parent": name, "parenttype": SSA},
		["cost_center", "percentage"],
		order_by="idx",
		parent_doctype=SSA,
	)


def _stale(generated, source, structure: str) -> bool:
	"""Whether the generated assignment differs from what a carry-over of `source` would make now."""
	return (
		generated.salary_structure != structure
		or any((generated[field] or 0) != (source[field] or 0) for field in COPIED)
		or _centers(generated.name) != _centers(source.name)
	)


def _plan(company: str, start, through, targets: dict[str, str]) -> list[tuple]:
	"""One `(action, employee, row to cancel or None, source row, target structure)` per employee and change. An action
	is `carried_over`, `refreshed`, `repointed`, `unchanged`, or the reason an employee is skipped (`no_assignment`,
	`other_structure`, `slip_since_start`)."""
	# Everyone the payroll run counts on a day of the period, as `workday` does: a person who left in it keeps a slip.
	employed = [e.name for e in workday._employees(start, through)]
	employees = (
		frappe.get_all("Employee", {"name": ["in", employed], "company": company}, ["name"], order_by="name")
		if employed
		else []
	)
	rows: dict[str, list] = {}
	for row in (
		frappe.get_all(
			SSA,
			{"employee": ["in", [e.name for e in employees]], "company": company, "docstatus": 1},
			["name", "employee", "from_date", "salary_structure", KEY, *COPIED],
			order_by="from_date desc",
		)
		if employees
		else []
	):
		rows.setdefault(row.employee, []).append(row)
	plan = []
	for person in employees:
		history = rows.get(person.name, [])
		if not history:
			plan.append(("no_assignment", person.name, None, None, None))
			continue
		inside = [row for row in history if start <= getdate(row.from_date) <= through]
		at_start = next((row for row in inside if getdate(row.from_date) == start), None)
		before = next((row for row in history if getdate(row.from_date) < start), None)
		generated = at_start and (at_start[KEY] or "").startswith(CARRY_PREFIX)
		for row in inside:
			if row is at_start and generated:
				continue
			regime = rehearsal_rules.regime_of(row.salary_structure)
			if regime is None:
				plan.append(("other_structure", person.name, None, None, None))
			elif row.salary_structure == targets[regime]:
				plan.append(("unchanged", person.name, None, None, None))
			elif lark_pay_import._slip_since(person.name, row.from_date):
				plan.append(("slip_since_start", person.name, None, None, None))
			else:
				plan.append(("repointed", person.name, row, row, targets[regime]))
		if before is None or (at_start and not generated):
			continue
		regime = rehearsal_rules.regime_of(before.salary_structure)
		if regime is None:
			plan.append(("other_structure", person.name, None, None, None))
		elif generated:
			if not _stale(at_start, before, targets[regime]):
				plan.append(("unchanged", person.name, None, None, None))
			elif lark_pay_import._slip_since(person.name, start):
				plan.append(("slip_since_start", person.name, None, None, None))
			else:
				plan.append(("refreshed", person.name, at_start, before, targets[regime]))
		else:
			plan.append(("carried_over", person.name, None, before, targets[regime]))
	return plan


def _cancel(old) -> None:
	"""Cancel the assignment; its Lark key goes to the one made in its place (the key is unique), and a comment on the
	cancelled one says so."""
	doc = frappe.get_doc(SSA, old.name)
	doc.flags.ignore_permissions = True  # as the insert of the one made in its place
	doc.cancel()
	if old[KEY]:
		frappe.db.set_value(SSA, old.name, KEY, None, update_modified=False)
		doc.add_comment(
			"Info",
			f"Key {old[KEY]} cleared by the period rollover: it moved to the assignment made in its place.",
		)


def _make(employee: str, company: str, structure: str, from_date, source, key: str | None) -> None:
	"""Submit an assignment on `structure` from `from_date` with the pay values and cost centers of `source`."""
	doc = frappe.get_doc(
		{
			"doctype": SSA,
			"employee": employee,
			"company": company,
			"salary_structure": structure,
			"from_date": from_date,
			"currency": frappe.db.get_value("Salary Structure", structure, "currency"),
			KEY: key,
			**{field: source[field] for field in COPIED},
			"payroll_cost_centers": _centers(source.name),
		}
	)
	doc.docstatus = 1  # submitted on insert, as the pay import makes them
	doc.insert(ignore_permissions=True)
