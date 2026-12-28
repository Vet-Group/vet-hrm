"""The rules of a KPI payment (`VET KPI Payment`): KPI pay that goes out after the salary of its month, on its own bank
transfer, typed before tax. Pure, no Frappe.

Income tax counts salary income at the time it is paid (Decree 253/2026/ND-CP Article 46 clause 3), and is withheld on the
taxable income of the calendar month (Article 50 clause 1). So the tax of a KPI is the tax of everything paid to the person
in that calendar month, less what was already withheld in it: a payslip and a KPI of one payment month share one family
deduction and one run through the brackets, whatever months they are the pay of.
"""

from datetime import date

from vet_hrm import vn_payroll, vn_pit
from vet_hrm.attendance import calendar

FIRST_MONTH = "2027-01"  # the pay of 2026 went out through Lark

DRAFT, PENDING, APPROVED, PAID, CANCELLED = "Draft", "Pending", "Approved", "Paid", "Cancelled"
STATUSES = (DRAFT, PENDING, APPROVED, PAID, CANCELLED)
# The figures of these are decided: they count as paid in the calendar month of their pay date.
DECIDED = (APPROVED, PAID)

# What became of one person's line: still to be paid, in a bank file nobody has decided yet, paid, or taken off the payment.
OPEN, IN_FILE, SENT, DROPPED = "", "In file", "Paid", "Dropped"

KPI_COMPONENT = "TKPI"  # the KPI line of a payslip: a month that has one may be paying the same KPI twice
MAX_LINES = 500
MAX_KPI = 1_000_000_000  # above it, a slip of the keyboard
# Set on a payment by a step of `payroll.kpi`, never by a form: an object nobody can send in a request.
STEP = object()
PROGRESSIVE, FLAT = "progressive", "flat10"


def slip_base(earnings: dict[str, float], deductions: dict[str, float], day: date) -> float:
	"""What one payslip adds to the taxable income of the month, before the family deductions: its taxable pay less the
	employee's insurance. Not the slip's own taxable income, which stops at zero and so forgets a deduction left unused.
	Both are abbreviation -> amount; `day` is the end of the slip's month, whose rules the slip was made with."""
	insurance = sum(deductions.get(abbr, 0) for abbr in vn_payroll.EMPLOYEE_INSURANCE)
	return vn_pit.taxable_gross(earnings, day) - insurance


def tax(
	kpi: int,
	regime: str,
	day: date,
	*,
	paid: tuple[tuple[float, float], ...] | list[tuple[float, float]] = (),
	dependants: int = 0,
	commitment: bool = False,
) -> int:
	"""The income tax to withhold from a KPI of `kpi` paid on `day`. `paid` is (taxable amount before the family deductions,
	tax withheld) of every payslip and every KPI already paid to the person in the calendar month of `day`.

	Without a contract of three months or more (`FLAT`), each payment stands alone (Article 50 clause 2)."""
	if regime == FLAT:
		return vn_pit.withholding_10(kpi, commitment)
	taxable = sum(base for base, _tax in paid) + kpi - vn_pit.family_deduction(dependants, day)
	withheld = sum(tax for _base, tax in paid)
	return max(0, vn_pit.monthly_pit(max(0, taxable), day) - vn_pit.half_up(withheld))


def month_problem(month: str, pay_date: date) -> str | None:
	"""Why KPI of `month` cannot be paid on `pay_date`: "month" (not a month, or before the first one) or "pay_date" (not
	after the month ends)."""
	try:
		_start, end = calendar.month_bounds(month)
	except ValueError:
		return "month"
	if month < FIRST_MONTH:
		return "month"
	return "pay_date" if pay_date <= end else None


def line_problems(lines: list[dict]) -> dict[str, list[str]]:
	"""reason -> employee ids of the lines typed in that cannot be kept: "twice" (more than one line of a person) and "amount"
	(not a whole number of dong from 1 to `MAX_KPI`)."""
	seen, problems = set(), {"twice": set(), "amount": set()}
	for line in lines:
		employee, kpi = line["employee"], line["kpi"]
		if employee in seen:
			problems["twice"].add(employee)
		seen.add(employee)
		if isinstance(kpi, bool) or not isinstance(kpi, int) or not 0 < kpi <= MAX_KPI:
			problems["amount"].add(employee)
	return {reason: sorted(ids) for reason, ids in problems.items() if ids}
