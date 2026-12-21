"""Rows of the annual-leave ledger that hrms does not write, kept in step with the requests and leave of ERP.

hrms deducts leave through its own Leave Applications and one Leave Adjustment per allocation, which refuses to go below
the balance. Three Base rules need more, so each is a derived row of the Leave Ledger Entry, one per source and always
recomputed from the source (`sync`), never accumulated:

- `LATE`: the quarter day of an approved late-arrival or early-leave request on annual leave (from 2027-01-01; the Lark
  import owns the earlier ones, see `late_early_leave`). The owner's cap stays: the quarter days never take the balance
  below zero (the earliest requests win) and `sync` answers the requests that were short, for HR's list.
- `SAT`: the Base counts half a day for every work Saturday of a leave range from 2026-11-01, hrms a whole day for each
  one but the half day a Leave Application names, so each other Saturday gives half a day back.
- `NEG`: a negative closing balance of the year before, carried as the Base does (`leave_opening`).

A row has the type "Leave Adjustment" because hrms sums only the ledger rows of that type (and of allocations) into the
balance of an allocation, the rows of any other type are not leave taken; its name carries `MARK`, the kind and the
source, which is how it is found again. `sync` runs when a late or early request changes state, after HR posts a leave,
and every night (the net for a leave cancelled by hand), so a run in the middle of a crash only leaves a stale row until
the next one. Every row is read from the database again, so a second run changes nothing.
"""

from datetime import date

import frappe
from frappe.utils import flt, getdate, nowdate
from hrms.hr.doctype.leave_application import leave_application as hrms_leave

from vet_hrm import lark_map
from vet_hrm import leave_rules as L
from vet_hrm.attendance.engine import LATE_EARLY_TYPES
from vet_hrm.requests import rules as R
from vet_hrm.requests.guards import work_saturdays

LEDGER, ALLOCATION, REQUEST, LEAVE = (
	"Leave Ledger Entry",
	"Leave Allocation",
	"VET HR Request",
	"Leave Application",
)
ROW_TYPE = "Leave Adjustment"
MARK = "VETHRM"
LATE, SATURDAY, NEGATIVE = "LATE", "SAT", "NEG"
FROM = lark_map.CUTOVER  # the quarter days of requests starting from here are this module's
JOB = "vet_hrm:leave_ledger"


def _key(kind: str, *parts: str) -> str:
	return ":".join((MARK, kind, *parts))


def _rows(employee: str, prefix: str, extras: list | None = None) -> dict[str, tuple[str, tuple]]:
	"""The derived rows of the employee whose key starts with `prefix`: key -> (row name, (leaves, from, to)). A key
	found twice (two runs at once) keeps its first row; the names of the others go to `extras`."""
	found: dict[str, tuple[str, tuple]] = {}
	for row in frappe.get_all(
		LEDGER,
		{
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"transaction_type": ROW_TYPE,
			"transaction_name": ["like", f"{prefix}%"],
			"docstatus": 1,
		},
		["name", "transaction_name", "leaves", "from_date", "to_date"],
		order_by="creation asc, name asc",
	):
		if row.transaction_name in found:
			if extras is not None:
				extras.append(row.name)
			continue
		found[row.transaction_name] = (
			row.name,
			(flt(row.leaves), getdate(row.from_date), getdate(row.to_date)),
		)
	return found


def _lock(employee: str) -> None:
	"""One writer per employee: a second run waits here and then reads the rows the first one wrote."""
	frappe.db.get_value("Employee", employee, "name", for_update=True)


