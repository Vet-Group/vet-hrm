"""The rules of one payroll month run (`VET Payroll Month`): its statuses and the moves between them, the refusal of a month
no reviewed policy covers, and the slip fields the run sets before a Salary Slip is inserted. Pure, no Frappe."""

from vet_hrm import vn_payroll
from vet_hrm.attendance import calendar

DRAFT, LOCKED, INPUTS, DRAFTED, PUBLISHED, CONFIRMED, PAID, CLOSED, LARK_CLOSED = (
	"Draft",
	"Công locked",
	"Inputs ready",
	"Slips drafted",
	"Published",
	"Confirmed",
	"Paid",
	"Closed",
	"Closed by Lark",
)
STATUSES = (DRAFT, LOCKED, INPUTS, DRAFTED, PUBLISHED, CONFIRMED, PAID, CLOSED, LARK_CLOSED)
# status -> the statuses it may move to. Back to INPUTS discards the draft slips (never after a slip is submitted).
# A month of 2026 (`is_past`) goes from INPUTS straight to LARK_CLOSED: its slips are submitted at once, paid through
# Lark, and it moves back to LOCKED only when the run cancels its slips to make them again.
MOVES = {
	DRAFT: (LOCKED,),
	LOCKED: (INPUTS,),
	INPUTS: (DRAFTED, LARK_CLOSED),
	DRAFTED: (PUBLISHED, INPUTS),
	PUBLISHED: (CONFIRMED, INPUTS),
	CONFIRMED: (PAID, INPUTS),
	PAID: (CLOSED,),
	CLOSED: (),
	LARK_CLOSED: (LOCKED,),
}

# Components whose Additional Salary rows the run owns: it replaces them every time it prepares the inputs. Every other
# component (bonuses, one-offs, clawback, ...) is entered by HR and is left alone.
OVERTIME_WITHIN, OVERTIME_OVER, ADVANCE_SALARY, ADVANCE_BONUS = "TC", "TCVG", "TU", "TUT"
# A month with a salary change: the days paid on the older rows (`payroll.split`); designer overtime (piece rates, taxable).
OLD_SALARY, OLD_LUNCH, DESIGN_OVERTIME = "LTC_LSC", "PCAN_LSC", "TCTK"
# Sunday business-trip credit, paid in money (the Base does not count it as a workday).
SUNDAY_TRIP = "CTCN"
# Set on a month by a payroll step, never by a form: an object nobody can send in a request.
RUN_TOKEN = object()

OWNED_COMPONENTS = (
	OVERTIME_WITHIN,
	OVERTIME_OVER,
	ADVANCE_SALARY,
	ADVANCE_BONUS,
	OLD_SALARY,
	OLD_LUNCH,
	DESIGN_OVERTIME,
	SUNDAY_TRIP,
)


def owned_components(parallel: bool) -> tuple:
	"""The 2026 parallel run keeps the older lines (the part of a salary change, designer overtime) as HR's own rows."""
	return OWNED_COMPONENTS[:4] if parallel else OWNED_COMPONENTS


# HR's forced insurance of one employee and one month (`VET Payroll Month.insurance_overrides`): no row is "automatic".
INSURANCE_ON, INSURANCE_OFF = "Ép có", "Ép không"
# The statuses in which the overrides may change: the slips are drafted from them.
OVERRIDES_OPEN = (DRAFT, LOCKED, INPUTS)
# The problems only the inputs step finds: the later reports keep them.
INPUT_PROBLEMS = (
	"overtime_without_slip",
	"design_overtime_without_slip",
	"design_overtime_without_price",
	"sunday_trip_without_slip",
	"request_outside_employment",
	"advance_without_slip",
)
# The kind of a `VET Salary Advance` -> the component that takes it back from the slip.
ADVANCE_KINDS = {"Ứng lương": ADVANCE_SALARY, "Ứng thưởng": ADVANCE_BONUS}


def insurance_flags(rows) -> dict[str, bool]:
	"""employee -> forced insurance, from (employee, mode) pairs; an employee with no row follows the rules."""
	return {employee: mode == INSURANCE_ON for employee, mode in rows}


