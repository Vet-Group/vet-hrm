"""Vietnamese payroll rules besides the income tax of `vn_pit`: compulsory insurance with dated rates and caps, the
standard and paid days of a month, the 14-day insurance rule, and the salary component formulas of the VET salary
structures.

Pure rules, no Frappe. Same pattern as `vn_pit`: rule changes come in as a new dated entry, never an edit of an old
one, and a new entry needs a patch that updates the components and adds the structures of the new rule period.

Every legal figure names its source. A figure read only in a secondary source (or not known yet) is marked
`TODO-verify`: check it in the signed text before it changes real pay.
"""

import ast
import contextlib
import contextvars
import math
from datetime import date

from vet_hrm import vn_pit

# Shares of the insurance salary (primary sources, read 2026-12-19; the source of each is in `RATE_SOURCE`). Union member
# fee: not deducted (owner decision).
_EMPLOYEE_RATES = {
	"BHXH": 0.08,  # pension and survivor fund
	"BHYT": 0.015,  # 1/3 of 4.5 %
	"BHTN": 0.01,
}
# Employer shares: shown on the slip as memo lines, out of the totals and the ledger.
_EMPLOYER_RATES = {
	"BHXH_DN": 0.17,  # 3 % sickness and maternity + 14 % pension and survivor
	"BHTNLD_DN": 0.005,  # occupational accident fund, normal rate; 0.3 % in 2027, see `_EMPLOYER_RATES_2027`
	"BHYT_DN": 0.03,  # 2/3 of 4.5 %
	"BHTN_DN": 0.01,
	"KPCD_DN": 0.02,  # trade union levy
}
RATE_SOURCE = {
	"BHXH": "Law 41/2024/QH15 Article 33 clause 1 point a, from 2025-07-01",
	"BHYT": "Decree 188/2025/ND-CP Article 6 clause 1 point a, from 2025-07-01",
	"BHTN": "Law 74/2025/QH15 Article 33 clause 1 point a (ceiling) and Decree 374/2025/ND-CP Article 4 clause 1, from 2026-01-01",
	"BHXH_DN": "Law 41/2024/QH15 Article 34 clause 1",
	"BHTNLD_DN": "Decree 58/2020/ND-CP Article 4 clause 1 point a as amended by Decree 158/2025/ND-CP (consolidated 5/VBHN-BNV); 0.3 % from 2027-02-01 through 2027-12-31: Decree 424/2026/ND-CP Article 3 clause 1 points a and b, Article 8 clause 1",
	"BHYT_DN": "Decree 188/2025/ND-CP Article 6 clause 1 point a",
	"BHTN_DN": "Decree 374/2025/ND-CP Article 4 clause 2 (Law 74/2025/QH15 Article 33 clause 1 point b)",
	"KPCD_DN": "Law 50/2024/QH15 Article 29 clause 1 point b, kept by Law 97/2025/QH15",
}
# Decree 424/2026/ND-CP Article 3 clause 1 points a and b, Article 8 clause 1: 0.3 % from 2027-02-01 through 2027-12-31,
# 0.5 % again from 2028-01-01. The 0 % rate of newly founded businesses does not apply to an existing company.
_EMPLOYER_RATES_2027 = {**_EMPLOYER_RATES, "BHTNLD_DN": 0.003}
# The cap each contribution is taken on (fund of the cap below).
CAP_OF = {
	"BHXH": "BHXH",
	"BHYT": "BHYT",
	"BHTN": "BHTN",
	"BHXH_DN": "BHXH",
	"BHTNLD_DN": "BHXH",
	"BHYT_DN": "BHYT",
	"BHTN_DN": "BHTN",
	"KPCD_DN": "BHXH",
}
# Caps as multiples of a dated figure: social insurance 20 x the reference level, which is the base salary while a base
# salary exists; health insurance 20 x the reference level; unemployment 20 x the regional minimum wage.
SI_CAP_MULTIPLE = 20
HI_CAP_MULTIPLE = 20
UI_CAP_MULTIPLE = 20
CAP_SOURCE = {
	"BHXH": "Law 41/2024/QH15 Article 31 clause 1 point đ and Article 141 clause 13",
	"BHYT": "Law on Health Insurance Article 14 clause 5 as amended by Law 51/2024/QH15 Article 1 clause 12; the reference level follows the base salary, Law 51/2024/QH15 Article 3 clause 5 point b",
	"BHTN": "Law 74/2025/QH15 Article 34 clause 2",
}

