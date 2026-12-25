"""Annual leave rules of the Base (table 26 Phép năm) that ERP keeps at the opening of a leave year. Pure: no Frappe, so
every rule is tested without a site; `leave_opening` writes what they decide.

- Carried in: the closing balance of the employee's row of the year before. Automation 26.W1 archives the balance at
  31/12 23:30 into `1M_Phép tồn cũ 1 (Lưu trữ)` and 26.W2 copies that archive into the new row at 01/01 08:00, so the
  archive wins when set; before it runs the live `4F_Phép4 Số phép tồn` is the same number, and after the new year the
  Base shows the archive as the balance of a past row, so a later correction reaches ERP only through the archive
  cell. The days are usable until 31 March (owner 02/11): what is left is paid in the March payroll.
- A joiner's balance is already pro rata (the Base accrues one day a month from the official contract), so it is
  carried as it is.
- A negative balance is carried as the Base does (the Base copies it into the next year's extra days): ERP keeps it as
  a negative row of the leave ledger from 1 January (`leave_ledger.set_negative`), so the year starts below zero and
  nothing deducts below zero on top of it. The cap below is not lifted: the quarter days of late and early requests
  never take a balance under zero, and the employees short of balance are listed for HR.
- A request filed in the year before for days of the new year is deducted in the Base's row of the year before, so it
  is part of the closing balance: ERP deducts it again through the Leave Application the carry-over makes, so the
  opening adds those days back (`add_back`) and the leave is deducted once.
- Seniority: one day per full five years of work on 1 January (Labour Code 2019, Article 114). It covers the Base's one
  day when the calendar years since joining exceed five (`1F_2. Thâm niên trên 5 năm`), which means five full years by
  1 January, and adds the Base's missing ten-year step. Fixed on 1 January as the Base does: an anniversary later in
  the year adds nothing until the next year. The monthly close sets `new_leaves_allocated` to these days plus accrual.
"""

from datetime import date

from vet_hrm import lark_map

ARCHIVED = "1M_Phép tồn cũ 1 (Lưu trữ)"
BALANCE = "4F_Phép4 Số phép tồn"
CREATED = "1F_Thời gian tạo"
MAX_DAYS = 366  # beyond a year of leave the cell was misread
P = lark_map.DAY_PRECISION
BUCKETS = ((0, "0"), (5, "0-5"), (10, "5-10"), (None, "10+"))  # upper bound (inclusive), label
DIFFERENCES = (
	(0.5, "up to 0.5"),
	(1, "up to 1"),
	(3, "up to 3"),
	(None, "over 3"),
)  # same shape, for day gaps


def seniority_days(joined: date | None, year: int) -> int:
	if not joined:
		return 0
	full_years = year - joined.year - ((joined.month, joined.day) > (1, 1))
	return max(full_years, 0) // 5


def carry_until(year: int) -> date:
	"""The last day the carried days can be taken."""
	return date(year, 3, 31)


def closing_balances(records: list[dict], year: int) -> tuple[dict[str, list[dict]], list[str]]:
	"""Per Lark employee record id, the rows of table 26 created in `year` with their closing balance (None when the row
	has none), and the record ids of rows of that year that name no employee."""
	rows_of: dict[str, list[dict]] = {}
	orphans = []
	for record in records:
		f = record["fields"]
		created = lark_map.day(f.get(CREATED))
		if not created or created.year != year:
			continue
		ids = lark_map.link_ids(f.get("NV-ID"))
		if not ids:
			orphans.append(record["record_id"])
			continue
		archived = lark_map.number(f.get(ARCHIVED))
		balance = archived if archived is not None else lark_map.number(f.get(BALANCE))
		rows_of.setdefault(ids[0], []).append({"record": record["record_id"], "balance": balance})
	return rows_of, orphans


def opening(
	year: int, employees: list[dict], rows_of: dict[str, list[dict]], add_back: dict[str, float] | None = None
) -> dict:
	"""What opens `year` for each active employee (`employee`, `joined`, `lark_id`): the days carried in and the
	seniority days, from the first day of the year (or of work) to its last. An employee whose row of the year before
	cannot be read is skipped by reason. `add_back` gives, per employee, the days of leave filed the year before that
	the balance already lost and ERP deducts again; a balance still below zero carries 0 and its days are listed (and
	kept by the caller as a negative ledger row)."""
	start, end = date(year, 1, 1), date(year, 12, 31)
	add_back = add_back or {}
	out = {"open": [], "skipped": {}, "negative": {}, "no_previous_row": []}
	for e in employees:
		rows = rows_of.get(e["lark_id"], []) if e["lark_id"] else []
		balance = rows[0]["balance"] if len(rows) == 1 else None
		reason = (
			"several_previous_rows"
			if len(rows) > 1
			else "no_balance"
			if rows and balance is None
			else "balance_out_of_range"
			if rows and abs(balance) > MAX_DAYS
			# A row of the year before for someone who (re)joins after 1 January: hrms would date the carry expiry from
			# the joining day, past 31 March, so HR settles this person by hand.
			else "previous_row_but_joins_later"
			if rows and e["joined"] and e["joined"] > start
			else None
		)
		if reason:
			out["skipped"].setdefault(reason, []).append(e["employee"])
			continue
		if not rows:
			out["no_previous_row"].append(e["employee"])
			balance = 0.0
		balance = round(balance + add_back.get(e["employee"], 0.0), P)
		if balance < 0:
			out["negative"][e["employee"]] = round(-balance, P)
		joined = e["joined"]
		out["open"].append(
			{
				"employee": e["employee"],
				"from_date": max(start, joined) if joined else start,
				"to_date": end,
				"carry": round(max(balance, 0.0), P),
				"seniority": seniority_days(joined, year),
			}
		)
	return out


