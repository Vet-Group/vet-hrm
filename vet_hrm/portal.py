"""The employee portal of the HR space (`/hr/my/*`): the home with its check-in card and summary cards, the punch itself,
the workdays of any month, the annual leave, the days a calendar marks and the preview of a request.

None of these methods takes an Employee: each reads or writes for the Employee whose confirmed identity is the session
user (`identity.employee_of`), so a person never reaches another's record, whatever the roles of the account. A left
employee, or an account without an Employee, reads nothing but how many requests wait on it, and punches nothing. Every
answer is one person's, so none is cached. The punch takes a position (none from the office network) and nothing else:
the time is the server's, the way (in or out) follows the last punch of the day, and where and by whom is certified in
the save (vet_erp, child-app contract 1.21, and `checkin`).
"""

import math
import re
from datetime import date, datetime, timedelta

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime, nowdate, strip_html

from vet_hrm import checkin, confirm, leave_ledger, leave_rules, notices, reminders, self_2026, vet_contract
from vet_hrm.attendance import day_plan, days_off, engine, explain, workday
from vet_hrm.attendance.lark_attendance_map import PUNCH_FROM
from vet_hrm.errors import safe_error
from vet_hrm.lark_map import CUTOVER
from vet_hrm.late_early_leave import DAY as LATE_EARLY_LEAVE_DAY
from vet_hrm.requests import api as requests_api
from vet_hrm.requests import rules as R
from vet_hrm.requests.guards import work_saturdays
from vet_hrm.requests.self_service import (
	MAX_ROWS,
	_approved_not_posted,
	_closed,
	annual_left,
	if_filed,
	leave_days_if_filed,
	leave_figures,
	to_decide_count,
)
from vet_hrm.requests.team_calendar import team_size

PUNCH = "Employee Checkin"
REQUEST, ADVANCE, REQUEST_TYPE = "VET HR Request", "VET Salary Advance", "VET Request Type"
ALLOCATION, LEDGER = "Leave Allocation", "Leave Ledger Entry"
DAY_NOTE = "VET Day Note"
MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
DAY = re.compile(r"2[0-9]{3}-[0-9]{2}-[0-9]{2}")
# A second punch within this time of the last one is a double tap, not a second punch.
PUNCH_GAP_SECONDS = 60
# One person taps a few times a minute at most (a retry, a second tab); the gap above refuses the rest by itself.
PUNCHES_PER_MINUTE = 5
MONTHS_LISTED = 36
# A calendar shows one month with the weeks around it (42 days); a request form may ask for two.
CALENDAR_DAYS = 92
_own, _safe = self_2026._own, self_2026._safe


def _stamp(moment) -> str:
	return get_datetime(moment).strftime("%Y-%m-%d %H:%M:%S")


def _day_bounds(day) -> list:
	day = getdate(day)
	return [["time", ">=", f"{day} 00:00:00"], ["time", "<", f"{day + timedelta(days=1)} 00:00:00"]]


def _punches_of(employee: str, day, order: str = "asc", limit: int = MAX_ROWS) -> list:
	return frappe.get_all(
		PUNCH,
		filters=[["employee", "=", employee], *_day_bounds(day)],
		fields=["time", "log_type", "custom_vet_location_ok", checkin.BY_NETWORK],
		order_by=f"time {order}",
		limit_page_length=limit,
	)


def _last_punch_locked(employee: str, day):
	"""The last punch of the day, read as a locking read: it sees the punches committed by a request that held the lock
	before this one, which the snapshot of a plain read (taken earlier in the request) would not."""
	day = getdate(day)
	[last] = frappe.db.sql(
		"select `time`, `log_type`, `custom_vet_source`, `custom_vet_location_ok`, `custom_vet_distance_m`, "
		"`custom_vet_office_network` "
		"from `tabEmployee Checkin` where `employee` = %s and `time` >= %s and `time` < %s "
		"order by `time` desc limit 1 for update",
		(employee, f"{day} 00:00:00", f"{day + timedelta(days=1)} 00:00:00"),
		as_dict=True,
	) or [None]
	return last


def _consented(employee: str) -> bool:
	return frappe.db.get_value(checkin.CONSENT, employee, "notice_version") == checkin.NOTICE_VERSION


def _is_open() -> bool:
	"""Whether punching is open to staff: vet_erp certifies this app's office and HR Settings allows mobile check-in."""
	return not checkin.ingress_problems() and bool(frappe.db.get_single_value("HR Settings", checkin.MOBILE))


def _way(now, punches: list) -> tuple[str, dict | None, datetime]:
	"""The way the next punch is recorded as, the no-credit window the clock is in (the punch earns its session nothing),
	and the moment the card must ask again: the engine reads a punch by its time of day, so both hold until the first
	minute it reads differently, at the latest until midnight. Without a rule in force the way follows the day's last
	punch."""
	midnight = datetime.combine(getdate(now) + timedelta(days=1), datetime.min.time())
	try:
		settings = workday.settings()
		way, window = engine.way_of(now, settings), _no_credit(now, settings, punches)
		moment = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
		while moment < midnight:
			if (engine.way_of(moment, settings), _no_credit(moment, settings, punches)) != (way, window):
				return way, window, moment
			moment += timedelta(minutes=1)
	except (ValueError, KeyError):
		way, window = "OUT" if punches and punches[-1].log_type == "IN" else "IN", None
	return way, window, midnight