def _apply(employee: str, prefix: str, wanted: dict[str, tuple]) -> None:
	"""Make the rows under `prefix` the wanted ones: the changed or unwanted go, the missing are written."""
	_lock(employee)
	extras: list[str] = []
	have = _rows(employee, prefix, extras)
	drop, write = L.changed_rows({key: row for key, (_, row) in have.items()}, wanted)
	for name in extras:
		frappe.db.delete(LEDGER, {"name": name})
	for key in drop:
		frappe.db.delete(LEDGER, {"name": have[key][0]})
	for key in write:
		leaves, start, end = wanted[key]
		doc = frappe.get_doc(
			{
				"doctype": LEDGER,
				"employee": employee,
				"company": frappe.db.get_value(
					"Employee", employee, "company"
				),  # ignore_links skips the fetch
				"leave_type": R.ANNUAL_LEAVE,
				"transaction_type": ROW_TYPE,
				"transaction_name": key,
				"leaves": leaves,
				"from_date": start,
				"to_date": end,
				"is_carry_forward": 0,
				"is_expired": 0,
				"is_lwp": 0,
			}
		)
		doc.flags.ignore_links = True  # the key names no document
		doc.docstatus = 1  # submitted on insert, as the Lark import does
		doc.insert(ignore_permissions=True)


def _balance(employee: str, on) -> float:
	"""The hrms balance on `on`: the body of `get_leave_balance_on` without its read check, which an approver's session
	may fail (the caller has checked what the session may do)."""
	on = getdate(on)
	allocation = hrms_leave.get_leave_allocation_records(employee, on, R.ANNUAL_LEAVE).get(
		R.ANNUAL_LEAVE, frappe._dict()
	)
	return flt(
		hrms_leave.get_remaining_leaves(
			allocation,
			hrms_leave.get_leaves_for_period(employee, R.ANNUAL_LEAVE, allocation.from_date, on),
			on,
			hrms_leave.get_allocation_expiry_for_cf_leaves(
				employee, R.ANNUAL_LEAVE, nowdate(), allocation.from_date
			),
			hrms_leave.get_manually_expired_leaves(employee, R.ANNUAL_LEAVE, allocation.from_date, on),
		).leave_balance
	)


def leave_credit(leave, first=None, last=None) -> float:
	"""The days a Leave Application of `employee` deducts beyond the Base inside `first`..`last` (see `SAT`)."""
	start, end = max(getdate(leave.from_date), first or L.HALF_SATURDAY_FROM), getdate(leave.to_date)
	end = min(end, last or end)
	if start > end:
		return 0.0
	half = getdate(leave.half_day_date) if leave.half_day and leave.half_day_date else None
	return L.saturday_credit(work_saturdays(leave.employee, R.ANNUAL_LEAVE, start, end), half)


def _saturday_rows(employee: str, allocation) -> dict[str, tuple]:
	first, last = max(getdate(allocation.from_date), L.HALF_SATURDAY_FROM), getdate(allocation.to_date)
	rows = {}
	for leave in frappe.get_all(
		LEAVE,
		{
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 1,
			"status": "Approved",
			"from_date": ["<=", last],
			"to_date": [">=", first],
		},
		["name", "employee", "from_date", "to_date", "half_day", "half_day_date"],
	):
		if credit := leave_credit(leave, first, last):
			rows[_key(SATURDAY, leave.name, allocation.name)] = (
				credit,
				max(getdate(leave.from_date), first),
				last,
			)
	return rows


def _late_rows(employee: str, allocation, have: dict[str, tuple[str, tuple]]) -> tuple[dict, list[str]]:
	"""The quarter-day rows of the allocation and the requests that were short of balance. shortcut: a row reduces the
	days newly allocated, not the carried ones, so after 31 March it no longer eats into a balance that expired."""
	last = getdate(allocation.to_date)
	first = max(getdate(allocation.from_date), FROM)
	if last < first:
		return {}, []
	requests = frappe.get_all(
		REQUEST,
		{
			"employee": employee,
			"status": R.APPROVED,
			"uses_annual_leave": 1,
			"request_type": ["in", sorted(LATE_EARLY_TYPES)],
			"start_at": ["between", [f"{first} 00:00:00", f"{last} 23:59:59"]],
		},
		["name", "start_at"],
		order_by="start_at asc, name asc",
	)
	if not requests:
		return {}, []
	# The balance today (the carried days still count), or on the last request when it is later, without the rows this
	# allocation already holds, so a second run decides on the same number.
	on = min(last, max(getdate(nowdate()), getdate(requests[-1].start_at)))
	taken = sum(leaves for _, (leaves, start, _end) in have.values() if first <= start <= on)
	kept = L.quarter_days_kept(len(requests), _balance(employee, on) - taken)
	rows = {
		_key(LATE, request.name): (-L.QUARTER_DAY, getdate(request.start_at), last)
		for request in requests[:kept]
	}
	return rows, [request.name for request in requests[kept:]]


