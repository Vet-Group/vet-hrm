"""Open a leave year in ERP from the Base's closing balances: one Leave Allocation of annual leave per active employee.

    bench --site <site> execute vet_hrm.leave_opening.run --kwargs '{"year": 2027, "dump_dir": "<dir>"}'
    bench --site <site> execute vet_hrm.leave_opening.run \
        --kwargs '{"year": 2027, "dump_dir": "<dir>", "apply": 1, "confirm": "<site>"}'

`dump_dir` is a profile dump of `scripts/dump_lark_hrm.py` taken after the last Base change of the year before (the
Base makes its own new-year rows only at 01/01 08:00). The rules are `leave_rules`'.

With `"source": "erp"` the days carried in are ERP's own closing balance of the year before (the hrms leave balance of
the annual Leave Type on 31/12, Leave Applications and Leave Adjustments counted) instead of the Base's: no dump is
needed, and an employee without a submitted allocation on that day is listed under `no_previous_row`. The days December
still earned are given first (`leave_month.close_year`; a dry-run only lists them): the opening closes that year. Whom that
run fails for is not opened and is listed under `errors`; a later apply opens them.
`compare` reads
both closing balances and reports where they differ (Employee ids and counts only), to check the ERP ledger against
the Base before the opening.

- The allocation runs from 1 January (or the first day of work) to 31 December. Its carry-forward (`unused_leaves`)
  is the Base's closing balance, which hrms expires after 31 March; its new days are the seniority days. Monthly
  accrual belongs to the month close, which owns `new_leaves_allocated` from then on: a later run never changes it.
- A negative balance is carried as the Base does: the allocation carries 0 and the year starts with a negative row of
  the leave ledger (`leave_ledger.set_negative`), listed with its days for HR (`negative_carried`); the cap of the
  quarter days is not lifted. An employee with nothing to carry and no seniority day gets no allocation (hrms refuses an
  empty one) and is listed under `nothing_to_open`; their negative row is still written.
- The Base deducts a request in the row of the year it was filed, so a request filed before 1 January for days of the new
  year is already in the closing balance, and `lark_carry_over` deducts it again through a Leave Application. In the
  `lark` source the opening adds those days back to the days carried in (`added_back`), counting the Leave Applications
  of the carried requests: run it again once the carry-over has run (the final run of the cutover does). A request the
  Base approved after its 31/12 23:30 archive was not in the balance, so its leave then goes undeducted: HR checks the
  employees listed in `added_back` against the Base.
- A dry-run (the default) only reads: no write, no DDL, no job. An apply needs `confirm` equal to the site name and a
  dump at most 48 hours old that holds the balance fields, on or after 1 January of the year. It sets the carry-forward expiry of the Leave Type, creates
  the Leave Period of the year per company when missing, then the allocations, one savepoint for all of a person (a refusal is
  listed under `errors` by Employee id and error type). `bench execute` commits.
- A second apply creates nothing. An opening allocation whose Base balance changed since (the final run after the
  December Base payroll) gets its carried days set again while they have not expired. An allocation of the year that
  the opening did not make (HR's) is left alone and listed. Each change of carried days leaves a comment on the
  allocation with the old and new number.
- Order on 1 January: the last Lark import of the year before first. A carry-forward allocation closes ERP's
  allocation of the year before, and hrms then refuses any later change to it (back-dated allocation).
- The year before is closed for each person the opening settled: a mark of the leave ledger (`leave_ledger.set_opened`),
  written with their allocation and negative row, also when there was nothing to open; no request takes a day of that
  year after it. No mark for who is listed for HR: a balance that cannot be read, no row of the year before, HR's own
  allocation, or days that came after 31 March (a mark of an earlier apply stays). `marked` lists whose mark the apply wrote, or in
  a dry-run would write: when it names people of a year opened by a version without marks, apply once more.
- Someone relieved before 1 January gets nothing, even with the status still Active, and is listed under
  `relieved_before_year`; an allocation they already hold is not touched. Relieved on 1 January or later is as anyone.
- The result holds counts, Employee ids and Lark record ids, never a name.
"""

from datetime import datetime

import frappe
from frappe.utils import cint, flt, getdate
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on
from hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry import create_leave_ledger_entry

from vet_hrm import lark_fields as F
from vet_hrm import lark_map, leave_ledger
from vet_hrm import leave_rules as L
from vet_hrm.lark_import import KEY
from vet_hrm.requests.rules import ANNUAL_LEAVE, APPROVED

