"""Monthly payroll totals of 2026 for the ledger, pure part: the closed Lark months (`VET Lark Payslip`) added up by month,
department and line group. No Frappe: `payroll.ledger_totals` reads the records, checks the caller and logs the read.

Where the month's figures live: the totals of a month are in tables 40 and 41 of the Base. A month paid on two salary rows
(39.5 parts "39.5#1", "39.5#2") is already added up there (table 40 uses the 39.5 total when the month is split), so no
39.5 line is read and no split month is counted twice. The money lines are table 41's: the total pay after bonuses
(`4F_TL-Tổng lương 3`) is the gross salary plus the bonuses, so the gross salary is that total less the bonus lines.

Rounding: every Base line is rounded to the dong (half away from zero, `vn_pit.half_up`) and the dong are added as integers,
so a total never depends on the order of the rows. The employer insurance of a payslip is the sum of its funds, each
rounded to the dong as the Base rounds its own lines.

The result holds counts and totals per month, department and group, never a name, an id or a per-person amount.
"""

from collections import defaultdict

from vet_hrm import vn_payroll, vn_pit
from vet_hrm.attendance import calendar

YEAR = "2026"  # the months the rule rows of `vn_payroll.RULES` and the 2026 books cover

GROSS, BONUS, EMPLOYEE_INSURANCE, EMPLOYER_INSURANCE = (
	"gross_salary",
	"bonus",
	"employee_insurance",
	"employer_insurance",
)
PIT, ADVANCE, OTHER_DEDUCTION, NET = "pit_base", "advance_deduction", "other_deduction", "net_pay"
GROUPS = (GROSS, BONUS, EMPLOYEE_INSURANCE, EMPLOYER_INSURANCE, PIT, ADVANCE, OTHER_DEDUCTION, NET)
COMPUTED = frozenset({EMPLOYER_INSURANCE})  # ERP computes these: the Base has no such line
PROVISIONAL = frozenset({PIT})  # the Base's income tax is not the truth: accounting computes it in MISA

# Base columns, as (source table, column) of `lark_fields.PAYSLIP_LINES`; the source is the label of
# `lark_fields.PAYSLIP_SOURCE`.
TOTAL_PAY = ("41", "4F_TL-Tổng lương 3 (sau Cộng khác)")
# The frozen copy of the total pay that the Base's net pay and income tax read, once the Base wrote it: it wins over the live line.
TOTAL_PAY_PASTE = ("41", "4F_TL-Tổng lương 3 (sau Cộng khác) - Paste")
BONUS_TOTAL = ("41", "4F_CK1.10-Tổng thưởng tháng")  # revenue, Sunday trip, arrears, other, KPI bonuses
BONUS_PERFORMANCE = ("41", "4M_CK3-Thưởng hiệu suất")
EMPLOYEE_INSURANCE_LINE = ("41", "4F_NLĐ4-TỔNG (10.5%)")  # the Base's one total of the employee's three funds
PIT_LINE = (
	"41",
	"4F_Thuế 7-Số tiền chịu thuế",
)  # the tax the Base withholds: 0 while "not taxed" is ticked, as today
ADVANCE_LINE, CLAWBACK_LINE = ("41", "4M_TRỪ-Ứng lương/thưởng"), ("41", "4M_Truy thu (nếu có)")
NET_LINE = ("41", "4F_THỰC NHẬN 3 (final)")  # the manual net when the employee confirmed, else the Base's own
INSURANCE_SALARY = ("41", "4F_BH3-Mức đóng BHXH")  # empty when not insured
# (source, column, group, sign): a column adds `sign` times its value to the group of the payslip. A group exists on a
# payslip when one of its lines of sign +1 is there; a line of sign -1 only takes away from a group that exists.
LINE_GROUPS = (
	(*TOTAL_PAY, GROSS, 1),
	(*BONUS_TOTAL, GROSS, -1),
	(*BONUS_PERFORMANCE, GROSS, -1),
	(*BONUS_TOTAL, BONUS, 1),
	(*BONUS_PERFORMANCE, BONUS, 1),
	(*EMPLOYEE_INSURANCE_LINE, EMPLOYEE_INSURANCE, 1),
	(*PIT_LINE, PIT, 1),
	(*ADVANCE_LINE, ADVANCE, 1),
	(*CLAWBACK_LINE, OTHER_DEDUCTION, 1),
	("41", "4F_CĐ2-Đoàn phí (1%)", OTHER_DEDUCTION, 1),  # the union fee, empty in the Base today
	(*NET_LINE, NET, 1),
)
# Every Base column read: the group lines, the paste of the total pay and the insurance salary.
COLUMNS = {(source, column) for source, column, _group, _sign in LINE_GROUPS} | {
	TOTAL_PAY_PASTE,
	INSURANCE_SALARY,
}
UNION_LEVY = "KPCD_DN"  # an employer cost on the salary, not an insurance


