"""The steps that explain a payslip, on slips made with the formulas of the salary structures: the numbers of an explained
step give the amount stored on the slip to the dong, and a line changed by hand gets no formula."""

import json
import random
from datetime import date
from types import SimpleNamespace

import pytest

from vet_hrm import payslip_labels, payslip_why, vn_payroll, vn_pit
from vet_hrm.payroll import split
from vet_hrm.tests import fake_payroll as fake

JAN, FEB, MAR = date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)
REGION = vn_payroll.PAYROLL_REGION
COMPANY, OTHER_COMPANY = "Test Company", "Other Test Company"
JOINED = date(2025, 1, 1)
RULES = vn_pit.rules_on(JAN)
CAPS = vn_payroll.caps(JAN, REGION)
MEMO = ("TNTT", *vn_payroll.EMPLOYER_MEMO)
FULL = {"custom_vn_month_days": 22, "custom_vn_standard_days": 22, "custom_vn_paid_days": 22}


def salary_row(pay: dict, regime: str = "progressive", end: date = JAN, **over) -> SimpleNamespace:
	structure = vn_payroll.structure_name(regime, end, "TC", REGION)
	fields = dict.fromkeys(payslip_why.ROW_FIELDS, 0) | {"company": COMPANY, "salary_structure": structure}
	pay = {name: value for name, value in pay.items() if name in fields}
	return SimpleNamespace(**{**fields, "from_date": date(2026, 6, 1), **pay, **over})


def line(abbr: str, amount: float, table: str) -> SimpleNamespace:
	return SimpleNamespace(
		parentfield=table,
		abbr=abbr,
		salary_component=abbr,
		amount=float(amount),
		do_not_include_in_total=int(abbr in MEMO),
		statistical_component=0,
	)


class Slip:
	"""A payslip as the payroll run stores it, with what `payslip_why.facts` reads beside it. `extra`: the Additional Salary
	earnings; `taken`: the other deductions; `overwritten`: earnings HR replaced, the slip computed again after them."""

	def __init__(self, regime, end, pay, days, *, extra=None, taken=None, overwritten=None, **over):
		commitment = int(over.pop("commitment", False))
		self.joined = over.pop("joined", JOINED)
		slip = {"custom_vn_insured": 1, "custom_vn_dependants": 0, "custom_vn_new_ls_days": 0, **days, **over}
		values = {**pay, **slip, "custom_vn_pit_commitment": commitment}
		out = vn_payroll.evaluate(regime, end, values, extra, REGION)
		earnings = {abbr: out.pop(abbr) for abbr in vn_payroll.EARNINGS} | (extra or {})
		if overwritten:
			earnings |= overwritten
			values |= {**earnings, "gross_pay": sum(earnings.values())}
			out = vn_payroll.statutory_amounts(regime, end, values, REGION)
		out |= taken or {}
		# hrms keeps no line of 0.
		self.lines = [line(a, amount, "earnings") for a, amount in earnings.items() if amount]
		self.lines += [line(a, amount, "deductions") for a, amount in out.items() if amount]
		gross = sum(earnings.values())
		deducted = sum(amount for abbr, amount in out.items() if abbr not in MEMO)
		self.rows = [salary_row(pay, regime, end)]
		self.slip = SimpleNamespace(
			company=COMPANY,
			salary_structure=self.rows[0].salary_structure,
			custom_vn_payroll_region=REGION,
			start_date=end.replace(day=1),
			end_date=end,
			gross_pay=float(gross),
			total_deduction=float(deducted),
			net_pay=float(gross - deducted),
		)
		vars(self.slip).update(slip)

	def steps(self) -> list[dict] | None:
		return payslip_why.facts(self.slip, self.lines, self.rows, self.joined)

	def amount(self, *abbrs) -> int:
		return sum(int(row.amount) for row in self.lines if row.abbr in abbrs)

	def change(self, abbr: str, by: int = 1) -> None:
		"""Another amount in the stored line, nothing else computed again."""
		next(row for row in self.lines if row.abbr == abbr).amount += by


