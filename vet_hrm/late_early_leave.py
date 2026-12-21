"""Annual leave taken by late arrivals and early leaves.

Lark deducts 0.25 day of annual leave for every approved late-arrival or early-leave request that uses annual leave.
ERP keeps such a request as a `VET HR Request` only (Lark-carried or native), so the deduction is one Leave Adjustment
of the allocation: hrms allows one submitted adjustment per allocation, and in the import's `leave_applications` mode
(the leave days reach the ledger through Leave Applications) that slot is free. The Lark import (`lark_import.leave`)
recomputes it on every run: it counts the approved requests that start inside the allocation period and, when the days
differ from the adjustment it made, cancels that adjustment and submits a new one, so a withdrawn or rejected request
gives its quarter day back and a second run changes nothing. An adjustment HR made is never touched. The days stop at
the balance left at the end of the period, on purpose: the deduction never makes the year-end balance negative on its
own (hrms checks only the balance of the posting date). The allocation is then listed.

    bench --site <site> execute vet_hrm.late_early_leave.report --kwargs '{"year": 2026}'

is the read-only preview: counts and Employee ids only, never a day count of a person.

This is the Lark path: it owns the requests that start before 2027-01-01 (the Base's time). From 2027-01-01 the quarter
day of a request approved in ERP is a row of the leave ledger (`leave_ledger`, kept in step on every approval, rejection
and cancellation, and every night), under the same cap: it never takes a balance below zero, and the employees short of
balance are listed for HR (`report`, `short_of_balance`).
"""

import frappe
from frappe.utils import add_days, flt, getdate
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

from vet_hrm import lark_map, leave_ledger
from vet_hrm.attendance.engine import LATE_EARLY_TYPES
from vet_hrm.requests import rules as R

REQUEST = "VET HR Request"  # approval.py names it too, but imports the Lark import
DAY = 0.25
# Marks the Leave Adjustment of the import's `leave_applications` mode; the used-days one carries `USED_REASON`.
REASON = "Đi trễ, về sớm dùng phép năm"


def requests_in(employee: str, from_date, to_date) -> int:
	"""The approved late-arrival and early-leave requests on annual leave that start inside the period and before 2027."""
	to_date = min(getdate(to_date), add_days(lark_map.CUTOVER, -1))
	if getdate(from_date) > to_date:
		return 0
	return frappe.db.count(
		REQUEST,
		{
			"employee": employee,
			"status": R.APPROVED,
			"uses_annual_leave": 1,
			"request_type": ["in", sorted(LATE_EARLY_TYPES)],
			"start_at": ["between", [f"{getdate(from_date)} 00:00:00", f"{to_date} 23:59:59"]],
		},
	)


def days(employee: str, from_date, to_date) -> float:
	return round(DAY * requests_in(employee, from_date, to_date), lark_map.DAY_PRECISION)


def within_balance(employee: str, leave_type: str, to_date, wanted: float, given_back: float = 0) -> float:
	"""`wanted` days, at most the balance on `to_date` once the days of the adjustment about to be replaced
	(`given_back`) are counted back in; never below 0."""
	if not wanted:
		return 0.0
	balance = flt(get_leave_balance_on(employee, leave_type, getdate(to_date))) + flt(given_back)
	return round(max(min(wanted, balance), 0), lark_map.DAY_PRECISION)


def report(year: int) -> dict:
	"""Read-only: for each annual-leave allocation of the leave year, whether its adjustment already holds the days of
	the approved requests (the Lark path), and which employees' requests of 2027 on are short of balance (the ledger
	path). Employee ids only."""
	allocations = frappe.get_all(
		"Leave Allocation",
		{
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 1,
			"custom_lark_legacy_key": [
				"is",
				"set",
			],  # the allocations of the Lark import: the ones it recomputes
			"from_date": ["<=", f"{year}-12-31"],
			"to_date": [">=", f"{year}-01-01"],
		},
		["name", "employee", "from_date", "to_date"],
	)
	changes, short, other = [], [], []
	requests = 0
	for allocation in allocations:
		count = requests_in(allocation.employee, allocation.from_date, allocation.to_date)
		adjustments = frappe.get_all(
			"Leave Adjustment",
			{"leave_allocation": allocation.name, "docstatus": 1},
			["leaves_to_adjust", "adjustment_type", "reason_for_adjustment", "amended_from"],
		)
		if any(a.amended_from or a.reason_for_adjustment != REASON for a in adjustments):
			if count:
				other.append(
					allocation.employee
				)  # the slot is taken (HR's, or the import's own used days): nothing is deducted
			continue
		own = sum(flt(a.leaves_to_adjust) for a in adjustments)
		wanted = round(DAY * count, lark_map.DAY_PRECISION)
		deduct = within_balance(allocation.employee, R.ANNUAL_LEAVE, allocation.to_date, wanted, own)
		requests += count
		if deduct != round(own, lark_map.DAY_PRECISION):
			changes.append(allocation.employee)
		if deduct < wanted:
			short.append(allocation.employee)
	if year >= lark_map.CUTOVER.year:
		holders = frappe.get_all(
			"Leave Allocation",
			{
				"leave_type": R.ANNUAL_LEAVE,
				"docstatus": 1,
				"from_date": ["<=", f"{year}-12-31"],
				"to_date": [">=", f"{year}-01-01"],
			},
			pluck="employee",
		)
		short += [
			employee for employee in set(holders) if leave_ledger.sync(employee, apply=False, year=year)
		]
	return {
		"site": frappe.local.site,
		"year": year,
		"counts": {
			"requests": requests,
			"allocations": len(allocations),
			"to_change": len(changes),
			"short_of_balance": len(set(short)),
			"other_adjustment": len(other),
		},
		"to_change": sorted(changes),
		"short_of_balance": sorted(set(short)),
		"other_adjustment": sorted(other),
	}
