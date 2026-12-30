"""Rows of the annual-leave ledger that hrms does not write, kept in step with the requests and leave of ERP.

hrms deducts leave through its own Leave Applications and one Leave Adjustment per allocation, which refuses to go below
the balance. Three Base rules need more, so each is a derived row of the Leave Ledger Entry, one per source and always
recomputed from the source (`sync`), never accumulated:

- `LATE`: the quarter day of an approved late-arrival or early-leave request on annual leave (from 2027-01-01; the Lark
  import owns the earlier ones, see `late_early_leave`), a one-day row dated the request's day. The owner's cap stays:
  the quarter days never take the balance below zero (the earliest requests win) and `sync` answers the requests that
  were short, for HR's list.
- `SAT`: the Base counts half a day for every work Saturday of a leave range from 2026-11-01, hrms a whole day for each
  one but the half day a Leave Application names, so each other Saturday gives half a day back (`SATW` and `SATC` for
  the Saturdays inside the carry window, see `_saturday_rows`).
- `MAN`: the days HR entered by hand as used in the Base (`set_manual`), for the 2026 allocations whose other used days
  are Leave Applications.
- `NEG`: a negative closing balance of the year before, carried as the Base does (`leave_opening`).

One more row holds no days: `OPEN` marks that the opening of a year settled the employee (`set_opened`), which is what
closes the year before for them. It is here so that whatever restores the leave tables takes the mark back too. Its type is
Leave Period, which no balance of hrms reads.

The Base takes every deduction from the carried days until they expire (31 March) and then from the new ones, as hrms
does for a leave: hrms counts as leave taken only the ledger rows of a Leave Application or a Leave Encashment inside a
period, so `LATE` is a Leave Encashment row and falls in the carry window or after it by its day. `SAT` and `NEG` add
days, which hrms counts only as Leave Adjustment rows (the new days of the allocation). A row's name carries `MARK`, the
kind and the source, which is how it is found again. `sync` runs when a late or early request changes state, after HR
posts a leave, once more in a job when that change is committed (`resync`), and every night (the net for a leave
cancelled by hand), so a run in the middle of a crash only leaves a stale row until the next one. Every row is read from
the database again, so a second run changes nothing.
"""

from datetime import date

import frappe
from frappe.utils import add_days, flt, getdate, nowdate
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
ENCASHMENT = "Leave Encashment"  # hrms counts only these (and leave applications) as leaves taken
PERIOD = "Leave Period"  # the type of the marks: hrms counts none of these
MARK = "VETHRM"
LATE, SATURDAY, SATURDAY_WINDOW, SATURDAY_CARRIED, NEGATIVE = "LATE", "SAT", "SATW", "SATC", "NEG"
MANUAL, OPENED = "MAN", "OPEN"
SATURDAYS = f"{MARK}:{SATURDAY}"  # the prefix of all three Saturday kinds
SIMULATION = "leave_ledger_late"
TYPE_OF = {LATE: ENCASHMENT, MANUAL: ENCASHMENT, OPENED: PERIOD}  # the others are Leave Adjustment
FROM = lark_map.CUTOVER  # the quarter days of requests starting from here are this module's
JOB = "vet_hrm:leave_ledger"


def _key(kind: str, *parts: str) -> str:
	return ":".join((MARK, kind, *parts))


