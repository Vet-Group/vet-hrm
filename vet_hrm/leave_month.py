"""Monthly annual-leave accrual of the Base (table 26) in ERP, and the allocation of anyone who has none.

    bench --site <site> execute vet_hrm.leave_month.run --kwargs '{"as_of": "2027-02-10", "apply": 0}'

From 2027-01-01 every employee with a final confirmation date (the official contract) holds, for the leave year, one
annual-leave allocation whose `new_leaves_allocated` is the seniority days plus the months earned (`leave_rules`:
every month elapsed since the official contract, the contract month only when 14 days are left in it, and the current
month once it has 14 workdays, nobody earning after the relieving day). The run creates the allocation of an employee who
has none (nothing carried, or just made official) and sets the days of one the opening or an earlier run made: the
opening's allocations share its description, so its carried days stay the opening's and the days new here are this
run's. An allocation of anyone else (HR's) is left alone and listed. An employee HR marked as having no annual leave
(`custom_no_annual_leave`) gets none and is listed; an allocation already made stays as it is. A second run changes nothing; a dry-run
(`apply` 0) only counts. The report holds counts and Employee ids, never a day count of a person.

The daily job (`nightly`) queues one run a day on the queue of `infra/worker-queues.json`, deduplicated by day; it reads
the workdays the workday engine recomputes the same night, so a month's day appears the day after its 14th workday.
Until 31 March it first runs the year before again as of its 31 December (`close_year`): the day whose 14th workday is
31 December is only known in January, and so is a December corrected late. That run only gives days. It lists, and leaves
to HR, who already has more than was earned (`more_than_earned`), whose allocation HR added days to since December with an
"Allocate" Leave Adjustment, which leaves `new_leaves_allocated` as it was, so the day would be given twice (`added_by_hand`), and
whose year the opening of the next one has closed (`year_closed`): the balance was carried on, so a day given there would
reach nobody. Whose days of that year the next one does not carry is listed under `open_again` until the opening is applied
once more: they came after the opening, which had nothing to carry then or left them out for an error, or the allocation
of the new year was made again without them. The opening from ERP's own balances makes that run too before it reads them.
The daily job keeps the ids of these lists and of `errors` for the overview of the HR space (`to_check`).

shortcut: a December that ends under 14 workdays earns nothing, while any other month earns its day once it is over,
because the Base counts so and closes its year on 31 December; change `leave_rules.accrued_months` if HR decides otherwise.
"""

import json

import frappe
from frappe.defaults import clear_defaults_cache
from frappe.utils import cint, flt, getdate, nowdate

from vet_hrm import lark_map, leave_opening
from vet_hrm import leave_rules as L
from vet_hrm.requests.rules import ANNUAL_LEAVE
from vet_hrm.requests.self_service import _closed

JOB = "vet_hrm:leave_month"
ALLOCATION = "Leave Allocation"
# What the last night left to HR, the most pressing first. A row of the database: it goes with a restore of the site.
TO_CHECK = ("errors", "year_closed", "open_again", "added_by_hand", "more_than_earned", "short_by_hr")
CHECK, MARKS = "to_check", "vet_hrm_leave_month"


def nightly() -> None:
	frappe.enqueue(
		"vet_hrm.leave_month.daily", queue="resolve", job_id=f"{JOB}:{nowdate()}", deduplicate=True
	)


def daily() -> None:
	today = getdate(nowdate())
	reports = [_close_last_year(today.year - 1)] if today <= L.carry_until(today.year) else []
	reports.append(run())
	left = {reason: [i for report in reports for i in report.get(reason, [])] for reason in TO_CHECK}
	left["errors"] = [error["employee"] for error in left["errors"]]
	frappe.db.set_default(CHECK, json.dumps(left), MARKS)
	# Once more: the overview read before the commit would keep the list of the night before cached.
	frappe.db.after_commit.add(lambda: clear_defaults_cache(MARKS))


