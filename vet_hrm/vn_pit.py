"""Vietnamese personal income tax on salary, monthly withholding (Law 109/2025/QH15, Decree 253/2026/ND-CP).

Pure rules, no Frappe: the salary components of the HRM app use the formula strings built here, and the tests check
them against the same table. Rule changes come in with an effective date; add a new entry, never edit an old one.
A Salary Component formula is only the default an hrms structure copies when a component is picked, so a new entry
also needs a patch that updates the components and a new salary structure from that date (one per rule period).
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

# Tax periods from 2026 (Law 109 Articles 9 and 10, Article 29 clause 2): monthly brackets in VND, upper bound
# inclusive, and the family deductions. Cash lunch allowance is exempt up to a cap from 2026-07-01 (Decree 253
# Article 8 clause 2 point g); `None` means the cap of that period is not set here yet.
RULES = (
	{
		"from": date(2026, 1, 1),
		"source": "Law 109/2025/QH15 Articles 9 and 10 and Article 29 clause 2 (brackets and family deductions); the cash lunch cap is not set (TODO-verify)",
		"brackets": (
			(10_000_000, 0.05),
			(30_000_000, 0.10),
			(60_000_000, 0.20),
			(100_000_000, 0.30),
			(None, 0.35),
		),
		"self_deduction": 15_500_000,
		"dependant_deduction": 6_200_000,
		"lunch_exempt": None,
	},
	{
		"from": date(2026, 7, 1),
		"source": "Law 109/2025/QH15 Articles 9 and 10 and Article 29 clause 2 (brackets and family deductions); Decree 253/2026/ND-CP Article 8 clause 2 point g (cash lunch cap)",
		"brackets": (
			(10_000_000, 0.05),
			(30_000_000, 0.10),
			(60_000_000, 0.20),
			(100_000_000, 0.30),
			(None, 0.35),
		),
		"self_deduction": 15_500_000,
		"dependant_deduction": 6_200_000,
		"lunch_exempt": 1_200_000,
	},
)

# Decree 253 Article 50 clause 2: no contract or a contract under 3 months, from 5 million VND per payment.
WITHHOLDING_RATE = 0.10
WITHHOLDING_FROM = 5_000_000
WITHHOLDING_SOURCE = "Decree 253/2026/ND-CP Article 50 clause 2"

# Abbreviations of the components of setup.py the formulas read. A component missing from a structure reads as 0.
EXEMPT_EARNINGS = ("TC",)  # overtime and night work within the legal limit
EXEMPT_SOURCE = "Law 109/2025/QH15 Article 4 clause 8"
# Cash lunch: the structure's line and the old salary row's part of a month with a salary change (Additional Salary).
LUNCH = ("PCAN", "PCAN_LSC")


def half_up(amount: float) -> int:
	"""Round money to the dong, halves away from zero as in MISA AMIS (Python's `round` rounds halves to even).

	The formulas do the same with `floor(x + 0.5)`; amounts here are never negative."""
	return int(Decimal(repr(amount)).quantize(Decimal(1), ROUND_HALF_UP))


def rules_on(day: date) -> dict:
	"""The rules in force on `day` (the end date of the salary period)."""
	found = [r for r in RULES if r["from"] <= day]
	if not found:
		raise ValueError(f"no PIT rules before {RULES[0]['from']}")
	return max(found, key=lambda r: r["from"])


def latest() -> date:
	return max(r["from"] for r in RULES)


def _quick_table(day: date):
	"""(upper bound, rate, quick deduction) per bracket: tax = taxable * rate - quick deduction."""
	rows, low, quick, prev_rate = [], 0, 0, 0.0
	for high, rate in rules_on(day)["brackets"]:
		quick += low * (rate - prev_rate)
		rows.append((high, rate, round(quick)))
		prev_rate, low = rate, high or low
	return rows


def monthly_pit(taxable: float, day: date) -> int:
	"""Tax on one month's taxable income (after insurance and family deductions), rounded to the dong.

	Same arithmetic as `pit_formula`, so the slip and this function agree to the dong."""
	for high, rate, quick in _quick_table(day):
		if high is None or taxable <= high:
			return half_up(max(0, taxable * rate - quick))
	raise AssertionError("the last bracket has no upper bound")


def pit_formula(day: date, taxable: str = "TNTT") -> str:
	"""The bracket rule as a Salary Component formula (quick-deduction form, one expression)."""
	parts = []
	for high, rate, quick in _quick_table(day):
		term = f"{taxable} * {rate:g}" + (f" - {quick}" if quick else "")
		parts.append(term if high is None else f"{term} if {taxable} <= {high}")
	return f"floor(max(0, {' else '.join(parts)}) + 0.5)"


def family_deduction(dependants: int, day: date) -> int:
	r = rules_on(day)
	return r["self_deduction"] + r["dependant_deduction"] * dependants


def taxable_gross(earnings: dict, day: date, lunch: bool = True) -> float:
	"""A month's pay less its exempt parts, before insurance and family deductions: the first term of
	`taxable_formula` (`lunch` False: the term of `withholding_formula`, which exempts overtime only). `earnings` is
	abbr -> amount; a component not given reads as 0."""
	pay = sum(earnings.values()) - sum(earnings.get(abbr, 0) for abbr in EXEMPT_EARNINGS)
	if lunch and (cap := rules_on(day)["lunch_exempt"]):
		pay -= min(sum(earnings.get(abbr, 0) for abbr in LUNCH), cap)
	return pay


def taxable_formula(day: date) -> str:
	"""Monthly taxable income for staff on a contract of 3 months or more, as a Salary Component formula: gross pay
	without exempt overtime and the exempt part of the lunch allowance, less employee insurance and family
	deductions (Law 109 Article 8 clause 2). Other exempt allowances (uniform, phone) depend on company policy and
	are not handled here."""
	r = rules_on(day)
	exempt = " - ".join(EXEMPT_EARNINGS)
	lunch = f" - min({' + '.join(LUNCH)}, {r['lunch_exempt']})" if r["lunch_exempt"] else ""
	return (
		f"max(0, gross_pay - {exempt}{lunch} - BHXH - BHYT - BHTN"
		f" - {r['self_deduction']} - {r['dependant_deduction']} * custom_vn_dependants)"
	)


def withholding_10(payment: float, commitment: bool) -> int:
	"""Tax withheld on one payment to a person without a contract or with a contract under 3 months."""
	if commitment or payment < WITHHOLDING_FROM:
		return 0
	return half_up(payment * WITHHOLDING_RATE)


def withholding_formula() -> str:
	"""`withholding_10` as a Salary Component formula, on the month's pay without exempt overtime."""
	base = f"(gross_pay - {' - '.join(EXEMPT_EARNINGS)})"
	return (
		f"0 if custom_vn_pit_commitment else "
		f"(floor({base} * {WITHHOLDING_RATE:g} + 0.5) if {base} >= {WITHHOLDING_FROM} else 0)"
	)