def months(month: str, through: str | None = None) -> list[str]:
	"""The months `month` to `through` (both `YYYY-MM`, inclusive) of 2026; ValueError when a month is not one of 2026 or
	`through` is before `month`."""
	last = through or month
	for value in (month, last):
		calendar.month_bounds(value)
		if not (value.isascii() and value.startswith(YEAR)):
			raise ValueError("a month of 2026")
	if last < month:
		raise ValueError("through is before month")
	return [f"{YEAR}-{number:02d}" for number in range(int(month[5:]), int(last[5:]) + 1)]


def amounts(lines: dict[tuple[str, str], float]) -> dict[str, int]:
	"""The group amounts of one payslip in whole dong by group, from its lines by (source, column); a group with no line
	is absent. The total pay is the paste when the Base wrote one, else the live line."""
	if TOTAL_PAY_PASTE in lines:
		lines = {**lines, TOTAL_PAY: lines[TOTAL_PAY_PASTE]}
	out: dict[str, int] = {}
	for source, column, group, sign in LINE_GROUPS:
		if sign > 0 and (source, column) in lines:
			out[group] = out.get(group, 0) + vn_pit.half_up(lines[source, column])
	for source, column, group, sign in LINE_GROUPS:
		if sign < 0 and group in out and (source, column) in lines:
			out[group] -= vn_pit.half_up(lines[source, column])
	return out


def employer_insurance_of(month: str):
	"""A function of the insurance salary giving the employer's insurance of that month in whole dong: the funds of
	`vn_payroll.EMPLOYER_MEMO` less the union levy, each at the rate of the month's rule row, on the salary up to the cap of
	the fund, rounded per fund."""
	end = calendar.month_bounds(month)[1]
	entry = vn_payroll.policy(vn_payroll.rules_on(end)["from"], end, (vn_payroll.PAYROLL_REGION,))
	caps, rates = entry["caps"][vn_payroll.PAYROLL_REGION], entry["rates"]
	funds = [abbr for abbr in vn_payroll.EMPLOYER_MEMO if abbr != UNION_LEVY]
	return lambda salary: sum(
		vn_pit.half_up(min(salary, caps[vn_payroll.CAP_OF[abbr]]) * rates[abbr]) for abbr in funds
	)


def totals(slips: list[tuple[str, str, dict[tuple[str, str], float]]]) -> dict:
	"""The totals of `slips`, each (month, department, lines by (source, column)):
	`rows`: one per month, department and group, {month, department, line_group, amount (whole dong), rows (the payslips
	that count in it), computed, provisional}; `missing`: per month and department the number of payslips with employee
	insurance and no insurance salary, whose employer insurance is left out and never guessed."""
	sums: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0])
	missing: dict[tuple[str, str], int] = defaultdict(int)
	employer: dict[str, object] = {}
	for month, department, lines in slips:
		found = amounts(lines)
		salary = lines.get(INSURANCE_SALARY) or 0
		if salary > 0:
			if month not in employer:
				employer[month] = employer_insurance_of(month)
			found[EMPLOYER_INSURANCE] = employer[month](salary)
		elif found.get(EMPLOYEE_INSURANCE):
			missing[month, department] += 1
		for group, amount in found.items():
			entry = sums[month, department, group]
			entry[0] += amount
			entry[1] += 1
	return {
		"rows": [
			{
				"month": month,
				"department": department,
				"line_group": group,
				"amount": amount,
				"rows": count,
				"computed": group in COMPUTED,
				"provisional": group in PROVISIONAL,
			}
			for (month, department, group), (amount, count) in sorted(
				sums.items(), key=lambda item: (*item[0][:2], GROUPS.index(item[0][2]))
			)
		],
		"missing": [
			{"month": month, "department": department, "employees": count}
			for (month, department), count in sorted(missing.items())
		],
	}