def _close_last_year(year: int) -> dict:
	"""`close_year`, where a failure undoes itself only: the month of this year is still given the same night."""
	frappe.db.savepoint("leave_close_year")
	try:
		return close_year(year)
	except Exception:
		frappe.db.rollback(save_point="leave_close_year")
		frappe.log_error(title="Leave month: the year before was not closed")
		return {}


def to_check() -> dict[str, list[str]]:
	"""reason (`TO_CHECK`) -> the Employee ids the last night left to HR, for the overview of the HR space."""
	left = frappe.db.get_default(CHECK, MARKS)
	return json.loads(left) if left else {}


def close_year(year: int, apply: int = 1) -> dict:
	"""The run of 31 December of a year that is over, with the workdays known by now."""
	return run(f"{cint(year)}-12-31", apply, closing=True)


def run(as_of: str | None = None, apply: int = 1, closing: bool = False) -> dict:
	today, apply = getdate(as_of or nowdate()), bool(cint(apply))
	year = today.year
	counts = {
		"create": [],
		"update": [],
		"unchanged": [],
		"allocation_of_hr": [],
		"short_by_hr": [],
		"not_official": [],
		"no_annual_leave": [],
		"more_than_earned": [],
		"added_by_hand": [],
		"year_closed": [],
		"open_again": [],
		"errors": [],
	}
	if today < lark_map.CUTOVER:
		return {
			"site": frappe.local.site,
			"as_of": str(today),
			"mode": "before the cutover",
			**_counts(counts),
		}
	start, end = f"{year}-01-01", f"{year}-12-31"
	held: dict[str, list] = {}
	for row in frappe.get_all(
		ALLOCATION,
		{"leave_type": ANNUAL_LEAVE, "docstatus": 1, "from_date": ["<=", end], "to_date": [">=", start]},
		["name", "employee", "new_leaves_allocated", "description"],
	):
		held.setdefault(row.employee, []).append(row)
	# One allocation of the opening is ours; several, or one with another description, are HR's.
	existing = {employee: rows[0] for employee, rows in held.items()}
	of_hr = {employee for employee, rows in held.items() if len(rows) > 1}
	for e in frappe.get_all(
		"Employee",
		fields=[
			"name",
			"company",
			"status",
			"date_of_joining",
			"final_confirmation_date",
			"relieving_date",
			"custom_no_annual_leave",
		],
		filters={"status": ["in", ["Active", "Left"]]},
	):
		relieved = getdate(e.relieving_date) if e.relieving_date else None
		if e.status == "Left" and not (relieved and relieved >= getdate(start)):
			continue
		if e.custom_no_annual_leave:
			counts["no_annual_leave"].append(e.name)
			continue
		if not e.final_confirmation_date:
			counts["not_official"].append(e.name)
			continue
		official = getdate(e.final_confirmation_date)
		# A leaver's last month is the one of the relieving day: its workdays decide whether it earns its day.
		last = min(today, relieved) if relieved else today
		workdays = flt(
			frappe.db.get_value(
				"VET Monthly Workday",
				{"employee": e.name, "month": f"{last.year}-{last.month:02d}"},
				"month_total",
			)
		)
		joined = getdate(e.date_of_joining) if e.date_of_joining else None
		# The Base makes an employee's row when the employee joins: a joiner of the year is counted from that month.
		target = round(
			L.seniority_days(joined, year)
			+ L.accrued_months(official, year, today, workdays, relieved, joined),
			L.P,
		)
		allocation = existing.get(e.name)
		if allocation and (e.name in of_hr or allocation.description != leave_opening.note(year)):
			counts["allocation_of_hr"].append(e.name)
			# The month adds nothing to it: HR is told while it holds less than was earned, and only in its own year.
			held_days = sum(flt(row.new_leaves_allocated) for row in held[e.name])
			if not closing and e.status == "Active" and held_days < target:
				# Days HR added by an "Allocate" Leave Adjustment stand beside `new_leaves_allocated`, not in it.
				added = frappe.get_all(
					"Leave Adjustment",
					{
						"leave_allocation": ["in", [row.name for row in held[e.name]]],
						"adjustment_type": "Allocate",
						"docstatus": 1,
					},
					pluck="leaves_to_adjust",
				)
				if held_days + sum(map(flt, added)) < target:
					counts["short_by_hr"].append(e.name)
		elif allocation:
			if flt(allocation.new_leaves_allocated) == target:
				counts["unchanged"].append(e.name)
			elif closing and flt(allocation.new_leaves_allocated) > target:
				counts["more_than_earned"].append(e.name)
			elif closing and frappe.db.exists(
				"Leave Adjustment",
				{
					"leave_allocation": allocation.name,
					"adjustment_type": "Allocate",
					"docstatus": 1,
					# One made earlier in the year stands for other days than the one of December.
					"creation": [">=", f"{end[:4]}-12-01"],
				},
			):
				counts["added_by_hand"].append(e.name)
			elif closing and _closed(e.name, end):
				counts["year_closed"].append(e.name)
			elif not apply or leave_opening._write(
				counts["errors"], e.name, lambda a=allocation, t=target: _set(a, t)
			):
				counts["update"].append(e.name)
		# Relieved before the year with the status still Active: nothing new, but days already given are corrected above.
		elif target > 0 and not (relieved and relieved < getdate(start)):
			row = {
				"employee": e.name,
				"from_date": max(getdate(start), official),
				"to_date": end,
				"carry": 0,
				"seniority": target,
			}
			if not apply:
				counts["create"].append(e.name)
				continue
			period = leave_opening._period(e.company, start, end) or leave_opening._make_period(
				e.company, start, end
			)
			if leave_opening._write(
				counts["errors"],
				e.name,
				lambda r=row, p=period: leave_opening._create(r, p, leave_opening.note(year)),
			):
				counts["create"].append(e.name)
	if closing:
		counts["open_again"] = _open_again(year)
	return {
		"site": frappe.local.site,
		"as_of": str(today),
		"mode": "apply" if apply else "dry-run",
		**_counts(counts),
	}