def unexplained(steps: list[dict]) -> set[str]:
	for step in steps:
		assert step["explained"] or set(step) == {"step", "amount", "explained"}, "an amount only"
	return {step["step"] for step in steps if not step["explained"]}


def assert_reads_right(made: Slip) -> dict:
	"""Work out every step again from its own numbers, as the reader would, against the lines of the slip."""
	steps = made.steps()
	json.dumps(steps)
	assert unexplained(steps) == set()
	stored = {
		"wage": ("LTC",),
		"old_wage": ("LTC_LSC",),
		"lunch": ("PCAN",),
		"old_lunch": ("PCAN_LSC",),
		"insurance": vn_payroll.EMPLOYEE_INSURANCE,
		"taxable": ("TNTT",),
		"tax": ("TNCN",),
		"withholding": ("TNCN10",),
	}
	by_step = {step["step"]: step for step in steps}
	for name, abbrs in stored.items():
		assert by_step.get(name, {"amount": 0})["amount"] == made.amount(*abbrs), name
	for step in steps:
		amount = step["amount"]
		match step["step"]:
			case "wage" | "old_wage" | "lunch" | "old_lunch":
				assert amount == vn_pit.half_up(step["monthly"] * step["days"] / step["standard"]) > 0
			case "insurance" if step["insured"]:
				taken = {fund["fund"]: vn_pit.half_up(fund["wage"] * fund["rate"]) for fund in step["funds"]}
				assert taken == {fund: made.amount(fund) for fund in vn_payroll.EMPLOYEE_INSURANCE}
				assert amount == sum(taken.values())
				assert step["wage"] in (None, max(fund["wage"] for fund in step["funds"]))
			case "insurance":
				assert amount == 0
			case "taxable":
				assert amount == max(
					0, by_step["gross"]["amount"] - sum(item["amount"] for item in step["less"])
				)
			case "tax":
				assert sum(bracket["part"] for bracket in step["brackets"]) == by_step["taxable"]["amount"]
				assert sum(bracket["amount"] for bracket in step["brackets"]) == amount
				for bracket in step["brackets"]:
					assert abs(bracket["part"] * bracket["rate"] - bracket["amount"]) < 0.5001
			case "withholding" if step["reason"]:
				assert amount == 0
			case "withholding":
				assert amount == vn_pit.half_up(step["base"] * step["rate"])
	# The list adds up from top to bottom: the earnings to the gross, the gross less the deductions to the net pay.
	names = [step["step"] for step in steps]
	at = names.index("gross")
	gross, net = steps[at]["amount"], steps[-1]["amount"]
	assert (names[0], names[-1]) == ("days", "net")
	assert sum(step["amount"] for step in steps[1:at]) == gross == made.slip.gross_pay
	deducted = sum(step["amount"] for step in steps[at + 1 : -1] if step["step"] != "taxable")
	assert deducted == steps[-1]["deducted"] == gross - net
	assert net == made.slip.net_pay
	return by_step


# ---------------------------------------------------------------- slips as the run makes them


@pytest.mark.parametrize("end", [JAN, FEB, MAR])
@pytest.mark.parametrize("regime", list(vn_payroll.STRUCTURES))
def test_every_step_of_a_made_slip_gives_its_stored_amount(regime, end):
	rng = random.Random(f"{regime} {end}")
	for _ in range(120):
		extra = {
			abbr: fake.amount(rng) for abbr in ("TC", "TCVG", "TCTK", "THK", "HPPS") if rng.random() < 0.4
		}
		assert_reads_right(
			Slip(
				regime,
				end,
				fake.assignment(rng),
				fake.days(rng),
				extra=extra,
				taken={abbr: fake.amount(rng) for abbr in ("TU", "TT") if rng.random() < 0.3},
				custom_vn_insured=rng.choice((0, 1)),
				custom_vn_dependants=rng.choice((0, 1, 2)),
				commitment=rng.random() < 0.3,
			)
		)


