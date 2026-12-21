"""The payroll rehearsal of 2026, pure part: ERP's own figures for one closed Lark month (`VET Lark Payslip`) and the
line-by-line comparison with the Base. No Frappe: `payroll.rehearsal` reads the records and writes the results.

ERP computes the lines of its salary structures with the formula strings of the real slips
(`vn_payroll.common_formulas`) and the insurance of the month's `vn_payroll.RULES` row for `vn_payroll.PAYROLL_REGION`,
built with `vn_payroll.policy`. That row is a reference candidate, not a verified policy: nothing here authorizes
payroll, and `vn_payroll.VERIFIED_POLICIES` and the slip guards are neither read nor changed.

Inputs of a month: the Base's workdays for pay (`WORKDAYS`) and the Salary Structure Assignment in force. What ERP does
not compute is carried from the Base: overtime (the Base payslip keeps its pay, not its hours), bonuses, leave payout and
the other Base-only earnings, advances and clawbacks. Gross and net before tax therefore differ only where ERP's own
lines do. The union member fee and the income tax are reference lines, never a difference: ERP deducts no member fee
(owner decision) and the Base keeps an older tax method on purpose.
"""

import re

from vet_hrm import vn_payroll
from vet_hrm.attendance import calendar
from vet_hrm.payroll import month as rules

MONTH = re.compile(r"2026-(0[1-9]|1[0-2])")  # the months the 2026 rule rows cover
REGION = vn_payroll.PAYROLL_REGION
# A difference of up to this many dong is rounding: the Base rounds its cells its own way.
TOLERANCE = 1

# Base columns, as (source table, column) of `lark_fields.PAYSLIP_LINES`.
WORKDAYS = ("40", "4F_Công 6-Công tính lương cho NS")
GROSS = ("41", "4F_TL-Tổng lương 3 (sau Cộng khác)")
OVERTIME = ("40", "4F_LTT7-Lương OT 3 (Final)")
EMPLOYEE_INSURANCE = ("41", "4F_NLĐ4-TỔNG (10.5%)")
UNION_FEE = ("41", "4F_CĐ2-Đoàn phí (1%)")
ADVANCE = ("41", "4M_TRỪ-Ứng lương/thưởng")
CLAWBACK_LINE = "TT"  # ERP's clawback component against the Base's column
ADVANCE_LINE = "TU"  # ERP's advance components `TU` and `TUT` against the Base's one column
CLAWBACK = ("41", "4M_Truy thu (nếu có)")
SPLIT = "39.5"  # the source of the parts of a month split between two salary rows
SPLIT_DAYS = "4F_CTL-Công tính lương cho NS"  # the workdays of one part
# ERP earning of the structures -> the Base column of the same line.
EARNINGS = {
	"LTC": ("40", "4F_LTT2-Lương gross (B40)"),
	"PCAN": ("40", "4F_LTT2-PC Ăn trưa 3 (Final)"),
	"PCNC": ("40", "4F_LTT3-Nuôi con nhỏ 3 (Final)"),
	"PCTN": ("40", "4F_LTT4-Trách nhiệm 3 (Final)"),
	"PCNO": ("40", "4F_LTT6-Nhà ở"),
	"PCK": ("40", "4F_MT2-Phụ cấp khác"),
}
# Salary Structure Assignment fields the formulas read.
SSA_VALUES = (
	"base",
	"custom_vn_si_base",
	"custom_vn_lunch",
	"custom_vn_childcare",
	"custom_vn_housing",
	"custom_vn_other_allowance",
	"custom_vn_responsibility",
	"custom_vn_full_cong",
)
# Comparison lines that are not a component.
GROSS_LINE, INSURANCE_LINE, UNION_LINE, NET_LINE = "GROSS", "BH_NLD", "DOAN_PHI", "NET_BEFORE_PIT"
CARRIED = "CARRIED"  # the Base-only taxable earnings, an additional earning of the rehearsal
# Notes of the reference lines (shown to HR), never counted as a difference.
NOTE_OVERTIME = "Lark không lưu giờ tăng ca: ERP không tính lại, dùng số của Lark"
NOTE_PART = "Lark chỉ có tổng bảo hiểm người lao động (dòng BH_NLD)"
NOTE_EMPLOYER = "Phiếu lương Lark không có dòng này"
NOTE_UNION = "ERP không trừ đoàn phí"
NOTE_TAX = "Chỉ để tham khảo: Lark tính thuế theo cách cũ"


