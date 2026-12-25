"""The sums of "Báo cáo" (`hr_report`): the months it shows, who is employed at the end of each, what a month and a
department add up to, and the bands of the staff. Pure: no Frappe.

What is counted goes through one list of entries (month, employee, figure, amount), so a month and its departments are
two sums of the same entries. An amount of None is not known, and neither is a figure that no entry speaks of.
"""

from collections import Counter, defaultdict
from datetime import date

from vet_hrm.attendance import calendar, engine
from vet_hrm.notice_rules import previous_month
from vet_hrm.payroll import sheet
from vet_hrm.requests import rules

MONTHS = 12
STAFF = ("people", "joined", "left")
FLAGS = ("late", "early", "forgot_out")
APPROVED = ("leave_days", "overtime_hours")
FIGURES = (*STAFF, "paid_days", *FLAGS, *APPROVED)
STATUSES = {"approved": rules.APPROVED, "pending": rules.PENDING, "rejected": rules.REJECTED}
# Not even counted for a reader outside HR, who is not told of such a request before it is approved
# (`team_calendar.absences_between`): the attendance board shows the approved ones, so any total would tell of the rest.
WITHHELD = tuple(
	kind["request_type"]
	for kind in rules.REQUEST_TYPES
	if kind["is_health"] or rules.QLTT not in rules.steps(kind["approval_chain"])
)
# (the full years it ends before, its name), the youngest first.
AGE_BANDS = ((25, "under_25"), (35, "25_34"), (45, "35_44"), (None, "from_45"))
SENIORITY_BANDS = ((1, "under_1"), (3, "1_3"), (5, "3_5"), (None, "from_5"))


def window(month: str) -> list[str]:
	"""`month` and the 11 before it, oldest first."""
	months = [month]
	while len(months) < MONTHS:
		months.append(previous_month(calendar.month_bounds(months[-1])[0]))
	return months[::-1]


def employed_at(person: dict, last: date) -> bool:
	"""Whether the person is employed at the end of a month, `last` being its last day: a last working day on it counts."""
	joined = person["date_of_joining"]
	return (joined is None or joined <= last) and sheet.employed_through(person, last)


def staff_entries(people: dict[str, dict], months: list[str]) -> list[tuple]:
	"""Who is employed at the end of each month, and who joined and who left in it."""
	entries = []
	for month in months:
		first, last = calendar.month_bounds(month)
		for name, person in people.items():
			joined, left = person["date_of_joining"], person["relieving_date"]
			entries += [
				(month, name, "people", int(employed_at(person, last))),
				(month, name, "joined", int(bool(joined) and first <= joined <= last)),
				(month, name, "left", int(bool(left) and first <= left <= last)),
			]
	return entries


def _employed_on(person: dict, day: date) -> bool:
	return engine.employed_on(day, person["date_of_joining"], person["relieving_date"])


def leave_entries(asked: dict[str, dict], people: dict[str, dict], types) -> list[tuple]:
	"""The days of leave of `asked`, each month with its `requests.api.month_requests_of`: the days of a type in `types`,
	paid or not, a half day as a half. As on the attendance board, none outside the employment."""
	return [
		(month, name, "leave_days", rules.session_cong(row["session"], None, row["date"]))
		for month, requests in asked.items()
		for name, rows in requests.items()
		for row in rows
		if row["type"] in types and _employed_on(people[name], row["date"])
	]


def overtime_entries(rows: list[tuple], people: dict[str, dict]) -> list[tuple]:
	"""The hours of `rows` (`requests.api.overtime_of_months`), inside the employment as the pay run takes them."""
	return [
		(calendar.month_of(day), name, "overtime_hours", minutes / 60)
		for name, day, minutes in rows
		if _employed_on(people[name], day)
	]


def zero_entries(entries: list[tuple], people: dict[str, dict]) -> list[tuple]:
	"""In a month ERP holds a workday or an approved request of, who has no leave and no overtime has 0 of them; in the
	other months nobody knows."""
	held = {month for month, _name, figure, _amount in entries if figure not in STAFF}
	return [(month, name, figure, 0) for month in held for name in people for figure in APPROVED]


def _add_up(entries: list[tuple], group_of, groups) -> list[dict]:
	"""The figures of each of `groups`; `group_of(month, employee)` is the group of an entry."""
	amounts = defaultdict(list)
	for month, name, figure, amount in entries:
		amounts[group_of(month, name), figure].append(amount)

	def total(found: list) -> float | None:
		return None if not found or None in found else round(sum(found), engine.PLACES)

	return [{figure: total(amounts[group, figure]) for figure in FIGURES} for group in groups]


def by_month(entries: list[tuple], months: list[str]) -> list[dict]:
	rows = _add_up(entries, lambda month, _name: month, months)
	return [{"month": month, **row} for month, row in zip(months, rows, strict=True)]


def by_department(entries: list[tuple], month: str, people: dict[str, dict]) -> list[dict]:
	"""The figures of `month` for each department that has any, in the order of `people`, those without one last."""
	departments = {name: person["department"] or None for name, person in people.items()}
	groups = sorted(dict.fromkeys(departments.values()), key=lambda department: department is None)
	rows = _add_up(
		[entry for entry in entries if entry[0] == month], lambda _month, name: departments[name], groups
	)
	return [
		{"department": group, **row} for group, row in zip(groups, rows, strict=True) if any(row.values())
	]


def requests_by_type(rows: list[dict]) -> list[dict]:
	"""`rows` (request_type, status, n) as one row for each type, the most asked for first."""
	counts = defaultdict(Counter)
	for row in rows:
		counts[row["request_type"]][row["status"]] += row["n"]
	return [
		{"request_type": name, **{key: count[status] for key, status in STATUSES.items()}}
		for name, count in sorted(counts.items(), key=lambda item: (-item[1].total(), item[0]))
	]


def band(since: date | None, on: date, bands: tuple) -> str | None:
	"""The band of the full years from `since` to `on`; the birthday or the anniversary itself starts the next year."""
	if since is None:
		return None
	years = on.year - since.year - ((on.month, on.day) < (since.month, since.day))
	return next(name for end, name in bands if end is None or years < end)


def in_force(contracts: list[tuple], on: date) -> str | None:
	"""The type of the newest of `contracts` (start, end, type) begun by `on`, or None when that one is over by then."""
	begun = [contract for contract in contracts if contract[0] <= on]
	_start, end, kind = max(begun, key=lambda contract: contract[:2], default=(None, date.min, None))
	return kind if end >= on else None


def tally(values, bands: tuple = ()) -> list[dict]:
	"""How many people have each value: every one of `bands` in its order, else the most common value first. An empty field
	is a line of its own, the last."""
	counts = Counter(value or None for value in values)
	empty = counts.pop(None, 0)
	names = [name for _end, name in bands] or sorted(counts, key=lambda value: (-counts[value], value))
	lines = [{"value": name, "count": counts[name]} for name in names]
	return lines + ([{"value": None, "count": empty}] if empty else [])
