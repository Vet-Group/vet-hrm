"""The payroll sheet of a month ("Bảng lương"): the lines of each slip in their groups, the totals, and the flags of an
unusual slip. Pure, no Frappe. The rows hold the fields of `ROW_FIELDS` and the lines those of `LINE_FIELDS`, nothing else:
the endpoint builds them with `row` and `line`, never from a record."""

from datetime import date
from itertools import pairwise

from vet_hrm import payslip_labels, vn_payroll

INCOME, INSURANCE, TAX, OTHER, TAXABLE, EMPLOYER = (
	"income",
	"insurance",
	"tax",
	"other",
	"taxable",
	"employer",
)
# The groups of the deductions that add up to the slip's total deduction, then the memo lines (out of the totals).
GROUPS = (INCOME, INSURANCE, TAX, OTHER)
MEMO_GROUPS = (TAXABLE, EMPLOYER)
INCOME_TAX = ("TNCN", "TNCN10")
TAXABLE_INCOME = "TNTT"

NEW_JOINER, LEAVER, RAISE, NO_BANK, NO_MISA_CODE = "new_joiner", "leaver", "raise", "no_bank", "no_misa_code"
NET_CHANGED = "net_changed"
FLAGS = (NEW_JOINER, LEAVER, RAISE, NO_BANK, NO_MISA_CODE, NET_CHANGED)
# The change of a person's net pay from the month before, in percent of it, from which the slip is flagged.
NET_CHANGE_PERCENT = 10

LINE_FIELDS = ("abbr", "label", "amount", "group")
ROW_FIELDS = (
	"slip",
	"employee",
	"employee_name",
	"department",
	"docstatus",
	"paid_days",
	"insured",
	"dependants",
	"gross",
	"deductions",
	"net",
	"previous_net",
	"net_change",
	"sums",
	"lines",
	"flags",
)


def group_of(parentfield: str, abbr: str) -> str:
	"""The group of a slip line: income for the earnings table, else the kind of the deduction."""
	if parentfield == "earnings":
		return INCOME
	if abbr in vn_payroll.EMPLOYEE_INSURANCE:
		return INSURANCE
	if abbr in INCOME_TAX:
		return TAX
	if abbr == TAXABLE_INCOME:
		return TAXABLE
	if abbr in vn_payroll.EMPLOYER_MEMO:
		return EMPLOYER
	return OTHER


def line(detail) -> dict:
	"""One line of a slip from a `Salary Detail` row (`parentfield`, `abbr`, `salary_component`, `amount`)."""
	return {
		"abbr": detail["abbr"],
		"label": payslip_labels.COMPONENTS.get(detail["salary_component"], detail["salary_component"]),
		"amount": detail["amount"] or 0,
		"group": group_of(detail["parentfield"], detail["abbr"]),
	}


def net_by_person(slips) -> dict[str, float]:
	"""The net pay of each employee: the slips of a person with several in the month are added together."""
	nets: dict[str, float] = {}
	for slip in slips:
		nets[slip["employee"]] = nets.get(slip["employee"], 0) + slip["net_pay"]
	return nets


def net_changed(previous: float | None, net: float, flags: list[str]) -> bool:
	"""Whether a person's net pay moved from the month before (`previous`, None: no slip then, not compared) by
	`NET_CHANGE_PERCENT` of it or more, up or down, and none of the `flags` of the slip explains it."""
	return (
		previous not in (None, net)
		and abs(net - previous) * 100 >= NET_CHANGE_PERCENT * abs(previous)
		and not {NEW_JOINER, LEAVER, RAISE} & set(flags)
	)


def employed_through(person, end: date) -> bool:
	"""Whether the person is employed up to the last day of the month (`relieving_date`, else `status`)."""
	return person["relieving_date"] >= end if person["relieving_date"] else person["status"] != "Left"


def row(
	slip, lines: list[dict], flags: list[str], previous_net: float | None = None, person_net: float = 0
) -> dict:
	"""One row of the sheet from a Salary Slip record and its lines: the person, the days, the count of dependants, the
	slip's totals, the sum of each group and the lines. `previous_net` is the person's net pay of the month before (None:
	not compared) and `person_net` that of this month, over all the person's slips (`net_by_person`): each of two slips of
	one person carries the change of the person."""
	change = None if previous_net is None else person_net - previous_net
	if net_changed(previous_net, person_net, flags):
		flags = [*flags, NET_CHANGED]
	sums = {
		group: sum(item["amount"] for item in lines if item["group"] == group)
		for group in (*GROUPS, *MEMO_GROUPS)
	}
	return {
		"slip": slip["name"],
		"employee": slip["employee"],
		"employee_name": slip["employee_name"],
		"department": slip["department"],
		"docstatus": slip["docstatus"],
		"paid_days": slip["custom_vn_paid_days"],
		"insured": int(bool(slip["custom_vn_insured"])),
		"dependants": slip["custom_vn_dependants"] or 0,
		"gross": slip["gross_pay"],
		"deductions": slip["total_deduction"],
		"net": slip["net_pay"],
		"previous_net": previous_net,
		"net_change": change,
		"sums": sums,
		"lines": lines,
		"flags": flags,
	}


def totals(rows: list[dict]) -> dict:
	"""The totals row: the sum of each group, the slips' gross, deductions and net, and how many slips carry each flag."""
	return {
		"sums": {group: sum(r["sums"][group] for r in rows) for group in (*GROUPS, *MEMO_GROUPS)},
		"gross": sum(r["gross"] for r in rows),
		"deductions": sum(r["deductions"] for r in rows),
		"net": sum(r["net"] for r in rows),
		"slips": len(rows),
		"flags": {flag: sum(flag in r["flags"] for r in rows) for flag in FLAGS},
	}


def raised(history: list[tuple[date, float]], start: date, end: date) -> bool:
	"""Whether a salary row that starts inside the month pays more than the row before it. `history` is (from_date, base),
	newest first; a first row has nothing before it."""
	return any(start <= first <= end and base > before for (first, base), (_, before) in pairwise(history))


def flags(person, start: date, end: date, history: list, has_bank: bool) -> list[str]:
	"""The flags of one slip: a joiner or a leaver of the month, a raise inside it, no bank account, no MISA code.
	`person` has `date_of_joining`, `relieving_date`, `status` and `custom_misa_code`."""
	found = []
	if person["date_of_joining"] and start <= person["date_of_joining"] <= end:
		found.append(NEW_JOINER)
	if (person["relieving_date"] and start <= person["relieving_date"] <= end) or (
		person["status"] == "Left" and not person["relieving_date"]
	):
		found.append(LEAVER)
	if raised(history, start, end):
		found.append(RAISE)
	if not has_bank:
		found.append(NO_BANK)
	if not person["custom_misa_code"]:
		found.append(NO_MISA_CODE)
	return found