def _no_credit(moment, settings, punches: list = ()) -> dict | None:
	"""Where a punch at `moment` earns its session nothing (the Base matrix): the session, the last time to arrive and
	the time from which a punch is a check-out, as "HH:MM"; None elsewhere, and None once one of the day's `punches`
	already stands for the session (only the first valid punch of a session carries its score)."""
	window = engine.no_credit_window(moment, settings)
	if (
		window is None or moment.weekday() == 6
	):  # a Sunday earns nothing whatever the punch: nothing to warn of
		return None
	session, last_in, out_from = window
	for row in punches:
		punched, verdict = engine.check_of(get_datetime(row.time), bool(row.custom_vet_location_ok), settings)
		if punched == session and verdict not in ("no_credit", "wrong_location"):
			return None
	return {"session": session, "last_in": explain.clock(last_in), "out_from": explain.clock(out_from)}


def _refuse_account() -> None:
	frappe.throw(_("Tài khoản chưa gắn với hồ sơ nhân viên đang làm."), frappe.PermissionError)


def _not_working(employee: str, today, for_update: bool = False) -> str | None:
	"""Why the person may not punch: "inactive" (the profile is not Active), "past_last_day" (`today` is after the
	`relieving_date` of an Active one: HR may set the date weeks before anyone changes the status), or None."""
	status, last_day = frappe.db.get_value(
		"Employee", employee, ["status", "relieving_date"], for_update=for_update
	)
	if status != "Active":
		return "inactive"
	return "past_last_day" if last_day and getdate(last_day) < today else None


def _shift(employee: str, day) -> dict | None:
	"""The working hours of `day` as "HH:MM", by session, for the card to tell how the day stands: no afternoon on a half
	Saturday. None on a Sunday, on a day off of the person and without a rule in force. Shown only: the punch is
	judged by the engine."""
	if day.weekday() == R.SUNDAY or day in requests_api._holidays(employee, day, day):
		return None
	try:
		rows = engine.schedule_on(day, workday.settings())
		hours = {
			key: {
				"start": _hour_text(rows[(session, engine.IN)].work_start),
				"end": _hour_text(rows[(session, engine.OUT)].work_end),
			}
			for key, session in (("morning", R.MORNING), ("afternoon", R.AFTERNOON))
		}
	except (ValueError, KeyError):
		return None
	return {**hours, "afternoon": None} if R.saturdays(day, day) else hours


def _hour_text(hour: float | None) -> str:
	return explain.clock(round(engine.required_hour(hour) * 60))


# ---------------------------------------------------------------- home


@frappe.whitelist(methods=["GET"])
def my_home() -> dict:
	"""The home of the session user: the server's clock, the check-in card (consent, the office's fence, today's punches)
	and the summary cards, each count the rows of the screen it opens (`team`: the calendar of a direct manager's
	team). `to_decide`: the requests that wait on the session user, also for an account without an Employee, as the
	board's is."""
	employee = _own()
	now = now_datetime()
	home = _safe(_home, employee, now) if employee else {"employee": False, "now": _stamp(now)}
	return home | {"to_decide": _safe(to_decide_count)}


def _home(employee: str, now) -> dict:
	today = getdate(now)
	punches = _punches_of(employee, today)
	consent = _consented(employee)
	opened = _is_open()
	way, no_credit, refresh_at = _way(now, punches)
	not_working = _not_working(employee, today)
	shift = _shift(employee, today)
	stands = [] if not_working else reminders.day_of(employee, now)
	if (change := day_plan.changes_at(stands, now)) is not None:
		refresh_at = min(refresh_at, datetime.combine(today, datetime.min.time()) + timedelta(minutes=change))
	card = {
		"active": not not_working,
		"past_last_day": not_working == "past_last_day",
		"open": opened,
		"way": way,
		"no_credit": no_credit if shift else None,  # a day without hours (a holiday) has no credit to lose
		"shift": shift,
		"refresh_at": _stamp(refresh_at),
		"consent": consent,
		"punches": [
			{
				"time": _stamp(row.time),
				"log_type": row.log_type,
				"location_ok": bool(row.custom_vet_location_ok),
				"office_network": bool(row.get(checkin.BY_NETWORK)),
			}
			for row in punches
		],
		"gap_seconds": PUNCH_GAP_SECONDS,
		"steps": [_step(one) for one in stands],
		"gap": None if not_working else _gap(employee, today),
		# The wish of the person for today, also on a day off: a device is set up ahead of the first morning. None: the
		# switch is off, or this person need not punch.
		"reminders": {"quiet": reminders.is_quiet(employee, today)}
		if not not_working and notices.is_on(notices.PUNCH) and (stands or reminders.staff(today, employee))
		else None,
	}
	if not consent:
		card["notice"] = {"version": checkin.NOTICE_VERSION, "text": _(checkin.NOTICE)}
	elif opened:
		[fence] = vet_contract.CHECKIN_LOCATION["geofences"]
		card["fence"] = {"lat": fence["lat"], "lng": fence["lng"], "radius_m": fence["radius_m"]}
		card["office_network"] = checkin.on_office_network()
	month = str(today)[:7]
	total = frappe.db.get_value(workday.DOCTYPE, {"employee": employee, "month": month}, "month_total")
	published = {slip.custom_vn_payroll_month for slip in confirm.shown_slips(employee)[0]}
	months = published or _payslip_months(employee)
	return {
		"employee": True,
		"now": _stamp(now),
		"checkin": card,
		"cards": {
			"workdays": {"month": month, "total": None if total is None else flt(total)},
			"leave_left": annual_left(employee),
			"requests_waiting": _waiting(employee),
			"team": 0 if not_working else team_size(employee),
			"payslip": {
				"count": len(months),
				"latest": max(months) if months else None,
			},
		},
	}