def _rows(
	employee: str, prefix: str, extras: list | None = None, leave_type: str = R.ANNUAL_LEAVE
) -> dict[str, tuple[str, tuple]]:
	"""The derived rows of the employee whose key starts with `prefix`: key -> (row name, (leaves, from, to)). A key
	found twice (two runs at once) keeps its first row; the names of the others go to `extras`."""
	found: dict[str, tuple[str, tuple]] = {}
	for row in frappe.get_all(
		LEDGER,
		{
			"employee": employee,
			"leave_type": leave_type,
			"transaction_type": ["in", [ROW_TYPE, ENCASHMENT]],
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
	"""One writer per employee at a time: a second run waits here. What its transaction had read before stays as it was
	(REPEATABLE READ), so only a run that starts with this lock (`resync`) surely sees the first one's rows."""
	frappe.db.get_value("Employee", employee, "name", for_update=True)


def _apply(
	employee: str, prefix: str, wanted: dict[str, tuple], lock: bool = True, leave_type: str = R.ANNUAL_LEAVE
) -> bool:
	"""Make the rows under `prefix` the wanted ones: the changed or unwanted go, the missing are written. True when
	anything was written or removed."""
	if lock:
		_lock(employee)
	extras: list[str] = []
	have = _rows(employee, prefix, extras, leave_type)
	drop, write = L.changed_rows({key: row for key, (_, row) in have.items()}, wanted)
	for name in extras:
		frappe.db.delete(LEDGER, {"name": name})
	for key in drop:
		frappe.db.delete(LEDGER, {"name": have[key][0]})
	for key in write:
		_insert(employee, key, *wanted[key], leave_type)
	return bool(extras or drop or write)


def _insert(employee: str, key: str, leaves: float, start, end, leave_type: str = R.ANNUAL_LEAVE) -> str:
	doc = frappe.get_doc(
		{
			"doctype": LEDGER,
			"employee": employee,
			"company": frappe.db.get_value("Employee", employee, "company"),  # ignore_links skips the fetch
			"leave_type": leave_type,
			"transaction_type": TYPE_OF.get(key.split(":")[1], ROW_TYPE),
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
	return doc.insert(ignore_permissions=True).name


def given_back(employee: str, after: date, until: date) -> float:
	"""The half Saturdays given back for the leaves that start after `after`, up to `until`: hrms sums the given days that have
	started by the day it is asked for, so these are not among them."""
	return sum(
		leaves
		for _, (leaves, start, _) in _rows(employee, _key(SATURDAY, "")).values()
		if after < start <= until
	)


def _balance(employee: str, on, taken_to=None) -> float:
	"""The hrms balance on `on`: the body of `get_leave_balance_on` without its read check, which an approver's session
	may fail (the caller has checked what the session may do). `taken_to`: the leaves taken up to that later day count too."""
	on = getdate(on)
	taken_to = getdate(taken_to or on)
	allocation = hrms_leave.get_leave_allocation_records(employee, on, R.ANNUAL_LEAVE).get(
		R.ANNUAL_LEAVE, frappe._dict()
	)
	# The carry expiry is looked up as far as today or `on`, so a request dated after 31 March is judged without the
	# carried days even when it is approved before.
	to_date = max(getdate(nowdate()), on)
	return given_back(employee, on, taken_to) + flt(
		hrms_leave.get_remaining_leaves(
			allocation,
			hrms_leave.get_leaves_for_period(employee, R.ANNUAL_LEAVE, allocation.from_date, taken_to),
			on,
			hrms_leave.get_allocation_expiry_for_cf_leaves(
				employee, R.ANNUAL_LEAVE, to_date, allocation.from_date
			),
			hrms_leave.get_manually_expired_leaves(employee, R.ANNUAL_LEAVE, allocation.from_date, taken_to),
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


# What `days_taken` reads of a leave.
DAY_FIELDS = (
	"employee",
	"leave_type",
	"from_date",
	"to_date",
	"half_day",
	"half_day_date",
	"total_leave_days",
)


def days_taken(leave, first=None, last=None) -> float:
	"""The days a leave takes once it is posted, those inside `first`..`last` when given. hrms counts every Saturday of the
	range whole but the one named as the half day; the ledger gives the other halves of an annual leave back, and of no other
	type. A leave that runs past `first` or `last` is counted part by part, as hrms posts one over two allocations."""
	days = flt(leave.total_leave_days)
	if first:
		start, end = getdate(leave.from_date), getdate(leave.to_date)
		if start < getdate(first) or end > getdate(last):
			start, end = max(start, getdate(first)), min(end, getdate(last))
			part = hrms_leave.get_number_of_leave_days(
				leave.employee, leave.leave_type, start, end, leave.half_day, leave.half_day_date
			)
			# hrms answers -0.5 for a holiday alone beside a half day named elsewhere
			days = max(flt(part), 0.0)
	return days - leave_credit(leave, first, last) if leave.leave_type == R.ANNUAL_LEAVE else days


def _carry(employee: str, allocation) -> tuple[float, date | None]:
	"""The days an allocation carries in and the day they expire; (0, None) for one without."""
	record = hrms_leave.get_leave_allocation_records(employee, allocation.to_date, R.ANNUAL_LEAVE).get(
		R.ANNUAL_LEAVE
	)
	expiry = hrms_leave.get_allocation_expiry_for_cf_leaves(
		employee, R.ANNUAL_LEAVE, allocation.to_date, allocation.from_date
	)
	if not (record and expiry and flt(record.unused_leaves) > 0):
		return 0.0, None
	return flt(record.unused_leaves), getdate(expiry)


def _saturday_rows(employee: str, allocation) -> dict[str, tuple]:
	"""The give-back rows of the allocation. hrms takes a leave's days from the carried days until they expire and the
	rest from the new ones, so a Saturday inside that window only reaches the new days by what the carried days could
	not cover (`SATW`, one row); a Saturday after it gives its half day back to the new days."""
	first, last = max(getdate(allocation.from_date), L.HALF_SATURDAY_FROM), getdate(allocation.to_date)
	carry, expiry = _carry(employee, allocation)
	later = max(first, add_days(expiry, 1)) if expiry else first
	rows, in_window = {}, 0.0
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
		if expiry:
			in_window += leave_credit(leave, first, expiry)
		if credit := leave_credit(leave, later, last):
			rows[_key(SATURDAY, leave.name, allocation.name)] = (
				credit,
				max(getdate(leave.from_date), later),
				last,
			)
	if in_window:
		taken = -hrms_leave.get_leaves_for_period(employee, R.ANNUAL_LEAVE, allocation.from_date, expiry)
		new_days = L.window_credit(carry, taken, in_window)
		if new_days:
			rows[_key(SATURDAY_WINDOW, allocation.name)] = (new_days, getdate(allocation.from_date), last)
		# The rest is a carried day given back: it counts until the carried days expire, and not after.
		if carried := round(in_window - new_days, L.P):
			rows[_key(SATURDAY_CARRIED, allocation.name)] = (carried, getdate(allocation.from_date), expiry)
	return rows


def _settle_saturdays(employee: str, allocations: list, lock: bool = True) -> None:
	_apply(
		employee,
		SATURDAYS,
		{k: v for a in allocations for k, v in _saturday_rows(employee, a).items()},
		lock,
	)


def quarter_days(employee: str, first, last) -> float:
	"""The annual leave the `LATE` rows take from `first` to `last`."""
	rows = _rows(employee, _key(LATE, "")).values()
	return -sum(leaves for _, (leaves, day, _) in rows if getdate(first) <= day <= getdate(last))


def _late_rows(employee: str, allocations: list) -> tuple[dict, list[str]]:
	"""The quarter-day rows of the allocations and the requests that were short of balance, decided on hrms's own
	balance: every row goes in (earliest request first) and stays only if the balance at `on` is not below zero, so the
	carried days are used first, as the Base does, and the cap is the one hrms reports. It runs in a savepoint that is
	rolled back: `sync` writes the difference."""
	rows, short = {}, []
	frappe.db.savepoint(SIMULATION)
	try:
		extras: list[str] = []
		stale = _rows(employee, _key(LATE, ""), extras)
		for name in [name for name, _ in stale.values()] + extras:
			frappe.db.delete(LEDGER, {"name": name})
		_settle_saturdays(
			employee, allocations, lock=False
		)  # the balance below has the give-backs of the leaves
		for allocation in allocations:
			last = getdate(allocation.to_date)
			first = max(getdate(allocation.from_date), FROM)
			requests = (
				frappe.get_all(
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
				if first <= last
				else []
			)
			if not requests:
				continue
			expiry = _carry(employee, allocation)[1]
			# The balance today, or on the last request when it is later: nothing already taken may be left below zero.
			on = min(last, max(getdate(nowdate()), getdate(requests[-1].start_at)))
			for request in requests:
				day, key = getdate(request.start_at), _key(LATE, request.name)
				name = _insert(employee, key, -L.QUARTER_DAY, day, day)
				if in_window := bool(expiry and day <= expiry):
					_settle_saturdays(
						employee, allocations, lock=False
					)  # a day taken there moves their give-back
				if round(_balance(employee, on), L.P) < 0:
					frappe.db.delete(LEDGER, {"name": name})
					if in_window:
						_settle_saturdays(employee, allocations, lock=False)
					short.append(request.name)
				else:
					rows[key] = (-L.QUARTER_DAY, day, day)
	finally:
		frappe.db.rollback(save_point=SIMULATION)
	return rows, short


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
	wanted, short = _late_rows(employee, allocations)
	if apply:
		# The quarter days first: the Saturdays' give-back reads the days taken inside the carry window.
		_apply(employee, _key(LATE, ""), wanted)
		_settle_saturdays(employee, allocations)
	return short


def set_negative(employee: str, year: int, days: float) -> None:
	"""The negative balance the year opens with: `days` below zero from 1 January to 31 December (none: no row)."""
	key = _key(NEGATIVE, employee, str(year))
	row = {key: (-round(days, L.P), date(year, 1, 1), date(year, 12, 31))} if days > 0 else {}
	_apply(employee, key, row)


def opened(employee: str, year: int) -> bool:
	"""Whether the opening of `year` settled the employee."""
	mark = {"employee": employee, "transaction_name": _key(OPENED, str(year)), "docstatus": 1}
	return bool(frappe.db.exists(LEDGER, mark))


def year_opened(year: int) -> bool:
	"""Whether `year` is opened at all: the opening marked somebody. Before it, an allocation of the year holds at most
	the seniority day the accrual gave, so it is nobody's balance."""
	return bool(frappe.db.exists(LEDGER, {"transaction_name": _key(OPENED, str(year)), "docstatus": 1}))


def set_opened(employee: str, year: int) -> None:
	"""Mark that the opening of `year` settled the employee, once. Only `leave_opening` calls it, never the accrual."""
	if not opened(employee, year):
		start = date(year, 1, 1)
		_insert(employee, _key(OPENED, str(year)), 0, start, start)


def set_manual(employee: str, source: str, days: float, start, leave_type: str = R.ANNUAL_LEAVE) -> bool:
	"""The days HR entered by hand as used in the Base (no request behind them), for the allocation the Lark record
	`source` made: one Leave Encashment row dated `start`, the allocation's first day, so hrms counts them as leave taken
	(none: no row). Written by the 2026 import when Leave Applications carry the rest of the used days. Refused when no
	submitted allocation starts on `start`: hrms never counts a row outside one, and takes a later day off the new days
	instead of the carried ones."""
	key = _key(MANUAL, source)
	start = getdate(start)
	allocation = {"employee": employee, "leave_type": leave_type, "docstatus": 1, "from_date": start}
	if days > 0 and not frappe.db.exists(ALLOCATION, allocation):
		frappe.throw(
			f"Manual days refused: no submitted {leave_type} allocation of this employee starts on {start}"
		)
	row = {key: (-round(days, L.P), start, start)} if days > 0 else {}
	return _apply(employee, key, row, leave_type=leave_type)


def window_giveback(employee: str, first) -> float:
	"""The half days given back for Saturdays inside the carry window of the allocation that starts on `first` (the
	`SATW` and `SATC` rows, dated that day): the days the carry-forward loses to a whole Saturday that the Base counts
	as half."""
	rows = frappe.get_all(
		LEDGER,
		{
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"transaction_type": ROW_TYPE,
			"transaction_name": ["like", f"{SATURDAYS}_:%"],
			"from_date": getdate(first),
			"docstatus": 1,
		},
		["transaction_name", "leaves"],
	)
	return round(
		sum(
			flt(r.leaves)
			for r in rows
			if r.transaction_name.split(":")[1] in (SATURDAY_WINDOW, SATURDAY_CARRIED)
		),
		L.P,
	)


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
	nightly run is the net). A deadlock is raised: it ended the whole transaction, the savepoint too, and a job that
	raises it is run again."""
	frappe.db.savepoint("leave_ledger_row")
	try:
		work(employee)
	except frappe.QueryDeadlockError:
		raise
	except Exception:
		frappe.db.rollback(save_point="leave_ledger_row")
		frappe.log_error(title="Leave ledger", reference_doctype="Employee", reference_name=employee)


def resync(employee: str) -> None:
	"""`sync` in a transaction of its own, for a job: the lock comes before its reads, those inside hrms too, and goes at
	the next commit. It ends the caller's transaction."""
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- only jobs call this, see the docstring
	_safe(sync, employee)


def _resync_later(employee: str) -> None:
	# Not deduplicated: a job already queued or running may have read before this commit.
	frappe.enqueue(
		"vet_hrm.leave_ledger.resync", queue="resolve", enqueue_after_commit=True, employee=employee
	)


def sync_request(doc, method=None) -> None:
	"""Controller hook of a VET HR Request: a late or early request on annual leave moved, so its quarter day does."""
	before = doc.get_doc_before_save()
	# Only an approved request holds a day. Else a draft saved from the form would lock the Employee after its own row, the
	# other way round than `approval.take_turn`.
	if R.APPROVED not in (doc.status, before and before.status):
		return
	if doc.request_type in LATE_EARLY_TYPES and doc.uses_annual_leave:
		from vet_hrm.requests.approval import CARRY_FLAG  # approval may reach this module on import

		if doc.flags.get(CARRY_FLAG):
			# One carry-over saves many records: no job for each, the nightly run is their net.
			_safe(sync, doc.employee)
		else:
			sync_leave(doc.employee)


def sync_leave(employee: str) -> None:
	"""Write the rows now, and again once this transaction is committed: it may not see what another one has just
	committed. Also called after HR posts a Leave Application, for the Saturdays it ranges over."""
	_safe(sync, employee)
	_safe(_resync_later, employee)


def sync_all(commit: bool = False) -> dict:
	"""Every employee with an annual-leave allocation or a derived row. Counts only. `commit` is for the job: one
	transaction per employee, so that no row lock outlives its employee."""
	employees = set(
		frappe.get_all(
			ALLOCATION,
			{"leave_type": R.ANNUAL_LEAVE, "docstatus": 1, "to_date": [">=", L.HALF_SATURDAY_FROM]},
			pluck="employee",
		)
	) | set(
		frappe.get_all(
			LEDGER,
			{
				"transaction_type": ["in", [ROW_TYPE, ENCASHMENT]],
				"transaction_name": ["like", f"{MARK}:%"],
				"docstatus": 1,
			},
			pluck="employee",
		)
	)
	for employee in sorted(employees):
		if commit:
			resync(employee)
		else:
			_safe(sync, employee)
	return {"employees": len(employees)}


def nightly() -> None:
	"""Queue the run over every employee (one job at a time)."""
	frappe.enqueue(
		"vet_hrm.leave_ledger.sync_all", queue="resolve", job_id=JOB, deduplicate=True, commit=True
	)
