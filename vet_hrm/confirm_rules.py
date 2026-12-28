"""Pure rules of the staff confirmation of a workday month and of a payslip (the buttons of the Base's cards 41.W1 and
41.W2), and of the complaint that stands beside them. No frappe here, so they are tested without a site; `confirm`
applies what they decide. Each rule answers with the code of its refusal, or None when the step is allowed."""

from vet_hrm.payroll.month import CLOSED, CONFIRMED, PAID, PUBLISHED

# The Base keeps handling its own months until the end of 2026: ERP asks for a confirmation from the first month of 2027.
FIRST_MONTH = "2027-01"
WORKDAY, PAYSLIP = "workday", "payslip"
# A payroll month shows its slips to the staff from its publishing on; they confirm until the slips are submitted.
VISIBLE = (PUBLISHED, CONFIRMED, PAID, CLOSED)
OPEN = (PUBLISHED, CONFIRMED)


def workday_problem(month: str, current: str, locked: bool, blocked: bool, confirmed: bool) -> str | None:
	"""Why the employee cannot confirm the workday record of `month` (`current`: this month, "YYYY-MM"), else None: a
	month is confirmed once it is over and before HR locks it, while its total can be read."""
	if month < FIRST_MONTH:
		return "out_of_scope"
	if confirmed:
		return "confirmed"
	if month >= current:
		return "not_finished"
	if locked:
		return "locked"
	return "blocked" if blocked else None


def confirmed(confirmed_on, creation) -> bool:
	"""Whether this slip itself was confirmed. Desk's Amend copies the time of the cancelled slip onto the new one, so
	a time older than the slip is of other figures."""
	return bool(confirmed_on) and confirmed_on >= creation


def unconfirmed(slips: list) -> set[str]:
	"""The employees of `slips` (rows of `employee`, `custom_vn_confirmed_on`, `creation`) with a slip not `confirmed`."""
	return {
		slip["employee"] for slip in slips if not confirmed(slip["custom_vn_confirmed_on"], slip["creation"])
	}


def visible(month: str, status: str | None) -> bool:
	"""Whether the slips of payroll `month` (status `status`) are shown to their owners."""
	return month >= FIRST_MONTH and status in VISIBLE


def payslip_problem(month: str, status: str | None, submitted: bool, confirmed: bool) -> str | None:
	"""Why the employee cannot confirm a slip of payroll `month` (its status is `status`), else None. A month that is
	not published shows nothing, so it answers the same whether or not it exists."""
	if not visible(month, status):
		return "not_published"
	if confirmed:
		return "confirmed"
	return "closed" if submitted or status not in OPEN else None


def complaint_problem(month: str, confirmed: bool) -> str | None:
	"""A complaint is made before the confirmation: after it the figures were accepted."""
	if month < FIRST_MONTH:
		return "out_of_scope"
	return "confirmed" if confirmed else None
