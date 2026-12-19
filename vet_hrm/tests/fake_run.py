"""Made-up values for the payroll run tests: a test never writes an amount, it asks for one here."""

import random
from datetime import date, timedelta


def base(rng: random.Random) -> int:
	"""A made-up monthly base salary."""
	return rng.randrange(6_000_000, 40_000_000, 1000)


def net_pay(rng: random.Random) -> int:
	return rng.randrange(3_000_000, 30_000_000, 1000)


def bank(rng: random.Random, employee: str) -> dict:
	"""A made-up bank record; the account keeps a leading zero, as some do."""
	return {
		"bank": rng.choice(("Bank A", "Bank B")),
		"account": "0" + "".join(rng.choice("0123456789") for _ in range(11)),
		"holder": f"Holder of {employee}",
	}


def overtime_entries(
	rng: random.Random, hours: float, day_type: str = "NT", night_share: float = 0
) -> list[tuple]:
	"""Entries (date, day minutes, night minutes, day type) of about `hours` in all, in requests of up to 4 hours."""
	minutes = round(hours * 60)
	entries, day = [], date(2027, 1, 4)
	while minutes > 0:
		span = min(minutes, rng.choice((60, 120, 180, 240)))
		night = round(span * night_share)
		entries.append((day, span - night, night, day_type))
		minutes -= span
		day += timedelta(days=1)
	return entries