def _step(one: day_plan.Stand) -> dict:
	"""One punch the day asks for, and how it stands."""
	return {
		"slot": one.step.slot,
		"session": one.step.session,
		"way": one.step.way,
		"at": explain.clock(one.step.at),
		"until": explain.clock(one.step.until),
		"state": one.state,
		"time": one.time and _stamp(one.time),
	}


def _gap(employee: str, today) -> dict | None:
	"""The punches of the last working day that are missing or do not count, until a request explains them."""
	try:
		found = reminders.gap_before(employee, today)
	except (ValueError, KeyError):  # no rule in force
		return None
	return found and {"day": str(found[0]), "slots": [step.slot for step in found[1]]}


def _waiting(employee: str) -> int:
	"""Own requests and advances that wait for a decision: the rows of "Đơn từ của tôi" filtered on Chờ duyệt."""
	return sum(
		len(frappe.get_list(doctype, filters={"employee": employee, "status": R.PENDING}, pluck="name"))
		for doctype in (REQUEST, ADVANCE)
	)


def _payslip_months(employee: str) -> set[str]:
	"""The months of 2026 with a payslip, as "Thu nhập" lists them. Months only: no amount is read, so no
	Access Log row is written."""
	months = {
		str(month)[:7]
		for month in frappe.get_all(
			self_2026.LARK_PAYSLIP,
			filters={"employee": employee, "month": ["between", [self_2026.FIRST_DAY, self_2026.LAST_DAY]]},
			pluck="month",
		)
	}
	if frappe.get_meta(self_2026.SALARY_SLIP).has_field(self_2026.PAID_VIA_LARK):
		months |= {
			str(start)[:7]
			for start in frappe.get_all(
				self_2026.SALARY_SLIP,
				filters={
					"employee": employee,
					"docstatus": 1,
					self_2026.PAID_VIA_LARK: 1,
					"start_date": [">=", self_2026.FIRST_DAY],
					"end_date": ["<=", self_2026.LAST_DAY],
				},
				pluck="start_date",
			)
		}
	return months


# ---------------------------------------------------------------- punch


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=PUNCHES_PER_MINUTE, seconds=60, ip_based=False, user_based=True)
def my_punch(latitude: float | None = None, longitude: float | None = None) -> dict:
	"""Punch for the session user's own Employee, now. Refused without an active Employee, after the last working day,
	without the agreement to the location notice, while punching is closed, outside the office (vet_erp, in the save) and
	the other way within a minute. The same way again within the minute is the same punch, pressed twice or pressed again
	because its answer was lost: nothing is written and the stored punch is answered. From the office's own network no
	position is needed, and one that was sent is not looked at. Answers the session of the punch, whether it was on time,
	and the verdict on its place."""
	employee = _own()
	# The lock holds a second request of the same person until this one is saved, so the gap and the way below are read
	# after the first punch and never beside it.
	not_working = _not_working(employee, getdate(now_datetime()), for_update=True) if employee else "inactive"
	if not_working == "past_last_day":
		checkin.refuse_past_last_day()
	if not_working:
		_refuse_account()
	if not _consented(employee):
		frappe.throw(
			_("Bạn cần đồng ý thông báo về vị trí trước khi chấm công. Hãy tải lại trang."),
			frappe.PermissionError,
		)
	if not _is_open():
		frappe.throw(_("Chưa mở chấm công."), frappe.PermissionError)
	by_network = checkin.on_office_network()
	if by_network:
		# vet_erp certifies positions only: the office's own stands for "in the office", and the row says how it was known.
		[fence] = vet_contract.CHECKIN_LOCATION["geofences"]
		latitude, longitude = fence["lat"], fence["lng"]
	elif latitude is None or longitude is None:
		frappe.throw(_("Thiết bị không còn ở mạng văn phòng. Hãy tải lại trang để chấm công bằng vị trí."))
	lat, lng = flt(latitude), flt(longitude)
	if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180) or not (
		lat or lng
	):
		frappe.throw(_("Không đọc được vị trí hợp lệ của thiết bị."))
	now = now_datetime()
	last = _last_punch_locked(employee, now)
	way = _way_of_punch(now, last)
	if last and (now - get_datetime(last.time)).total_seconds() < PUNCH_GAP_SECONDS:
		if _same_punch(last, way, now):
			# From the locked row: a plain read would miss a punch committed after this request began.
			return {**_feedback(last), "office_network": bool(last.get(checkin.BY_NETWORK))}
		frappe.throw(_("Bạn vừa chấm công lúc {0}. Đợi một phút để chấm lại.").format(_stamp(last.time)[11:]))
	try:
		doc = frappe.get_doc(
			{
				"doctype": PUNCH,
				"employee": employee,
				"log_type": way,
				"time": now,
				"latitude": lat,
				"longitude": lng,
			}
		).insert()
	except (frappe.ValidationError, frappe.PermissionError):
		raise  # the messages of the guards name the office and its radius, never the position
	except Exception as error:
		raise safe_error(error, PUNCH) from None
	if by_network:
		# After the insert: the field is above the person's permission level, so the insert would drop it.
		frappe.db.set_value(PUNCH, doc.name, checkin.BY_NETWORK, 1, update_modified=False)
	fields = ["time", "log_type", "custom_vet_location_ok", "custom_vet_distance_m"]
	stored = frappe.db.get_value(PUNCH, doc.name, fields, as_dict=True)
	reminders.punched(employee, frappe.session.user, stored.log_type, stored.time)
	return {**_feedback(stored), "office_network": by_network}