def taxed_on(taxable: int, end: date = JAN, dependants: int = 0) -> Slip:
	"""A full month whose taxable income is exactly `taxable`, by a bonus."""
	pay = {"base": RULES["self_deduction"], "custom_vn_si_base": fake.amount(random.Random(4))}
	args = {"custom_vn_dependants": dependants}
	high = RULES["brackets"][-2][0]
	bonus = high + taxable - Slip("progressive", end, pay, FULL, extra={"THK": high}, **args).amount("TNTT")
	return Slip("progressive", end, pay, FULL, extra={"THK": bonus}, **args)


@pytest.mark.parametrize("end", [JAN, FEB, MAR])
def test_the_tax_is_told_by_bracket_up_to_and_past_each_edge(end):
	edges = [high for high, _rate in RULES["brackets"] if high]
	for used, edge in enumerate(edges, 1):
		for taxable, brackets in ((edge - 1, used), (edge, used), (edge + 1, used + 1)):
			made = taxed_on(taxable, end, dependants=used % 3)
			step = assert_reads_right(made)["tax"]
			assert made.amount("TNTT") == taxable
			rates = [rate for _high, rate in RULES["brackets"]][:brackets]
			assert [bracket["rate"] for bracket in step["brackets"]] == rates
			assert all(bracket["part"] > 0 for bracket in step["brackets"])


def test_half_a_dong_in_the_last_bracket_does_not_break_the_sum():
	# 35 % of these parts ends in half a dong, which the slip's formula does not round as the part alone would be.
	top = RULES["brackets"][-2][0]
	for part in (90, 170, 330):
		assert_reads_right(taxed_on(top + part))


def test_nothing_to_tax_shows_what_was_taken_off_and_no_tax_step():
	rng = random.Random(5)
	pay = {**fake.assignment(rng), "base": fake.amount(rng), "custom_vn_lunch": 2 * RULES["lunch_exempt"]}
	made = Slip("progressive", JAN, pay, FULL, extra={"TC": fake.amount(rng)}, custom_vn_dependants=2)
	steps = assert_reads_right(made)
	assert "tax" not in steps
	assert [(item["code"], item["amount"]) for item in steps["taxable"]["less"]] == [
		("overtime", made.amount("TC")),
		("lunch", RULES["lunch_exempt"]),
		("insurance", steps["insurance"]["amount"]),
		("self", RULES["self_deduction"]),
		("dependants", 2 * RULES["dependant_deduction"]),
	]
	assert steps["taxable"]["less"][-1]["count"] == 2


@pytest.mark.parametrize("end", [JAN, FEB, MAR])
def test_each_fund_is_taken_on_the_wage_below_its_own_cap(end):
	low, high = CAPS["BHXH"], CAPS["BHTN"]
	assert low < high
	for wage in (low - 1, low, low + 1, high, high + 1):
		made = Slip("progressive", end, {"base": wage, "custom_vn_si_base": wage}, FULL)
		step = assert_reads_right(made)["insurance"]
		# Above every cap the wage itself says nothing about the amounts.
		assert step["wage"] == (wage if wage <= high else None)
		assert {fund["fund"]: fund["wage"] for fund in step["funds"]} == {
			"BHXH": min(wage, low),
			"BHYT": min(wage, low),
			"BHTN": min(wage, high),
		}


def test_the_flat_rate_says_why_nothing_was_withheld():
	threshold = vn_pit.WITHHOLDING_FROM
	overtime = fake.amount(random.Random(6))

	def step(pay: int, **over) -> dict:
		made = Slip("flat10", JAN, {"base": pay}, FULL, extra={"TC": overtime}, custom_vn_insured=0, **over)
		return assert_reads_right(made)["withholding"]

	# Exempt overtime is out of the base: with it the first payment would pass the threshold.
	below, at, committed = step(threshold - 1), step(threshold), step(threshold, commitment=True)
	assert (below["amount"], below["reason"], below["overtime"]) == (0, "below", overtime)
	assert (at["amount"], at["reason"], at["base"]) == (
		vn_pit.withholding_10(threshold, False),
		None,
		threshold,
	)
	assert (committed["amount"], committed["reason"]) == (0, "commitment")
	assert step(threshold - 1, commitment=True)["reason"] == "below"