LARK, ERP = "lark", "erp"
ALLOCATION = "Leave Allocation"
LEDGER = "Leave Ledger Entry"


def note(year: int) -> str:
	"""The description that marks an allocation made by the opening (shown on the allocation)."""
	return f"Mở phép năm {year}: phép tồn {year - 1} chuyển sang (dùng đến 31/03) và phép thâm niên"


def run(
	year: int = 2027,
	dump_dir: str | None = None,
	apply: int = 0,
	confirm: str | None = None,
	source: str = LARK,
) -> dict:
	"""Plan (and with `apply`, make) the opening allocations of `year`; returns the report. `source` is the closing
	balance the days carried in come from: the Base's (`lark`, needs `dump_dir`) or ERP's own (`erp`)."""
	year, apply = cint(year), bool(cint(apply))
	if source not in (LARK, ERP):
		raise ValueError(f"source must be {LARK} or {ERP}")
	if source == LARK and not dump_dir:
		raise ValueError("dump_dir is required: the days carried in are the Base's closing balances")
	dump = lark_map.load_dump(dump_dir) if source == LARK else None
	problems = _problems(dump, confirm, year)
	if apply and problems:
		raise frappe.ValidationError("Leave opening refused: " + "; ".join(problems))

	employees = frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "date_of_joining", "relieving_date", "company", "custom_no_annual_leave", KEY],
	)
	first_day = getdate(f"{year}-01-01")
	year_before, failed = None, []
	# The status may still say Active: the relieving date decides, as in the nightly run (`leave_month`).
	relieved = {e.name for e in employees if e.relieving_date and getdate(e.relieving_date) < first_day}
	if source == ERP:
		from vet_hrm.leave_month import close_year  # it reaches this module on import

		year_before = close_year(year - 1, apply)
		failed = year_before.get("errors", [])
		lark_of = {e.name: e.name for e in employees}  # the plan looks a row up by this id
		rows_of, orphans = _erp_rows(employees, year - 1), []
	else:
		lark_of = {e.name: _lark_id(e.get(KEY)) for e in employees}
		rows_of, orphans = L.closing_balances(dump["tables"][F.LEAVE], year - 1)
	add_back = _carried_leave_days(year) if source == LARK else {}
	# Opened now, they would lose the day that could not be written: the opening closes the year before.
	not_now = relieved | {error["employee"] for error in failed}
	plan = L.opening(
		year,
		[
			{
				"employee": e.name,
				"joined": getdate(e.date_of_joining) if e.date_of_joining else None,
				"lark_id": lark_of[e.name],
			}
			for e in employees
			if not e.custom_no_annual_leave and e.name not in not_now
		],
		rows_of,
		add_back,
	)
	add_back = {e: days for e, days in add_back.items() if e not in relieved}
	company_of = {e.name: e.company for e in employees}
	known = set(lark_of.values())

	ours, theirs = _existing(year)
	expired = _expired_carry(list(ours.values()))
	until = L.carry_until(year)
	skipped = {reason: list(ids) for reason, ids in plan["skipped"].items()}
	if exempt := [e.name for e in employees if e.custom_no_annual_leave and e.name not in relieved]:
		skipped["no_annual_leave"] = exempt
	if relieved:
		skipped["relieved_before_year"] = list(relieved)
	create, update, unchanged = [], [], []
	for row in plan["open"]:
		employee = row["employee"]
		if employee in theirs:
			skipped.setdefault("allocation_of_hr", []).append(employee)
		elif employee not in ours:
			if row["carry"] or row["seniority"]:
				create.append(row)
			else:
				skipped.setdefault("nothing_to_open", []).append(employee)
		elif flt(ours[employee].unused_leaves) == row["carry"]:
			unchanged.append(employee)
		elif ours[employee].name in expired or _today() > until:
			skipped.setdefault("carry_expired", []).append(employee)
		else:
			update.append((ours[employee].name, row))

	# An employee whose allocation is HR's keeps HR's: no carried days and no negative row from here.
	known_open = {row["employee"] for row in plan["open"]} - set(skipped.get("allocation_of_hr", ()))
	negative = {e: days for e, days in plan["negative"].items() if e in known_open}
	unsettled = {*plan["no_previous_row"], *skipped.get("carry_expired", ())}
	marked = [e for e in sorted(known_open - unsettled) if not leave_ledger.opened(e, year)]
	start, end = f"{year}-01-01", f"{year}-12-31"
	companies = sorted({company_of[row["employee"]] for row in create})
	periods = {c: _period(c, start, end) for c in companies}
	missing = [c for c in companies if not periods[c]]
	leave_type = _leave_type_changes(year)
	errors = [*failed]
	if apply:
		if leave_type:
			frappe.get_doc("Leave Type", ANNUAL_LEAVE).update(leave_type).save(ignore_permissions=True)
		for company in companies:
			periods[company] = periods[company] or _make_period(company, start, end)
		to_create = {row["employee"]: row for row in create}
		to_update = {row["employee"]: (name, row["carry"]) for name, row in update}

		def open_year(employee: str) -> None:
			if row := to_create.get(employee):
				_create(row, periods[company_of[employee]], note(year))
			elif employee in to_update:
				_set_carry(*to_update[employee], until)
			leave_ledger.set_negative(employee, year, negative.get(employee, 0.0))
			if employee in marked:
				leave_ledger.set_opened(employee, year)

		# Who holds a negative row although the allocation is HR's loses it.
		held = set(leave_ledger.negative_employees(year)) & set(skipped.get("allocation_of_hr", ()))
		for employee in sorted(known_open | held):
			_write(errors, employee, lambda e=employee: open_year(e))
		failed = {error["employee"] for error in errors}
		create = [row for row in create if row["employee"] not in failed]
		update = [(name, row) for name, row in update if row["employee"] not in failed]
		marked = [employee for employee in marked if employee not in failed]

	opened = [row for row in plan["open"] if row["employee"] not in skipped.get("allocation_of_hr", ())]
	return {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"year": year,
		"source": source,
		"dumped_at": dump["dumped_at"].isoformat() if dump else None,
		"apply_problems": problems,
		"year_before": year_before,
		"counts": {
			"employees": len(employees),
			"create": len(create),
			"update_carry": len(update),
			"unchanged": len(unchanged),
			"marked": len(marked),
			"skipped": sum(len(ids) for ids in skipped.values()),
			"errors": len(errors),
		},
		"create": sorted(row["employee"] for row in create),
		"update_carry": sorted(row["employee"] for _, row in update),
		"unchanged": sorted(unchanged),
		"marked": marked,
		"carry_days": {
			"total": round(sum(row["carry"] for row in opened), L.P),
			"buckets": L.buckets([row["carry"] for row in opened]),
		},
		"seniority_days": sum(row["seniority"] for row in opened),
		"negative_carried": {"employees": sorted(negative), "days": round(sum(negative.values()), L.P)},
		"added_back": {
			"employees": sorted(e for e in add_back if add_back[e]),
			"days": round(sum(add_back.values()), L.P),
		},
		"no_previous_row": sorted(plan["no_previous_row"]),
		"skipped": {reason: sorted(ids) for reason, ids in skipped.items()},
		# Base rows of the year before that no active employee takes: leavers, or an employee not imported.
		"lark_rows_not_opened": sorted(
			row["record"] for lark_id, rows in rows_of.items() if lark_id not in known for row in rows
		)
		+ sorted(orphans),
		"leave_periods_created" if apply else "leave_periods_to_create": missing,
		"leave_type_changes": leave_type,
		"errors": errors,
	}


