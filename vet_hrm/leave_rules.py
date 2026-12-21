"""Annual leave rules of the Base (table 26 Phép năm) that ERP keeps at the opening of a leave year. Pure: no Frappe, so
every rule is tested without a site; `leave_opening` writes what they decide.

- Carried in: the closing balance of the employee's row of the year before. Automation 26.W1 archives the balance at
  31/12 23:30 into `1M_Phép tồn cũ 1 (Lưu trữ)` and 26.W2 copies that archive into the new row at 01/01 08:00, so the
  archive wins when set; before it runs the live `4F_Phép4 Số phép tồn` is the same number, and after the new year the
  Base shows the archive as the balance of a past row, so a later correction reaches ERP only through the archive
  cell. The days are usable until 31 March (owner 02/11): what is left is paid in the March payroll.
- A joiner's balance is already pro rata (the Base accrues one day a month from the official contract), so it is
  carried as it is.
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


def opening(year: int, employees: list[dict], rows_of: dict[str, list[dict]]) -> dict:
	"""What opens `year` for each active employee (`employee`, `joined`, `lark_id`): the days carried in and the
	seniority days, from the first day of the year (or of work) to its last. An employee whose row of the year before
	cannot be read is skipped by reason; a negative balance carries 0 and is listed with its days."""
	start, end = date(year, 1, 1), date(year, 12, 31)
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