def test_a_line_without_a_rule_is_shown_as_it_stands_with_the_label_the_payslip_uses():
	rng = random.Random(7)
	pay = {**fake.assignment(rng), "custom_vn_childcare": fake.amount(rng)}
	made = Slip(
		"progressive", JAN, pay, FULL, extra={"THK": fake.amount(rng)}, taken={"TU": fake.amount(rng)}
	)
	names = {"PCNC": "Phu cap nuoi con nho", "THK": "Thuong khac", "TU": "Tam ung luong"}
	for row in made.lines:
		row.salary_component = names.get(row.abbr, row.abbr)
	shown = {step["label"]: step["amount"] for step in made.steps() if step["step"] == "line"}
	for abbr, name in names.items():
		assert shown[payslip_labels.COMPONENTS[name]] == made.amount(abbr)


# ---------------------------------------------------------------- whether the month carries insurance


def uninsured(regime: str = "progressive", paid: float = 22, **over) -> str | None:
	days = {**FULL, "custom_vn_paid_days": paid}
	made = Slip(regime, JAN, fake.assignment(random.Random(8)), days, custom_vn_insured=0, **over)
	return assert_reads_right(made)["insurance"]["reason"]


def test_a_month_without_insurance_gives_a_reason_only_when_the_slip_proves_it():
	limit = 22 - vn_payroll.UNINSURED_FROM_DAYS
	assert uninsured("flat10") == "contract"
	assert uninsured(paid=limit) == "days"
	assert uninsured(paid=limit + 0.5) is None  # HR set the month so
	# Someone who joined in the month is counted from their first day, whatever credit the month adds.
	assert uninsured(paid=limit + 1, custom_vn_new_ls_days=limit) == "days"
	# A raise does not shorten the month: the days on both salary rows count, also when the older one paid none.
	for old_days, new_days in ((9, limit), (0, 22)):
		made, old = split_month(random.Random(8), old_days, new_days, insured=0)
		made.slip.custom_vn_new_ls_days = min(new_days, limit)
		assert assert_reads_right(made)["insurance"]["reason"] is None
	# After two changes in the month its days are not known, and nothing is made of the newest row's alone.
	made, old = split_month(random.Random(8), 9, 1, insured=0)
	made.rows.insert(1, salary_row(vars(old), from_date=date(2027, 1, 8)))
	assert {step["step"]: step for step in made.steps()}["insurance"]["reason"] is None


@pytest.mark.parametrize(("full_cong", "paid", "told"), [(1, 22, True), (0, 22, False), (1, 12, False)])
def test_the_days_say_when_the_salary_row_pays_them_whatever_the_attendance(full_cong, paid, told):
	made = Slip("progressive", JAN, fake.assignment(random.Random(17)), {**FULL, "custom_vn_paid_days": paid})
	made.rows[0].custom_vn_full_cong = full_cong
	assert assert_reads_right(made)["days"]["full"] is told


@pytest.mark.parametrize(("old_full", "new_full", "told"), [(1, 1, True), (0, 1, False), (1, 0, False)])
def test_the_days_of_a_split_month_say_so_when_both_rows_pay_them_whatever_the_attendance(
	old_full, new_full, told
):
	new_days = 9
	old_days = FULL["custom_vn_standard_days"] - new_days
	made, _old = split_month(random.Random(17), old_days, new_days, custom_vn_full_cong=old_full)
	made.rows[0].custom_vn_full_cong = new_full
	assert assert_reads_right(made)["days"]["full"] is told


# ---------------------------------------------------------------- a month with a salary change