def sync(employee: str, apply: bool = True, year: int | None = None) -> list[str]:
	"""Make the `SAT` and `LATE` rows of the employee what their sources say; returns the late or early requests that
	could not take their quarter day because the balance was short (of the allocations of `year`, which only a read
	without `apply` takes: a write always reconciles every allocation). Without `apply` nothing is written."""
	if apply:
		_lock(employee)
	allocations = frappe.get_all(
		ALLOCATION,
		{
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 1,
			"to_date": [">=", L.HALF_SATURDAY_FROM],
		},
		["name", "from_date", "to_date"],
		order_by="from_date asc",
	)
	if year and not apply:
		allocations = [a for a in allocations if getdate(a.from_date).year <= year <= getdate(a.to_date).year]
	if apply:
		_apply(
			employee,
			_key(SATURDAY, ""),
			{k: v for a in allocations for k, v in _saturday_rows(employee, a).items()},
		)
	have = _rows(employee, _key(LATE, ""))
	wanted, short = {}, []
	for allocation in allocations:
		rows, lost = _late_rows(employee, allocation, have)
		wanted |= rows
		short += lost
	if apply:
		_apply(employee, _key(LATE, ""), wanted)
	return short


def set_negative(employee: str, year: int, days: float) -> None:
	"""The negative balance the year opens with: `days` below zero from 1 January to 31 December (none: no row)."""
	key = _key(NEGATIVE, employee, str(year))
	row = {key: (-round(days, L.P), date(year, 1, 1), date(year, 12, 31))} if days > 0 else {}
	_apply(employee, key, row)


def negative_year(employee: str, year: int) -> float:
	"""The days below zero `set_negative` holds for the year."""
	have = _rows(employee, _key(NEGATIVE, employee, str(year)))
	return round(-sum(leaves for _, (leaves, _start, _end) in have.values()), L.P)


def negative_employees(year: int) -> list[str]:
	"""The employees `set_negative` holds a row of `year` for."""
	return frappe.get_all(
		LEDGER,
		{
			"transaction_type": ROW_TYPE,
			"transaction_name": ["like", f"{_key(NEGATIVE, '%')}:{year}"],
			"docstatus": 1,
		},
		pluck="employee",
	)


def _safe(work, employee: str) -> None:
	"""One employee's writes in a savepoint: a refusal rolls them back and is logged, never raised into the caller (the
	nightly run is the net)."""
	frappe.db.savepoint("leave_ledger_row")
	try:
		work(employee)
	except Exception:
		frappe.db.rollback(save_point="leave_ledger_row")
		frappe.log_error(title="Leave ledger", reference_doctype="Employee", reference_name=employee)


def sync_request(doc, method=None) -> None:
	"""Controller hook of a VET HR Request: a late or early request on annual leave moved, so its quarter day does."""
	if doc.request_type in LATE_EARLY_TYPES and doc.uses_annual_leave:
		_safe(sync, doc.employee)


def sync_leave(employee: str) -> None:
	"""After HR posts a Leave Application: the Saturdays it ranges over."""
	_safe(sync, employee)


def sync_all() -> dict:
	"""Every employee with an annual-leave allocation or a derived row. Counts only."""
	employees = set(
		frappe.get_all(
			ALLOCATION,
			{"leave_type": R.ANNUAL_LEAVE, "docstatus": 1, "to_date": [">=", L.HALF_SATURDAY_FROM]},
			pluck="employee",
		)
	) | set(
		frappe.get_all(
			LEDGER,
			{"transaction_type": ROW_TYPE, "transaction_name": ["like", f"{MARK}:%"], "docstatus": 1},
			pluck="employee",
		)
	)
	for employee in sorted(employees):
		_safe(sync, employee)
	return {"employees": len(employees)}


def nightly() -> None:
	"""Queue the run over every employee (one job at a time)."""
	frappe.enqueue("vet_hrm.leave_ledger.sync_all", queue="resolve", job_id=JOB, deduplicate=True)