def can_move(current: str, wanted: str) -> bool:
	return wanted in MOVES.get(current, ())


def is_past(month: str) -> bool:
	"""Whether the whole month lies in a 2026 policy (`vn_payroll.PAST_POLICIES`): it runs only as the parallel run."""
	start, end = calendar.month_bounds(month)
	return vn_payroll.is_past(start) and vn_payroll.is_past(end)


def past_skips(people: list, start, split: list) -> tuple[set, dict]:
	"""The employees of a month of 2026 that get no slip: those with a second salary row inside the month (the Base
	pays them in two parts) and the joiners whose workday record holds no day rows (a month copied from the Base has
	only its total), whose days from the start of the row would count 0. `people` are (employee, row start, has day
	rows). Returns the ids and the problems to list."""
	skipped = set(split)
	bare = sorted(e for e, row_from, rows in people if row_from > start and not rows and e not in skipped)
	return skipped | set(bare), ({"joiner_without_day_rows": bare} if bare else {})


def held_cycles(cycles: list, start, end) -> tuple[list, bool]:
	"""The cycles of a Salary Withholding that still hold pay of the month from `start` to `end`, and whether one of them
	also has days outside it: hrms releases a cycle whole, so releasing that one would pay the other month too."""
	held = [
		cycle
		for cycle in cycles
		if not cycle.is_salary_released and cycle.from_date <= end and cycle.to_date >= start
	]
	return held, any(cycle.from_date < start or cycle.to_date > end for cycle in held)


def month_slips(company: str, month: str) -> dict:
	"""The filters of the slips of a company's month, of any status. The flag keeps a month of 2026 to the slips of the
	parallel run, and a later month to the others."""
	return {
		"company": company,
		"custom_vn_payroll_month": month,
		"custom_vn_paid_via_lark": int(is_past(month)),
	}


def require_verified(month: str, region: int = vn_payroll.PAYROLL_REGION) -> None:
	"""Raises `UnverifiedPayrollPolicy` (a message without any pay value) unless a reviewed policy covers the whole month for
	the region. The month is checked on its first and its last day, and both must lie in one policy."""
	start, end = calendar.month_bounds(month)
	try:
		policy = vn_payroll.require_policy(start, region)
		if end > policy["through"]:
			raise vn_payroll.UnverifiedPayrollPolicy("The month crosses the end of the reviewed policy.")
		vn_payroll.require_policy(end, region)
	except vn_payroll.UnverifiedPayrollPolicy as refusal:
		raise vn_payroll.UnverifiedPayrollPolicy(
			f"Payroll for {month} (region {region}) cannot run: {refusal} Only months with a reviewed payroll policy run."
		) from None


def slip_fields(
	month: str,
	month_days: float,
	stage_code: str | None,
	month_total: float,
	full_cong: bool,
	new_ls_days: float = 0,
	joiner: bool = False,
	hr_flag: bool | None = None,
	split: tuple[float, float] | None = None,
) -> dict:
	"""The `payroll.fields.SLIP_FIELDS` values of one slip: the month's standard days, the position's (stage deduction), the
	paid days from the month's workday total, and the insurance flag by HR's override, else the 14-day rule (official
	staff only). A month with a salary change gives `split`, the days paid on the older rows and on the newest: the slip
	pays the newest, the insurance rule counts both."""
	standard = vn_payroll.standard_days(month_days, stage_code)
	paid_all = vn_payroll.paid_days(month_total, standard, full_cong) if split is None else sum(split)
	paid = paid_all if split is None else split[1]
	insured = vn_payroll.insured(
		vn_payroll.is_official(stage_code),
		paid_all,
		standard,
		new_ls_days=new_ls_days,
		hr_flag=hr_flag,
		joiner=joiner,
	)
	return {
		"custom_vn_payroll_region": vn_payroll.PAYROLL_REGION,
		"custom_vn_payroll_month": month,
		"custom_vn_month_days": month_days,
		"custom_vn_standard_days": standard,
		"custom_vn_paid_days": paid,
		"custom_vn_new_ls_days": new_ls_days,
		"custom_vn_insured": int(insured),
	}