def split_month(lines: dict) -> bool:
	"""Whether the Base paid the month in two parts with workdays each. The Base also writes a part of 0 workdays for
	the old salary row when the new one starts on the 1st: that month has one salary row and is rehearsed."""
	return (
		sum(
			1
			for (source, name), value in lines.items()
			if source.startswith(SPLIT) and name == SPLIT_DAYS and value
		)
		> 1
	)


def regime_of(structure: str) -> str | None:
	"""The regime of a VET salary structure, or None for any other structure."""
	return next(
		(regime for regime, (label, _) in vn_payroll.STRUCTURES.items() if structure.startswith(f"{label} ")),
		None,
	)


def stage_in_month(regime: str, current: str | None) -> str | None:
	"""The stage of a month whose salary row has `regime`. The pay import keeps per row only the regime of its stage (the
	structure), so the employee's current stage is used only when it has that regime; otherwise official staff ("CT")
	for the progressive regime and no stage (no day deduction, not official) for the 10 % one. shortcut: a past
	part-time or intern month of someone now in another stage loses its standard-day deduction; keep the stage code on
	the assignment at import to fix it."""
	if vn_payroll.regime_of_stage(current) == regime:
		return current
	return "CT" if regime == "progressive" else None


def contribution_formula(abbr: str, entry: dict, region: int = REGION) -> str:
	"""The insurance formula of a real slip (`vn_payroll._contribution_formula`), with the caps and rates of `entry`."""
	cap = entry["caps"][region][vn_payroll.CAP_OF[abbr]]
	return (
		f"floor(min(custom_vn_si_base, {cap}) * {entry['rates'][abbr]:g} + 0.5) if custom_vn_insured else 0"
	)


def erp_amounts(
	month: str,
	regime: str,
	assignment: dict,
	stage: str | None,
	workdays: float,
	joiner: bool,
	employee: dict,
	carried: dict,
) -> dict:
	"""ERP's amounts of one month by abbr, evaluated in the order hrms evaluates a slip. `employee` holds
	`custom_vn_dependants` and `custom_vn_pit_commitment`; `carried` the additional earnings by abbr."""
	_start, end = calendar.month_bounds(month)
	fields = rules.slip_fields(
		month,
		calendar.standard_days(month),
		stage,
		workdays,
		bool(assignment.get("custom_vn_full_cong")),
		workdays if joiner else 0,  # a joiner works every paid day of the month on the new row
		joiner,
	)
	entry = vn_payroll.policy(vn_payroll.rules_on(end)["from"], end, (REGION,))
	f = {
		**vn_payroll.common_formulas(end),
		**{abbr: contribution_formula(abbr, entry) for abbr in vn_payroll.CAP_OF},
	}
	data = {name: 0 for name in vn_payroll._names(f)} | assignment | fields | employee | carried
	out = {}
	# Same restricted eval as `vn_payroll.evaluate`: only formula strings of this app run; values are data.
	for abbr in vn_payroll.EARNINGS:
		data[abbr] = out[abbr] = eval(f[abbr], vn_payroll._GLOBALS, data)
	data["gross_pay"] = sum(out.values()) + sum(carried.values())
	for abbr in vn_payroll.STRUCTURES[regime][1]:
		data[abbr] = out[abbr] = eval(f[abbr], vn_payroll._GLOBALS, data)
	return out


def line(name: str, lark_line: str, lark: float | None, erp: float | None, note: str | None = None) -> dict:
	"""One comparison row; a row with a note is a reference and never differs."""
	difference = None if lark is None or erp is None else erp - lark
	return {
		"line": name,
		"lark_line": lark_line,
		"lark_value": lark,
		"erp_value": erp,
		"difference": difference,
		"differs": int(note is None and difference is not None and abs(difference) > TOLERANCE),
		"note": note,
	}


