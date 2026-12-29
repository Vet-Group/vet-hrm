"""Who is at work today, for the overview of the HR space: read again each minute, before the nightly run has computed
the day.

No rule of its own: the engine reads each punch (`check_of`, `way_of`), the approved requests and leaves say who is away
(`month_requests_of`, and `notices._away` for a leave HR has not posted yet), and who need not punch is `full_cong`. A
person is at work once one punch of today counts; how much of the day it earns is known only after the nightly run. There
is one schedule for everybody, so no night or flexible shift. No reason, type, distance or place leaves this module.
"""

from collections import defaultdict

import frappe
from frappe.utils import getdate, now_datetime, strip_html

from vet_hrm import checkin, notices, portal, workspace
from vet_hrm.attendance import calendar, engine, explain, workday
from vet_hrm.requests.api import month_requests_of

# The sessions of a day with the check-in reminder each belongs to (`notices._away`).
SLOTS = {engine.MORNING: "morning_in", engine.AFTERNOON: "afternoon_in"}


@frappe.whitelist(methods=["GET"])
def today() -> dict:
	"""How today stands. `state`: "sunday", "holiday" (with its name), "closed" (nobody can punch on the ERP yet, or now)
	or "open", which has the figures. Of the `expected` people, `punched` are in, `waiting` have not reached the time from
	which they would be late, and the rest are `missing`; `away` is who has not punched and is on leave, or has an approved
	request, for the whole day. `late` is who came after that time without an approved request, `no_in` who punched but
	not to come in for their first session.
	`starts_at`: the start of the day, while it is ahead."""
	frappe.only_for(workspace.SPACE_ROLES)
	now = now_datetime()
	day = getdate(now)
	answer = {"now": portal._stamp(now), "holiday": None}
	if day.weekday() == calendar.SUNDAY:
		return answer | {"state": "sunday"}
	staff = _staff(day)
	off = _holiday_names({row.name: row.company for row in staff}, day)
	if staff and len(off) == len(staff):
		return answer | {"state": "holiday", "holiday": next(iter(off.values()))}
	punches = _punches(day)
	if day < checkin.START or not (punches or portal._is_open()):
		return answer | {"state": "closed"}
	return answer | {"state": "open"} | _figures([r for r in staff if r.name not in off], punches, now)


def _staff(day) -> list:
	"""The active people employed on `day` who have to punch: not who is paid the full month whatever they punch."""
	# The role is the gate, as on the attendance board: a User Permission on Employee narrows no công (README, "Who reads").
	rows = frappe.get_all(
		workspace.EMPLOYEE,
		filters={"status": "Active"},
		fields=[
			"name",
			"employee_name",
			"department",
			"company",
			"date_of_joining",
			"relieving_date",
			workday.WORK_STATUS,
		],
		order_by="employee_name asc, name asc",
	)
	rows = [row for row in rows if engine.employed_on(day, row.date_of_joining, row.relieving_date)]
	[full] = workday.full_cong([row.name for row in rows], [calendar.month_of(day)]) if rows else [set()]
	return [row for row in rows if row.name not in full]


def _holiday_names(people: dict[str, str], day) -> dict[str, str | None]:
	"""Whose own list has a public holiday on `day`, with its name."""
	from hrms.utils.holiday_list import get_holiday_list_ranges_for_employees, get_holidays_in_ranges_map

	if not people:
		return {}
	ranges = get_holiday_list_ranges_for_employees(people, day, day)
	return {
		employee: strip_html(rows[0].description or "").strip() or None
		for employee, rows in get_holidays_in_ranges_map(ranges, skip_weekly_offs=True).items()
		if rows
	}


