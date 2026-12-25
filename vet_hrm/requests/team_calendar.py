"""The month calendar of who is away: HR reads any department or everyone, a direct manager the active people who report
to them (`reports_to`) and nobody else. Anyone else is refused.

It is read as the system, after that check: a direct manager may not list the requests of their team. So it tells what
planning a week needs and no more, names, days and pending or approved: never a type, a reason or the name of a request,
to HR neither, because a sick or maternity leave is health data (`absences_between`).
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, getdate, nowdate, strip_html

from vet_hrm import workspace
from vet_hrm.identity import employee_of
from vet_hrm.requests import approval
from vet_hrm.requests import rules as R

EMPLOYEE = "Employee"
MONTH = re.compile(r"2[0-9]{3}-(0[1-9]|1[0-2])")
# The most absences, and the most people, one answer lists.
MAX_ROWS = 500


def absences_between(people: list[str], first, last, limit: int) -> tuple[list[tuple[str, dict]], bool]:
	"""The pending and approved absences of `people` in the days `first` to `last` as (employee, what may be told), by
	name and start, and whether there are more than `limit`. The caller has checked that the reader may know them.

	Nothing here may differ by type: a health check counts though it is no leave, and `R.absence_shown` cuts the days (a
	leave of months would tell its type) and drops a session that would tell."""
	if not people:
		return [], False
	rows = frappe.get_all(
		approval.REQUEST,
		filters=[
			["employee", "in", people],
			["status", "in", [R.PENDING, R.APPROVED]],
			["start_at", "<", add_days(last, 1)],
			["end_at", ">=", first],
		],
		or_filters=[["request_type", "in", list(workspace.ABSENCE_TYPES)], ["is_health", "=", 1]],
		fields=["employee", "employee_name", "start_at", "end_at", "session", "status"],
		order_by="employee_name asc, employee asc, start_at asc",
		limit_page_length=limit + 1,
	)
	told = [
		(
			row.employee,
			{
				"employee_name": row.employee_name,
				**R.absence_shown(getdate(row.start_at), getdate(row.end_at), row.session, first, last),
				"status": row.status,
			},
		)
		for row in rows[:limit]
	]
	return told, len(rows) > limit


@frappe.whitelist(methods=["GET"])
def month_absences(month: str, department: str | None = None) -> dict:
	"""Who is away in `month` ("YYYY-MM"). HR: everyone, or the people of `department`; of everyone only those with an
	absence are listed. A direct manager: all their direct reports, whatever `department` says."""
	hr = approval.is_hr()
	staff = _active({}) if hr else _reports_of_reader()
	if not hr and not staff:
		frappe.throw(_("Lịch nghỉ chỉ mở cho HR và quản lý trực tiếp."), frappe.PermissionError)
	if not MONTH.fullmatch(month):
		frappe.throw(_("Tháng không hợp lệ."))
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	departments = sorted({row.department for row in staff if row.department}) if hr else None
	if hr and department:
		if department not in departments:
			frappe.throw(_("Phòng ban này không có nhân viên đang làm."))
		staff = [row for row in staff if row.department == department]
	everyone = hr and not department
	first, last = R.month_bounds(month)
	rows, more = absences_between([row.name for row in staff], first, last, MAX_ROWS)
	absences: dict[str, list[dict]] = {}
	for employee, absence in rows:
		absence.pop("employee_name")
		absences.setdefault(employee, []).append(absence)
	# When some absences were not read, a person without one may still be away: not listed as if they were not.
	listed = [row for row in staff if row.name in absences] if everyone or more else staff
	return {
		"month": month,
		"everyone": everyone,
		"departments": departments,
		"size": len(staff),
		"more": more or len(listed) > MAX_ROWS,
		"holidays": _holidays({row.company for row in staff}, first, last),
		"people": [
			{"employee_name": row.employee_name, "absences": absences.get(row.name, [])}
			for row in listed[:MAX_ROWS]
		],
	}


def team_size(employee: str) -> int:
	"""How many people the calendar shows the session user as the direct manager `employee`: the active ones who report to
	them. 0 for HR, who has the calendar of everyone in the menu."""
	return 0 if approval.is_hr() else frappe.db.count(EMPLOYEE, {"status": "Active", "reports_to": employee})


def _active(filters: dict) -> list:
	return frappe.get_all(
		EMPLOYEE,
		filters={"status": "Active", **filters},
		fields=["name", "employee_name", "department", "company"],
		order_by="employee_name asc, name asc",
	)


def _reports_of_reader() -> list:
	"""The active people who report to the session user, none once that user no longer works here: HR may set the last day
	weeks before anyone changes the status."""
	own = employee_of(frappe.session.user)
	if not own:
		return []
	status, last_day = frappe.db.get_value(EMPLOYEE, own, ["status", "relieving_date"])
	if status != "Active" or (last_day and getdate(last_day) < getdate(nowdate())):
		return []
	return _active({"reports_to": own})


def _holidays(companies: set[str], first, last) -> list[dict]:
	"""The public holidays of the companies between two days, each once with its name. A list of one person's own is not
	asked: the calendar shades the days nobody works."""
	from hrms.utils.holiday_list import get_holiday_list_ranges_for_employees, get_holidays_in_ranges_map

	ranges = get_holiday_list_ranges_for_employees(dict.fromkeys(companies), first, last)
	names = {
		getdate(row.holiday_date): strip_html(row.description or "").strip()
		for rows in get_holidays_in_ranges_map(ranges, skip_weekly_offs=True).values()
		for row in rows
	}
	return [{"date": day, "label": names[day] or _("Ngày lễ")} for day in sorted(names)]
