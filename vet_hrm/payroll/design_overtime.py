"""Designer overtime: a product bonus paid on the slip as the component `TCTK` (taxable, outside insurance). Pure rules, no
Frappe.

A request lists items (a row of `VET Designer OT Rate` and a quantity). Its pay is the sum of quantity times the unit
price of each item (`VET Designer OT Price`), times the coefficient of the day the request starts: 1 on a working day
(Saturday included), 2 on a Sunday, 3 on a public holiday (the Base's table 37.5). The unit prices are read here, by the
payroll run, and nowhere else: the request, its approvers and its notices carry quantities only.
"""

from fractions import Fraction

from vet_hrm.payroll.overtime import half_up

# Day types of `requests.rules.day_type`: a working day, Sunday, a public holiday.
COEFFICIENT = {"NT": 1, "CN": 2, "NL": 3}
# The most of one item on a request: a typed quantity times a unit price is money, and no real request lists more.
MAX_QUANTITY = 1000


def items_problem(items: list[tuple[str, int]]) -> str | None:
	"""Why the items of a request are refused (`empty`, `quantity`, `duplicate`), or None."""
	if not items:
		return "empty"
	if any(not 1 <= quantity <= MAX_QUANTITY for _item, quantity in items):
		return "quantity"
	if len({item for item, _quantity in items}) != len(items):
		return "duplicate"
	return None


def unpriced(requests: list[tuple[str, list]], prices: dict) -> list[str]:
	"""The items of `requests` ((day type, [(item, quantity)]) each) that have no unit price above 0."""
	return sorted({item for _kind, items in requests for item, _quantity in items if not prices.get(item)})


def month_pay(requests: list[tuple[str, list]], prices: dict) -> int:
	"""The month's pay in dong, rounded once at the end. `prices`: item to unit price."""
	total = Fraction(0)
	for kind, items in requests:
		total += COEFFICIENT[kind] * sum(Fraction(str(prices[item])) * quantity for item, quantity in items)
	return half_up(total)
