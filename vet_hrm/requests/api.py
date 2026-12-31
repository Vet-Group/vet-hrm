"""What the requests hand to attendance and payroll for one employee and one month. Approved records only; no amount.

`month` is "YYYY-MM" or a date inside the month.
"""

from collections import defaultdict

import frappe
from frappe.utils import get_datetime, getdate
from hrms.utils.holiday_list import get_holiday_list_ranges_for_employees

from vet_hrm.attendance import days_off
from vet_hrm.requests import rules as R

REQUEST, ADVANCE, TYPE = "VET HR Request", "VET Salary Advance", "VET Request Type"
ITEM = "VET Designer OT Item"


def _holidays(employee: str, start, end) -> set:
	"""The days off of the employee's holiday list between two dates, but for the Sundays (`days_off`)."""
	return set(days_off.between(employee, start, end))


def _day_type(employee: str, day) -> str:
	"""The day type of overtime on `day`: a day the company closes without pay is no public holiday."""
	days = days_off.between(employee, day, day)
	return R.day_type(day, days.keys() - days_off.without_pay(days))


def month_requests(employee: str, month) -> list[dict]:
	"""Approved request-days of the month, sorted by date: (date, session, type, counts_as_workday, voids_punch,
	uses_annual_leave, cong), from VET HR Requests (overtime aside) and approved Leave Applications."""
	return month_requests_of([employee], month).get(employee, [])


def month_requests_of(employees: list[str], month) -> dict[str, list[dict]]:
	"""The `month_requests` of each of `employees` who asked for anything, in as many reads as for one of them."""
	return requests_of_months(employees, [month])[0]


def requests_of_months(employees: list[str], months: list) -> list[dict[str, list[dict]]]:
	"""The `month_requests_of` of each of `months`, given oldest first, in as many reads as for one of them."""
	if not employees:
		return [{} for _ in months]
	bounds = [R.month_bounds(month) for month in months]
	first, last = bounds[0][0], bounds[-1][1]
	requests, leaves = defaultdict(list), defaultdict(list)
	for doc in frappe.get_all(
		REQUEST,
		filters={
			"employee": ["in", employees],
			"status": R.APPROVED,
			"leave_application": ["is", "not set"],
			"start_at": ["<=", f"{last} 23:59:59"],
			"end_at": [">=", f"{first} 00:00:00"],
		},
		fields=[
			"employee",
			"request_type",
			"session",
			"start_at",
			"end_at",
			"uses_annual_leave",
			"override_cong",
		],
	):
		requests[doc.employee].append(doc)
	for leave in frappe.get_all(
		"Leave Application",
		filters={
			"employee": ["in", employees],
			"status": "Approved",
			"docstatus": 1,
			"from_date": ["<=", last],
			"to_date": [">=", first],
		},
		fields=[
			"employee",
			"leave_type",
			"custom_request_type",
			"custom_session",
			"from_date",
			"to_date",
			"half_day",
			"half_day_date",
		],
	):
		leaves[leave.employee].append(leave)
	asked = [employee for employee in employees if employee in requests or employee in leaves]
	if not asked:
		return [{} for _ in months]
	# One read of the type table, of the leave without pay and of the holidays of the whole period.
	kinds = {
		kind.name: kind
		for kind in frappe.get_all(
			TYPE, fields=["name", "counts_as_workday", "voids_punch", "cong_per_shift", "is_overtime"]
		)
	}
	unpaid = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
	spans = [(getdate(doc.start_at), getdate(doc.end_at)) for docs in requests.values() for doc in docs]
	spans += [(getdate(doc.from_date), getdate(doc.to_date)) for docs in leaves.values() for doc in docs]
	companies = dict(
		frappe.get_all("Employee", filters={"name": ["in", asked]}, fields=["name", "company"], as_list=True)
	)
	lists = get_holiday_list_ranges_for_employees(
		companies, min(start for start, _ in spans), max(end for _, end in spans)
	)
	holidays = days_off.in_ranges(lists)
	return [
		{
			employee: _request_days(
				requests[employee],
				leaves[employee],
				kinds,
				unpaid,
				holidays.get(employee, {}),
				start,
				end,
			)
			for employee in asked
		}
		for start, end in bounds
	]