def _carried_leave_days(year: int) -> dict[str, float]:
	"""Per employee, the days the Leave Applications of the carried Lark requests of annual leave deduct in `year`, as the
	Base counts them (a Saturday half a day): the Base took these days off the balance of the year before already."""
	names = frappe.get_all(
		"VET HR Request",
		{"lark_legacy_key": ["is", "set"], "status": APPROVED, "leave_application": ["is", "set"]},
		pluck="leave_application",
	)
	days: dict[str, float] = {}
	for leave in frappe.get_all(
		"Leave Application",
		{
			"name": ["in", names or [""]],
			"docstatus": 1,
			"status": "Approved",
			"leave_type": ANNUAL_LEAVE,
			"from_date": [">=", f"{year}-01-01"],
			"to_date": ["<=", f"{year}-12-31"],
		},
		["employee", "total_leave_days", "from_date", "to_date", "half_day", "half_day_date"],
	):
		taken = flt(leave.total_leave_days) - leave_ledger.leave_credit(leave)
		days[leave.employee] = round(days.get(leave.employee, 0.0) + taken, L.P)
	return days


def _erp_rows(employees: list, year: int) -> dict[str, list[dict]]:
	"""Per Employee, the closing balance on 31/12 of `year` that hrms holds for the annual leave, as the plan's rows; an
	employee with no submitted allocation on that day has none."""
	end = f"{year}-12-31"

	def balance(employee: str) -> float:
		# Up to `end`: until today, hrms may take the expiry of the next year's carried days for that of this year.
		return round(flt(get_leave_balance_on(employee, ANNUAL_LEAVE, end, to_date=end)), L.P)

	holders = set(
		frappe.get_all(
			ALLOCATION,
			filters={
				"leave_type": ANNUAL_LEAVE,
				"docstatus": 1,
				"from_date": ["<=", end],
				"to_date": [">=", end],
			},
			pluck="employee",
		)
	)
	return {e.name: [{"record": e.name, "balance": balance(e.name)}] for e in employees if e.name in holders}


