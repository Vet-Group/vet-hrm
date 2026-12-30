"""Pure rules of the requests: the request types of the Base catalogue (table 37.2), the Leave Types, the approval
chains and the statuses. No frappe here, so the rules are tested without a site; `leave_types` writes the masters and
`approval` walks the chains.

Labels are the Base's own (Vietnamese) so a carried Lark request finds its type by label. No amount anywhere.
"""

from datetime import date, datetime, time, timedelta
from itertools import groupby

from vet_hrm import lark_fields as F
from vet_hrm import lark_map
from vet_hrm.attendance.calendar import SATURDAY_HALF_FROM
from vet_hrm.attendance.engine import LATE_EARLY_TYPES

# Statuses of `VET HR Request` and `VET Salary Advance`.
DRAFT, PENDING, APPROVED, REJECTED, CANCELLED = "Draft", "Pending", "Approved", "Rejected", "Cancelled"
OPEN = (DRAFT, PENDING)

# Steps of an approval chain (37.2 `Luồng phê duyệt`): the direct manager, HR, the CEO.
QLTT, HCNS, CEO = "Quản lý trực tiếp", "HCNS", "CEO"
ARROW = " → "
CHAINS = (QLTT, f"{QLTT}{ARROW}{HCNS}", f"{QLTT}{ARROW}{HCNS}{ARROW}{CEO}", f"{HCNS}{ARROW}{CEO}")

HR_ROLES = ("HR Manager", "HR User")
# The board (BOD): approves the CEO step and salary advances, reads pay. Created and granted by the access walls.
VIEWER = "VET HR Viewer"

# Sessions of a request (37 `4M_Ca làm việc`).
MORNING, AFTERNOON, FULL_DAY = "Sáng", "Chiều", "Cả ngày"

GROUP_1 = "I. VẮNG MẶT & SẮP XẾP CÔNG VIỆC ĐẶC THÙ"
GROUP_2 = "II. NGHỈ HƯỞNG LƯƠNG DO NSDLĐ CHI TRẢ"
GROUP_3 = "III. NGHỈ HƯỞNG TRỢ CẤP TỪ QUỸ BẢO HIỂM XÃ HỘI (BHXH)"
GROUP_4 = "IV. NGHỈ KHÔNG HƯỞNG LƯƠNG & TẠM NGƯNG CÔNG VIỆC"
GROUP_5 = "V. LIÊN QUAN ĐẾN THỜI GIAN LÀM VIỆC"

HR_REQUEST, LEAVE_APPLICATION = "VET HR Request", "Leave Application"

# Leave Types of hrms: name -> flags. Annual leave and paid personal leave may go negative like the Base; the social
# insurance and unpaid types are leave without pay for the company.
ANNUAL_LEAVE = "Phép năm"
PAID_PERSONAL = "Việc riêng có lương"
SICK, CHILD_SICK, MATERNITY, UNPAID, SUSPENSION = "Ốm đau", "Con ốm", "Thai sản", "Không lương", "Tạm hoãn HĐ"
MOTHERS_LEAVE = "Nghỉ Thai sản (Lao động nữ)"
LEAVE_TYPES = {
	ANNUAL_LEAVE: {"allow_negative": 1, "is_carry_forward": 1},
	PAID_PERSONAL: {"allow_negative": 1},
	SICK: {"is_lwp": 1},
	CHILD_SICK: {"is_lwp": 1},
	MATERNITY: {"is_lwp": 1},
	UNPAID: {"is_lwp": 1},
	SUSPENSION: {"is_lwp": 1},
}


def _type(label, group, chain, target=HR_REQUEST, **flags):
	return {
		"request_type": label,
		"request_group": group,
		"approval_chain": chain,
		"chain_with_annual_leave": None,
		"target_doctype": target,
		"counts_as_workday": 0,
		"may_use_annual_leave": 0,
		"voids_punch": 0,
		"is_health": 0,
		"is_overtime": 0,
		"cong_per_shift": None,
		"leave_type": None,
		**flags,
	}


_QH, _QHC, _HC = CHAINS[1], CHAINS[2], CHAINS[3]
_LEAVE = {"target": LEAVE_APPLICATION, "voids_punch": 1}