@frappe.whitelist(methods=["POST"])
def my_reminders(quiet: bool) -> dict:
	"""No more check-in reminders today for the session user, or again. Tomorrow they are back by themselves."""
	employee = _own()
	if not employee:
		_refuse_account()
	reminders.set_quiet(employee, getdate(nowdate()), bool(cint(quiet)))
	return {"quiet": bool(cint(quiet))}


def _same_punch(last, way: str, now) -> bool:
	"""Whether a press now, within a minute of `last`, would only store it again: the person's own check-in (one typed by
	HR earns nothing), the same way, and the same reading by the rules (a leave of 16:29 is early, one of 16:30 is not)."""
	if last.custom_vet_source != "self" or last.log_type != way:
		return False
	try:
		settings, place = workday.settings(), bool(last.custom_vet_location_ok)
		return engine.check_of(get_datetime(last.time), place, settings) == engine.check_of(
			now, place, settings
		)
	except (ValueError, KeyError):
		return False


def _way_of_punch(now, last) -> str:
	"""As the engine reads the punch by its time; the way after the day's last punch only when no rule is in force."""
	try:
		return engine.way_of(now, workday.settings())
	except (ValueError, KeyError):
		return "OUT" if last and last.log_type == "IN" else "IN"


def _feedback(row) -> dict:
	session = verdict = None
	try:
		settings = workday.settings()
		session, verdict = engine.check_of(get_datetime(row.time), bool(row.custom_vet_location_ok), settings)
	except (ValueError, KeyError):
		pass  # the rules are not set up: the punch is stored, only the verdict is missing
	return {
		"time": _stamp(row.time),
		"log_type": row.log_type,
		"session": session,
		"verdict": verdict,
		"location_ok": bool(row.custom_vet_location_ok),
		"distance_m": cint(row.custom_vet_distance_m),
	}


# ---------------------------------------------------------------- workdays


@frappe.whitelist(methods=["GET"])
def my_workday(month: str | None = None) -> dict:
	"""The session user's own totals and day rows of `month` ("YYYY-MM", this month by default), and the months that
	have a record. For a month of 2026 the Base's own total comes beside ERP's, where there is one."""
	employee = _own()
	month = month or nowdate()[:7]
	if not MONTH.fullmatch(month):
		frappe.throw(_("The month is written YYYY-MM."), frappe.ValidationError)
	if not employee:
		return {"employee": False, "month": month, "found": False, "totals": None, "days": [], "months": []}
	return _safe(_workday, employee, month)


def _workday(employee: str, month: str) -> dict:
	answer = self_2026._workday_month(employee, month)
	answer["months"] = frappe.get_list(
		workday.DOCTYPE,
		filters={"employee": employee},
		pluck="month",
		order_by="month desc",
		limit_page_length=MONTHS_LISTED,
	)
	answer["confirm"] = confirm.workday_state(month, answer["totals"]) if answer["found"] else None
	answer["lark_total"] = None
	if answer["found"] and month.startswith(f"{self_2026.YEAR}-"):
		# Level 1 of the record, read through the Employee filter of this method: the person's own Base total.
		values = frappe.db.get_value(
			workday.DOCTYPE, {"employee": employee, "month": month}, ["lark", "lark_total"], as_dict=True
		)
		answer["lark_total"] = flt(values.lark_total) if values and values.lark else None
	# A month before the cutover was worked by the rules of the Base: its rows stay as they are stored, and none is marked short.
	if answer["found"] and month >= str(CUTOVER)[:7] and not answer["totals"]["blocked"]:
		answer["days"] = _marked_days(employee, month, answer["days"])
	return answer


# Without a rule in force, or with a check-in HR still has to review, nothing can be said about a day.
UNEXPLAINED = (ValueError, KeyError)


class UnreviewedPunch(ValueError):
	"""The month holds a check-in HR has to review."""


def _inputs(employee: str, month: str) -> dict:
	try:
		return workday.month_inputs(employee, month, *workday.employment_dates(employee))
	except workday.BlockedMonth as blocked:
		raise UnreviewedPunch from blocked


def _marked_days(employee: str, month: str, rows: list) -> list:
	"""The day rows of a month ERP computes, with every past working day in it: one nobody punched has no stored row. On
	each of them `short` says that it counts less than it can and `leave` that an approved absence without pay is on it;
	`uncounted` is a day whose first punch or request came after the last run, so its 0 is not a result yet."""
	try:
		settings, inputs = workday.settings(), _inputs(employee, month)
		today = getdate(nowdate())
		past = [day for day in R.days(*R.month_bounds(month)) if day < today]
		reach = explain.reach(inputs, settings, past)
	except UNEXPLAINED:
		return rows
	known = {punch.time.date() for punch in inputs["punches"]} | {r.date for r in inputs["requests"]}
	by_date = {row["date"]: row for row in rows}
	for day, can in reach.items():
		row = by_date.get(str(day))
		if not row:
			row = by_date[str(day)] = {
				"date": str(day),
				**dict.fromkeys(self_2026.DAY_FLOATS, 0.0),
				**dict.fromkeys(self_2026.DAY_FLAGS, False),
				"no_punch": day not in known,
				"uncounted": day in known,
			}
		row["short"] = not row.get("uncounted") and row["day_final"] < can.total
		row["leave"] = can.away
	return [by_date[day] for day in sorted(by_date)]


