"""Notices that replace the Base's staff-facing workflows: the check-in reminders (30.A1-A4), the result of a request
(37.W2, to the person who filed it), a request that waits for a decision (to the person who decides it), the reminder of 25 March to pay out the old leave (26.A1, to HR only) and the
monthly cards that ask for the confirmation of the workdays (41.W1), of the payslip (41.W2, 41.W8) and tell the people who pay.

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
from vet_hrm import confirm_rules as C
from vet_hrm import notice_rules as N
from vet_hrm.access_fields import PAYER
from vet_hrm.attendance import calendar, workday
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER
from vet_hrm.requests import api as requests_api
from vet_hrm.requests import approval
from vet_hrm.requests import rules as R

SETTINGS = "VET HR Settings"
PUNCH, DECISION, PAYOUT = "punch_reminders", "decision_notices", "leave_payout_reminder"
WAITING = "approver_notices"
MONTHLY = "monthly_confirm_notices"
QUEUE = "notify"
BUSINESS_TRIP = "Nghỉ đi công tác"
DAY_SECONDS = 86400
# Requests that come to wait on one person within this time are one push; the bell and My Work list each of them.
WAITING_SECONDS = 300
# The people who got a request inside that time: `remind_waiting` tells them once it is over.
WAITING_LATER = "vet_hrm:waiting_later"
# Pages of the Workspace (a push links inside /workspace/): the punch card of the home page, a request, HR's overview.
HOME, OVERVIEW = "/workspace/hr/my/home", "/workspace/hr/overview"
WORKDAY_PAGE, INCOME_PAGE = "/workspace/hr/my/cong", "/workspace/hr/my/thu-nhap"


def is_on(switch: str) -> bool:
	return bool(cint(frappe.db.get_single_value(SETTINGS, switch)))


def punch_job(slot: str, day) -> str:
	return f"vet_hrm:punch:{day}:{slot}"


def waiting_job(user: str) -> str:
	return f"vet_hrm:waiting:{user}"


def payout_job(year: int) -> str:
	return f"vet_hrm:payout:{year}"


def _claim(job: str, seconds: int) -> bool:
	"""True the first time `job` is claimed within `seconds`. The job id of the queue stops a second copy only while one
	is waiting or running, so a replay of a job that has finished would send again: the claim (Redis, atomic) stops it.
	A job that dies after its claim is not run again: a missed reminder is better than a repeated one."""
	return bool(frappe.cache.set(frappe.cache.make_key(job), 1, ex=seconds, nx=True))


def _holders(*roles: str) -> list[str]:
	"""The enabled users who hold one of `roles`."""
	holders = frappe.get_all(
		"Has Role", filters={"role": ["in", list(roles)], "parenttype": "User"}, pluck="parent"
	)
	return sorted(
		frappe.get_all("User", filters={"name": ["in", holders or [""]], "enabled": 1}, pluck="name")
	)


def _users_of(employees: set[str]) -> list[str]:
	"""The accounts of `employees` that are confirmed as theirs (an unbound account gets nothing)."""
	rows = frappe.get_all(
		"Employee",
		filters={
			"name": ["in", sorted(employees) or [""]],
			"status": ["!=", "Left"],
			"user_id": ["is", "set"],
		},
		fields=["user_id", CONFIRMED, CONFIRMED_USER],
	)
	users = {row.user_id for row in rows if row.get(CONFIRMED) and row.get(CONFIRMED_USER) == row.user_id}
	return sorted(
		frappe.get_all("User", filters={"name": ["in", sorted(users) or [""]], "enabled": 1}, pluck="name")
	)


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


# ---------------------------------------------------------------- a request that waits


def waiting(user: str, request: str) -> None:
	"""Queue the push that tells `user` a request now waits on them, once what made it wait is committed; never to the
	person whose own action did. A queue that refuses the job (full, or Redis is down) never undoes that action."""
	if user == frappe.session.user or not is_on(WAITING):
		return
	try:
		frappe.enqueue(
			"vet_hrm.notices.send_waiting",
			queue=QUEUE,
			enqueue_after_commit=True,
			user=user,
			request=request,
		)
	except Exception:  # best effort by design, as in `tell`
		log_error_without_locals("vet_hrm notice of a waiting request not queued")


def _waiting_request(user: str, **filters) -> str | None:
	"""The newest request that waits on `user`: the open ToDo of `requests.my_work`."""
	filters |= {
		"allocated_to": user,
		"status": "Open",
		"reference_type": ["in", [approval.REQUEST, approval.ADVANCE]],
	}
	return frappe.db.get_value("ToDo", filters, "reference_name", order_by="creation desc")


def send_waiting(user: str, request: str) -> bool:
	"""Push that something waits, and nothing of what: not the type (it may be about health), the person or the reason.
	It opens the page the bell opens. Looks at the switch again, and whether `request` still waits on them. Within
	WAITING_SECONDS of the last push it leaves the person to `remind_waiting`; a push that failed does not count."""
	if not is_on(WAITING) or not _waiting_request(user, reference_name=request):
		return False
	if not _claim(waiting_job(user), WAITING_SECONDS):
		frappe.cache.sadd(WAITING_LATER, user)
		return False
	sent = tell(
		user,
		_("Có đơn chờ bạn duyệt"),
		_("Mở để xem và quyết định."),
		f"/workspace/hr/requests/{quote(request, safe='')}",
	)
	if not sent:
		frappe.cache.delete(frappe.cache.make_key(waiting_job(user)))
	return sent


def remind_waiting() -> int:
	"""Cron, every minute: one push to each person who got a request too soon after the last push, once that time is over
	and if something still waits on them; returns how many."""
	sent = 0
	for user in map(frappe.safe_decode, frappe.cache.smembers(WAITING_LATER)):
		if frappe.cache.exists(waiting_job(user)):
			continue
		frappe.cache.srem(WAITING_LATER, user)
		if request := _waiting_request(user):
			sent += send_waiting(user, request)
	return sent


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
	covers = {"from_date": ["<=", day], "to_date": [">=", day]}
	fields = ["employee", "half_day", "half_day_date", "custom_session"]
	leaves = frappe.get_all(
		"Leave Application", filters={"status": "Approved", "docstatus": 1, **covers}, fields=fields
	)
	# Approved, but not posted by HR yet: the draft stays Open, and only its request says it is approved.
	if approved := frappe.get_all(
		"VET HR Request",
		filters={
			"leave_application": ["is", "set"],
			"status": R.APPROVED,
			"start_at": ["<=", f"{day} 23:59:59"],
			"end_at": [">=", f"{day} 00:00:00"],
		},
		pluck="leave_application",
	):
		leaves += frappe.get_all(
			"Leave Application",
			filters={
				"name": ["in", approved],
				"status": ["in", ["Open", "Approved"]],
				"docstatus": 0,
				**covers,
			},
			fields=fields,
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
	"""Push the check-in reminder `slot` to every employee with a confirmed account who works here on `day` (HR may set the last
	working day before anyone changes the status) and has no holiday on it;
	returns how many pushes were handed to the queue (an employee who never subscribed counts). Looks at the switch again: a job queued before it was turned off sends nothing."""
	day = getdate(day)
	if not is_on(PUNCH) or not N.slot_runs(slot, day, False, checkin.START):
		return 0
	if not _claim(punch_job(slot, day), 3 * DAY_SECONDS):
		return 0
	rows = frappe.get_all(
		"Employee",
		filters={"status": "Active", "user_id": ["is", "set"], CONFIRMED: ["is", "set"]},
		fields=["name", "user_id", CONFIRMED_USER, "date_of_joining", "relieving_date"],
	)
	away = _away(slot, day)
	sent = 0
	for row in rows:
		if (
			row.get(CONFIRMED_USER) != row.user_id
			or not getdate(row.date_of_joining) <= day <= getdate(row.relieving_date or day)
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
	return sum(tell(user, _("Đến hạn thanh lý phép tồn"), body, OVERVIEW) for user in _holders("HR Manager"))


# ---------------------------------------------------------------- monthly confirmation cards

# Each says the kind of thing and the month only: no workday total, no amount, no name.


def remind_workday_confirm() -> None:
	"""Cron of the 1st, 07:30 and then each hour until 12:00 (41.W1): queue the card of the workday month that has just
	ended once its recompute of the night is done, or at 12:00 without it, with a note to HR. One job a month."""
	today = getdate(nowdate())
	month = N.previous_month(today)
	if not is_on(MONTHLY) or month < C.FIRST_MONTH:
		return
	step = N.workday_card_step(workday.is_recomputed(month, today), now_datetime().hour)
	if step:
		frappe.enqueue(
			"vet_hrm.notices.send_workday_notice",
			queue=QUEUE,
			job_id=f"vet_hrm:workday-notice:{month}",
			deduplicate=True,
			month=month,
			late=step == "late",
		)


def _full_cong(employees: list[str], month: str) -> set[str]:
	"""The employees whose pay of `month` is the full standard days (their latest assignment says so): no card for them."""
	latest: dict[str, int] = {}
	for row in frappe.get_all(
		"Salary Structure Assignment",
		filters={
			"employee": ["in", employees],
			"docstatus": 1,
			"from_date": ["<=", calendar.month_bounds(month)[1]],
		},
		fields=["employee", "custom_vn_full_cong"],
		order_by="from_date desc, creation desc",
	):
		latest.setdefault(row.employee, cint(row.custom_vn_full_cong))
	return {employee for employee, full in latest.items() if full}


def send_workday_notice(month: str, late: bool = False) -> int:
	"""Tell everyone whose workday record of `month` is open and not confirmed to check it and confirm or complain; returns
	how many pushes were handed to the queue. Looks at the switch again, and sends a month once. `late`: the recompute
	of the month was not done by noon, so HR is told the card went without it."""
	if not is_on(MONTHLY) or not _claim(f"vet_hrm:workday-notice:{month}", 40 * DAY_SECONDS):
		return 0
	if late:
		note = _("Thẻ công tháng {0} đã gửi khi công chưa tính lại xong. Kiểm tra lần tính lại.").format(
			N.month_label(month)
		)
		for user in _holders("HR Manager"):
			tell(user, _("Thẻ công gửi muộn"), note, OVERVIEW)
	people = frappe.get_all(
		"VET Monthly Workday",
		filters={"month": month, "locked": 0, "blocked": 0, "employee_confirmed_on": ["is", "not set"]},
		pluck="employee",
	)
	title = _("Xác nhận công tháng {0}").format(N.month_label(month))
	body = _("Phiếu công đã sẵn sàng. Vào xem, rồi xác nhận hoặc khiếu nại.")
	url = f"{WORKDAY_PAGE}?month={month}"
	skipped = _full_cong(people, month) if people else set()
	return sum(tell(user, title, body, url) for user in _users_of(set(people) - skipped))


def _unconfirmed(month: str, open_only: bool = True) -> set[str]:
	"""The employees whose slip of `month` is not confirmed; `open_only`: only those that can still be (not submitted)."""
	return set(
		frappe.get_all(
			"Salary Slip",
			filters={
				"custom_vn_payroll_month": month,
				"docstatus": 0 if open_only else ["<", 2],
				"custom_vn_confirmed_on": ["is", "not set"],
			},
			pluck="employee",
		)
	)


def remind_payslip() -> None:
	"""Cron of the 5th, 09:00 (41.W2): the payslip card again to those who have not confirmed."""
	_queue_payslip("day5")


def remind_unconfirmed() -> None:
	"""Cron of the 6th, 09:30 (41.W8): a reminder to those who have not confirmed, and the count to the people who pay."""
	_queue_payslip("day6")


def _queue_payslip(kind: str) -> None:
	if not is_on(MONTHLY):
		return
	for month in frappe.get_all(
		"VET Payroll Month",
		filters={"status": ["in", list(C.OPEN)], "month": [">=", C.FIRST_MONTH]},
		pluck="month",
	):
		frappe.enqueue(
			"vet_hrm.notices.send_payslip_notice",
			queue=QUEUE,
			job_id=f"vet_hrm:payslip:{month}:{kind}",
			deduplicate=True,
			month=month,
			kind=kind,
		)


def send_payslip_notice(month: str, kind: str) -> int:
	"""Tell the employees whose slip of `month` is not confirmed to check it and confirm or complain (`kind`: "published"
	when HR publishes the month, "day5", or "day6", which also tells the people who pay how many are left). Each kind goes
	once a month; looks at the switch again."""
	if not is_on(MONTHLY) or not _claim(f"vet_hrm:payslip:{month}:{kind}", 40 * DAY_SECONDS):
		return 0
	waiting = _unconfirmed(month)
	label = N.month_label(month)
	if kind == "day6":
		title, body = (
			_("Nhắc xác nhận lương tháng {0}").format(label),
			_("Bạn chưa xác nhận phiếu lương. Vào xem, rồi xác nhận hoặc khiếu nại."),
		)
	else:
		title, body = (
			_("Phiếu lương tháng {0}").format(label),
			_("Phiếu lương đã công bố. Vào xem, rồi xác nhận hoặc khiếu nại."),
		)
	sent = sum(tell(user, title, body, INCOME_PAGE) for user in _users_of(waiting))
	if kind == "day6" and (left := len(_unconfirmed(month, False))):
		count = _("{0} nhân viên chưa xác nhận phiếu lương.").format(left)
		for user in _holders(PAYER, "HR Manager"):
			tell(user, _("Xác nhận lương tháng {0}").format(label), count, OVERVIEW)
	return sent


def send_all_confirmed(month: str) -> int:
	"""Tell the people who pay that every slip of `month` is confirmed (queued by the last confirmation); once a month."""
	# The job reads with a fresh snapshot: two last confirmations at once are both seen here, though by neither request.
	if (
		not is_on(MONTHLY)
		or _unconfirmed(month, False)
		or not _claim(f"vet_hrm:payslip:{month}:all", 40 * DAY_SECONDS)
	):
		return 0
	title = _("Xác nhận lương tháng {0}").format(N.month_label(month))
	body = _("Tất cả nhân viên đã xác nhận phiếu lương.")
	return sum(tell(user, title, body, OVERVIEW) for user in _holders(PAYER, "HR Manager"))
