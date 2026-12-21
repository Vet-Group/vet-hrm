"""Notices that replace the Base's staff-facing workflows: the check-in reminders (30.A1-A4), the result of a request
(37.W2, to the person who filed it) and the reminder of 25 March to pay out the old leave (26.A1, to HR only).

They go out as Web Push through the notification path of vet_erp (`vet_erp.contract.notices.push`) to the people who
subscribed in the Workspace; nothing goes to Lark. Each has its own switch in VET HR Settings, off by default on every
site (staging too): HR turns one on when the Base workflow it replaces is off. A notice names the kind of thing only,
never a person, a reason or an amount.
"""

from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime, nowdate
from vet_erp.contract.notices import push
from vet_erp.contract.ops import log_error_without_locals

from vet_hrm import checkin
from vet_hrm import notice_rules as N
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER
from vet_hrm.requests import api as requests_api
from vet_hrm.requests import rules as R

SETTINGS = "VET HR Settings"
PUNCH, DECISION, PAYOUT = "punch_reminders", "decision_notices", "leave_payout_reminder"
QUEUE = "notify"
BUSINESS_TRIP = "Nghỉ đi công tác"
DAY_SECONDS = 86400
# Pages of the Workspace (a push links inside /workspace/): the punch card of the home page, a request, HR's overview.
HOME, OVERVIEW = "/workspace/hr/my/home", "/workspace/hr/overview"


def is_on(switch: str) -> bool:
	return bool(cint(frappe.db.get_single_value(SETTINGS, switch)))


def punch_job(slot: str, day) -> str:
	return f"vet_hrm:punch:{day}:{slot}"


def payout_job(year: int) -> str:
	return f"vet_hrm:payout:{year}"


def _claim(job: str, seconds: int) -> bool:
	"""True the first time `job` is claimed within `seconds`. The job id of the queue stops a second copy only while one
	is waiting or running, so a replay of a job that has finished would send again: the claim (Redis, atomic) stops it.
	A job that dies after its claim is not run again: a missed reminder is better than a repeated one."""
	return bool(frappe.cache.set(frappe.cache.make_key(job), 1, ex=seconds, nx=True))


def tell(user: str, title: str, body: str, url: str) -> bool:
	"""One Web Push. A notice that fails never undoes what it tells of: the failure goes to Error Log (without locals)
	and the caller carries on."""
	try:
		return push(user, title, body, url)
	except Exception:  # best effort by design
		log_error_without_locals(f"vet_hrm notice not sent to {url}")
		return False


# ---------------------------------------------------------------- the result of a request


def decided(user: str | None, name: str, what: str, approved: bool) -> None:
	"""Tell the person who filed request `name` (of the kind `what`) that it was approved or rejected."""
	if not user or user == frappe.session.user or not is_on(DECISION):
		return
	title = _("Đơn của bạn đã được duyệt") if approved else _("Đơn của bạn bị từ chối")
	tell(user, title, what, f"/workspace/hr/my/requests/{quote(name, safe='')}")


# ---------------------------------------------------------------- check-in reminders


def remind_morning_in():
	_queue_reminder("morning_in")


def remind_morning_out():
	_queue_reminder("morning_out")


def remind_afternoon_in():
	_queue_reminder("afternoon_in")


def remind_afternoon_out():
	_queue_reminder("afternoon_out")


def _queue_reminder(slot: str) -> None:
	today = getdate(nowdate())
	# Holidays are looked up per employee in `send_reminder`; here only the days that no one works.
	if (
		not is_on(PUNCH)
		or not N.slot_runs(slot, today, False, checkin.START)
		or N.stale(slot, now_datetime())
	):
		return
	frappe.enqueue(
		"vet_hrm.notices.send_reminder",
		queue=QUEUE,
		job_id=punch_job(slot, today),
		deduplicate=True,
		slot=slot,
		day=str(today),
	)


def _away(slot: str, day) -> set[str]:
	"""Employees with approved leave or an approved business trip on `day` that covers `slot`: no reminder for them."""
	leaves = frappe.get_all(
		"Leave Application",
		filters={"status": "Approved", "docstatus": 1, "from_date": ["<=", day], "to_date": [">=", day]},
		fields=["employee", "half_day", "half_day_date", "custom_session"],
	)
	trips = frappe.get_all(
		"VET HR Request",
		filters={
			"request_type": BUSINESS_TRIP,
			"status": R.APPROVED,
			"start_at": ["<=", f"{day} 23:59:59"],
			"end_at": [">=", f"{day} 00:00:00"],
		},
		fields=["employee", "session"],
	)
	out = {
		row.employee
		for row in leaves
		if N.away(
			slot,
			(row.custom_session or R.MORNING) if row.half_day and getdate(row.half_day_date) == day else None,
		)
	}
	return out | {row.employee for row in trips if N.away(slot, row.session)}


def send_reminder(slot: str, day: str) -> int:
	"""Push the check-in reminder `slot` to every working employee with a confirmed account who has no holiday on `day`;
	returns how many pushes were handed to the queue (an employee who never subscribed counts). Looks at the switch again: a job queued before it was turned off sends nothing."""
	day = getdate(day)
	if not is_on(PUNCH) or not N.slot_runs(slot, day, False, checkin.START):
		return 0
	if not _claim(punch_job(slot, day), 3 * DAY_SECONDS):
		return 0
	rows = frappe.get_all(
		"Employee",
		filters={"status": "Active", "user_id": ["is", "set"], CONFIRMED: ["is", "set"]},
		fields=["name", "user_id", CONFIRMED_USER],
	)
	away = _away(slot, day)
	sent = 0
	for row in rows:
		if (
			row.get(CONFIRMED_USER) != row.user_id
			or row.name in away
			or day in requests_api._holidays(row.name, day, day)
		):
			continue
		sent += tell(row.user_id, _("Nhắc chấm công"), N.PUNCH_TEXT[slot], HOME)
	return sent


# ---------------------------------------------------------------- leave payout reminder


def remind_leave_payout() -> None:
	"""Cron of 25 March: queue the reminder to HR (one job a year)."""
	if not is_on(PAYOUT):
		return
	year = getdate(nowdate()).year
	frappe.enqueue(
		"vet_hrm.notices.send_leave_payout",
		queue=QUEUE,
		job_id=payout_job(year),
		deduplicate=True,
	)


def send_leave_payout() -> int:
	"""Push the reminder to the enabled HR Managers, with how many employees have old leave to pay out; returns how many
	were sent. The report "VET Leave Payout" lists them (HR only)."""
	if not is_on(PAYOUT) or not _claim(payout_job(getdate(nowdate()).year), 400 * DAY_SECONDS):
		return 0
	from vet_hrm import leave_payout

	body = _("{0} nhân viên còn phép tồn cần thanh lý. Xem báo cáo VET Leave Payout.").format(
		len(leave_payout.rows())
	)
	holders = frappe.get_all("Has Role", filters={"role": "HR Manager", "parenttype": "User"}, pluck="parent")
	users = frappe.get_all("User", filters={"name": ["in", holders or [""]], "enabled": 1}, pluck="name")
	return sum(tell(user, _("Đến hạn thanh lý phép tồn"), body, OVERVIEW) for user in sorted(users))
