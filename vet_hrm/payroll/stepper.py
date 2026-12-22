"""The stepper of a payroll month (`VET Payroll Month`): the eight steps a person reads, each the status the month is in,
which run step may be started in each status, the four milestone dates and which of them is overdue. Pure, no Frappe: the
statuses and their moves are those of `payroll.month`; nothing here adds a status or a pay rule."""

from datetime import date

from vet_hrm.payroll import month as rules

STEPS = (
	rules.DRAFT,
	rules.LOCKED,
	rules.INPUTS,
	rules.DRAFTED,
	rules.PUBLISHED,
	rules.CONFIRMED,
	rules.PAID,
	rules.CLOSED,
)
# The date fields of the month and the step each is due by: the workday notice once the workdays are locked, the payslip
# notice at publishing, the cut-off at the employees' confirmation, the pay date at payment.
MILESTONES = (
	("workday_notice_on", rules.LOCKED),
	("payslip_notice_on", rules.PUBLISHED),
	("cutoff_on", rules.CONFIRMED),
	("pay_on", rules.PAID),
)
# status -> the whitelisted methods of `payroll.run` HR Manager may call in it. A month of 2026 (closed by Lark) has none.
ACTIONS = {
	rules.DRAFT: ("lock_workdays",),
	rules.LOCKED: ("prepare_inputs",),
	rules.INPUTS: ("prepare_inputs", "draft_slips"),
	rules.DRAFTED: ("publish", "back_to_inputs"),
	rules.PUBLISHED: ("confirm", "back_to_inputs"),
	rules.CONFIRMED: ("submit_slips", "mark_paid", "back_to_inputs"),
	rules.PAID: ("close",),
}


def position(status: str) -> int:
	"""The index of the step the month is at; a month closed by Lark has passed them all."""
	return STEPS.index(status) if status in STEPS else len(STEPS)


def item(code: str, rows: list[dict]) -> dict:
	"""A problem and the rows it opens: its count is the number of those rows, never another figure."""
	return {"code": code, "count": len(rows), "rows": rows}


def steps(status: str, blockers: list[dict]) -> list[dict]:
	"""The eight steps with their state (`done`, `current`, `todo`); the blockers are those of the current step."""
	here = position(status)
	return [
		{
			"status": step,
			"state": "done" if number < here else "current" if number == here else "todo",
			"blockers": blockers if number == here else [],
		}
		for number, step in enumerate(STEPS)
	]


def milestones(dates: dict, status: str, today: date) -> list[dict]:
	"""The four dates, each with the status it is due by and whether it has passed before the month reached that status."""
	here = position(status)
	return [
		{
			"key": key,
			"date": dates.get(key),
			"step": step,
			"overdue": bool(dates.get(key)) and dates[key] < today and here < STEPS.index(step),
		}
		for key, step in MILESTONES
	]


def out_of_order(dates: dict) -> str | None:
	"""The first milestone date that falls before an earlier milestone's (the order of `MILESTONES`: the Base calendar's
	workday notice, payslip notice, confirmation cut-off, then the pay date); None when the dates set follow it."""
	previous = None
	for key, _step in MILESTONES:
		if dates.get(key) is None:
			continue
		if previous is not None and dates[key] < previous:
			return key
		previous = dates[key]
	return None
