"""Vietnamese personal income tax on salary, monthly withholding (Law 109/2025/QH15, Decree 253/2026/ND-CP).

Pure rules, no Frappe: the salary components of the HRM app use the formula strings built here, and the tests check
them against the same table. Rule changes come in with an effective date; add a new entry, never edit an old one,
because a payroll of an earlier month must still compute with the rules of its own period.
"""

from datetime import date

# Tax periods from 2026 (Law 109 Article 9 and Article 10, Article 29 clause 2): monthly brackets in VND, upper bound
# inclusive, and the family deductions.
RULES = (
	{
		"from": date(2026, 1, 1),
		"brackets": (
			(10_000_000, 0.05),
			(30_000_000, 0.10),
			(60_000_000, 0.20),
			(100_000_000, 0.30),
			(None, 0.35),
		),
		"self_deduction": 15_500_000,
		"dependant_deduction": 6_200_000,
	},
)

# Decree 253 Article 50 clause 2: no contract or a contract under 3 months, from 5 million VND per payment.
WITHHOLDING_RATE = 0.10
WITHHOLDING_FROM = 5_000_000


def rules_on(day: date) -> dict:
	"""The rules in force on `day` (the end date of the salary period)."""
	found = [r for r in RULES if r["from"] <= day]
	if not found:
		raise ValueError(f"no PIT rules before {RULES[0]['from']}")
	return max(found, key=lambda r: r["from"])


def monthly_pit(taxable: float, day: date) -> int:
	"""Tax on one month's taxable income (after insurance and family deductions), rounded to the dong."""
	tax, low = 0.0, 0
	for high, rate in rules_on(day)["brackets"]:
		if taxable > low:
			tax += (taxable - low if high is None else min(taxable, high) - low) * rate
		if high is None:
			break
		low = high
	return round(tax)


def family_deduction(dependants: int, day: date) -> int:
	r = rules_on(day)
	return r["self_deduction"] + r["dependant_deduction"] * dependants


def withholding_10(payment: float, commitment: bool) -> int:
	"""Tax withheld on one payment to a person without a contract or with a contract under 3 months."""
	if commitment or payment < WITHHOLDING_FROM:
		return 0
	return round(payment * WITHHOLDING_RATE)


def pit_formula(day: date, taxable: str = "TNTT") -> str:
	"""The bracket rule as a Salary Component formula (quick-deduction form, one expression)."""
	parts, low, quick, prev_rate = [], 0, 0, 0.0
	for high, rate in rules_on(day)["brackets"]:
		quick += low * (rate - prev_rate)
		term = f"{taxable} * {rate:g}" + (f" - {round(quick)}" if quick else "")
		parts.append(term if high is None else f"{term} if {taxable} <= {high}")
		prev_rate = rate
		low = high or low
	return f"round(max(0, {' else '.join(parts)}))"