# The payroll region of every slip and structure unless one is set explicitly; the one value to change.
# Provisional region II, accounting to confirm (owner decision 2026-12-18): the only workplace is in Nha Trang,
# Khanh Hoa, region II under Decree 293/2025 Annex item 24, and the owner wants the lowest lawful contribution.
# Region II is still the Nha Trang annex item under Decree 399/2026/ND-CP from 2027-01-01. A slip whose region is
# cleared still refuses.
PAYROLL_REGION = 2


class UnverifiedPayrollPolicy(ValueError):
	"""No reviewed payroll policy covers the period and region; safe to display without pay values."""


# Whether the 2026 policies (`PAST_POLICIES`) count. Only `past_policies()` turns it on, in the code of the 2026 parallel
# run, so no request, form or job of another kind reaches them.
_PAST = contextvars.ContextVar("vn_payroll_past", default=False)


@contextlib.contextmanager
def past_policies():
	"""Inside the block the months of 2026 have a policy (`PAST_POLICIES`): the parallel run of 2026 beside the Base."""
	token = _PAST.set(True)
	try:
		yield
	finally:
		_PAST.reset(token)


def is_past(day: date) -> bool:
	"""Whether `day` lies in a 2026 policy: a month before ERP's books open, which runs only in the parallel mode."""
	return any(entry["from"] <= day <= entry["through"] for entry in PAST_POLICIES)


def require_policy(day: date, region: int | None) -> dict:
	if type(region) is not int or region not in (1, 2, 3, 4):
		raise UnverifiedPayrollPolicy("Payroll region requires explicit review.")
	for entry in (*VERIFIED_POLICIES, *PAST_POLICIES) if _PAST.get() else VERIFIED_POLICIES:
		if entry["from"] <= day <= entry["through"] and region in entry["caps"]:
			if (
				not CAP_OF.keys() <= entry["rates"].keys()
				or not {*CAP_OF.values()} <= entry["caps"][region].keys()
			):
				raise UnverifiedPayrollPolicy("Payroll statutory policy is incomplete.")
			return entry
	raise UnverifiedPayrollPolicy("Payroll statutory policy is not verified for this period and region.")


# Reference candidates only: these rows never authorize payroll or generate live formulas. `source` names where the base
# salary and the regional minimum wages of the row come from (the rates and caps: `RATE_SOURCE`, `CAP_SOURCE`).
RULES = (
	{
		"from": date(2026, 1, 1),
		"source": "Decree 73/2024/ND-CP Article 3 clause 2 (base salary, 2024-07-01 to 2026-06-30); Decree 293/2025/ND-CP Article 3 clause 1, from 2026-01-01 (Article 5) (regional minimum)",
		"base_salary": 2_340_000,
		"regional_minimum": {1: 5_310_000, 2: 4_730_000, 3: 4_140_000, 4: 3_700_000},
		"employee": _EMPLOYEE_RATES,
		"employer": _EMPLOYER_RATES,
	},
	{
		"from": date(2026, 7, 1),
		"source": "Decree 161/2026/ND-CP Article 3 clause 2, from 2026-07-01 (base salary); Decree 293/2025/ND-CP Article 3 clause 1 (regional minimum)",
		"base_salary": 2_530_000,
		"regional_minimum": {1: 5_310_000, 2: 4_730_000, 3: 4_140_000, 4: 3_700_000},
		"employee": _EMPLOYEE_RATES,
		"employer": _EMPLOYER_RATES,
	},
	{
		"from": date(2027, 1, 1),
		"source": "Decree 161/2026/ND-CP Article 3 clause 2 stays in force: no later base salary decree found on 2026-12-19; Decree 399/2026/ND-CP Article 3.1 (primary), dated 2026-11-02, from 2027-01-01, replaces Decree 293/2025 Article 5 (regional minimum); Nha Trang, Khanh Hoa, stays region II under its annex item 24",
		"base_salary": 2_530_000,
		"regional_minimum": {1: 5_700_000, 2: 5_080_000, 3: 4_450_000, 4: 4_040_000},
		"employee": _EMPLOYEE_RATES,
		"employer": _EMPLOYER_RATES,
	},
	{
		# Occupational accident fund 0.3 % (`_EMPLOYER_RATES_2027`); the other figures are those of 2027-01-01.
		"from": date(2027, 2, 1),
		"source": "Decree 161/2026/ND-CP Article 3 clause 2 stays in force: no later base salary decree found on 2026-12-22 (base salary); Decree 399/2026/ND-CP Article 3.1 (regional minimum); Decree 424/2026/ND-CP Article 3 clause 1 points a and b (occupational accident fund 0.3 %)",
		"base_salary": 2_530_000,
		"regional_minimum": {1: 5_700_000, 2: 5_080_000, 3: 4_450_000, 4: 4_040_000},
		"employee": _EMPLOYEE_RATES,
		"employer": _EMPLOYER_RATES_2027,
	},
	{
		# Occupational accident fund back to 0.5 %.
		"from": date(2028, 1, 1),
		"source": "TODO-verify: the 2028 base salary and minimum wages are not known, so no region has a minimum wage and no policy can be built for this period yet; Decree 424/2026/ND-CP Article 8 clause 1 (occupational accident fund back to 0.5 %)",
		"base_salary": 2_530_000,
		"regional_minimum": {},
		"employee": _EMPLOYEE_RATES,
		"employer": _EMPLOYER_RATES,
	},
)