# The catalogue 37.2 (labels, group, chain, counts as workday, may use annual leave) plus what ERP needs: the DocType a
# request of the type is filed on, its Leave Type, whether it voids the punches it covers, whether it is health data
# (type and dates only: no reason at level 0) and the công of one session when it is not the schedule's. Types the
# Base never used (Nghỉ Lễ Tết: holidays come from the Holiday List; Nghỉ Hằng năm: annual leave is a flag) are left
# out. A carried Lark request of a leave type stays a VET HR Request, the approval of the Leave Application that
# deducts its leave.
# Frappe refuses "<" and ">" in a name: the Base's label of the long leave is kept in `LARK_LABELS` for the carry-over.
HALF_DAY_LEAVE, SHORT_LEAVE = "Nghỉ phép nửa ngày (0.5 ngày)", "Nghỉ phép (≤ 3 ngày)"
OVER_3_DAYS = "Nghỉ phép (trên 3 ngày)"
LARK_LABELS = {"Nghỉ phép (> 3 ngày)": OVER_3_DAYS}
# The annual leave types of the Base, and the type of leave without pay a Lark leave request that does not use annual
# leave is carried as (it is never deducted from annual leave).
ANNUAL_LEAVE_TYPES = (HALF_DAY_LEAVE, SHORT_LEAVE, OVER_3_DAYS)
# What the form files for all three: `guards.annual_type` names the one the days ask for. No type of the catalogue, and
# never stored.
ANNUAL_CHOICE = "Nghỉ phép"
UNPAID_LEAVE = "Nghỉ việc riêng không hưởng lương"

# Designer overtime: a product bonus (items and quantities on the request, unit prices only in `VET Designer OT Price`),
# paid on the payroll as the component `TCTK`. Not overtime by the hour: `is_overtime` stays 0.
BUSINESS_TRIP = "Nghỉ đi công tác"
DESIGN_OVERTIME = "Tăng ca thiết kế"
EXPLANATION = "Giải trình công"

REQUEST_TYPES = (
	# Every overtime request: the leader first, then HR (owner, 2026-12-19).
	_type("Tăng ca", GROUP_5, _QH, is_overtime=1),
	_type(DESIGN_OVERTIME, GROUP_5, _QH),
	_type(EXPLANATION, GROUP_5, _QH, counts_as_workday=1, voids_punch=1),
	# A late arrival or an early leave that takes annual leave goes on to HR as well (Base 37.2, from 2026-10).
	_type("Đi trễ", GROUP_5, QLTT, may_use_annual_leave=1, chain_with_annual_leave=_QH),
	_type("Về sớm", GROUP_5, QLTT, may_use_annual_leave=1, chain_with_annual_leave=_QH),
	_type("Làm việc từ xa / tại nhà", GROUP_1, _QH, counts_as_workday=1, voids_punch=1),
	_type(BUSINESS_TRIP, GROUP_1, _QH, counts_as_workday=1, voids_punch=1),
	_type(
		"Ra ngoài trong giờ làm việc", GROUP_1, QLTT, counts_as_workday=1, voids_punch=1, cong_per_shift=0.5
	),
	_type("Nghỉ do cử đi học/đào tạo", GROUP_1, _QH, counts_as_workday=1, voids_punch=1),
	_type("Nghỉ khám sức khoẻ định kỳ", GROUP_1, _QH, counts_as_workday=1, voids_punch=1, is_health=1),
	_type(
		"Làm việc theo phân công của cấp trên",
		GROUP_1,
		QLTT,
		counts_as_workday=1,
		voids_punch=1,
		cong_per_shift=0.5,
	),
	_type("Nghỉ việc", GROUP_4, _QHC),
	_type(
		HALF_DAY_LEAVE,
		GROUP_4,
		QLTT,
		may_use_annual_leave=1,
		leave_type=ANNUAL_LEAVE,
		**_LEAVE,
	),
	_type(SHORT_LEAVE, GROUP_4, QLTT, may_use_annual_leave=1, leave_type=ANNUAL_LEAVE, **_LEAVE),
	_type(OVER_3_DAYS, GROUP_4, _QHC, may_use_annual_leave=1, leave_type=ANNUAL_LEAVE, **_LEAVE),
	_type(
		"Nghỉ việc riêng có hưởng lương",
		GROUP_2,
		QLTT,
		counts_as_workday=1,
		leave_type=PAID_PERSONAL,
		**_LEAVE,
	),
	_type(UNPAID_LEAVE, GROUP_4, QLTT, leave_type=UNPAID, **_LEAVE),
	_type("Nghỉ Ốm đau (Bản thân)", GROUP_3, _QH, is_health=1, leave_type=SICK, **_LEAVE),
	_type("Nghỉ Chăm sóc con ốm", GROUP_3, _QH, is_health=1, leave_type=CHILD_SICK, **_LEAVE),
	_type(MOTHERS_LEAVE, GROUP_3, _HC, is_health=1, leave_type=MATERNITY, **_LEAVE),
	_type("Nghỉ Thai sản (Lao động nam)", GROUP_3, _HC, is_health=1, leave_type=MATERNITY, **_LEAVE),
	_type("Tạm hoãn Hợp đồng lao động", GROUP_4, _HC, leave_type=SUSPENSION, **_LEAVE),
)