def compare(year: int = 2027, dump_dir: str | None = None) -> dict:
	"""Read-only: per active employee, ERP's closing balance of the year before `year` against the Base's (the rule of
	`leave_rules.closing_balances`). The report holds counts and Employee ids, never a day count."""
	if not dump_dir:
		raise ValueError("dump_dir is required: it holds the Base's closing balances")
	year = cint(year)
	dump = lark_map.load_dump(dump_dir)
	employees = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", KEY])
	lark_rows, _ = L.closing_balances(dump["tables"][F.LEAVE], year - 1)
	erp_rows = _erp_rows(employees, year - 1)
	missing: dict[str, list[str]] = {"no_lark_balance": [], "no_erp_allocation": []}
	differ: dict[str, list[str]] = {label: [] for _, label in L.DIFFERENCES}
	higher = lower = equal = 0
	for e in employees:
		rows = lark_rows.get(_lark_id(e.get(KEY)) or "", [])
		lark = rows[0]["balance"] if len(rows) == 1 else None
		if lark is None:
			missing["no_lark_balance"].append(e.name)
		elif e.name not in erp_rows:
			missing["no_erp_allocation"].append(e.name)
		elif difference := round(erp_rows[e.name][0]["balance"] - lark, L.P):
			higher, lower = higher + (difference > 0), lower + (difference < 0)
			differ[L.difference_label(abs(difference))].append(e.name)
		else:
			equal += 1
	return {
		"site": frappe.local.site,
		"year": year,
		"dumped_at": dump["dumped_at"].isoformat(),
		"counts": {
			"employees": len(employees),
			"equal": equal,
			"erp_higher": higher,
			"erp_lower": lower,
			**{reason: len(ids) for reason, ids in missing.items()},
		},
		"differ_by_size": {label: sorted(ids) for label, ids in differ.items()},
		**{reason: sorted(ids) for reason, ids in missing.items()},
	}


def _lark_id(key: str | None) -> str | None:
	"""The Lark record id of an Employee imported from table 20."""
	prefix = f"{F.EMPLOYEES}:"
	return key.removeprefix(prefix) if key and key.startswith(prefix) else None


def _problems(dump: dict | None, confirm: str | None, year: int) -> list[str]:
	"""What an apply needs; a dry-run reports them and goes on. `dump` is None when the balances are ERP's own."""
	problems = []
	if _today().year < year:
		# The carry-forward closes ERP's allocation of the year before, which the Lark import still updates until then.
		problems.append(f"the leave year {year} has not started")
	if dump and datetime.now(lark_map.TZ) - dump["dumped_at"] > lark_map.MAX_DUMP_AGE:
		problems.append("the dump is older than 48 hours, dump again")
	if dump and {L.ARCHIVED, L.BALANCE} & set(dump["ignored_fields"].get(F.LEAVE, ())):
		problems.append("the dump lacks the leave balance fields (ignored_fields)")
	if confirm != frappe.local.site:
		problems.append("confirm must be the site name")
	return problems


def _existing(year: int) -> tuple[dict, set]:
	"""Submitted annual leave allocations touching `year`: the opening's by employee, and the employees with another."""
	rows = frappe.get_all(
		ALLOCATION,
		filters={
			"leave_type": ANNUAL_LEAVE,
			"docstatus": 1,
			"from_date": ["<=", f"{year}-12-31"],
			"to_date": [">=", f"{year}-01-01"],
		},
		fields=["name", "employee", "unused_leaves", "description"],
	)
	ours = {row.employee: row for row in rows if row.description == note(year)}
	theirs = {row.employee for row in rows if row.description != note(year)}
	return {e: row for e, row in ours.items() if e not in theirs}, theirs