@frappe.whitelist(methods=["GET"])
def my_day(date: str) -> dict:
	"""One day ("YYYY-MM-DD") of the session user, explained from today's data: the punches with what the engine made of
	each, the requests on the day, and, for a past day that counts less than it can, why each short session is short and
	the requests that would raise it. `closed`: the month is locked, so nothing is offered. `explained` is false where the
	engine has nothing to say (a month before `PUNCH_FROM`, no rule in force); `review` when that is a check-in of the
	month HR has to review. `lark`: the day is before the cutover, so Lark's credit is the one paid and no request is
	offered. `note` is what HR wrote on the day for everyone. Writes nothing."""
	employee = _own()
	try:
		day = datetime.strptime(date, "%Y-%m-%d").date() if DAY.fullmatch(date) else None
	except ValueError:
		day = None
	if not day:
		frappe.throw(_("The day is written YYYY-MM-DD."), frappe.ValidationError)
	if not employee:
		return {"employee": False, "date": date}
	return _safe(_explained_day, employee, day)


def _explained_day(employee: str, day) -> dict:
	month = str(day)[:7]
	kinds = {
		kind.name: kind
		for kind in frappe.get_all(
			REQUEST_TYPE,
			fields=[
				"name",
				"disabled",
				"target_doctype",
				"leave_type",
				"counts_as_workday",
				"voids_punch",
				"cong_per_shift",
				"may_use_annual_leave",
			],
		)
	}
	requests = _day_requests(employee, day)
	answer = {
		"employee": True,
		"date": str(day),
		"closed": workday.is_locked(month),
		"explained": False,
		"review": False,
		"lark": day < CUTOVER,
		"note": frappe.db.get_value(DAY_NOTE, {"parent": workday.SETTINGS, "date": day}, "note"),
		"final": None,
		"off": None,
		"punches": [],
		"sessions": [],
		"requests": requests,
	}
	if month < PUNCH_FROM:
		return answer
	waiting = [
		(row["type"], row["session"])
		for row in requests
		if row["state"] != "approved" and _changes_a_day(kinds.get(row["type"]))
	]

	def leave_days(offer: dict) -> float | None:
		if answer["closed"] or answer["lark"]:
			return None
		return leave_days_if_filed(kinds[offer["type"]], employee, day, offer["session"], offer["annual"])

	try:
		inputs = _inputs(employee, month)
		past = day < getdate(nowdate())
		answer |= explain.explain(inputs, workday.settings(), day, past, kinds, waiting, leave_days)
	except UnreviewedPunch:
		return answer | {"review": True}
	except UNEXPLAINED:
		return answer
	answer["explained"] = True
	if answer["off"] == "holiday" and days_off.without_pay(days_off.between(employee, day, day)):
		# Closed without pay: its own name says so, where "a holiday" promises the pay of one.
		answer |= {"off": None, "note": "\n".join(filter(None, (_named([day])[0][1], answer["note"])))}
	# An approved leave without a request of its own (posted straight to the ledger) is on the day all the same.
	listed = {row["type"] for row in requests if row["state"] == "approved"}
	answer["requests"] += [
		{"name": None, "type": row.type, "session": row.session, "state": "approved"}
		for row in inputs["requests"]
		if row.date == day and row.type not in listed
	]
	return answer


def _changes_a_day(kind) -> bool:
	return bool(kind) and (
		kind.target_doctype == R.LEAVE_APPLICATION
		or bool(kind.counts_as_workday)
		or kind.name in engine.LATE_EARLY_TYPES
	)


def _requests_between(employee: str, first, last) -> list:
	"""The own requests that touch `first`..`last` and are not refused, oldest first, each with its `state` and its
	`leave`, the Leave Application it made: "waiting" for a decision, "approved", or "posting", an approved leave HR has
	not submitted yet, which counts nothing until then. A leave HR cancelled is on no day."""
	rows = frappe.get_all(
		REQUEST,
		filters={
			"employee": employee,
			"status": ["in", [R.PENDING, R.APPROVED]],
			"start_at": ["<=", f"{last} 23:59:59"],
			"end_at": [">=", f"{first} 00:00:00"],
		},
		fields=["name", "request_type", "session", "status", "leave_application", "start_at", "end_at"],
		order_by="start_at asc, creation asc",
	)
	names = [row.leave_application for row in rows if row.leave_application]
	leaves = {
		leave.name: leave
		for leave in (
			frappe.get_all(
				R.LEAVE_APPLICATION,
				filters={"name": ["in", names], "employee": employee},
				fields=["name", "docstatus", "half_day", "half_day_date"],
			)
			if names
			else []
		)
	}
	for row in rows:
		row.leave = leaves.get(row.leave_application)
		row.state = "waiting" if row.status == R.PENDING else "approved"
		if row.state == "approved" and row.leave and row.leave.docstatus == 0:
			row.state = "posting"
	return [row for row in rows if not (row.leave and row.leave.docstatus == 2)]