# The most leave days (`leave_ledger.days_taken`: holidays aside, a Saturday of annual leave half) a type's chain covers. A
# longer leave needs the longer type and its longer chain; a short leave may still take the stricter type.
MAX_LEAVE_DAYS = {HALF_DAY_LEAVE: 0.5, SHORT_LEAVE: 3}
# A late arrival or an early leave names one day and one of these sessions (37 form of the Base).
POINT_SESSIONS = (MORNING, AFTERNOON)
# Requests that name one day: the late and early ones (one session) and the explanation of a day's punches.
ONE_DAY_TYPES = frozenset({*LATE_EARLY_TYPES, EXPLANATION})
# The longest span of a request filed now (carried Lark requests keep theirs).
MAX_SPAN_DAYS = 366


# What may be approved from the list, several at a time and without opening each: everyday requests of three days at
# most, whose half of the day, annual leave and reason are read in the question before the approval
# (`workspace._mark_bulk`). Anything else is opened and read first, and is never added here: a private
# (health) request, overtime by the hour or by the design (paid), more than three days, leave without pay, a resignation,
# a suspended contract, maternity. A salary advance is another DocType and has no such list.
BULK_KINDS = frozenset({HALF_DAY_LEAVE, SHORT_LEAVE, *LATE_EARLY_TYPES, EXPLANATION})
# The most requests approved in one call: each is a full approval, and their rows stay locked until the last.
BULK_LIMIT = 20


def may_bulk(request_type, is_health, uses_annual_leave, leave_application) -> bool:
	"""Whether a request is of a kind approved from the list (`BULK_KINDS`). A leave only on annual leave, which a half
	or short leave is not when its switch is off, and only with the Leave Application that counts its days."""
	if is_health or request_type not in BULK_KINDS:
		return False
	return request_type not in ANNUAL_LEAVE_TYPES or bool(uses_annual_leave and leave_application)


def span_too_wide(start, end) -> bool:
	"""Whether a request from `start` to `end` (datetimes) is longer than a filed request may be. Checked before
	anything walks its days: the day counts of a request and of its Leave Application go one day at a time."""
	return (end - start).days > MAX_SPAN_DAYS


def too_long(request_type: str, leave_days: float) -> bool:
	limit = MAX_LEAVE_DAYS.get(request_type)
	return limit is not None and leave_days > limit


def overlap(one: tuple, other: tuple, by_day: bool) -> bool:
	"""Whether two requests of a type, or two leaves, each (start, end, session), ask the same time: their hours overlap, and so do their
	halves of the day (no session is the whole day, as attendance reads it). `by_day`: the hours of the type say nothing, so
	its days count; so they do for one that starts and ends at midnight, which carries no hours. One that ends at the hour
	it starts, as the form fills it in at first, asks that minute. Touching ends are no overlap."""

	def span(start: datetime, end: datetime) -> tuple[datetime, datetime]:
		if by_day or (start == end and start.time() == time.min):
			return whole_days(start, end)
		return start, max(end, start + timedelta(minutes=1))

	(start, end), (first, last) = span(*one[:2]), span(*other[:2])
	return start < last and first < end and {one[2], other[2]} != set(POINT_SESSIONS)