def _punches(day) -> dict[str, list]:
	"""The punches of `day` by person, the first one first; None in the place of one that does not count (typed by HR,
	made outside the office, or not verified)."""
	rows = frappe.get_all(
		portal.PUNCH,
		filters=portal._day_bounds(day),
		fields=["employee", "time", "creation", workday.CHECKIN_SOURCE, workday.CHECKIN_LOCATION_VALID],
		order_by="time asc, creation asc",
	)
	by_person = defaultdict(list)
	for row in rows:
		try:
			punch = engine.punch_from(
				{
					"time": row.time,
					"source": row.get(workday.CHECKIN_SOURCE),
					"location_valid": row.get(workday.CHECKIN_LOCATION_VALID),
				}
			)
		except engine.UnverifiedCheckin:
			punch = None
		counts = punch and punch.location_ok and not punch.no_credit
		by_person[row.employee].append(punch if counts else None)
	return by_person


def _figures(staff: list, punches: dict[str, list], now) -> dict:
	day, settings = getdate(now), workday.settings()
	schedule = engine.schedule_on(day, settings)
	names = [row.name for row in staff]
	is_hr = workspace._is_hr()
	asked = {
		name: [workday._request(row) for row in rows if row["date"] == day]
		for name, rows in month_requests_of(names, day).items()
	}
	half = calendar.standard_credit(day) < 1  # a half Saturday has a morning only
	sessions = [engine.MORNING] if half else [engine.MORNING, engine.AFTERNOON]
	away = {session: notices._away(SLOTS[session], day) for session in sessions}

	def due(session: str) -> bool:
		"""Whether who arrives now for the session is late (`engine._classify`)."""
		return engine._hour(now) >= engine.required_hour(schedule[(session, engine.IN)].on_time)

	counts = dict.fromkeys(("expected", "punched", "waiting", "away"), 0)
	late, no_in, missing = [], [], []
	for row in staff:
		requests = asked.get(row.name, [])
		covering = [r for r in requests if r.voids_punch or r.type in explain.ABSENCES]
		works = [
			s for s in sessions if row.name not in away[s] and not any(engine._covers(r, s) for r in covering)
		]
		if row.get(workday.WORK_STATUS) == workday.ON_MATERNITY:
			works = []  # by the profile alone, until HR files the leave (as `workday.unpaid_holidays`)
		tried = punches.get(row.name, [])
		valid = [punch for punch in tried if punch]
		if not works:  # who punched is at work all the same, as with an approved explanation of the day
			for key in ("expected", "punched") if valid else ("away",):
				counts[key] += 1
			continue
		counts["expected"] += 1
		person = {
			"employee": row.name,
			"employee_name": row.employee_name or row.name,
			"department": row.department if is_hr else None,
		}
		excused = {
			s
			for s in works
			if any(r.type in engine.LATE_EARLY_TYPES and engine._covers(r, s) for r in requests)
		}
		if valid:
			counts["punched"] += 1
			first = {}  # the first punch of a session tells how the person came in, as in the engine
			for punch in valid:
				session, verdict = engine.check_of(punch.time, True, settings)
				first.setdefault(session, (punch.time, verdict))
			came_late = next(
				(
					first[s]
					for s in works
					if s in first
					and (first[s][1] == "no_credit" or (first[s][1] == "late" and s not in excused))
				),
				None,
			)
			# A morning punch counts for an afternoon too: who came in although a request covers the morning is in.
			came_in = any(
				s in first and engine.way_of(first[s][0], settings) == engine.IN
				for s in sessions[: sessions.index(works[0]) + 1]
			)
			if due(works[0]) and not came_in:
				no_in.append(person | {"time": f"{valid[0].time:%H:%M}"})
			elif came_late:
				time, verdict = came_late
				late.append(person | {"time": f"{time:%H:%M}", "no_credit": verdict == "no_credit"})
		elif due(works[0]):
			told = any(r.type == explain.LATE and engine._covers(r, works[0]) for r in requests)
			missing.append(person | {"late_request": told, "uncounted_punch": bool(tried)})
		else:
			counts["waiting"] += 1
	return {
		**counts,
		"starts_at": None
		if due(engine.MORNING)
		else portal._hour_text(schedule[(engine.MORNING, engine.IN)].work_start),
		**{
			# By name within a department, as `staff` is.
			key: sorted(rows, key=lambda person: person["department"] or "")
			for key, rows in (("late", late), ("no_in", no_in), ("missing", missing))
		},
	}
