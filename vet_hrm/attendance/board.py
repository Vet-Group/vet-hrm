"""The attendance board ("Bảng công") of the HR space: one screen of a month for HR, the grid of employees by day, the
queue of what HR must look at, the totals of each person and the month lock.

Reads go through `frappe.get_list`, so the permission rules of `VET Monthly Workday` apply (HR every record, the viewer
read-only). Nothing here computes a workday: the numbers are the engine's, stored on the records, and HR's changes are
saves of those records, which keep their history (`track_changes`). No salary, pay, bank or personal field is read,
but for who need not punch (`workday.full_cong`): that only takes them off the blank days.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt

from vet_hrm import workspace
from vet_hrm.attendance import board_rows, calendar, engine, workday
from vet_hrm.requests.api import month_requests_of, requests_of_months

DOCTYPE, DAY, REQUEST = workday.DOCTYPE, "VET Workday Day", workspace.REQUEST
LEAVE_TYPES = frozenset(workspace.ABSENCE_TYPES)
RECORD_FIELDS = (
	"name",
	"employee",
	"employee_name",
	"locked",
	"blocked",
	"unverified_checkins",
	"lark",
	"punch_total",
	"day_total",
	"holiday_credit",
	"manual_extra",
	"override",
	"override_total",
	"month_total",
	"month",
)
DAY_FIELDS = ("parent", "date", "morning", "afternoon", "punch_total", "request_cong", "day_cap", "day_final")
PENDING_FIELDS = ("name", "employee", "employee_name", "request_type", "start_at", "end_at", "is_health")


def _records(month: str, employee: str | None = None) -> list[dict]:
	filters = {"month": month} | ({"employee": employee} if employee else {})
	return frappe.get_list(
		DOCTYPE,
		filters=filters,
		fields=list(RECORD_FIELDS),
		order_by="employee_name asc, employee asc",
		limit_page_length=0,
	)


def _days_by_record(names: list[str]) -> dict[str, list[dict]]:
	rows = frappe.get_list(
		DAY,
		parent_doctype=DOCTYPE,
		filters=[["parent", "in", names]],
		fields=[*DAY_FIELDS, *workday.DAY_FLAGS],
		order_by="date asc",
		limit_page_length=0,
	)
	by_record = defaultdict(list)
	for row in rows:
		by_record[row.pop("parent")].append(row)
	return by_record


def _departments(employees: list[str]) -> dict[str, str | None]:
	"""The department of each person, for the filter of the board; none for who may not read employees."""
	if not employees or not frappe.has_permission(workspace.EMPLOYEE, "read"):
		return {}
	rows = frappe.get_list(
		workspace.EMPLOYEE,
		filters={"name": ["in", employees]},
		fields=["name", "department"],
		limit_page_length=0,
	)
	return {row["name"]: row["department"] for row in rows}


def _requests_of(records: list[dict], month: str) -> dict[str, dict]:
	"""The approved request-days of the month of each person of `records`, by date, each with whether it is `outside` the
	employment dates; the Base's own months have no day rows and no requests."""
	asked = month_requests_of([r["employee"] for r in records if r["lark"] != workday.LARK_COPY], month)
	return _by_date(asked, workday.employment_dates_of(list(asked)) if asked else {})


def _by_date(asked: dict[str, list[dict]], employed: dict[str, tuple]) -> dict[str, dict]:
	"""The `month_requests_of` of each person by date, each request-day with whether it is `outside` the employment dates
	(`employed`, `workday.employment_dates_of`)."""
	by_person = {employee: defaultdict(list) for employee in asked}
	for employee, rows in asked.items():
		for row in rows:
			outside = not engine.employed_on(row["date"], *employed[employee])
			by_person[employee][row["date"]].append(row | {"outside": outside})
	return by_person


def _hide_types(rows: list[dict]) -> list[dict]:
	"""`rows` (`_day_rows`) without the type of a health request, for who is not HR."""
	health = workspace._health_types()
	for row in rows:
		for request in row["requests"]:
			if request["type"] in health:
				request["type"] = None
	return rows


def _day_rows(days: list[dict], by_date: dict) -> list[dict]:
	"""A row per day, with the type of every request: `_hide_types` before they leave for who is not HR."""
	rows = []
	for day in days:
		requests = by_date.get(day["date"], [])
		uncounted = board_rows.uncounted(day, requests)
		counted = [] if uncounted else requests
		rows.append(
			{
				"date": day["date"].isoformat(),
				**{
					name: flt(day[name])
					for name in ("morning", "afternoon", "punch_total", "request_cong", "day_final")
				},
				"chips": board_rows.chips(day, counted, LEAVE_TYPES),
				"reasons": board_rows.exception_reasons(day, counted),
				"requests": [
					{
						"type": r["type"],
						"session": r["session"],
						"cong": 0.0 if uncounted else flt(r["cong"]),
						"outside_employment": uncounted,
					}
					for r in requests
				],
			}
		)
	return rows


