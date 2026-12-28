"""How the figures of one payslip were reached ("Vì sao ra số này" of the screen "Thu nhập"): ordered steps of codes and
numbers. The screen writes the sentences. Pure: no Frappe.

The amounts stored on the slip are the truth. A step is `explained` only when its numbers give the stored amount to the
dong. Where they do not (HR changed the line, a value is missing) the step carries that amount alone, so no formula can
stand beside another result. Every rate, cap, bracket and deduction comes from the dated rules of `vn_payroll` and
`vn_pit`.
"""

from datetime import date

from vet_hrm import payslip_labels, vn_payroll, vn_pit
from vet_hrm.attendance.engine import PLACES
from vet_hrm.payroll.month import OLD_LUNCH, OLD_SALARY
from vet_hrm.payroll.rehearsal_rules import regime_of

# What `facts` reads of each record; of the slip, beside the dates and totals of `self_2026.SLIP_FIELDS`.
SLIP_FIELDS = (
	"company",
	"salary_structure",
	"custom_vn_payroll_region",
	"custom_vn_month_days",
	"custom_vn_standard_days",
	"custom_vn_paid_days",
	"custom_vn_new_ls_days",
	"custom_vn_insured",
	"custom_vn_dependants",
)
LINE_FIELDS = (
	"parentfield",
	"abbr",
	"salary_component",
	"amount",
	"do_not_include_in_total",
	"statistical_component",
)
ROW_FIELDS = (
	"company",
	"salary_structure",
	"from_date",
	"base",
	"custom_vn_si_base",
	"custom_vn_lunch",
	"custom_vn_full_cong",
)

WAGE, LUNCH, TAXABLE, TAX, WITHHELD = "LTC", "PCAN", "TNTT", "TNCN", "TNCN10"


def _dong(amount) -> int:
	return vn_pit.half_up(float(amount or 0))


def _step(step: str, amount: float, explained: bool, **numbers) -> dict:
	"""One step with the amount stored on the slip, and its numbers only when they give that amount."""
	return {"step": step, "amount": amount, "explained": explained, **(numbers if explained else {})}


def facts(slip, lines: list, rows: list, joined: date) -> list[dict] | None:
	"""The steps of `slip` in the order to read them, the days first where they are known. None when they cannot be built: a
	slip the payroll run did not make (no workdays on it), no salary row, or no reviewed policy for its period. `lines`: its
	Salary Detail rows; `rows`: the employee's submitted salary rows, newest first."""
	regime = regime_of(slip.salary_structure or "")
	row, old = salary_rows(slip, rows, joined)
	if not (regime and row and slip.custom_vn_month_days and slip.custom_vn_standard_days):
		return None
	try:
		vn_payroll.require_policy(slip.end_date, slip.custom_vn_payroll_region)
	except vn_payroll.UnverifiedPayrollPolicy:
		return None
	amounts = {line.abbr: _dong(line.amount) for line in lines}
	counted = [line for line in lines if not (line.do_not_include_in_total or line.statistical_component)]
	total = {
		table: sum(_dong(line.amount) for line in counted if line.parentfield == table)
		for table in ("earnings", "deductions")
	}
	gross, deducted, net = _dong(slip.gross_pay), _dong(slip.total_deduction), _dong(slip.net_pay)
	# The lines with a step of their own; every other line is shown as it stands.
	own = {WAGE, LUNCH, OLD_SALARY, OLD_LUNCH, *vn_payroll.STRUCTURES[regime][1]}

	def as_they_stand(table: str) -> list[dict]:
		return [
			_step(
				"line",
				_dong(line.amount),
				True,
				label=payslip_labels.COMPONENTS.get(line.salary_component, line.salary_component),
			)
			for line in counted
			if line.parentfield == table and line.abbr not in own and line.amount
		]

	days, pay = _work(slip, row, old, amounts)
	first_row = not any(r.company == slip.company and r.from_date < row.from_date for r in rows)
	insurance = _insurance(slip, row, regime, amounts, days, first_row)
	taxes = (
		_progressive(slip, amounts, gross, insurance["amount"])
		if regime == "progressive"
		else _flat(amounts, gross)
	)
	return [
		*([days] if days else []),
		*pay,
		*as_they_stand("earnings"),
		_step("gross", gross, gross == total["earnings"]),
		insurance,
		*taxes,
		*as_they_stand("deductions"),
		_step("net", net, net == gross - deducted and deducted == total["deductions"], deducted=deducted),
	]


