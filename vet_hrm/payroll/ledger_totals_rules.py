"""Monthly payroll totals for the ledger, pure part: the payslips of a month added up by month, department and line group.
No Frappe: `payroll.ledger_totals` reads the records, checks the caller and logs the read. A month of 2026 is read from
the closed Lark months (`VET Lark Payslip`), a month from 2027 on from the submitted Salary Slips of the payroll month.

Where the figures of a month of 2026 live: the totals of a month are in tables 40 and 41 of the Base. A month paid on two salary rows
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

YEAR = "2026"  # the year read from the closed Lark months; a later year is read from the Salary Slips

GROSS, BONUS, EMPLOYEE_INSURANCE, EMPLOYER_INSURANCE = (
	"gross_salary",
	"bonus",
	"employee_insurance",
	"employer_insurance",
)
PIT, ADVANCE, OTHER_DEDUCTION, NET = "pit_base", "advance_deduction", "other_deduction", "net_pay"
UNION = "union_levy"  # from 2027 on only: there is no union before
GROUPS = (GROSS, BONUS, EMPLOYEE_INSURANCE, EMPLOYER_INSURANCE, UNION, PIT, ADVANCE, OTHER_DEDUCTION, NET)
COMPUTED = frozenset({EMPLOYER_INSURANCE, UNION})  # the employer's own costs, computed by ERP
PROVISIONAL = frozenset({PIT})  # 2026 only: the Base's income tax is not the truth, MISA is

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
# A Salary Slip: group -> the abbreviations of `setup.SALARY_COMPONENTS` it adds up. The net pay is the slip's `net_pay`.
SLIP_GROUPS = {
	GROSS: (
		*("LTC", "PCAN", "PCNC", "PCTN", "PCNO", "PCK", "TC", "TCVG", "TCTK"),
		*("LTC_LSC", "PCAN_LSC", "HPPS"),
	),
	BONUS: ("TDT", "TDTM", "CTCN", "TRL", "THK", "TKPI", "T7", "THS"),
	EMPLOYEE_INSURANCE: vn_payroll.EMPLOYEE_INSURANCE,
	EMPLOYER_INSURANCE: tuple(abbr for abbr in vn_payroll.EMPLOYER_MEMO if abbr != UNION_LEVY),
	UNION: (UNION_LEVY,),
	PIT: ("TNCN", "TNCN10"),
	ADVANCE: ("TU", "TUT"),
	OTHER_DEDUCTION: ("TT",),
}
SLIP_GROUP_OF = {abbr: group for group, abbrs in SLIP_GROUPS.items() for abbr in abbrs}
# The groups also given per component: each fund has its own account. The others stay whole, as one component of a small
# department can be one person's bonus.
SPLIT = (EMPLOYEE_INSURANCE, EMPLOYER_INSURANCE)
SLIP_MEMO = frozenset({"TNTT"})  # the taxable income: shown on the slip, never an amount of the books


def months(month: str, through: str | None = None) -> list[str]:
	"""The months `month` to `through` (both `YYYY-MM`, inclusive) of one year from 2026 on; ValueError when a month is
	not one, or `through` is in another year or before `month`. One year only: 2026 is already in the books."""
	last = through or month
	for value in (month, last):
		calendar.month_bounds(value)
		if not (value.isascii() and value[:4] >= YEAR and value[:4] == month[:4]):
			raise ValueError("months of one year from 2026 on")
	if last < month:
		raise ValueError("through is before month")
	return [f"{month[:4]}-{number:02d}" for number in range(int(month[5:]), int(last[5:]) + 1)]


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


def slip_amounts(lines: list[tuple[str, float]], net_pay: float) -> dict[str, int]:
	"""The group amounts of one Salary Slip from its (abbreviation, amount) lines and its net pay. ValueError(reason,
	abbreviation): "unmapped" (an amount of no group), "fraction" (not whole dong) or "unbalanced" (the lines do not give
	the net pay)."""

	def dong(abbr: str, amount: float | None) -> int:
		if (amount or 0) != int(amount or 0):
			raise ValueError("fraction", abbr)
		return int(amount or 0)

	out = {NET: dong(NET, net_pay)}
	for abbr, amount in lines:
		if abbr in SLIP_MEMO:
			continue
		if group := SLIP_GROUP_OF.get(abbr):
			out[group] = out.get(group, 0) + dong(abbr, amount)
		elif amount:
			raise ValueError("unmapped", abbr)
	taken = sum(out.get(group, 0) for group in (EMPLOYEE_INSURANCE, PIT, ADVANCE, OTHER_DEDUCTION))
	if out.get(GROSS, 0) + out.get(BONUS, 0) - taken != out[NET]:
		raise ValueError("unbalanced", "")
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
	"""The totals (see `_add_up`) of Lark payslips, each (month, department, lines by (source, column)). The employer
	insurance of a payslip with no insurance salary is left out and never guessed."""
	employer: dict[str, object] = {}
	found_slips = []
	for month, department, lines in slips:
		found = amounts(lines)
		salary = lines.get(INSURANCE_SALARY) or 0
		if salary > 0:
			if month not in employer:
				employer[month] = employer_insurance_of(month)
			found[EMPLOYER_INSURANCE] = employer[month](salary)
		found_slips.append((month, department, found))
	return _add_up(found_slips, PROVISIONAL)


def slip_totals(slips: list[tuple[str, str, dict[str, int], list[tuple[str, float]]]]) -> dict:
	"""The totals (see `_add_up`) of Salary Slips, each (month, department, group amounts of `slip_amounts`, its lines). A
	row of a group of `SPLIT` also has `components`: its amount by abbreviation."""
	sums: dict[tuple[str, str, str], int] = defaultdict(int)
	for month, department, _found, lines in slips:
		for abbr, amount in lines:
			sums[month, department, abbr] += int(amount or 0)  # whole dong: `slip_amounts` checked it
	result = _add_up([slip[:3] for slip in slips], frozenset())
	for row in result["rows"]:
		if row["line_group"] in SPLIT:
			row["components"] = {
				abbr: sums[row["month"], row["department"], abbr] for abbr in SLIP_GROUPS[row["line_group"]]
			}
	return result


def _add_up(slips: list[tuple[str, str, dict[str, int]]], provisional: frozenset) -> dict:
	"""`rows`: one per month, department and group, {month, department, line_group, amount (whole dong), rows (the
	payslips that count in it), computed, provisional}; `missing`: per month and department the number of payslips with
	employee insurance and no employer insurance."""
	sums: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0])
	missing: dict[tuple[str, str], int] = defaultdict(int)
	for month, department, found in slips:
		if found.get(EMPLOYEE_INSURANCE) and EMPLOYER_INSURANCE not in found:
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
				"provisional": group in provisional,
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