def split_month(
	rng, old_days: float, new_days: float, insured: int = 1, **over
) -> tuple[Slip, SimpleNamespace]:
	"""A slip whose newest salary row starts on the 15th, with the days of the older row (`over`: its fields) paid as inputs
	of the run."""
	days = {**FULL, "custom_vn_month_days": 24, "custom_vn_paid_days": new_days}
	old = salary_row(fake.assignment(rng), from_date=date(2025, 3, 1), **over)
	salary, lunch = split.old_amounts(
		[(old, old_days)], days["custom_vn_standard_days"], days["custom_vn_month_days"]
	)
	extra = {abbr: amount for abbr, amount in (("LTC_LSC", salary), ("PCAN_LSC", lunch)) if amount}
	slip = {"custom_vn_insured": insured, "custom_vn_new_ls_days": new_days}
	made = Slip("progressive", JAN, fake.assignment(rng), days, extra=extra, **slip)
	made.slip.start_date = made.rows[0].from_date = date(2027, 1, 15)
	made.rows.append(old)
	return made, old


def test_the_days_on_the_older_salary_row_are_read_back_from_what_they_paid():
	rng = random.Random(9)
	for old_days in (0, 0.25, 3.5, 7.875, 8, 10):
		for new_days in (0.5, 11.375, 12):
			made, old = split_month(rng, old_days, new_days)
			steps = assert_reads_right(made)
			assert (steps["days"]["amount"], steps["days"]["old"]) == (old_days + new_days, old_days)
			assert (steps["days"]["standard"], steps["days"]["month"]) == (22, 24)
			assert steps["wage"]["days"] == new_days
			if old_days:
				assert (steps["old_wage"]["monthly"], steps["old_wage"]["days"]) == (old.base, old_days)


def test_the_days_on_an_older_salary_row_that_paid_nothing_are_not_known():
	made, _ = split_month(random.Random(9), 9, 8, insured=0, base=0, custom_vn_lunch=0)
	steps = {step["step"]: step for step in made.steps()}
	assert "days" not in steps, "the 8 days of the newer row are not the month's"
	assert steps["wage"]["days"] == 8
	assert steps["insurance"]["reason"] is None, "nor do they prove why there is no insurance"


def test_a_change_of_contract_in_the_month_reads_the_older_row_of_the_other_structure():
	probation = vn_payroll.structure_name("flat10", JAN, "TC", REGION)
	made, _old = split_month(random.Random(10), 9, 12, salary_structure=probation)
	assert assert_reads_right(made)["days"]["old"] == 9


def test_two_changes_in_one_month_leave_the_older_part_without_a_formula_and_the_days_out():
	made, old = split_month(random.Random(11), 9, 12, custom_vn_lunch=fake.amount(random.Random(11)))
	made.rows.insert(1, salary_row(vars(old), from_date=date(2027, 1, 8)))
	steps = made.steps()
	assert unexplained(steps) == {"old_wage", "old_lunch"}
	assert "days" not in {step["step"] for step in steps}


# ---------------------------------------------------------------- a line changed by hand


