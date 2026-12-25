"""The report of a month ("Báo cáo") in the HR space: the staff, the workdays, the leave, the overtime and the requests of
the company and of each department, with the 11 months before it. It takes the place of the staff, attendance and request
dashboards of the Lark Base.

Counts and sums only: no name, no employee id, no pay. That is why the method reads as the system once the role is
checked, as the leave calendar does. Every figure comes from the rule another screen already shows it by
(`hr_report_rules` only adds them up), and the reads are as many for one person as for the whole company.
"""

from collections import defaultdict
from datetime import date

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.rate_limiter import rate_limit
from frappe.utils import getdate, nowdate

from vet_hrm import hr_report_rules as report
from vet_hrm import workspace
from vet_hrm.attendance import calendar, workday
from vet_hrm.notice_rules import previous_month
from vet_hrm.requests.api import overtime_of_months, requests_of_months
from vet_hrm.requests.team_calendar import MONTH

EMPLOYEE_FIELDS = ("name", "department", "status", "date_of_joining", "relieving_date", "gender")
# Personal fields (level 7 of Employee): read for the HR roles alone.
PERSONAL_FIELDS = ("date_of_birth", "marital_status")


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=30, seconds=60, ip_based=False, user_based=True)
def month_report(month: str = "") -> dict:
	"""`months`: the figures of `month` (empty: the last one that is over) and of the 11 before it, oldest first, each
	with whether it is still `running`. `departments`: the same figures of `month` by the department people are in today.
	`requests`: those that start in it, by type. `structure`: who is employed at its end, of the whole company only, as a
	small department would tell who is who. A figure of None is not known."""
	frappe.only_for(workspace.SPACE_ROLES)
	today = getdate(nowdate())
	month = month or previous_month(today)
	if not MONTH.fullmatch(month):
		frappe.throw(_("Tháng không hợp lệ."))
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	hr = workspace._is_hr()
	people = {
		person["name"]: person
		for person in frappe.get_all(
			workspace.EMPLOYEE,
			fields=[*EMPLOYEE_FIELDS, *(PERSONAL_FIELDS if hr else ())],
			order_by="department asc, name asc",
		)
	}
	months = report.window(month)
	entries = _entries(people, months)
	return {
		"months": [
			{**row, "running": calendar.month_bounds(row["month"])[1] >= today}
			for row in report.by_month(entries, months)
		],
		"departments": report.by_department(entries, month, people),
		"requests": _requests(month),
		"structure": _structure(people, calendar.month_bounds(month)[1], hr),
	}


def _entries(people: dict[str, dict], months: list[str]) -> list[tuple]:
	asked = dict(zip(months, requests_of_months(list(people), months), strict=True))
	entries = [
		*report.staff_entries(people, months),
		*_workdays(months),
		*report.leave_entries(asked, people, workspace.ABSENCE_TYPES),
		*report.overtime_entries(overtime_of_months(months), people),
	]
	return entries + report.zero_entries(entries, people)


def _workdays(months: list[str]) -> list[tuple]:
	"""The paid days and the flagged days of the attendance board. A record that waits for HR (`blocked`) has no figure yet,
	and a total copied from Lark has no day rows: the sum of none is None, not known."""
	record, day = frappe.qb.DocType(workday.DOCTYPE), frappe.qb.DocType("VET Workday Day")
	rows = (
		frappe.qb.from_(record)
		.left_join(day)
		.on((day.parent == record.name) & (day.parenttype == workday.DOCTYPE))
		.select(
			record.month,
			record.employee,
			record.month_total.as_("paid_days"),
			*(Sum(day[flag]).as_(flag) for flag in report.FLAGS),
		)
		.where(record.month.isin(months) & (record.blocked == 0))
		.groupby(record.name, record.month, record.employee, record.month_total)
		.run(as_dict=True)
	)
	return [
		(row["month"], row["employee"], figure, row[figure])
		for row in rows
		for figure in ("paid_days", *report.FLAGS)
	]


def _requests(month: str) -> list[dict]:
	"""The requests that start in the month by type; who is not told the health types gets them as one, None."""
	first, last = calendar.month_bounds(month)
	rows = frappe.get_all(
		workspace.REQUEST,
		filters=[
			["status", "in", list(report.STATUSES.values())],
			["start_at", "between", [f"{first} 00:00:00", f"{last} 23:59:59"]],
		],
		fields=["request_type", "is_health", "status", {"COUNT": "*", "as": "n"}],
		group_by="request_type, is_health, status",
	)
	return report.requests_by_type(workspace._hide_health_types(rows))


def _structure(people: dict[str, dict], on: date, hr: bool) -> dict:
	"""The staff at the end of the month by each trait. The personal fields and the contracts are for the HR roles alone, as
	on the forms they come from: None for the others."""
	staff = [person for person in people.values() if report.employed_at(person, on)]
	structure = {
		"gender": report.tally(person["gender"] for person in staff),
		"seniority": report.tally(
			(report.band(person["date_of_joining"], on, report.SENIORITY_BANDS) for person in staff),
			report.SENIORITY_BANDS,
		),
		"age": None,
		"contract": None,
		"marital": None,
		"qualification": None,
	}
	if hr:
		contracts, degrees = _contracts(on), _degrees()
		structure |= {
			"age": report.tally(
				(report.band(person["date_of_birth"], on, report.AGE_BANDS) for person in staff),
				report.AGE_BANDS,
			),
			"contract": report.tally(contracts.get(person["name"]) for person in staff),
			"marital": report.tally(person["marital_status"] for person in staff),
			"qualification": report.tally(degrees.get(person["name"]) for person in staff),
		}
	return structure


def _contracts(on: date) -> dict[str, str | None]:
	"""The type of the contract each person has in force on the day, the papers read as "Hạn sắp tới" reads them."""
	contracts = defaultdict(list)
	for row in frappe.get_all(workspace.CONTRACT, fields=list(workspace.CONTRACT_FIELDS)):
		if workspace._is_contract(row):
			end = None if row["contract_type"] == workspace.OPEN_ENDED else row["end_date"]
			contracts[row["employee"]].append((row["start_date"], end or date.max, row["contract_type"]))
	return {employee: report.in_force(rows, on) for employee, rows in contracts.items()}


def _degrees() -> dict[str, str | None]:
	"""The qualification of the first row of each person's education, where the import of the Base writes the degree."""
	rows = frappe.get_all(
		"Employee Education",
		filters={"parenttype": workspace.EMPLOYEE, "idx": 1},
		fields=["parent", "qualification"],
	)
	return {row["parent"]: row["qualification"] for row in rows}