def chain_of(chain: str, chain_with_annual_leave: str | None, uses_annual_leave) -> str:
	"""The chain a request is sent on: the type's longer chain when it takes annual leave and the type has one."""
	return chain_with_annual_leave if uses_annual_leave and chain_with_annual_leave else chain


def leave_types_of(leave_type: str) -> tuple[str, ...]:
	"""The Leave Types a leave request of a type may be filed under: annual leave, or leave without pay when the person
	does not use annual leave (the type, its approval chain and its day limit stay the same)."""
	return (leave_type, UNPAID) if leave_type == ANNUAL_LEAVE else (leave_type,)


def filing_leave_type(leave_type: str, uses_annual_leave) -> str:
	return UNPAID if leave_type == ANNUAL_LEAVE and not uses_annual_leave else leave_type


def over_balance(balance: float | None, asked: float) -> bool:
	"""Whether `asked` days of annual leave exceed the balance."""
	return balance is not None and round(asked - balance, 3) > 0


def cut_days(days: list[tuple], free: float) -> list[tuple]:
	"""The `days` of a leave, each (day, days it takes, session), with whether annual leave pays them put before each: the
	`free` days go to the first ones, by the half day, and nothing after the first day they do not cover."""
	rows = []
	for day, count, session in days:
		if count <= free:
			rows.append((True, day, count, session))
			free -= count
			continue
		if count > HALF and free >= HALF:
			rows += [(True, day, HALF, MORNING), (False, day, HALF, AFTERNOON)]
		else:
			rows.append((False, day, count, session))
		free = 0.0
	return rows


def leave_parts(rows: list[tuple]) -> list[dict]:
	"""The runs of `cut_days` rows with and without annual leave, each what one leave is filed for."""
	found = []
	for annual, group in groupby(rows, key=lambda row: row[0]):
		run = list(group)
		half = next((row for row in run if row[3] != FULL_DAY), None)
		found.append(
			{
				"annual": annual,
				"from": run[0][1],
				"to": run[-1][1],
				"half": half and half[1],
				"session": half and half[3],
				"days": sum(row[2] for row in run),
			}
		)
	return found


def approver_candidates(leave_approver, manager_user, department_approvers) -> list[str]:
	"""Who may be the direct manager of a request, best first: the Employee's own leave approver, the login of the
	Employee they report to, then the leave approvers of their department and the ones above it."""
	return [user for user in (leave_approver, manager_user, *department_approvers) if user]


def steps(chain: str) -> tuple[str, ...]:
	"""The steps of a chain, in order."""
	found = tuple(step.strip() for step in (chain or "").split(ARROW.strip()) if step.strip())
	if not found or any(step not in (QLTT, HCNS, CEO) for step in found):
		raise ValueError(f"unknown approval chain {chain!r}")
	return found


# ---------------------------------------------------------------- days, workday credit and overtime

SATURDAY, SUNDAY = 5, 6
HALF = 0.5
# Night work under the Labour Code 2019 (Article 106): 22:00 to 06:00.
NIGHT_START, NIGHT_END = time(22), time(6)
# 37 `4F_Số phút OT  2 (Theo đơn)`: overtime counts from a span of 29.9 minutes, on the requested time.
OVERTIME_MIN_MINUTES = 29.9
# Day types of overtime (37 `1F_Mã loại ngày tăng ca`): holiday, Sunday, any other day (Saturday included).
HOLIDAY_DAY, SUNDAY_DAY, WORK_DAY = "NL", "CN", "NT"