def difference_label(gap: float) -> str:
	"""The size class of a gap between two balances, in days."""
	return next(label for top, label in DIFFERENCES if top is None or gap <= top)


def buckets(carries: list[float]) -> dict[str, dict]:
	"""Employees and days carried by size of the carry."""
	out = {label: {"employees": 0, "days": 0.0} for _, label in BUCKETS}
	for carry in carries:
		label = next(label for top, label in BUCKETS if top is None or carry <= top)
		out[label]["employees"] += 1
		out[label]["days"] = round(out[label]["days"] + carry, P)
	return out


# ---------------------------------------------------------------- ledger rows and monthly accrual

QUARTER_DAY = 0.25  # one late arrival or early leave on annual leave
SATURDAY_HALF = 0.5
HALF_SATURDAY_FROM = lark_map.HALF_SATURDAY_FROM
SHORT_MONTH_DAYS = (
	14  # an official contract starting with fewer days left in its month earns nothing for that month
)
WORKED_DAYS = 14  # a month earns its day once this many workdays are counted (the Base's "14 công")


def saturday_credit(saturdays: list[date], half_day: date | None) -> float:
	"""The days hrms deducts for a leave range beyond the Base: hrms takes a whole day for every work Saturday but the
	half day, the Base half a day for each Saturday from 2026-11-01. `saturdays` are the work Saturdays of the range."""
	return round(SATURDAY_HALF * sum(1 for d in saturdays if d >= HALF_SATURDAY_FROM and d != half_day), P)


def named_saturday(saturdays: list[date], start: date, end: date) -> date | None:
	"""The Saturday a full-day range names as its half day (hrms takes one), or None. hrms posts a leave in two parts where
	the carried days end and where the year ends, and counts a part of one day as half a day whichever day is named: a
	range with such a part names none, and the credit above gives the half of every Saturday back."""
	for year in range(start.year, end.year + 1):
		for last in (carry_until(year), date(year, 12, 31)):
			if start <= last < end and (start == last or (end - last).days == 1):
				return None
	return saturdays[0] if saturdays else None


def window_credit(carry: float, taken: float, credit: float) -> float:
	"""The days of `credit` (the half days the Base gives back for Saturdays inside the window where carried days are
	used first) that reach the new days: hrms took `taken` days in the window and the Base `taken - credit`, and
	only what goes beyond the `carry` falls on the new days."""
	return round(max(taken - carry, 0.0) - max(taken - credit - carry, 0.0), P)


def changed_rows(existing: dict[str, tuple], wanted: dict[str, tuple]) -> tuple[list[str], list[str]]:
	"""(keys to remove, keys to write) for rows `{key: (leaves, from_date, to_date)}`: a row that differs is both."""
	drop = [k for k, row in existing.items() if wanted.get(k) != row]
	return drop, [k for k, row in wanted.items() if existing.get(k) != row]


def accrued_months(
	official: date,
	year: int,
	as_of: date,
	worked_this_month: float,
	relieved: date | None = None,
	created: date | None = None,
) -> int:
	"""Months of annual leave earned in `year` by `as_of` (a leaver earns none after the relieving day), as the Base
	counts them: every month elapsed since the official contract (the month the contract starts earns nothing when
	fewer than 14 days are left in it, its start day counted), and the month of `as_of` only once it has 14 workdays.
	For one official before the year the count starts at the month the Base row was created (`created`, January when
	the row is from the new year's start)."""
	today = min(as_of, relieved) if relieved else as_of
	if today.year != year or official > today:
		return 0
	first = (
		official
		if official.year == year
		else (created if created and created.year == year else date(year, 1, 1))
	)
	elapsed = today.month - first.month
	remaining = _days_in_month(first) - first.day + 1
	# The Base's formula for a leaver (the second accrual formula of table 26) has no short-first-month rule.
	if official.year == year and remaining < SHORT_MONTH_DAYS and relieved is None:
		elapsed -= 1
	return max(elapsed + (1 if worked_this_month >= WORKED_DAYS else 0), 0)


def _days_in_month(day: date) -> int:
	nxt = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
	return (nxt - date(day.year, day.month, 1)).days