def small_lunch(seed: int) -> int:
	"""A lunch allowance below the exempt amount, so the taxable income depends on every dong of it."""
	return fake.amount(random.Random(seed), high=RULES["lunch_exempt"] // 4)


def full_slip(**over) -> Slip:
	"""A slip with every line there is, taxed in more than one bracket."""
	made, _old = split_month(random.Random(12), 9, 12, custom_vn_lunch=small_lunch(12))
	pay = {name: getattr(made.rows[0], name) for name in ("base", "custom_vn_si_base")}
	extra = {abbr: made.amount(abbr) for abbr in ("LTC_LSC", "PCAN_LSC")}
	extra |= {"THK": RULES["brackets"][2][0], "TC": fake.amount(random.Random(13))}
	days = {name: getattr(made.slip, name) for name in FULL}
	full = Slip(
		"progressive",
		JAN,
		{**pay, "custom_vn_lunch": small_lunch(14)},
		days,
		extra=extra,
		taken={"TU": fake.amount(random.Random(15))},
		**over,
	)
	full.slip.start_date = full.rows[0].from_date = made.slip.start_date
	full.rows.append(made.rows[1])
	return full


@pytest.mark.parametrize(
	("abbr", "steps"),
	[
		("LTC", {"wage", "gross"}),
		("PCAN", {"lunch", "gross", "taxable"}),
		("LTC_LSC", {"old_wage", "old_lunch", "gross"}),
		("PCAN_LSC", {"old_wage", "old_lunch", "gross", "taxable"}),
		("TC", {"gross", "taxable"}),
		("THK", {"gross"}),
		("BHXH", {"insurance", "taxable", "net"}),
		("BHTN", {"insurance", "taxable", "net"}),
		("TNTT", {"taxable", "tax"}),
		("TNCN", {"tax", "net"}),
		("TU", {"net"}),
	],
)
def test_an_amount_changed_on_the_slip_loses_its_formula_and_those_that_use_it(abbr, steps):
	made = full_slip()
	assert_reads_right(made)
	made.change(abbr)
	assert unexplained(made.steps()) == steps


@pytest.mark.parametrize(("abbr", "steps"), [("LTC", {"wage"}), ("PCAN", {"lunch"})])
def test_an_earning_hr_replaced_leaves_the_rest_of_the_slip_explained(abbr, steps):
	# HR's Additional Salary replaces the line and the slip is computed again on it: only that line has no formula.
	made = full_slip(overwritten={abbr: fake.amount(random.Random(16))})
	assert unexplained(made.steps()) == steps


def test_a_changed_total_is_not_explained():
	made = full_slip()
	made.slip.net_pay += 1
	assert unexplained(made.steps()) == {"net"}
	made.slip.gross_pay += 1
	made.slip.net_pay -= 1
	assert unexplained(made.steps()) == {"gross", "taxable", "net"}


def test_tax_nobody_can_account_for_is_not_explained():
	made = Slip("flat10", JAN, {"base": 2 * vn_pit.WITHHOLDING_FROM}, FULL, custom_vn_insured=0)
	made.change("TNCN10")
	assert unexplained(made.steps()) == {"withholding", "net"}
	# A month out of insurance that still carries a contribution.
	made = full_slip()
	made.slip.custom_vn_insured = 0
	assert unexplained(made.steps()) == {"insurance"}


# ---------------------------------------------------------------- the salary row, and a slip that cannot be explained


def test_the_salary_row_is_the_one_the_slip_was_made_from():
	made = full_slip()
	used, old = made.rows
	later = salary_row(vars(used), from_date=date(2027, 1, 16))
	elsewhere = salary_row(vars(used), company=OTHER_COMPANY)
	# A row back to the same day, of another contract, that HR entered after the slip was made.
	contract = vn_payroll.structure_name("flat10", JAN, "TC", REGION)
	retroactive = salary_row(vars(used), salary_structure=contract)
	rows = [later, elsewhere, retroactive, used, old]
	assert payslip_why.salary_rows(made.slip, rows, JOINED) == (used, old)
	# A slip starts with the month even for someone who joined in it: their row starts the day they did.
	made = Slip("progressive", JAN, fake.assignment(random.Random(17)), FULL, joined=date(2027, 1, 12))
	made.rows[0].from_date = made.joined
	assert payslip_why.salary_rows(made.slip, made.rows, made.joined) == (made.rows[0], None)


def test_a_slip_that_cannot_be_explained_gives_nothing():
	def steps(**over):
		made = full_slip()
		vars(made.slip).update(over)
		return made.steps()

	assert steps()
	assert steps(salary_structure="Another structure") is None
	assert steps(salary_structure=None) is None
	assert steps(custom_vn_month_days=0) is None  # a slip the payroll run did not make
	assert steps(custom_vn_payroll_region=0) is None
	assert steps(end_date=date(2027, 4, 30)) is None  # no reviewed policy yet
	made = full_slip()
	made.rows = []
	assert made.steps() is None