def _expired_carry(allocations: list) -> set[str]:
	"""The allocations whose carried days hrms has already expired."""
	if not allocations:
		return set()
	return set(
		frappe.get_all(
			LEDGER,
			filters={
				"transaction_type": ALLOCATION,
				"transaction_name": ["in", [a.name for a in allocations]],
				"is_carry_forward": 1,
				"is_expired": 1,
				"docstatus": 1,
			},
			pluck="transaction_name",
		)
	)


def _leave_type_changes(year: int) -> dict:
	"""What the annual Leave Type needs so hrms carries days in and expires them after 31 March of `year`."""
	days = (L.carry_until(year) - getdate(f"{year}-01-01")).days + 1
	wanted = {"is_carry_forward": 1, "expire_carry_forwarded_leaves_after_days": days}
	current = frappe.db.get_value("Leave Type", ANNUAL_LEAVE, list(wanted), as_dict=True)
	if current is None:
		raise frappe.DoesNotExistError(f"Leave Type {ANNUAL_LEAVE} is missing: run the requests setup first")
	return {field: value for field, value in wanted.items() if cint(current[field]) != value}


def _period(company: str, start: str, end: str) -> str | None:
	return frappe.db.get_value(
		"Leave Period", {"company": company, "from_date": ["<=", start], "to_date": [">=", end]}, "name"
	)


def _make_period(company: str, start: str, end: str) -> str:
	return (
		frappe.get_doc(
			{
				"doctype": "Leave Period",
				"company": company,
				"from_date": start,
				"to_date": end,
				"is_active": 1,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def _today():
	return getdate()


def _write(errors: list, employee: str, work) -> bool:
	"""Run one employee's writes in a savepoint: a refusal rolls them back and is listed, the run goes on."""
	frappe.db.savepoint("leave_opening_row")
	try:
		work()
	except Exception as e:
		frappe.db.rollback(save_point="leave_opening_row")
		errors.append({"employee": employee, "error": type(e).__name__})
		frappe.log_error(title="Leave opening", reference_doctype="Employee", reference_name=employee)
		return False
	return True


def _create(row: dict, period: str, description: str) -> None:
	doc = frappe.get_doc(
		{
			"doctype": ALLOCATION,
			"employee": row["employee"],
			"leave_type": ANNUAL_LEAVE,
			"from_date": row["from_date"],
			"to_date": row["to_date"],
			"leave_period": period,
			"new_leaves_allocated": row["seniority"],
			"carry_forward": int(row["carry"] > 0),
			"description": description,
		}
	)

	def carry_base_balance():
		# hrms would carry the balance of ERP's own ledger of last year, which is not the Base's: keep the Base's.
		doc.unused_leaves = row["carry"]
		doc.total_leaves_allocated = flt(row["carry"] + flt(doc.new_leaves_allocated), L.P)

	doc.calculate_total_leaves_allocated = carry_base_balance
	doc.docstatus = 1  # submitted on insert, as the Lark import does
	doc.insert(ignore_permissions=True)


def _set_carry(name: str, carry: float, until) -> None:
	"""Set the days a submitted opening allocation carries in. hrms keeps them in `unused_leaves` and in one
	carry-forward ledger row, neither editable after submit, and offers no other way: both are set here, before
	the row expires (the caller checks), so every balance hrms sums stays consistent."""
	doc = frappe.get_doc(ALLOCATION, name)
	old = flt(doc.unused_leaves)
	row = frappe.db.get_value(
		LEDGER,
		{"transaction_type": ALLOCATION, "transaction_name": name, "is_carry_forward": 1, "docstatus": 1},
		"name",
	)
	if row:
		frappe.db.set_value(LEDGER, row, "leaves", carry, update_modified=False)
	else:
		create_leave_ledger_entry(
			doc, {"leaves": carry, "from_date": doc.from_date, "to_date": until, "is_carry_forward": 1}
		)
	doc.db_set(
		{
			"carry_forward": 1,
			"unused_leaves": carry,
			"total_leaves_allocated": flt(carry + flt(doc.new_leaves_allocated), L.P),
		}
	)
	doc.set_carry_forwarded_leaves_in_previous_allocation()
	doc.add_comment("Info", f"Phép tồn chuyển sang đổi từ {old:g} thành {carry:g} ngày theo số dư Base.")