def _day_requests(employee: str, day) -> list[dict]:
	"""The own requests on `day` (`_requests_between`). A leave of several days is a half day on one of them only, the one
	its Leave Application names."""
	asked = []
	for row in _requests_between(employee, day, day):
		half = row.leave and row.leave.half_day and getdate(row.leave.half_day_date) == day
		session = R.FULL_DAY if row.leave and not half else row.session
		asked.append({"name": row.name, "type": row.request_type, "session": session, "state": row.state})
	return asked


# ---------------------------------------------------------------- calendar


@frappe.whitelist(methods=["GET"])
def my_calendar(from_date: str, to_date: str) -> dict:
	"""What a calendar marks between two days ("YYYY-MM-DD") for the session user: the public holidays of their own list
	with their names, the Saturdays that are half a day, and their own requests that wait or are approved."""
	employee = _own()
	try:
		if not (DAY.fullmatch(from_date) and DAY.fullmatch(to_date)):
			raise ValueError
		first, last = date.fromisoformat(from_date), date.fromisoformat(to_date)
		if not 0 <= (last - first).days < CALENDAR_DAYS:
			raise ValueError
	except ValueError:
		frappe.throw(_("Khoảng ngày của lịch không hợp lệ."), frappe.ValidationError)
	if not employee:
		return {"employee": False, "holidays": [], "half_saturdays": [], "mine": []}
	return _safe(_calendar, employee, first, last)


def _calendar(employee: str, first, last) -> dict:
	holidays = sorted(requests_api._holidays(employee, first, last))
	return {
		"employee": True,
		"holidays": [{"date": str(day), "label": name} for day, name in _named(holidays)],
		"half_saturdays": [str(day) for day in R.saturdays(first, last, holidays)],
		"mine": [
			{
				"from": str(getdate(row.start_at)),
				"to": str(getdate(row.end_at)),
				"type": row.request_type,
				"session": row.session,
				"state": row.state,
			}
			for row in _requests_between(employee, first, last)
		],
	}


def _named(holidays: list) -> list[tuple]:
	"""Each holiday with its name. The list in force for the person already chose the days; a public holiday has one name
	whichever list writes it, so any list that has the day names it."""
	if not holidays:
		return []
	names = {
		getdate(row.holiday_date): strip_html(row.description or "").strip()
		for row in frappe.get_all(
			"Holiday",
			filters={"parenttype": "Holiday List", "holiday_date": ["in", holidays]},
			fields=["holiday_date", "description"],
			order_by="weekly_off desc",  # the last name stays: that of a public holiday before "Sunday"
		)
	}
	return [(day, names.get(day) or _("Ngày lễ")) for day in holidays]


# ---------------------------------------------------------------- annual leave


@frappe.whitelist(methods=["GET"])
def my_leave(year: int | None = None) -> dict:
	"""The session user's annual leave of `year` (the current one by default; another year as of its last day) and the
	years that have an allocation: the balance broken down (opening, carried from last year with
	its last day, seniority, expired, used, pending, left), the ledger of the year, and the balance of each other leave
	type allocated then."""
	employee = _own()
	year = year or getdate(nowdate()).year
	if not 2000 <= year <= 2100:
		frappe.throw(_("The year is written YYYY."), frappe.ValidationError)
	if not employee:
		return {"employee": False, "year": year, "years": [], "balance": None, "ledger": [], "others": []}
	return _safe(_leave, employee, year)


def _open_days(
	employee: str, first: date, last: date, waiting_only: bool = False, asked_only: bool = False
) -> float:
	"""The days of the open annual leaves from `first` to `last`, as the ledger will count them: hrms counts a leave over
	the year end whole in both years. A leave stays open until HR posts it; `waiting_only` leaves out the ones whose
	request is approved, `asked_only` the drafts whose approval nobody asked for."""
	leaves = frappe.get_all(
		R.LEAVE_APPLICATION,
		filters={
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 0,
			"status": ["in", ["Open", R.APPROVED]],
			"from_date": ["<=", last],
			"to_date": [">=", first],
		},
		fields=["name", *leave_ledger.DAY_FIELDS],
	)

	def requested(*statuses) -> list:
		return frappe.get_all(
			REQUEST,
			filters={
				"employee": employee,
				"leave_application": ["in", [leave.name for leave in leaves]],
				"status": ["in", statuses],
			},
			pluck="leave_application",
		)

	if waiting_only:
		approved = requested(R.APPROVED)
		leaves = [leave for leave in leaves if leave.name not in approved]
	if asked_only:
		asked = requested(R.PENDING, R.APPROVED)
		leaves = [leave for leave in leaves if leave.name in asked]
	return flt(sum(leave_ledger.days_taken(leave, first, last) for leave in leaves), 2)