def _request_days(requests, leaves, kinds: dict, unpaid: set, holidays: dict, first, last) -> list[dict]:
	"""The rows of `month_requests` for one person's `requests` and `leaves`; `holidays` are their days off by date."""
	closed = days_off.without_pay(holidays)
	rows = []
	for doc in requests:
		start, end = getdate(doc.start_at), getdate(doc.end_at)
		kind = kinds.get(doc.request_type) or frappe._dict()
		if kind.is_overtime or doc.request_type == R.DESIGN_OVERTIME:
			continue
		for day, cong in R.request_days(
			start,
			end,
			first,
			doc.session,
			R.earns_cong(doc.request_type, kind.counts_as_workday, doc.uses_annual_leave),
			kind.cong_per_shift,
			holidays,
			doc.override_cong,
		):
			rows.append(
				R.hr_request_day(
					day, doc.session, doc.request_type, kind.voids_punch, doc.uses_annual_leave, cong
				)
			)
	for leave in leaves:
		start, end = getdate(leave.from_date), getdate(leave.to_date)
		paid = leave.leave_type not in unpaid
		half = getdate(leave.half_day_date or leave.from_date) if leave.half_day else None
		# hrms refuses a leave of days off only: such a leave was granted, and taken off the balance, before the company
		# closed its days, so they still count.
		granted = all(day.weekday() == R.SUNDAY or day in holidays for day in R.days(start, end))
		for day in R.days(max(start, first), min(end, last)):
			if day.weekday() == R.SUNDAY or (day in holidays and not (granted and day in closed)):
				continue
			session = (leave.custom_session or R.MORNING) if day == half else R.FULL_DAY
			label = leave.custom_request_type or leave.leave_type
			rows.append(R.leave_day(day, session, label, paid, leave.leave_type == R.ANNUAL_LEAVE))
	return sorted(rows, key=lambda row: row["date"])


def _approved_overtime(month, until=None) -> dict:
	"""The filters of the approved overtime requests dated by their start in the month, or in the months up to `until`."""
	first, last = R.month_bounds(month)[0], R.month_bounds(until or month)[1]
	overtime_types = frappe.get_all(TYPE, filters={"is_overtime": 1}, pluck="name")
	return {
		"status": R.APPROVED,
		"request_type": ["in", overtime_types or [""]],
		"start_at": ["between", [f"{first} 00:00:00", f"{last} 23:59:59"]],
	}


def month_overtime(employee: str, month) -> list[tuple]:
	"""Approved overtime of the month, dated by its start: (date, day minutes, night minutes, day type NL/CN/NT)."""
	rows = []
	for doc in frappe.get_all(
		REQUEST,
		filters={"employee": employee, **_approved_overtime(month)},
		fields=["start_at", "end_at"],
		order_by="start_at asc",
	):
		start, end = get_datetime(doc.start_at), get_datetime(doc.end_at)
		if minutes := R.overtime_minutes(start, end):
			day = start.date()
			rows.append((day, *minutes, _day_type(employee, day)))
	return rows


def month_overtime_employees(month) -> set[str]:
	"""Who has approved overtime of the month long enough to be paid (`month_overtime` gives it), of everyone."""
	return {employee for employee, _day, _minutes in overtime_of_months([month])}


def overtime_of_months(months: list) -> list[tuple]:
	"""The overtime `month_overtime` gives in `months` (oldest first), of everyone in one read: (employee, date, minutes)."""
	rows = []
	for doc in frappe.get_all(
		REQUEST,
		filters=_approved_overtime(months[0], months[-1]),
		fields=["employee", "start_at", "end_at"],
	):
		start, end = get_datetime(doc.start_at), get_datetime(doc.end_at)
		if minutes := R.overtime_minutes(start, end):
			rows.append((doc.employee, start.date(), sum(minutes)))
	return rows


