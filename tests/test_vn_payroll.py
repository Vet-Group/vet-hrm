import ast
import random
from datetime import date

import pytest

from vet_hrm import vn_payroll as P
from vet_hrm import vn_pit
from vet_hrm.payroll import fields
from vet_hrm.tests import fake_payroll as fake

JUNE = date(2026, 6, 30)
DEC = date(2026, 12, 31)
JAN = date(2027, 1, 31)


@pytest.fixture(autouse=True)
def synthetic_policy(monkeypatch):
	monkeypatch.setattr(P, "VERIFIED_POLICIES", fake.policies())


def test_candidate_rules_never_authorize_payroll(monkeypatch):
	monkeypatch.setattr(P, "VERIFIED_POLICIES", ())
	for day in (JUNE, DEC, JAN):
		with pytest.raises(P.UnverifiedPayrollPolicy):
			P.formulas(day, region=1)
		with pytest.raises(P.UnverifiedPayrollPolicy):
			P.evaluate("progressive", day, {}, region=1)
		with pytest.raises(P.UnverifiedPayrollPolicy):
			P.contribution(1, "BHXH", day, region=1)


@pytest.mark.parametrize("region", [None, 0, 5, "1", True])
def test_region_cannot_be_assumed(region):
	with pytest.raises(P.UnverifiedPayrollPolicy):
		P.formulas(JAN, region=region)


def test_policy_cannot_roll_forward_past_its_reviewed_end():
	with pytest.raises(P.UnverifiedPayrollPolicy):
		P.formulas(date(2027, 2, 1), region=1)


def test_no_rules_before_2026():
	with pytest.raises(ValueError):
		P.rules_on(date(2025, 12, 31))
	with pytest.raises(ValueError):
		P.period_start(date(2025, 12, 31))


@pytest.mark.parametrize(
	("day", "si_hi", "ui"),
	[
		# 20 x base salary 2,340,000 (Decree 73/2024) and 2,530,000 (Decree 161/2026); 20 x region I minimum wage
		(JUNE, 46_800_000, 106_200_000),
		(DEC, 50_600_000, 106_200_000),
		(JAN, 50_600_000, 114_000_000),
	],
)
def test_caps_by_period(day, si_hi, ui):
	assert P.caps(day, region=1) == {"BHXH": si_hi, "BHYT": si_hi, "BHTN": ui}


def test_a_region_without_a_known_minimum_wage_refuses():
	assert P.caps(DEC, region=2)["BHTN"] == 94_600_000
	with pytest.raises(ValueError):
		P.caps(JAN, region=2)


def test_rule_periods_and_structure_names():
	assert P.period_start(JUNE) == date(2026, 1, 1)
	assert P.period_start(DEC) == date(2026, 7, 1)
	assert P.period_start(JAN) == date(2027, 1, 1) == P.latest()
	assert P.structure_name("progressive", JAN, "VET", region=1) == "VET Chinh thuc 2027-01 R1 - VET"
	assert P.structure_name("flat10", DEC, "VET", region=1) == "VET Khong HD 10% 2026-07 R1 - VET"


@pytest.mark.parametrize("abbr", [*P.EMPLOYEE_INSURANCE, *P.EMPLOYER_MEMO])
def test_each_fund_is_capped_on_its_own_cap(abbr):
	cap = P.caps(JAN, region=1)[P.CAP_OF[abbr]]
	rate = P.rates(JAN, region=1)[abbr]
	for si in (cap - 1000, cap, cap + 1000, 2 * cap):
		assert P.contribution(si, abbr, JAN, region=1) == round(min(si, cap) * rate)
	assert P.contribution(2 * cap, abbr, JAN, region=1) == P.contribution(cap, abbr, JAN, region=1)


def test_employee_rates_add_up_to_the_base_total():
	# Base 41 `4F_NLD4` takes 10.5 % of the insurance salary in one rounding; per fund, each is rounded on its own.
	rng = random.Random(1)
	cap = min(P.caps(JAN, region=1).values())
	for _ in range(2000):
		si = rng.randrange(0, cap)
		per_fund = sum(P.contribution(si, abbr, JAN, region=1) for abbr in P.EMPLOYEE_INSURANCE)
		assert abs(per_fund - round(si * 0.105)) <= 1


def test_formulas_equal_the_contribution_function():
	rng = random.Random(2)
	for _ in range(500):
		si = rng.randrange(0, 150_000_000)
		insured = rng.choice((0, 1))
		out = P.evaluate(
			"progressive", JAN, {"custom_vn_si_base": si, "custom_vn_insured": insured}, region=1
		)
		for abbr in (*P.EMPLOYEE_INSURANCE, *P.EMPLOYER_MEMO):
			assert out[abbr] == (P.contribution(si, abbr, JAN, region=1) if insured else 0), abbr


def test_an_empty_slip_gives_zero_without_failing():
	for regime in P.STRUCTURES:
		assert set(P.evaluate(regime, JAN, {}, region=1).values()) == {0}


