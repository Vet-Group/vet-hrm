"""Annual leave never goes below zero (owner, 2026-12-30): a leave that asks for more days than are left is filed as
several, the days that are left on annual leave and the others without pay. The days left are used from the first day of the
leave on, by the half day.

Each part is a Leave Application of its own, so the workday, the payroll and the leave ledger read it as any other leave. All
of them keep the request type of the whole leave, and with it its approval chain.

The days left are those nobody asked for yet: what waits for a decision is taken off too. A year whose balance is not known
(not opened, or closed) cuts nothing here: `self_service.refuse_over_balance` holds that leave before it is posted."""

from datetime import date, timedelta

import frappe
from frappe.utils import flt, getdate

from vet_hrm import leave_ledger
from vet_hrm import leave_rules as L
from vet_hrm.portal import _open_days
from vet_hrm.requests import api
from vet_hrm.requests import rules as R
from vet_hrm.requests import self_service as S


def parts(leave) -> list[dict]:
	"""The parts `leave`, not saved yet, is filed in: `annual`, `from`, `to`, `half` (the day it takes half of, or None),
	`session` of that half and `days`. Empty when it is filed as it stands."""
	if leave.leave_type != R.ANNUAL_LEAVE:
		return []
	start, end = getdate(leave.from_date), getdate(leave.to_date)
	session = leave.custom_session if leave.half_day and start == end else None
	days = _work_days(leave.employee, start, end, session)
	found, before = [], 0.0
	for first, last, expiry in _spans(leave.employee, start, end):
		asked = [row for row in days if first <= row[0] <= last]
		free = _free(leave.employee, first, expiry, before) if asked else None
		cut = R.cut_days(asked, sum(row[1] for row in asked) if free is None else free)
		before = sum(row[2] for row in cut if row[0]) if expiry and last == expiry else 0.0
		found += R.leave_parts(cut)
	return found if any(not part["annual"] for part in found) else []


def documents(leave, found: list[dict]) -> list:
	"""The Leave Applications of the `found` parts of `leave`, not saved yet; the leave itself when there is none."""
	if not found:
		return [leave]
	kind = frappe.get_doc("VET Request Type", leave.custom_request_type)
	docs = []
	for part in found:
		one_day = part["from"] == part["to"]
		doc = S._leave(
			kind,
			leave.employee,
			part["from"],
			part["to"],
			part["session"] if one_day else None,
			leave.description,
			part["annual"],
		)
		if part["half"] and not one_day:
			# hrms takes one half day per leave: this one goes before a Saturday, whose half the ledger gives back
			doc.update({"half_day": 1, "half_day_date": part["half"], "custom_session": part["session"]})
		docs.append(doc)
	return docs


def _work_days(employee: str, start: date, end: date, session: str | None) -> list[tuple]:
	"""(day, days it takes, session) of each day of the range that annual leave is taken for."""
	off = api._holidays(employee, start, end)
	return [
		(
			day,
			0.5 if session or (day.weekday() == R.SATURDAY and day >= L.HALF_SATURDAY_FROM) else 1.0,
			session or R.FULL_DAY,
		)
		for day in R.days(start, end)
		if day.weekday() != R.SUNDAY and day not in off
	]


def _spans(employee: str, start: date, end: date) -> list[tuple]:
	"""(first, last, day the carried days expire) of each run of days with one balance: cut at the end of the leave year and
	where the carried days expire."""
	spans = []
	while start <= end:
		period = S._annual_period(employee, str(start))
		last = min(end, getdate(period[1]) if period else date(start.year, 12, 31))
		expiry = (
			leave_ledger._carry(employee, frappe._dict(from_date=period[0], to_date=period[1]))[1]
			if period
			else None
		)
		if expiry and start <= expiry < last:
			last = expiry
		spans.append((start, last, expiry))
		start = last + timedelta(days=1)
	return spans


def _free(employee: str, day: date, expiry: date | None, before: float) -> float | None:
	"""The annual leave nobody asked for yet on `day`, None when the balance is not known. `before`: the days the same
	leave takes of the carried days, before they expire."""
	if S.not_opened(employee, day) or S._closed(employee, day):
		return None
	first, last = (getdate(d) for d in S._annual_period(employee, str(day)))
	left = S.annual_left(employee, day=str(day))
	if not (expiry and day > expiry):
		return flt(left - _open_days(employee, first, last), 2)
	# What was asked for before the carried days expire takes new days only once the carried ones are used up.
	carried = S.annual_left(employee, day=str(expiry)) - left
	early = _open_days(employee, first, expiry) + before
	return flt(left - max(early - carried, 0.0) - _open_days(employee, expiry + timedelta(days=1), last), 2)