def month_sunday_trips(month) -> list[dict]:
	"""The Sunday credit of approved business trips dated by their start in the month, of everyone: employee, the day the
	trip starts and the credit HR typed. The Base pays it in money, so it never counts as a workday (`request_days`)."""
	first, last = R.month_bounds(month)
	return [
		{"employee": row.employee, "day": getdate(row.start_at), "cong": row.sunday_cong}
		for row in frappe.get_all(
			REQUEST,
			filters={
				"status": R.APPROVED,
				"request_type": R.BUSINESS_TRIP,
				"sunday_cong": [">", 0],
				"start_at": ["between", [f"{first} 00:00:00", f"{last} 23:59:59"]],
			},
			fields=["employee", "start_at", "sunday_cong"],
			order_by="start_at asc, name asc",
		)
	]


def _design_overtime_requests(month) -> tuple[list, dict[str, list[tuple]]]:
	"""The approved designer overtime requests dated by their start in the month, oldest first, and their items as
	(rate row, quantity) by request."""
	first, last = R.month_bounds(month)
	requests = frappe.get_all(
		REQUEST,
		filters={
			"status": R.APPROVED,
			"request_type": R.DESIGN_OVERTIME,
			"start_at": ["between", [f"{first} 00:00:00", f"{last} 23:59:59"]],
		},
		fields=["name", "employee", "start_at"],
		order_by="start_at asc, name asc",
	)
	items = {}
	for row in (
		frappe.get_all(
			ITEM,
			{"parent": ["in", [r.name for r in requests]], "parenttype": REQUEST},
			["parent", "item", "quantity"],
			order_by="idx asc",
		)
		if requests
		else []
	):
		items.setdefault(row.parent, []).append((row.item, int(row.quantity)))
	return requests, items


def month_design_overtime(month) -> list[dict]:
	"""Approved designer overtime requests dated by their start in the month, of everyone, oldest first: employee, day,
	day type (NL/CN/NT) and the items as (rate row, quantity). No price: the payroll run reads those."""
	requests, items = _design_overtime_requests(month)
	rows = []
	for doc in requests:
		day = getdate(doc.start_at)
		rows.append(
			{
				"employee": doc.employee,
				"day": day,
				"day_type": _day_type(doc.employee, day),
				"items": items.get(doc.name, []),
			}
		)
	return rows


def month_paid_rows(month) -> dict[str, list[tuple]]:
	"""Per kind, what the payroll inputs pay from the approved records of the month, each row led by the employee. Pay
	data, for the payroll run: it tells what changed since the inputs."""
	requests, items = _design_overtime_requests(month)
	overtime = frappe.get_all(REQUEST, _approved_overtime(month), ["employee", "start_at", "end_at"])
	return {
		# Day and night minutes apart, as they are paid: the same length at another hour is other pay.
		"overtime": [
			(r.employee, str(r.start_at), minutes)
			for r in overtime
			if (minutes := R.overtime_minutes(get_datetime(r.start_at), get_datetime(r.end_at)))
		],
		"design_overtime": [(r.employee, str(r.start_at), sorted(items.get(r.name, []))) for r in requests],
		"sunday_trip": [(t["employee"], t["day"], t["cong"]) for t in month_sunday_trips(month)],
		"advance": [(a.employee, a.kind, a.amount) for a in month_advance_amounts(month)],
	}


def month_advance_amounts(month) -> list[dict]:
	"""Approved salary advances dated in the month, of everyone: employee, kind and amount. Pay data, for the payroll run."""
	first, last = R.month_bounds(month)
	return frappe.get_all(
		ADVANCE,
		filters={"status": R.APPROVED, "advance_date": ["between", [first, last]]},
		fields=["employee", "kind", "amount"],
		order_by="advance_date asc, name asc",
	)


def month_advances(employee: str, month) -> list[str]:
	"""Names of the approved salary advances dated in the month (the amount stays with the record)."""
	first, last = R.month_bounds(month)
	return frappe.get_all(
		ADVANCE,
		filters={"employee": employee, "status": R.APPROVED, "advance_date": ["between", [first, last]]},
		order_by="advance_date asc, name asc",
		pluck="name",
	)