def policy(rule_from: date, through: date, regions: tuple[int, ...]) -> dict:
	"""The policy of the `RULES` row starting `rule_from`, valid through `through`, for `regions`: the rates and the
	caps from the row's dated figures and the cap multiples, so a reviewed policy is a call and never typed figures."""
	rule = next(r for r in RULES if r["from"] == rule_from)
	if through < rule_from or any(rule_from < r["from"] <= through for r in RULES):
		raise ValueError(
			f"policy {rule_from} to {through} is empty or spans a rule change; one policy per rule period"
		)
	return {
		"from": rule_from,
		"through": through,
		"rates": {**rule["employee"], **rule["employer"]},
		"caps": {
			region: {
				"BHXH": SI_CAP_MULTIPLE * rule["base_salary"],
				"BHYT": HI_CAP_MULTIPLE * rule["base_salary"],
				"BHTN": UI_CAP_MULTIPLE * rule["regional_minimum"][region],
			}
			for region in regions
		},
	}


# Add a bounded, source-reviewed policy only after every required statutory input and the resident/contract and
# uniform requirements are resolved; never promote a candidate just to unblock pay. An entry is a `policy(...)` call,
# so its figures are the labelled ones above. Verified: January 2027 and February-March 2027, region II (primary
# sources read 2026-12-19 and 2026-12-22). One policy covers February and March because no figure changes on
# 2027-03-01: Law 52/2026/QH16 Article 6 clause 1 and Law 53/2026/QH16 Article 2 clause 1 take effect that day, yet
# neither touches a contribution rate, a cap, the base salary, the minimum wage or the income tax. Law 53 Article 1
# clause 11 (Article 34 clause 3 of Law 41/2024/QH15) lets an employer agree to insure an employee who was unpaid for
# 14 or more working days of a month; the slip keeps the default of `insured` (no insurance) and has no input for such
# an agreement. April 2027 onward is not promoted.
VERIFIED_POLICIES = (
	policy(date(2027, 1, 1), date(2027, 1, 31), (2,)),
	policy(date(2027, 2, 1), date(2027, 3, 31), (2,)),
)
# 2026 beside the Base (owner decision 2026-12-21): the rule rows above are in force by law (sources on each row), and the
# slips of these months are drafts that post nothing. They count only inside `past_policies()`. One policy per rule
# period; the first period has no cash lunch exemption cap (`vn_pit.RULES`, TODO-verify), so no lunch is exempt in it.
PAST_POLICIES = (
	policy(date(2026, 1, 1), date(2026, 6, 30), (2,)),
	policy(date(2026, 7, 1), date(2026, 12, 31), (2,)),
)

