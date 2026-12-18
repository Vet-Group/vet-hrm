"""Made-up pay values for the payroll tests: a test never writes an amount, it asks for one here."""

import random
from datetime import date


def amount(rng: random.Random, low: int = 100_000, high: int = 5_000_000) -> int:
	return rng.randrange(low, high, 1000)


def assignment(rng: random.Random) -> dict:
	"""The pay values of a made-up salary row; the insurance salary (at most the gross) is above the cap now and then."""

	def maybe(low: int, high: int) -> int:
		return rng.choice((0, amount(rng, low, high)))

	base = amount(rng, 6_000_000, 90_000_000)
	return {
		"base": base,
		"custom_vn_si_base": amount(rng, 5_000_000, base + 1000),
		"custom_vn_lunch": maybe(500_000, 2_000_000),
		"custom_vn_childcare": maybe(300_000, 1_000_000),
		"custom_vn_housing": maybe(500_000, 3_000_000),
		"custom_vn_other_allowance": maybe(200_000, 1_000_000),
		"custom_vn_responsibility": maybe(500_000, 2_000_000),
	}


def days(rng: random.Random) -> dict:
	"""Made-up slip days: the month's standard days, the position's (a stage deduction now and then) and the paid
	days, often the whole standard."""
	month = rng.choice((22, 23.5, 24, 25.5))
	standard = month - rng.choice((0, 0, 2, 4))
	paid = rng.choice((standard, rng.randrange(0, int(standard)) + rng.choice((0, 0.5))))
	return {"custom_vn_month_days": month, "custom_vn_standard_days": standard, "custom_vn_paid_days": paid}


def policies() -> tuple:
	"""Explicit synthetic policies for arithmetic tests; never approval of candidate legal figures."""
	from vet_hrm import vn_payroll as payroll

	ends = (date(2026, 6, 30), date(2026, 12, 31), date(2027, 1, 31))
	return tuple(
		{
			"from": candidate["from"],
			"through": end,
			"rates": {**candidate["employee"], **candidate["employer"]},
			"caps": {
				region: {
					"BHXH": 20 * candidate["base_salary"],
					"BHYT": 20 * candidate["base_salary"],
					"BHTN": 20 * wage,
				}
				for region, wage in candidate["regional_minimum"].items()
			},
		}
		for candidate, end in zip(payroll.RULES, ends, strict=True)
	)
