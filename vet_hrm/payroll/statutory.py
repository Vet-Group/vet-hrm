"""The statutory rules the payroll runs on, as the rows of the read-only screen: the PIT rules (`vn_pit.RULES`), the
insurance rules (`vn_payroll.RULES`), the overtime rules (`payroll.overtime`) and the policies reviewed to run payroll on
(`vn_payroll.VERIFIED_POLICIES`, `PAST_POLICIES`). Every row has the date it takes effect, the date it ends (None while it
is the latest) and the legal source recorded beside the figure in code. Pure, no Frappe: a figure the code does not have yet
(`None`) stays a row with no value."""

from datetime import timedelta

from vet_hrm import vn_payroll, vn_pit
from vet_hrm.payroll import overtime

PIT, INSURANCE, OVERTIME, POLICY = "pit", "insurance", "overtime", "policy"
VND, RATE, MULTIPLE, HOURS = "vnd", "rate", "multiple", "hours"


def _row(area, code, value, unit, source, start=None, end=None, **extra) -> dict:
	return {
		"area": area,
		"code": code,
		"value": value,
		"unit": unit,
		"region": extra.pop("region", None),
		"from": start.isoformat() if start else None,
		"through": end.isoformat() if end else None,
		"source": source,
		**extra,
	}


def _ends(rules) -> list:
	"""The day each rule row ends: the day before the next one starts, None for the latest."""
	starts = [rule["from"] for rule in rules]
	return [*(day - timedelta(days=1) for day in starts[1:]), None]


def pit() -> list[dict]:
	rows = []
	for rule, end in zip(vn_pit.RULES, _ends(vn_pit.RULES), strict=True):
		args = (rule["source"], rule["from"], end)
		for number, (upto, rate) in enumerate(rule["brackets"], 1):
			rows.append(_row(PIT, f"bracket_{number}", rate, RATE, *args, upto=upto))
		rows.append(_row(PIT, "self_deduction", rule["self_deduction"], VND, *args))
		rows.append(_row(PIT, "dependant_deduction", rule["dependant_deduction"], VND, *args))
		rows.append(_row(PIT, "lunch_exempt", rule["lunch_exempt"], VND, *args))
	first = vn_pit.RULES[0]["from"]
	rows.append(
		_row(PIT, "withholding_rate", vn_pit.WITHHOLDING_RATE, RATE, vn_pit.WITHHOLDING_SOURCE, first)
	)
	rows.append(_row(PIT, "withholding_from", vn_pit.WITHHOLDING_FROM, VND, vn_pit.WITHHOLDING_SOURCE, first))
	rows.append(
		_row(PIT, "exempt_overtime", ", ".join(vn_pit.EXEMPT_EARNINGS), "text", vn_pit.EXEMPT_SOURCE, first)
	)
	return rows


def insurance() -> list[dict]:
	rows = []
	for rule, end in zip(vn_payroll.RULES, _ends(vn_payroll.RULES), strict=True):
		args = (rule["from"], end)
		rows.append(_row(INSURANCE, "base_salary", rule["base_salary"], VND, rule["source"], *args))
		for region, minimum in rule["regional_minimum"].items():
			rows.append(
				_row(INSURANCE, "regional_minimum", minimum, VND, rule["source"], *args, region=region)
			)
		for side in ("employee", "employer"):
			for fund, rate in rule[side].items():
				rows.append(_row(INSURANCE, fund, rate, RATE, vn_payroll.RATE_SOURCE[fund], *args, side=side))
	for fund, multiple in (
		("BHXH", vn_payroll.SI_CAP_MULTIPLE),
		("BHYT", vn_payroll.HI_CAP_MULTIPLE),
		("BHTN", vn_payroll.UI_CAP_MULTIPLE),
	):
		rows.append(
			_row(
				INSURANCE,
				f"cap_{fund}",
				multiple,
				MULTIPLE,
				vn_payroll.CAP_SOURCE[fund],
				vn_payroll.RULES[0]["from"],
			)
		)
	return rows


def overtime_rules() -> list[dict]:
	"""The overtime rows hold from the day the law they cite is in force (`overtime.RATE_FROM`, `LIMIT_FROM`)."""
	rate = overtime.RATE_SOURCE, overtime.RATE_FROM
	limit = overtime.LIMIT_SOURCE, overtime.LIMIT_FROM
	rows = [
		_row(OVERTIME, f"coefficient_{day}", float(c), MULTIPLE, *rate)
		for day, c in overtime.COEFFICIENT.items()
	]
	rows += [
		_row(OVERTIME, "night_premium", float(overtime.NIGHT_PREMIUM), RATE, *rate),
		_row(OVERTIME, "night_overtime_premium", float(overtime.NIGHT_OVERTIME_PREMIUM), RATE, *rate),
		_row(OVERTIME, "month_limit", overtime.MONTH_LIMIT_MINUTES // 60, HOURS, *limit),
		_row(OVERTIME, "year_limit", overtime.YEAR_LIMIT_MINUTES // 60, HOURS, *limit),
	]
	return rows


def policies() -> list[dict]:
	"""The periods and regions payroll may run on: `verified` for the real run, `past` for the 2026 parallel run."""
	return [
		_row(
			POLICY,
			kind,
			region,
			"text",
			vn_payroll.POLICY_SOURCE[kind],
			entry["from"],
			entry["through"],
			region=region,
		)
		for kind, entries in (("verified", vn_payroll.VERIFIED_POLICIES), ("past", vn_payroll.PAST_POLICIES))
		for entry in entries
		for region in entry["caps"]
	]


def rows() -> list[dict]:
	return [*pit(), *insurance(), *overtime_rules(), *policies()]