def month_bounds(month) -> tuple[date, date]:
	"""First and last day of `month`: "YYYY-MM" (or a longer ISO date text) or a date inside it."""
	if isinstance(month, datetime):
		month = month.date()
	if isinstance(month, date):
		first = month.replace(day=1)
	else:
		year, number = str(month)[:7].split("-")
		first = date(int(year), int(number), 1)
	return first, (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def days(start: date, end: date) -> list[date]:
	return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def whole_days(start: datetime, end: datetime) -> tuple[datetime, datetime]:
	"""The days a request touches, first to last, without its hours: as a leave is stored."""
	return datetime.combine(start, time.min), datetime.combine(end, time(23, 59, 59))


# The most days the strip of who else is away shows.
TEAM_DAYS = 14


def team_window(first: date, last: date) -> tuple[date, date]:
	"""The days shown around an absence of `first` to `last`: its weeks, Monday to Saturday (to Sunday when it ends on
	one). When those are more than `TEAM_DAYS`, its own days from the first one, cut there."""
	start = first - timedelta(days=first.weekday())
	end = max(last, last + timedelta(days=5 - last.weekday()))
	if (end - start).days < TEAM_DAYS:
		return start, end
	return first, min(last, first + timedelta(days=TEAM_DAYS - 1))


def absence_shown(start: date, end: date, session: str | None, first: date, last: date) -> dict:
	"""What a colleague may be told of an absence of `start` to `end` in the days `first` to `last`: its days cut to
	those, and the half of the day it takes when it is of one day, else None. A leave with a Saturday in it names a
	morning when it is paid and none when it is sick, maternity or unpaid, so the session there would tell the two
	apart."""
	half = session in (MORNING, AFTERNOON) and start == end and start.weekday() != SATURDAY
	return {"from": max(start, first), "to": min(end, last), "session": session if half else None}


def counts_part_day(cong_per_shift: float | None) -> bool:
	"""Whether one request of a type counts less than a full day: filed for one day, it names its session."""
	return 0 < (cong_per_shift or 0) < 1


def session_cong(session: str | None, cong_per_shift: float | None, day: date) -> float:
	"""Workday credit of one day of a request: the type's credit of a session, else half a day for a morning or an
	afternoon and a whole day otherwise; a Saturday is a half day from SATURDAY_HALF_FROM and a whole one before."""
	half_saturday = day.weekday() == SATURDAY and day >= SATURDAY_HALF_FROM
	if half_saturday and session == AFTERNOON:
		return 0.0
	credit = cong_per_shift or (HALF if session in (MORNING, AFTERNOON) else 1.0)
	return min(credit, HALF) if half_saturday else credit


def earns_cong(request_type: str, counts_as_workday: bool, uses_annual_leave: bool) -> bool:
	"""Whether a request of the type carries a workday credit of its own. A late arrival or an early leave never does:
	the attendance engine already pays the missed time of its session (as leave when it uses annual leave)."""
	return request_type not in LATE_EARLY_TYPES and bool(counts_as_workday or uses_annual_leave)


def request_days(
	start: date,
	end: date,
	month,
	session: str | None,
	counts: bool,
	cong_per_shift: float | None,
	holidays: set[date],
	override_cong: float | None = None,
) -> list[tuple[date, float]]:
	"""(day, workday credit) of each day of a request inside `month`. Sundays and `holidays` carry none: the Sunday
	credit HR types for a business trip is paid in money (`sunday_cong` of the request, kept for a payroll line that is not built yet), as in the
	Base, never counted as a workday. HR's credit for the whole request (`override_cong`) is spread over its other days;
	a request that does not count gets 0 on each."""
	workdays = [d for d in days(start, end) if d.weekday() != SUNDAY and d not in holidays]
	first, last = month_bounds(month)
	rows = []
	for day in workdays:
		if first <= day <= last:
			if override_cong:
				credit = override_cong / len(workdays)
			else:
				credit = session_cong(session, cong_per_shift, day) if counts else 0.0
			rows.append((day, round(credit, 3)))
	return sorted(rows)


def _day_row(day, session, label, counts, voids, annual, cong) -> dict:
	return {
		"date": day,
		"session": session,
		"type": label,
		"counts_as_workday": int(bool(counts)),
		"voids_punch": int(bool(voids)),
		"uses_annual_leave": int(bool(annual)),
		"cong": cong,
	}


def hr_request_day(day: date, session: str | None, label: str, voids_punch, annual, cong: float) -> dict:
	"""One day of an approved request as attendance reads it, `cong` from `request_days`. As in the Base (35.W1.1) a
	request voids the punches it covers only when it pays công of its own."""
	return _day_row(day, session, label, cong > 0, voids_punch and cong > 0, annual, cong)


def leave_day(day: date, session: str, label: str, paid: bool, annual: bool) -> dict:
	"""One day of an approved leave as attendance reads it."""
	cong = session_cong(session, None, day) if paid else 0.0
	return _day_row(day, session, label, paid, paid and cong > 0, annual, cong)


def overtime_minutes(start: datetime, end: datetime) -> tuple[int, int] | None:
	"""(day minutes, night minutes) of an overtime span, or None below the minimum."""
	total = (end - start).total_seconds() / 60
	if total < OVERTIME_MIN_MINUTES:
		return None
	night = 0.0
	for day in days(start.date() - timedelta(days=1), end.date()):
		window_start = datetime.combine(day, NIGHT_START)
		window_end = datetime.combine(day + timedelta(days=1), NIGHT_END)
		overlap = (min(end, window_end) - max(start, window_start)).total_seconds() / 60
		night += max(overlap, 0)
	return round(total) - round(night), round(night)


def day_type(day: date, holidays: set[date]) -> str:
	if day in holidays:
		return HOLIDAY_DAY
	return SUNDAY_DAY if day.weekday() == SUNDAY else WORK_DAY


def saturdays(start: date, end: date, holidays=()) -> list[date]:
	"""The Saturdays of a leave range that are half workdays (only the morning): none before SATURDAY_HALF_FROM, when a
	Saturday was a whole one."""
	return [
		d
		for d in days(start, end)
		if d.weekday() == SATURDAY and d >= SATURDAY_HALF_FROM and d not in holidays
	]


# ---------------------------------------------------------------- Lark requests of table 37

LARK_APPROVED = "Approved"
# The decided states of the Base (37 `2M_Status`) and the status each takes in ERP; any other text (Under Review,
# Processing) is not decided yet. A recalled, deleted, cancelled or terminated request grants nothing.
LARK_STATES = {
	LARK_APPROVED: APPROVED,
	"Rejected": REJECTED,
	"Recalled": CANCELLED,
	"Deleted": CANCELLED,
	"Canceled": CANCELLED,
	"Terminated": CANCELLED,
}
LARK_YES = "Có"


def _local(moment: datetime | None) -> datetime | None:
	"""A Lark time as the naive Asia/Bangkok datetime Frappe stores."""
	return moment.astimezone(lark_map.TZ).replace(tzinfo=None) if moment else None


def lark_request(record: dict) -> dict:
	"""The values of a carried `VET HR Request` from one record of table 37, plus its Lark status and staff code."""
	cells = record["fields"]
	start = lark_map.moment(cells.get("4M_Ngày bắt đầu")) or lark_map.moment(cells.get("4M_Ngày kết thúc"))
	end = lark_map.moment(cells.get("4M_Ngày kết thúc")) or start
	number = lark_map.text(cells.get("4M_Request No"))
	link = lark_map.MARKDOWN_LINK.fullmatch(number)
	session = lark_map.text(cells.get("4M_Ca làm việc"))
	label = lark_map.text(cells.get("4M_Loại đơn từ"))
	label = LARK_LABELS.get(label, label)
	uses_annual_leave = int(lark_map.text(cells.get("4M_Sử dụng phép năm")) == LARK_YES)
	if label in ANNUAL_LEAVE_TYPES and not uses_annual_leave:
		label = UNPAID_LEAVE  # a Lark leave request that does not use annual leave is leave without pay
	return {
		"lark_legacy_key": lark_map.legacy_key(F.REQUESTS, record["record_id"]),
		"lark_request_no": (link.group(1) if link else number) or None,
		"employee_number": lark_map.text(cells.get("4L_NV-ID")),
		"lark_status": lark_map.text(cells.get("2M_Status")),
		"request_type": label,
		"session": session if session in (MORNING, AFTERNOON, FULL_DAY) else None,
		"start_at": _local(start),
		"end_at": _local(end),
		"uses_annual_leave": uses_annual_leave,
		"override_cong": lark_map.number(cells.get("2M_Công được tính 2 (manual)")) or 0,
		"sunday_cong": lark_map.number(cells.get("4F_Công công tác CN (manual)")) or 0,
	}


def ends_on_or_after(row: dict, first: date) -> bool:
	"""Whether a request still covers a day on or after `first`."""
	return bool(row["end_at"]) and row["end_at"].date() >= first
