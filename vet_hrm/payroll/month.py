"""The rules of one payroll month run (`VET Payroll Month`): its statuses and the moves between them, the refusal of a month
no reviewed policy covers, and the slip fields the run sets before a Salary Slip is inserted. Pure, no Frappe."""

from vet_hrm import vn_payroll
from vet_hrm.attendance import calendar

DRAFT, LOCKED, INPUTS, DRAFTED, PUBLISHED, CONFIRMED, PAID, CLOSED = (
	"Draft",
	"Công locked",
	"Inputs ready",
	"Slips drafted",
	"Published",
	"Confirmed",
	"Paid",
	"Closed",
)
STATUSES = (DRAFT, LOCKED, INPUTS, DRAFTED, PUBLISHED, CONFIRMED, PAID, CLOSED)
# status -> the statuses it may move to. Back to INPUTS discards the draft slips (never after a slip is submitted).
MOVES = {
	DRAFT: (LOCKED,),
	LOCKED: (INPUTS,),
	INPUTS: (DRAFTED,),
	DRAFTED: (PUBLISHED, INPUTS),
	PUBLISHED: (CONFIRMED, INPUTS),
	CONFIRMED: (PAID, INPUTS),
	PAID: (CLOSED,),
	CLOSED: (),
}

# Components whose Additional Salary rows the run owns: it replaces them every time it prepares the inputs. Every other
# component (bonuses, one-offs, clawback, ...) is entered by HR and is left alone.
OVERTIME_WITHIN, OVERTIME_OVER, ADVANCE_SALARY, ADVANCE_BONUS = "TC", "TCVG", "TU", "TUT"
# Set on a month by a payroll step, never by a form: an object nobody can send in a request.
RUN_TOKEN = object()

OWNED_COMPONENTS = (OVERTIME_WITHIN, OVERTIME_OVER, ADVANCE_SALARY, ADVANCE_BONUS)
# The kind of a `VET Salary Advance` -> the component that takes it back from the slip.
ADVANCE_KINDS = {"Ứng lương": ADVANCE_SALARY, "Ứng thưởng": ADVANCE_BONUS}


def can_move(current: str, wanted: str) -> bool:
	return wanted in MOVES.get(current, ())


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
) -> dict:
	"""The `payroll.fields.SLIP_FIELDS` values of one slip: the month's standard days, the position's (stage deduction), the
	paid days from the month's workday total, and the insurance flag by the 14-day rule (official staff only)."""
	standard = vn_payroll.standard_days(month_days, stage_code)
	paid = vn_payroll.paid_days(month_total, standard, full_cong)
	insured = vn_payroll.insured(
		vn_payroll.is_official(stage_code), paid, standard, new_ls_days=new_ls_days, joiner=joiner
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
