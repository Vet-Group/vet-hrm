"""The month calendar of who is away: HR reads any department or everyone, a direct manager the active people who report
to them (`reports_to`) and nobody else. Anyone else is refused.

It is read as the system, after that check: a direct manager may not list the requests of their team. So it tells what
planning a week needs and no more, names, days and pending or approved: never a type, a reason or the name of a request,
to HR neither, because a sick or maternity leave is health data (`absences_between`).

How long an absence lasts can still be read month by month: whoever plans the work has to know it. So a direct manager
reads the months around today only (`_months_of_manager`), and no request that waits on others and never on them.
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, add_months, getdate, nowdate, strip_html

from vet_hrm import workspace
from vet_hrm.identity import employee_of
from vet_hrm.requests import approval
from vet_hrm.requests import rules as R

EMPLOYEE = "Employee"
MONTH = re.compile(r"2[0-9]{3}-(0[1-9]|1[0-2])")
# The most absences, and the most people, one answer lists.
MAX_ROWS = 500
# The months a direct manager reads, before and after this one.
MONTHS_BACK, MONTHS_AHEAD = 1, 3


def absences_between(people: list[str], first, last, limit: int) -> tuple[list[tuple[str, dict]], bool]:
	"""The pending and approved absences of `people` in the days `first` to `last` as (employee, what may be told), by
	name and start, and whether there are more than `limit`. The caller has checked that the reader may know them.

	Nothing here may differ by type: a health check counts though it is no leave, and `R.absence_shown` cuts the days (a
	leave of months would tell its type) and drops a session that would tell. A pending request whose steps skip the
	direct manager is left out for a reader who is not HR: only a maternity leave or a suspended contract has such steps,
	and the manager is told once it is approved."""
	if not people:
		return [], False
	filters = [
		["employee", "in", people],
		["start_at", "<", add_days(last, 1)],
		["end_at", ">=", first],
	]
	if not approval.is_hr():
		unasked = frappe.get_all(
			approval.REQUEST,
			filters=[*filters, ["status", "=", R.PENDING], ["approval_chain", "not like", f"%{R.QLTT}%"]],
			pluck="name",
		)
		if unasked:
			filters.append(["name", "not in", unasked])
	rows = frappe.get_all(
		approval.REQUEST,
		filters=[*filters, ["status", "in", [R.PENDING, R.APPROVED]]],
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
	absence are listed, and who has left since then is still there. A direct manager: all their direct reports, whatever
	`department` says, in the months from `first_month` to `last_month` of the answer (null for HR: any month)."""
	hr = approval.is_hr()
	staff = [] if hr else _reports_of_reader()
	if not hr and not staff:
		frappe.throw(_("Lịch nghỉ chỉ mở cho HR và quản lý trực tiếp."), frappe.PermissionError)
	if not MONTH.fullmatch(month):
		frappe.throw(_("Tháng không hợp lệ."))
	first, last = R.month_bounds(month)
	first_month, last_month = (None, None) if hr else _months_of_manager()
	if hr:
		staff = _staff(or_filters=[["status", "=", "Active"], ["relieving_date", ">=", first]])
	elif not first_month <= month <= last_month:
		frappe.throw(_("Quản lý chỉ xem được lịch nghỉ từ tháng trước đến ba tháng tới."))
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	departments = sorted({row.department for row in staff if row.department}) if hr else None
	if hr and department:
		if department not in departments:
			frappe.throw(_("Phòng ban này không có nhân viên đang làm."))
		staff = [row for row in staff if row.department == department]
	everyone = hr and not department
	rows, more = absences_between([row.name for row in staff], first, last, MAX_ROWS)
	absences: dict[str, list[dict]] = {}
	for employee, absence in rows:
		absence.pop("employee_name")
		absences.setdefault(employee, []).append(absence)
	# When some absences were not read, a person without one may still be away: not listed as if they were not.
	listed = [row for row in staff if row.name in absences] if everyone or more else staff
	return {
		"month": month,
		"first_month": first_month,
		"last_month": last_month,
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


def _months_of_manager() -> tuple[str, str]:
	this_month = getdate(nowdate()).replace(day=1)
	return tuple(str(add_months(this_month, count))[:7] for count in (-MONTHS_BACK, MONTHS_AHEAD))


def _staff(**filters) -> list:
	return frappe.get_all(
		EMPLOYEE,
		**filters,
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
	return _staff(filters={"status": "Active", "reports_to": own})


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