def _reason(record: dict) -> str | None:
	"""HR's note on the adjustment. Its own field level (HR only): the free text may name a health reason."""
	if not (record["manual_extra"] or record["override"]):
		return None
	return frappe.get_list(DOCTYPE, filters={"name": record["name"]}, fields=["adjustment_reason"])[0][
		"adjustment_reason"
	]


def _totals(record: dict, days: list[dict]) -> dict:
	return {
		"punch_total": flt(record["punch_total"]),
		"request_total": board_rows.request_total(days),
		"holiday_credit": flt(record["holiday_credit"]),
		"manual_extra": flt(record["manual_extra"]),
		"override_total": flt(record["override_total"]) if record["override"] else None,
		"month_total": flt(record["month_total"]),
	}


def _pending(months: list[str]) -> dict[str, list[dict]]:
	"""Pending requests that touch each of `months` (oldest first), in one read: they can still change its total. A private
	one has no type and no hours for anyone but HR."""
	bounds = {month: calendar.month_bounds(month) for month in months}
	first, last = bounds[months[0]][0], bounds[months[-1]][1]
	rows = workspace._requests(
		filters=[
			["status", "=", workspace.PENDING],
			["start_at", "<=", f"{last} 23:59:59"],
			["end_at", ">=", f"{first} 00:00:00"],
		],
		fields=list(PENDING_FIELDS),
		order_by="start_at asc",
		limit_page_length=0,
	)
	pending = [
		{
			"kind": "pending",
			"employee": row["employee"],
			"employee_name": row["employee_name"] or row["employee"],
			"date": str(row["start_at"])[:10],
			"request": row["name"],
			"request_type": row["request_type"],
			"start_at": str(row["start_at"]),
			"end_at": str(row["end_at"]),
		}
		for row in workspace._hide_health_types(sorted(rows, key=workspace.by_day))
	]
	return {
		month: [
			item
			for item in pending
			if item["start_at"][:10] <= str(end) and item["end_at"][:10] >= str(start)
		]
		for month, (start, end) in bounds.items()
	}


def _blank_days(records: list[dict], days: dict[str, list[dict]]) -> dict[str, list]:
	"""By record name, the working days with no day row up to the last recompute of the month (`workday.covered_before`);
	a request approved since is taken off by `_queued`. None of a blocked record (it has no day rows at all), a locked
	one (HR has closed it), a month
	copied from the Base or who need not punch (`workday.full_cong`)."""
	counted = [r for r in records if r["lark"] != workday.LARK_COPY and not r["blocked"] and not r["locked"]]
	covered = workday.covered_before(sorted({r["month"] for r in counted})) if counted else {}
	counted = [r for r in counted if r["month"] in covered]
	if not counted:
		return {}
	employed = workday.employment_dates_of(list({r["employee"] for r in counted}))
	blank = {}
	for record in counted:
		first, last = calendar.month_bounds(record["month"])
		known = {day["date"] for day in days.get(record["name"], [])}
		found = board_rows.blank_days(
			first, last, covered[record["month"]], known, employed[record["employee"]]
		)
		if found:
			blank[record["name"]] = found
	if not blank:
		return {}
	months = sorted(covered)
	exempt = workday.full_cong(list({r["employee"] for r in counted}), months)
	full = dict(zip(months, exempt, strict=True))
	return {
		r["name"]: blank[r["name"]]
		for r in counted
		if r["name"] in blank and r["employee"] not in full[r["month"]]
	}


def _queued(record: dict, rows: list[dict], blank: list, by_date: dict) -> list[dict]:
	"""What one person's month puts in the queue: the unverified punches, the working days nobody did anything on (one
	item for all of `blank` that have no request in `by_date`), then each of `rows` (`_day_rows`) HR must look at."""
	person = {"employee": record["employee"], "employee_name": record["employee_name"] or record["employee"]}
	queued = []
	if record["blocked"]:
		queued.append(
			{"kind": "blocked", **person, "date": None, "count": cint(record["unverified_checkins"])}
		)
	if absent := [day for day in blank if day not in by_date]:
		queued.append({"kind": "absent", **person, "date": absent[0].isoformat(), "count": len(absent)})
	return queued + [
		{"kind": "day", **person, "date": row["date"], "reasons": row["reasons"]}
		for row in rows
		if row["reasons"]
	]


def queues_of(months: list[str]) -> dict[str, list[dict]]:
	"""The `queue` of `board`, unsorted, for each of `months` (open, oldest first), for who only counts them, in as many
	reads as for one month. The requests are read only of who missed a punch or has a blank day: they take nothing else
	off the queue."""
	if not months:
		return {}
	records = frappe.get_list(
		DOCTYPE, filters={"month": ["in", months]}, fields=list(RECORD_FIELDS), limit_page_length=0
	)
	days = _days_by_record([r["name"] for r in records]) if records else {}
	blank = _blank_days(records, days)
	asking = list(
		dict.fromkeys(
			r["employee"]
			for r in records
			if r["lark"] != workday.LARK_COPY
			and (r["name"] in blank or any(d["forgot_out"] for d in days.get(r["name"], [])))
		)
	)
	asked = requests_of_months(asking, months)
	employed = workday.employment_dates_of(asking) if any(asked) else {}
	requests = {month: _by_date(rows, employed) for month, rows in zip(months, asked, strict=True)}
	queues = {month: [] for month in months}
	for record in records:
		by_date = requests[record["month"]].get(record["employee"], {})
		rows = _day_rows(days.get(record["name"], []), by_date)
		queues[record["month"]] += _queued(record, rows, blank.get(record["name"], []), by_date)
	pending = _pending(months)
	return {month: queue + pending[month] for month, queue in queues.items()}