# What stands behind each list of policies, for the screen of the statutory rules.
POLICY_SOURCE = {
	"verified": "Primary sources read 2026-12-19 (January 2027) and 2026-12-22 (February and March 2027), region II",
	"past": "The rule rows in force by law (owner decision 2026-12-21): the 2026 parallel run beside the Base",
}

# Stage of an Employment Type (`custom_vn_stage_code`, from the Base stage table): days taken off the month's standard
# days, and whether the stage is official staff. Company rules of the Base, not law.
STAGES = {
	"PT": (4, False),  # part-time
	"TTS": (2, False),  # intern
	"HV": (0, False),  # apprentice
	"TV": (0, False),  # probation
	"CT": (0, True),  # official
	"DV": (0, False),  # service contract
}
# Unworked standard days from which a month carries no insurance (the Base rule, after the social insurance law).
UNINSURED_FROM_DAYS = 14

# Earnings of the structures, read from the Salary Structure Assignment and the slip fields of `payroll.fields`.
EARNINGS = ("LTC", "PCAN", "PCNC", "PCTN", "PCNO", "PCK")
EMPLOYEE_INSURANCE = tuple(_EMPLOYEE_RATES)
EMPLOYER_MEMO = tuple(_EMPLOYER_RATES)
# regime -> (structure label, deductions in evaluation order: insurance before the taxable income, before the tax)
STRUCTURES = {
	"progressive": ("VET Chinh thuc", (*EMPLOYEE_INSURANCE, "TNTT", "TNCN", *EMPLOYER_MEMO)),
	"flat10": ("VET Khong HD 10%", (*EMPLOYEE_INSURANCE, "TNCN10", *EMPLOYER_MEMO)),
}

# What hrms gives a formula, of the names our formulas use. `evaluate` runs only this module's own formula strings.
_GLOBALS = {"__builtins__": {}, "floor": math.floor, "min": min, "max": max}


def rules_on(day: date) -> dict:
	"""The insurance rules in force on `day` (the end date of the salary period)."""
	found = [r for r in RULES if r["from"] <= day]
	if not found:
		raise ValueError(f"no insurance rules before {RULES[0]['from']}")
	return max(found, key=lambda r: r["from"])


def period_start(day: date) -> date:
	"""Start of the rule period of `day`: the latest change of the insurance or the income tax rules."""
	vn_pit.rules_on(day)  # raises before the first tax rules
	return max(rules_on(day)["from"], vn_pit.rules_on(day)["from"])


def latest() -> date:
	return max(RULES[-1]["from"], vn_pit.latest())


def caps(day: date, region: int | None = None) -> dict:
	return require_policy(day, region)["caps"][region]


def rates(day: date, region: int | None = None) -> dict:
	return require_policy(day, region)["rates"]


def contribution(si_base: float, abbr: str, day: date, region: int | None = None) -> int:
	"""One reviewed fund's contribution, capped and rounded to the dong per fund."""
	return vn_pit.half_up(min(si_base, caps(day, region)[CAP_OF[abbr]]) * rates(day, region)[abbr])


def standard_days(month_days: float, stage_code: str | None) -> float:
	"""The standard days of a position: the month's standard days less the stage deduction."""
	return month_days - STAGES.get(stage_code or "", (0, False))[0]


def is_official(stage_code: str | None) -> bool:
	return STAGES.get(stage_code or "", (0, False))[1]


def regime_of_stage(stage_code: str | None) -> str:
	"""Official staff: insurance and progressive tax; every other stage: 10 % withholding (as the Base)."""
	return "progressive" if is_official(stage_code) else "flat10"


def paid_days(month_total: float, standard: float, full_cong: bool) -> float:
	"""Days paid: the month's workdays up to the standard days, or the standard days for a "full công" salary row."""
	return standard if full_cong else min(month_total, standard)