def _leave(employee: str, year: int, day: date | None = None) -> dict:
	today = getdate(nowdate())
	day = day or (today if year == today.year else date(year, 12, 31))
	figures = leave_figures(employee, str(day))
	years = {
		getdate(start).year
		for start in frappe.get_all(
			ALLOCATION,
			filters={"employee": employee, "leave_type": R.ANNUAL_LEAVE, "docstatus": 1},
			pluck="from_date",
		)
	}
	answer = {"employee": True, "year": year, "years": sorted({*years, year}, reverse=True)}
	answer["others"] = [
		{
			"leave_type": kind,
			"total": flt(row.get("total_leaves")),
			"taken": flt(row.get("leaves_taken")),
			"pending": flt(row.get("leaves_pending_approval")),
			"remaining": flt(row.get("remaining_leaves")),
		}
		for kind, row in sorted(figures.items())
		if kind != R.ANNUAL_LEAVE
	]
	[allocation] = frappe.get_all(
		ALLOCATION,
		filters={
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 1,
			"from_date": ["<=", day],
			"to_date": [">=", day],
		},
		fields=["from_date", "to_date", "unused_leaves", "new_leaves_allocated", "total_leaves_allocated"],
		order_by="from_date desc",
		limit_page_length=1,
	) or [None]
	if not allocation:
		return {**answer, "balance": None, "ledger": []}
	used = figures.get(R.ANNUAL_LEAVE, {})
	seniority = leave_rules.seniority_days(
		getdate(joined) if (joined := frappe.db.get_value("Employee", employee, "date_of_joining")) else None,
		getdate(allocation.from_date).year,
	)
	until = leave_rules.carry_until(getdate(allocation.from_date).year)
	ledger = frappe.get_all(
		LEDGER,
		filters={
			"employee": employee,
			"leave_type": R.ANNUAL_LEAVE,
			"docstatus": 1,
			"transaction_type": ["!=", leave_ledger.PERIOD],  # the mark of an opened year holds no days
			"from_date": ["between", [allocation.from_date, allocation.to_date]],
		},
		fields=["transaction_type", "from_date", "to_date", "leaves", "is_carry_forward", "is_expired"],
		order_by="from_date desc, creation desc",
		limit_page_length=MAX_ROWS,
	)
	return {
		**answer,
		"balance": {
			"from": str(getdate(allocation.from_date)),
			"to": str(getdate(allocation.to_date)),
			"opening": flt(allocation.total_leaves_allocated),
			"carried": flt(allocation.unused_leaves),
			"carry_until": str(until),
			"carry_expired": today > until,
			"seniority": float(seniority),
			"accrued": max(flt(allocation.new_leaves_allocated) - seniority, 0.0),
			# What the adjustment rows of the ledger add or take: hrms counts them in its total, not in the days used.
			"adjusted": flt(flt(used.get("total_leaves")) - flt(allocation.total_leaves_allocated), 2),
			"expired": flt(used.get("expired_leaves")),
			"used": flt(used.get("leaves_taken")),
			"pending": _open_days(employee, allocation.from_date, allocation.to_date),
			"left": annual_left(employee, figures, str(day)),
		},
		"ledger": [
			{
				"from": str(getdate(row.from_date)),
				"to": str(getdate(row.to_date)),
				"days": flt(row.leaves),
				"kind": _ledger_kind(row),
			}
			for row in ledger
		],
	}


def _ledger_kind(row) -> str:
	if row.is_expired:
		# hrms ends an allocation with one row on its last day: those days moved to the next year or lapsed there.
		return "expired" if row.is_carry_forward else "closed"
	if row.transaction_type == "Leave Application":
		return "leave"
	if row.transaction_type == "Leave Allocation":
		return "carry" if row.is_carry_forward else "allocation"
	if row.transaction_type == "Leave Encashment":
		return "used"  # hrms counts these as leave taken, so the balance shows them there and not as an adjustment
	return "adjustment"


# ---------------------------------------------------------------- request preview


@frappe.whitelist(methods=["GET"])
def my_request_preview(
	request_type: str,
	start_at: str,
	end_at: str,
	session: str | None = None,
	uses_annual_leave: int | None = None,
) -> dict:
	"""What a request of the session user would count if it were filed and approved: the workdays it adds and the days of
	annual leave it takes. A day outside the employment dates adds no workday; `outside_days` counts them, and their leave
	is told because the leave ledger takes it. Also what filing would answer (`self_service.if_filed`): the type it is
	stored as, the refusal, if any, and the `parts` it is filed in when it asks more annual leave than is left (the days
	without pay count neither workday nor leave here); and for a type that may take annual leave, how much of it is left on the first day
	of the request in each year. Annual leave of a closed year is refused here too: filing takes it, but its approval
	does not (`self_service.refuse_closed_year`). Writes nothing."""
	employee = _own()
	if not employee:
		return {"employee": False}
	choice = request_type == R.ANNUAL_CHOICE
	kind = frappe.db.get_value(
		REQUEST_TYPE,
		R.OVER_3_DAYS if choice else request_type,
		[
			"name",
			"disabled",
			"target_doctype",
			"leave_type",
			"counts_as_workday",
			"cong_per_shift",
			"may_use_annual_leave",
		],
		as_dict=True,
	)
	if not kind or (kind.disabled and not choice):
		frappe.throw(_("Loại đơn {0} không dùng được.").format(request_type))
	try:
		start, end = get_datetime(start_at), get_datetime(end_at)
		if end < start or R.span_too_wide(start, end):
			raise ValueError
	except (ValueError, TypeError):
		frappe.throw(_("Khoảng thời gian của đơn không hợp lệ."))
	if session and session not in (R.MORNING, R.AFTERNOON, R.FULL_DAY):
		frappe.throw(_("Buổi không hợp lệ."))
	if (
		kind.target_doctype == R.LEAVE_APPLICATION
		and session in (R.MORNING, R.AFTERNOON)
		and start.date() != end.date()
	):
		frappe.throw(_("Nghỉ nửa ngày chỉ trong một ngày: chọn Cả ngày hoặc cùng một ngày."))
	if cint(uses_annual_leave) and not kind.may_use_annual_leave:
		frappe.throw(_("Loại đơn này không trừ vào phép năm."))
	# A leave type that takes annual leave does so unless the switch is off, as filing does.
	annual = kind.leave_type == R.ANNUAL_LEAVE if uses_annual_leave is None else bool(cint(uses_annual_leave))
	filed = _safe(if_filed, employee, request_type, start_at, end_at, session, uses_annual_leave)
	counted = _safe(_preview, employee, kind, start.date(), end.date(), session, annual, filed["parts"])
	closed = counted.pop("closed_year")
	if closed and not filed["refusal"]:
		message = _(
			"The annual leave of {0} is closed, so a request takes no day of it any more. Turn off the annual leave "
			"switch or ask HR."
		).format(closed)
		filed["refusal"] = {"message": message, "field": "annual"}
	filed["parts"] = [
		part | {day: str(part[day]) for day in ("from", "to", "half") if part[day]} for part in filed["parts"]
	]
	return filed | counted