def test_earnings_follow_the_base_table_40():
	rng = random.Random(3)
	for _ in range(300):
		ssa, d = fake.assignment(rng), fake.days(rng)
		out = P.evaluate("progressive", JAN, ssa | d, region=1)
		paid, standard, month = (
			d["custom_vn_paid_days"],
			d["custom_vn_standard_days"],
			d["custom_vn_month_days"],
		)
		assert out["LTC"] == round(ssa["base"] * paid / standard)
		assert out["PCAN"] == round(ssa["custom_vn_lunch"] * paid / month)  # over the month, not the position
		assert out["PCNC"] == ssa["custom_vn_childcare"]
		assert out["PCTN"] == ssa["custom_vn_responsibility"]
		assert out["PCNO"] == (ssa["custom_vn_housing"] if paid else 0)
		assert out["PCK"] == (ssa["custom_vn_other_allowance"] if paid else 0)


def test_taxable_income_and_tax_on_a_slip():
	rng = random.Random(4)
	for _ in range(300):
		ssa, d = fake.assignment(rng), fake.days(rng)
		values = ssa | d | {"custom_vn_insured": 1, "custom_vn_dependants": rng.randrange(0, 3)}
		extra = {"TC": fake.amount(rng), "TCTK": fake.amount(rng), "PCAN_LSC": fake.amount(rng)}
		out = P.evaluate("progressive", JAN, values, extra, region=1)
		gross = sum(out[a] for a in P.EARNINGS) + sum(extra.values())
		lunch = min(out["PCAN"] + extra["PCAN_LSC"], vn_pit.rules_on(JAN)["lunch_exempt"])
		insurance = sum(out[a] for a in P.EMPLOYEE_INSURANCE)
		taxable = (
			gross
			- extra["TC"]
			- lunch
			- insurance
			- vn_pit.family_deduction(values["custom_vn_dependants"], JAN)
		)
		assert out["TNTT"] == max(0, taxable)
		assert out["TNCN"] == vn_pit.monthly_pit(out["TNTT"], JAN)
		assert "TNCN10" not in out


def test_the_10_percent_regime():
	rng = random.Random(5)
	for _ in range(300):
		ssa, d = fake.assignment(rng), fake.days(rng)
		extra = {"TC": fake.amount(rng)}
		commitment = rng.choice((0, 1))
		out = P.evaluate("flat10", JAN, ssa | d | {"custom_vn_pit_commitment": commitment}, extra, region=1)
		gross = sum(out[a] for a in P.EARNINGS) + extra["TC"]
		assert out["TNCN10"] == vn_pit.withholding_10(gross - extra["TC"], bool(commitment))
		assert not {"TNTT", "TNCN"} & set(out)


def test_stage_deduction_and_paid_days():
	assert P.standard_days(24, "PT") == 20
	assert P.standard_days(24, "TTS") == 22
	assert P.standard_days(24, "CT") == P.standard_days(24, None) == 24
	assert P.paid_days(25, 24, False) == 24
	assert P.paid_days(20.5, 24, False) == 20.5
	assert P.paid_days(3, 24, True) == 24
	assert P.regime_of_stage("CT") == "progressive"
	assert {P.regime_of_stage(code) for code in ("PT", "TTS", "HV", "TV", "DV", None)} == {"flat10"}


@pytest.mark.parametrize(
	("official", "paid", "new_ls_days", "hr_flag", "insured"),
	[
		(True, 24, 0, None, True),
		(True, 11, 0, None, True),  # 13 unpaid days of 24
		(True, 10, 0, None, False),  # 14 unpaid days
		(True, 24, 10, None, False),  # a new salary row with 10 days: 14 days off it
		(True, 24, 11, None, True),
		(False, 24, 0, None, False),
		(False, 24, 0, True, True),  # HR opts in
		(True, 24, 0, False, False),  # HR opts out
	],
)
def test_fourteen_day_rule(official, paid, new_ls_days, hr_flag, insured):
	assert P.insured(official, paid, 24, new_ls_days, hr_flag) is insured


def test_stages_are_the_select_options():
	options = fields.EMPLOYMENT_TYPE_FIELDS[0]["options"].split()
	assert set(options) == set(P.STAGES)


def test_the_region_default_is_one_value_and_refuses_january_without_a_figure():
	(region,) = [df for df in fields.SLIP_FIELDS if df["fieldname"] == "custom_vn_payroll_region"]
	assert region["default"] == str(P.PAYROLL_REGION) == "2"
	with pytest.raises(P.UnverifiedPayrollPolicy):
		P.formulas(JAN, region=P.PAYROLL_REGION)


def test_amount_fields_sit_at_the_pay_level_out_of_lists():
	for doctype, defs in fields.CUSTOM_FIELDS.items():
		for df in defs:
			if df["fieldtype"] == "Currency":
				assert df["permlevel"] == fields.PAY, (doctype, df["fieldname"])
			assert not {"in_list_view", "in_standard_filter", "in_global_search", "bold"} & set(df)


def test_every_field_a_formula_reads_exists():
	names = {
		node.id
		for formula in P.formulas(JAN, region=1).values()
		for node in ast.walk(ast.parse(formula, mode="eval"))
		if isinstance(node, ast.Name) and node.id.startswith("custom_")
	}
	made = {df["fieldname"] for defs in fields.CUSTOM_FIELDS.values() for df in defs}
	employee = {"custom_vn_dependants", "custom_vn_pit_commitment"}  # setup.EMPLOYEE_FIELDS
	assert names <= made | employee
	assert names - employee <= {df["fieldname"] for df in fields.SLIP_FIELDS + fields.SSA_FIELDS}