def salary_rows(slip, rows: list, joined: date) -> tuple:
	"""(the salary row `slip` was made from, the earlier row of a month with a salary change), out of the employee's
	submitted rows, newest first. The first is found as `patches.payroll_structure.check_slip` finds it. The second is None
	without a change, and after two in one month: the days paid on each older row cannot be told apart then."""
	mine = [row for row in rows if row.company == slip.company]
	start = max(slip.start_date, joined)
	row = next(
		(r for r in mine if r.salary_structure == slip.salary_structure and r.from_date <= start), None
	)
	if row is None:
		return None, None
	first = max(slip.end_date.replace(day=1), joined)
	before = next((r for r in mine if r.from_date < row.from_date), None)
	return row, before if before and before.from_date <= first < row.from_date else None


# ---------------------------------------------------------------- the days and the pay that follows them


def _by_days(monthly: int, standard: float, days: float) -> int:
	"""A monthly amount over the standard days, times the days paid: the formula of `LTC` and `PCAN`."""
	return vn_pit.half_up(monthly * days / standard)


def _old_days(old, amounts: dict, standard: float, month: float) -> float | None:
	"""The days paid on the earlier salary row. The slip keeps only the two amounts they gave, so they are read back from
	those; None when the two do not agree on one number of days."""
	wage, lunch = amounts.get(OLD_SALARY, 0), amounts.get(OLD_LUNCH, 0)
	if not (wage or lunch):
		paid_nothing = old and not (_dong(old.base) or _dong(old.custom_vn_lunch))
		return None if paid_nothing else 0
	if not (old and _dong(old.base)):
		return None
	days = round(wage * standard / _dong(old.base), PLACES)
	given = _by_days(_dong(old.base), standard, days), _by_days(_dong(old.custom_vn_lunch), month, days)
	return days if given == (wage, lunch) else None


def _work(slip, row, old, amounts: dict) -> tuple[dict | None, list[dict]]:
	"""(the days paid, the salary and the lunch of each salary row): salary over the standard days of the position, lunch over
	those of the month. No days when those on the older row are not known: the newer row's alone are not the month's."""
	month, standard, paid = (
		round(float(days or 0), PLACES)
		for days in (slip.custom_vn_month_days, slip.custom_vn_standard_days, slip.custom_vn_paid_days)
	)
	old_days = _old_days(old, amounts, standard, month)
	known = old_days is not None
	total = None
	if known:
		# `full`: the salary row pays the standard days whatever the attendance says.
		full = (
			bool(row.custom_vn_full_cong)
			and (not old or bool(old.custom_vn_full_cong))
			and round(paid + old_days, PLACES) == standard
		)
		total = _step(
			"days",
			round(paid + old_days, PLACES),
			True,
			standard=standard,
			month=month,
			old=old_days,
			full=full,
		)
	steps = []
	for step, abbr, monthly, of, days in (
		("old_wage", OLD_SALARY, old.base if old and known else 0, standard, old_days or 0),
		("wage", WAGE, row.base, standard, paid),
		("old_lunch", OLD_LUNCH, old.custom_vn_lunch if old and known else 0, month, old_days or 0),
		("lunch", LUNCH, row.custom_vn_lunch, month, paid),
	):
		amount, monthly = amounts.get(abbr, 0), _dong(monthly)
		given = _by_days(monthly, of, days)
		if amount or given:
			steps.append(_step(step, amount, given == amount, monthly=monthly, standard=of, days=days))
	return total, steps


# ---------------------------------------------------------------- insurance