def _preview(employee: str, kind, first, last, session: str | None, annual: bool, parts: list[dict]) -> dict:
	holidays = requests_api._holidays(employee, first, last)
	dates = workday.employment_dates(employee)
	outside = {day for day in R.days(first, last) if not engine.employed_on(day, *dates)}
	cong = 0.0
	taken = dict.fromkeys(
		range(first.year, last.year + 1), 0.0
	)  # the days of annual leave asked by leave year
	unpaid = sum(part["days"] for part in parts if not part["annual"])
	if kind.target_doctype == R.LEAVE_APPLICATION:
		leave_type = R.filing_leave_type(kind.leave_type, annual)
		paid = not frappe.db.get_value("Leave Type", leave_type, "is_lwp")
		half = session in (R.MORNING, R.AFTERNOON)
		# As filing does: hrms takes a whole day for each day but the half day, which is the day asked for or the first
		# work Saturday, so the leave taken is not the workday credit; `leave_ledger` gives half a day back for every
		# other Saturday from 2026-11-01, so each of those counts half a day here.
		saturdays = [] if half else work_saturdays(employee, leave_type, first, last)
		half_day = first if half else (saturdays[0] if saturdays else None)
		half_saturdays = {d for d in saturdays if d >= leave_rules.HALF_SATURDAY_FROM}
		for day in R.days(first, last):
			if day.weekday() == R.SUNDAY or day in holidays:
				continue
			credit = R.session_cong(session if half and day == first else R.FULL_DAY, None, day)
			for part in parts:
				if not part["annual"] and part["from"] <= day <= part["to"]:
					credit = max(credit - R.HALF, 0.0) if day == part["half"] else 0.0
			cong += credit if paid and day not in outside else 0.0
			whole = 0.5 if day == half_day or day in half_saturdays else 1.0
			taken[day.year] += whole if leave_type == R.ANNUAL_LEAVE else 0.0
	else:
		earns = R.earns_cong(kind.name, kind.counts_as_workday, annual)
		month = first.replace(day=1)
		while month <= last:
			cong += sum(
				credit
				for day, credit in R.request_days(
					first, last, month, session, earns, kind.cong_per_shift, holidays
				)
				if day not in outside
			)
			month = (month + timedelta(days=32)).replace(day=1)
		if annual and kind.name in engine.LATE_EARLY_TYPES:
			taken[first.year] = LATE_EARLY_LEAVE_DAY
	# The first day of the request in each leave year: the day its approver reads the balance and the closed year on.
	since = {year: max(first, date(year, 1, 1)) for year in taken}
	closed = {
		year
		for year, day in since.items()
		if (taken[year] or kind.may_use_annual_leave) and _closed(employee, day)
	}
	return {
		"employee": True,
		"cong": round(cong, engine.PLACES),
		"leave_days": round(sum(taken.values()) - unpaid, engine.PLACES),
		"leave_type": R.ANNUAL_LEAVE,
		"outside_days": len(outside),
		"annual_years": [
			_annual_year(employee, since[year], round(days, engine.PLACES))
			for year, days in taken.items()
			if (days or year == first.year) and year not in closed
		]
		if kind.may_use_annual_leave
		else [],
		"closed_year": next((year for year in sorted(closed) if taken[year]), None),
	}


def _annual_year(employee: str, day: date, asked: float) -> dict:
	"""The annual leave of the year of `day` beside the days a request asks of it: the figures of the screen Phép năm, as
	of `day`, less the leave approved already that HR has not posted, as its approver reads them. No figure while the year is `opening`: it opens once, after the pay of the December before it, and leave is
	filed all the same. A person with a seniority day has an allocation by then, which is not their balance either."""
	year = day.year
	opening = year >= CUTOVER.year and not leave_ledger.year_opened(year)
	balance = None if opening else _leave(employee, year, day)["balance"]
	if balance and balance["left"] is not None:
		# approved and not posted by HR yet: taken already for the approver
		approved = _approved_not_posted(frappe._dict(employee=employee), str(day))
		balance["left"] = flt(balance["left"] - approved, 2)
		balance["pending"] = _open_days(
			employee, getdate(balance["from"]), getdate(balance["to"]), waiting_only=True
		)
	return {
		"year": year,
		"asked": asked,
		"opening": opening,
		"left": balance["left"] if balance else None,
		"pending": balance["pending"] if balance else 0.0,
	}