def insured(
	official: bool,
	paid: float,
	standard: float,
	new_ls_days: float = 0,
	hr_flag: bool | None = None,
	joiner: bool = False,
) -> bool:
	"""Whether the month carries insurance: HR's flag wins (True opts in, False opts out); otherwise official staff
	only, and not when 14 or more standard days are unpaid (for a joiner, whose first salary row starts in the month,
	counted on the days of that row; a later row, such as a raise, does not shorten the month)."""
	if hr_flag is not None:
		return hr_flag
	if not official:
		return False
	limit = standard - UNINSURED_FROM_DAYS
	if joiner and 0 < new_ls_days <= limit:
		return False
	return paid > limit


def structure_name(regime: str, day: date, company_abbr: str, region: int) -> str:
	"""The salary structure of a regime for the rule period of `day`, one per company."""
	return f"{STRUCTURES[regime][0]} {period_start(day):%Y-%m} R{region} - {company_abbr}"


def _contribution_formula(abbr: str, day: date, region: int) -> str:
	cap = caps(day, region)[CAP_OF[abbr]]
	return f"floor(min(custom_vn_si_base, {cap}) * {rates(day, region)[abbr]:g} + 0.5) if custom_vn_insured else 0"


def formulas(day: date, region: int | None = None) -> dict:
	require_policy(day, region)
	return {
		**common_formulas(day),
		**{abbr: _contribution_formula(abbr, day, region) for abbr in (*EMPLOYEE_INSURANCE, *EMPLOYER_MEMO)},
	}


def common_formulas(day: date) -> dict:
	"""abbr -> Salary Component formula for the rule period of `day`. Every division is guarded, so a slip made
	without the `payroll.fields` slip fields (all 0) gives 0 instead of failing the whole batch."""
	return {
		# Salary by workdays (Base 40: gross / standard days of the position x paid days).
		"LTC": "floor(base * custom_vn_paid_days / custom_vn_standard_days + 0.5) if custom_vn_standard_days else 0",
		# Lunch over the month's standard days (Base 40 rule).
		"PCAN": "floor(custom_vn_lunch * custom_vn_paid_days / custom_vn_month_days + 0.5) if custom_vn_month_days else 0",
		"PCNC": "custom_vn_childcare",
		"PCTN": "custom_vn_responsibility",
		"PCNO": "custom_vn_housing if custom_vn_paid_days else 0",
		"PCK": "custom_vn_other_allowance if custom_vn_paid_days else 0",
		"TNTT": vn_pit.taxable_formula(day),
		"TNCN": vn_pit.pit_formula(day),
		"TNCN10": vn_pit.withholding_formula(),
	}


def evaluate(
	regime: str, day: date, values: dict, additional: dict | None = None, region: int | None = None
) -> dict:
	"""The amounts of one slip of `regime`, computed the way hrms computes them: structure earnings in order, then
	`gross_pay` (with the additional earnings), then the deductions in order. `values` holds the assignment and slip
	fields (`base`, `custom_vn_*`, `custom_vn_dependants`, ...); `additional` the Additional Salary earnings by abbr.
	A name not given reads as 0, as an hrms component missing from the slip."""
	f = formulas(day, region)
	additional = additional or {}
	data = {name: 0 for name in _names(f)} | dict(values) | additional
	out = {}
	for abbr in EARNINGS:
		data[abbr] = out[abbr] = eval(f[abbr], _GLOBALS, data)
	data["gross_pay"] = sum(out.values()) + sum(additional.values())
	for abbr in STRUCTURES[regime][1]:
		data[abbr] = out[abbr] = eval(f[abbr], _GLOBALS, data)
	return out


def _names(f: dict) -> set:
	return {
		node.id
		for formula in f.values()
		for node in ast.walk(ast.parse(formula, mode="eval"))
		if isinstance(node, ast.Name) and node.id not in _GLOBALS
	}


def statutory_amounts(regime: str, day: date, values: dict, region: int) -> dict:
	"""Recompute statutory deductions from final earnings, preserving ordinary Additional Salary adjustments."""
	f = formulas(day, region)
	data = {name: 0 for name in _names(f)} | dict(values)
	out = {}
	# Same restricted eval as `evaluate`: only this module's formula strings run; values are data.
	for abbr in STRUCTURES[regime][1]:
		data[abbr] = out[abbr] = eval(f[abbr], _GLOBALS, data)
	return out