def _open_again(year: int) -> list[str]:
	"""Who has a balance of `year` that the opening of the next one, already applied, has not carried: not opened, or
	opened with an allocation of the next year made again without it; not HR's own allocations of the next year, which the
	opening leaves alone."""
	first_day, end = getdate(f"{year + 1}-01-01"), f"{year}-12-31"
	# A cancelled one still tells that the opening was applied.
	opening = {"description": leave_opening.note(year + 1), "carry_forward": 1, "docstatus": [">", 0]}
	if not frappe.db.exists(ALLOCATION, opening):
		return []
	ours, of_hr = leave_opening._existing(year + 1)
	waiting = [
		e
		for e in frappe.get_all(
			"Employee", {"status": "Active", "custom_no_annual_leave": 0}, ["name", "relieving_date"]
		)
		if e.name not in of_hr and not (e.relieving_date and getdate(e.relieving_date) < first_day)
	]
	return [
		name
		for name, [row] in leave_opening._erp_rows(waiting, year).items()
		# Who is marked has lost days only when the next year carries less than the balance.
		if row["balance"]
		and (not _closed(name, end) or row["balance"] > flt(ours.get(name, {}).get("unused_leaves")))
	]


def _set(allocation, days: float) -> None:
	"""The new days of a submitted allocation: hrms adds the difference to its ledger."""
	doc = frappe.get_doc(ALLOCATION, allocation.name)
	given = flt(doc.new_leaves_allocated)
	# hrms sums the ledger here, the row that closed an expired year included, and would give the whole year again.
	doc.get_existing_leave_count = lambda: given
	doc.new_leaves_allocated = days
	doc.save(ignore_permissions=True, ignore_version=True)


def _counts(counts: dict) -> dict:
	return {
		"counts": {key: len(value) for key, value in counts.items()},
		**{key: sorted(value, key=str) for key, value in counts.items() if value and key != "unchanged"},
	}
