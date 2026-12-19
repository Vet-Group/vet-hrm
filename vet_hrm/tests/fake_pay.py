"""Made-up pay values for the tests: a test never writes an amount, it asks for one here."""

import random


def fake_amount() -> int:
	"""Nine digits starting with 7: no other figure of a test page is likely to hold them."""
	return random.randrange(700_000_000, 800_000_000)


def fake_phone() -> str:
	return "09" + "".join(random.choices("0123456789", k=8))


def fake_words() -> str:
	return "Fake words " + "".join(random.choices("abcdefghij", k=12))