def rehearse(
	month: str,
	lark: dict,
	assignment: dict,
	regime: str,
	stage: str | None,
	joiner: bool,
	employee: dict,
) -> list[dict]:
	"""The comparison rows of one employee and month. `lark` maps (source, column) to the Base's value (an empty cell is
	absent and reads as 0); `assignment` holds `SSA_VALUES`."""

	def base(column: tuple[str, str]) -> float:
		return lark.get(column) or 0.0

	overtime = base(OVERTIME)
	carried = base(GROSS) - overtime - sum(base(column) for column in EARNINGS.values())
	# Overtime as the exempt component `TC`: the Base does not say which part is above the legal limits.
	erp = erp_amounts(
		month, regime, assignment, stage, base(WORKDAYS), joiner, employee, {"TC": overtime, CARRIED: carried}
	)
	gross = sum(erp[abbr] for abbr in vn_payroll.EARNINGS) + overtime + carried
	insurance = sum(erp[abbr] for abbr in vn_payroll.EMPLOYEE_INSURANCE)
	deducted = base(ADVANCE) + base(CLAWBACK)
	tax = "TNCN" if regime == "progressive" else "TNCN10"
	return [
		*(line(abbr, column[1], base(column), erp[abbr]) for abbr, column in EARNINGS.items()),
		line("TC", OVERTIME[1], overtime, None, NOTE_OVERTIME),
		line(GROSS_LINE, GROSS[1], base(GROSS), gross),
		line(INSURANCE_LINE, EMPLOYEE_INSURANCE[1], base(EMPLOYEE_INSURANCE), insurance),
		*(line(abbr, "", None, erp[abbr], NOTE_PART) for abbr in vn_payroll.EMPLOYEE_INSURANCE),
		*(line(abbr, "", None, erp[abbr], NOTE_EMPLOYER) for abbr in vn_payroll.EMPLOYER_MEMO),
		line(UNION_LINE, UNION_FEE[1], base(UNION_FEE), 0, NOTE_UNION),
		line(NET_LINE, "", base(GROSS) - base(EMPLOYEE_INSURANCE) - deducted, gross - insurance - deducted),
		line(tax, "", None, erp[tax], NOTE_TAX),
	]


def compare_slip(lark: dict, erp: dict, gross_pay: float) -> list[dict]:
	"""The comparison rows of a slip of the 2026 parallel run (`payroll.parallel`) with the Base's month. `erp` maps abbr to
	the slip's amount (earnings and deductions added up); `gross_pay` is the slip's. Unlike `rehearse`, nothing is carried
	from the Base: overtime, advances and the other earnings are ERP's own records, so a bonus or a clawback the Base paid
	and ERP does not hold shows as a difference. The tax and the employer lines are references and never compared."""

	def base(column: tuple[str, str]) -> float:
		return lark.get(column) or 0.0

	overtime = erp.get("TC", 0) + erp.get("TCVG", 0)
	advance = erp.get("TU", 0) + erp.get("TUT", 0)
	insurance = sum(erp.get(abbr, 0) for abbr in vn_payroll.EMPLOYEE_INSURANCE)
	return [
		*(line(abbr, column[1], base(column), erp.get(abbr, 0)) for abbr, column in EARNINGS.items()),
		line("TC", OVERTIME[1], base(OVERTIME), overtime),
		line(GROSS_LINE, GROSS[1], base(GROSS), gross_pay),
		line(INSURANCE_LINE, EMPLOYEE_INSURANCE[1], base(EMPLOYEE_INSURANCE), insurance),
		line(ADVANCE_LINE, ADVANCE[1], base(ADVANCE), advance),
		line(CLAWBACK_LINE, CLAWBACK[1], base(CLAWBACK), erp.get(CLAWBACK_LINE, 0)),
		line(
			NET_LINE,
			"",
			base(GROSS) - base(EMPLOYEE_INSURANCE) - base(ADVANCE) - base(CLAWBACK),
			gross_pay - insurance - advance - erp.get(CLAWBACK_LINE, 0),
		),
	]
