"""What the requests hand to attendance and payroll for one employee and one month. Approved records only; no amount.

`month` is "YYYY-MM" or a date inside the month.
"""

import frappe
from frappe.utils import get_datetime, getdate
from hrms.utils.holiday_list import get_holiday_dates_between_range

from vet_hrm.requests import rules as R

REQUEST, ADVANCE, TYPE = "VET HR Request", "VET Salary Advance", "VET Request Type"
ITEM = "VET Designer OT Item"


def _holidays(employee: str, start, end) -> set:
	"""Public holidays (not the weekly offs) of the employee's holiday list between two dates."""
	dates = get_holiday_dates_between_range(
		employee, start, end, skip_weekly_offs=True, raise_exception_for_holiday_list=False
	)
	return {getdate(d) for d in dates}


def _row(day, session, label, counts, voids, annual, cong) -> dict:
	return {
		"date": day,
		"session": session,
		"type": label,
		"counts_as_workday": int(bool(counts)),
		"voids_punch": int(bool(voids)),
		"uses_annual_leave": int(bool(annual)),
		"cong": cong,
	}


def month_requests(employee: str, month) -> list[dict]:
	"""Approved request-days of the month, sorted by date: (date, session, type, counts_as_workday, voids_punch,
	uses_annual_leave, cong), from VET HR Requests (overtime aside) and approved Leave Applications."""
	first, last = R.month_bounds(month)
	requests = frappe.get_all(
		REQUEST,
		filters={
			"employee": employee,
			"status": R.APPROVED,
			"leave_application": ["is", "not set"],
			"start_at": ["<=", f"{last} 23:59:59"],
			"end_at": [">=", f"{first} 00:00:00"],
		},
		fields=[
			"request_type",
			"session",
			"start_at",
			"end_at",
			"uses_annual_leave",
			"override_cong",
		],
	)
	leaves = frappe.get_all(
		"Leave Application",
		filters={
			"employee": employee,
			"status": "Approved",
			"docstatus": 1,
			"from_date": ["<=", last],
			"to_date": [">=", first],
		},
		fields=[
			"leave_type",
			"custom_request_type",
			"custom_session",
			"from_date",
			"to_date",
			"half_day",
			"half_day_date",
		],
	)
	if not (requests or leaves):
		return []
	# One read of the type table, of the leave without pay and of the holidays of the whole period.
	kinds = {
		kind.name: kind
		for kind in frappe.get_all(
			TYPE, fields=["name", "counts_as_workday", "voids_punch", "cong_per_shift", "is_overtime"]
		)
	}
	unpaid = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
	spans = [(getdate(doc.start_at), getdate(doc.end_at)) for doc in requests]
	spans += [(getdate(leave.from_date), getdate(leave.to_date)) for leave in leaves]
	holidays = _holidays(employee, min(start for start, _ in spans), max(end for _, end in spans))
	rows = []
	for doc in requests:
		start, end = getdate(doc.start_at), getdate(doc.end_at)
		kind = kinds.get(doc.request_type) or frappe._dict()
		if kind.is_overtime or doc.request_type == R.DESIGN_OVERTIME:
			continue
		# As in the Base (35.W1.1) a request voids the punches it covers only when it pays công of its own.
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
				_row(
					day,
					doc.session,
					doc.request_type,
					cong > 0,
					kind.voids_punch and cong > 0,
					doc.uses_annual_leave,
					cong,
				)
			)
	for leave in leaves:
		start, end = getdate(leave.from_date), getdate(leave.to_date)
		paid = leave.leave_type not in unpaid
		half = getdate(leave.half_day_date or leave.from_date) if leave.half_day else None
		for day in R.days(max(start, first), min(end, last)):
			if day.weekday() == R.SUNDAY or day in holidays:
				continue
			session = (leave.custom_session or R.MORNING) if day == half else R.FULL_DAY
			cong = R.session_cong(session, None, day) if paid else 0.0
			label = leave.custom_request_type or leave.leave_type
			rows.append(
				_row(day, session, label, paid, paid and cong > 0, leave.leave_type == "Phép năm", cong)
			)
	return sorted(rows, key=lambda row: row["date"])


def _approved_overtime(month) -> dict:
	"""The filters of the approved overtime requests dated by their start in the month."""
	first, last = R.month_bounds(month)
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
			rows.append((day, *minutes, R.day_type(day, _holidays(employee, day, day))))
	return rows


def month_overtime_employees(month) -> set[str]:
	"""Who has approved overtime of the month long enough to be paid (`month_overtime` gives it), of everyone."""
	return {
		row.employee
		for row in frappe.get_all(
			REQUEST, filters=_approved_overtime(month), fields=["employee", "start_at", "end_at"]
		)
		if R.overtime_minutes(get_datetime(row.start_at), get_datetime(row.end_at))
	}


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


def month_design_overtime(month) -> list[dict]:
	"""Approved designer overtime requests dated by their start in the month, of everyone, oldest first: employee, day,
	day type (NL/CN/NT) and the items as (rate row, quantity). No price: the payroll run reads those."""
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
	rows = []
	for doc in requests:
		day = getdate(doc.start_at)
		rows.append(
			{
				"employee": doc.employee,
				"day": day,
				"day_type": R.day_type(day, _holidays(doc.employee, day, day)),
				"items": items.get(doc.name, []),
			}
		)
	return rows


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