def _insurance(slip, row, regime: str, amounts: dict, days: dict | None, first_row: bool) -> dict:
	"""The employee's insurance: the wage each fund is taken on (after its cap), or that the month carries none."""
	stored = {fund: amounts.get(fund, 0) for fund in vn_payroll.EMPLOYEE_INSURANCE}
	amount = sum(stored.values())
	if not slip.custom_vn_insured:
		return _step(
			"insurance",
			amount,
			not amount,
			insured=False,
			reason=_uninsured_reason(slip, regime, days, first_row),
			from_days=vn_payroll.UNINSURED_FROM_DAYS,
		)
	day, region, wage = slip.end_date, slip.custom_vn_payroll_region, _dong(row.custom_vn_si_base)
	caps, rates = vn_payroll.caps(day, region), vn_payroll.rates(day, region)
	funds = [
		{"fund": fund, "wage": min(wage, caps[vn_payroll.CAP_OF[fund]]), "rate": rates[fund]}
		for fund in stored
	]
	given = {fund: vn_payroll.contribution(wage, fund, day, region) for fund in stored}
	# A wage above every cap has no part in the amounts, and the salary row may have been entered again since.
	used = any(fund["wage"] == wage for fund in funds)
	return _step("insurance", amount, given == stored, insured=True, wage=wage if used else None, funds=funds)


def _uninsured_reason(slip, regime: str, days: dict | None, first_row: bool) -> str | None:
	"""Why the month carries no insurance, when the slip proves it: the salary row is not one of a contract, or the days
	alone rule it out. None otherwise (HR set the month so). `first_row`: the person has no salary row before this one."""
	if regime != "progressive":
		return "contract"
	if not days:
		return None
	insured = vn_payroll.insured(
		True,
		days["amount"],
		days["standard"],
		new_ls_days=float(slip.custom_vn_new_ls_days or 0),
		joiner=first_row,
	)
	return None if insured else "days"


# ---------------------------------------------------------------- income tax


def _progressive(slip, amounts: dict, gross: int, insurance: int) -> list[dict]:
	"""The taxable income and what is taken off to reach it, then the part of it in each bracket. No tax step when there is
	nothing to tax and nothing was."""
	rules, dependants = vn_pit.rules_on(slip.end_date), slip.custom_vn_dependants or 0
	lunch = sum(amounts.get(abbr, 0) for abbr in vn_pit.LUNCH)
	less = [
		{"code": "overtime", "amount": _exempt_overtime(amounts)},
		{"code": "lunch", "amount": min(lunch, rules["lunch_exempt"] or 0)},
		{"code": "insurance", "amount": insurance},
		{"code": "self", "amount": rules["self_deduction"]},
		{"code": "dependants", "amount": rules["dependant_deduction"] * dependants, "count": dependants},
	]
	taxable, tax = amounts.get(TAXABLE, 0), amounts.get(TAX, 0)
	given = max(0, gross - sum(item["amount"] for item in less))
	less = [item for item in less if item["amount"]]
	steps = [_step("taxable", taxable, given == taxable, less=less)]
	brackets, low, due = [], 0, 0
	for high, rate in rules["brackets"]:
		if taxable <= low:
			break
		upto = min(taxable, high or taxable)
		# What the part adds to the tax, not part x rate rounded again: half a dong would then break the sum at times.
		so_far = vn_pit.monthly_pit(upto, slip.end_date)
		brackets.append({"part": upto - low, "rate": rate, "amount": so_far - due})
		low, due = upto, so_far
	if taxable or tax:
		steps.append(_step("tax", tax, due == tax, brackets=brackets))
	return steps


def _flat(amounts: dict, gross: int) -> list[dict]:
	"""The 10 % withheld, or why it is not. From `WITHHOLDING_FROM` on, nothing withheld proves the commitment that stops it:
	`patches.payroll_structure.check_slip` saves no other slip without it. The person's record of today is not asked."""
	overtime, tax = _exempt_overtime(amounts), amounts.get(WITHHELD, 0)
	base = gross - overtime
	reason = None
	if base < vn_pit.WITHHOLDING_FROM:
		reason = "below"
	elif not tax:
		reason = "commitment"
	return [
		_step(
			"withholding",
			tax,
			vn_pit.withholding_10(base, reason == "commitment") == tax,
			base=base,
			overtime=overtime,
			rate=vn_pit.WITHHOLDING_RATE,
			threshold=vn_pit.WITHHOLDING_FROM,
			reason=reason,
		)
	]


def _exempt_overtime(amounts: dict) -> int:
	return sum(amounts.get(abbr, 0) for abbr in vn_pit.EXEMPT_EARNINGS)