@frappe.whitelist(methods=["GET"])
def board(month: str) -> dict:
	"""The month for HR: a row per person with the chips of each day and the month's totals, the queue of people-days
	and requests HR must look at (as many rows as `queue`), and the lock of the month."""
	frappe.only_for(workspace.SPACE_ROLES)
	workday._month(month)
	records = _records(month)
	days = _days_by_record([r["name"] for r in records]) if records else {}
	requests = _requests_of(records, month)
	departments = _departments([r["employee"] for r in records])
	blank = _blank_days(records, days)
	people, queue = [], []
	for record in records:
		own_days = days.get(record["name"], [])
		by_date = requests.get(record["employee"], {})
		rows = _day_rows(own_days, by_date)
		queue += _queued(record, rows, blank.get(record["name"], []), by_date)
		people.append(
			{
				"employee": record["employee"],
				"employee_name": record["employee_name"] or record["employee"],
				"department": departments.get(record["employee"]),
				"locked": bool(record["locked"]),
				"blocked": bool(record["blocked"]),
				"from_base": record["lark"] == workday.LARK_COPY,
				"totals": _totals(record, own_days),
				"days": {row["date"][8:].lstrip("0"): row["chips"] for row in rows if row["chips"]},
			}
		)
	locked_count = sum(1 for p in people if p["locked"])
	locked = bool(people) and locked_count == len(people)
	if not locked:
		queue += _pending([month])[month]
	queue.sort(key=lambda row: (row["employee_name"], row["date"] or ""))
	return {
		"month": month,
		"people": people,
		"queue": queue,
		"locked": locked,
		"locked_count": locked_count,
		"standard_days": calendar.standard_days(month),
		# Only HR Manager writes HR's extra credit and the lock (`VET Monthly Workday`, field level 1).
		"can_write": "HR Manager" in frappe.get_roles(),
	}


@frappe.whitelist(methods=["GET"])
def person_month(employee: str, month: str) -> dict:
	"""One person's month for the side panel: what HR may change, and a row per day with the reasons."""
	frappe.only_for(workspace.SPACE_ROLES)
	workday._month(month)
	if not employee:
		frappe.throw(_("An employee is required."), frappe.ValidationError)
	records = _records(month, employee)
	if not records:
		frappe.throw(_("No workday record for this employee and month."), frappe.DoesNotExistError)
	record = records[0]
	days = _days_by_record([record["name"]]).get(record["name"], [])
	hr = workspace._is_hr()
	rows = _day_rows(days, _requests_of([record], month).get(record["employee"], {}))
	return {
		"employee": employee,
		"employee_name": record["employee_name"] or employee,
		"month": month,
		"locked": bool(record["locked"]),
		"from_base": record["lark"] == workday.LARK_COPY,
		"totals": _totals(record, days) | {"day_total": flt(record["day_total"])},
		"override": bool(record["override"]),
		"adjustment_reason": _reason(record) if hr else None,
		"days": rows if hr else _hide_types(rows),
	}


@frappe.whitelist(methods=["POST"])
def adjust(
	employee: str, month: str, manual_extra: float, override: int, override_total: float, reason: str
) -> dict:
	"""HR Manager: set HR's extra credit and total of one person's month, with the reason. A save of the record, so its
	history keeps who changed what; a locked month refuses it and so does a value outside the month's standard days."""
	frappe.only_for("HR Manager")
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("A reason is required for HR's extra credit or total."))
	name = frappe.db.get_value(DOCTYPE, {"employee": employee, "month": workday._month(month)})
	if not name:
		frappe.throw(_("No workday record for this employee and month."), frappe.DoesNotExistError)
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.lark == workday.LARK_COPY:
		frappe.throw(_("This month is the Base's total; it is not adjusted here."))
	doc.update(
		{
			"manual_extra": manual_extra,
			"override": cint(bool(override)),
			"override_total": override_total if override else 0,
			"adjustment_reason": reason,
		}
	)
	doc.save(ignore_version=False)
	return {"month_total": doc.month_total}


@frappe.whitelist(methods=["POST"])
def lock_month(month: str, reason: str) -> int:
	"""HR Manager: lock the month (`workday.lock`) with the reason noted on every record; returns how many were locked."""
	frappe.only_for("HR Manager")
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("A reason is required to lock a month."))
	return workday.lock(month, reason)
