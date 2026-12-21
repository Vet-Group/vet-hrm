"""The pure rules of the 2026 parallel run: the policies of 2026 count only inside `past_policies()`, which months are
past months and how they move, the slip flag, and the comparison of a slip with the Base's month."""

import random
from datetime import date

import pytest

from vet_hrm import vn_payroll
from vet_hrm.payroll import fields, month
from vet_hrm.payroll import rehearsal_rules as R
from vet_hrm.tests import fake_payroll as fake

HALF_YEAR_ENDS = (date(2026, 6, 30), date(2026, 12, 31))


def test_the_policies_of_2026_count_only_inside_the_parallel_run():
	for day in (date(2026, 1, 1), *HALF_YEAR_ENDS):
		with pytest.raises(vn_payroll.UnverifiedPayrollPolicy):
			vn_payroll.require_policy(day, 2)
		with vn_payroll.past_policies():
			assert vn_payroll.require_policy(day, 2)["from"] <= day
		with pytest.raises(vn_payroll.UnverifiedPayrollPolicy):
			vn_payroll.formulas(day, 2)


def test_the_block_ends_with_an_error_too():
	with pytest.raises(RuntimeError), vn_payroll.past_policies():
		raise RuntimeError
	with pytest.raises(vn_payroll.UnverifiedPayrollPolicy):
		vn_payroll.require_policy(date(2026, 3, 1), 2)


def test_each_half_of_2026_has_the_caps_of_its_own_rule_period():
	with vn_payroll.past_policies():
		first, second = (vn_payroll.caps(day, 2) for day in (date(2026, 3, 31), date(2026, 8, 31)))
		formulas = vn_payroll.formulas(date(2026, 3, 31), 2), vn_payroll.formulas(date(2026, 8, 31), 2)
	rules = vn_payroll.RULES
	assert first["BHXH"] == vn_payroll.SI_CAP_MULTIPLE * rules[0]["base_salary"]
	assert second["BHXH"] == vn_payroll.SI_CAP_MULTIPLE * rules[1]["base_salary"]
	assert first["BHTN"] == vn_payroll.UI_CAP_MULTIPLE * rules[0]["regional_minimum"][2]
	assert formulas[0]["BHXH"] != formulas[1]["BHXH"]
	assert vn_payroll.VERIFIED_POLICIES[0]["from"] == date(2027, 1, 1)  # the real payroll is unchanged


def test_a_past_month_is_a_whole_month_of_2026():
	assert [month.is_past(m) for m in ("2026-01", "2026-06", "2026-07", "2026-12", "2027-01", "2025-12")] == [
		True,
		True,
		True,
		True,
		False,
		False,
	]
	with vn_payroll.past_policies():
		month.require_verified("2026-06")
		month.require_verified("2026-07")
	with pytest.raises(vn_payroll.UnverifiedPayrollPolicy):
		month.require_verified("2026-06")


def test_a_past_month_closes_by_lark_and_reopens_only_to_be_made_again():
	assert month.can_move(month.INPUTS, month.LARK_CLOSED)
	assert month.MOVES[month.LARK_CLOSED] == (month.LOCKED,)
	for status in (month.DRAFT, month.LOCKED, month.DRAFTED, month.PUBLISHED, month.CONFIRMED, month.PAID):
		assert not month.can_move(status, month.LARK_CLOSED)


def test_the_slip_flag_is_a_check_the_run_alone_sets():
	(flag,) = [df for df in fields.SLIP_FIELDS if df["fieldname"] == "custom_vn_paid_via_lark"]
	assert (flag["fieldtype"], flag["read_only"], flag["no_copy"]) == ("Check", 1, 1)


def _month_of_the_base(rng: random.Random) -> tuple[dict, dict, float]:
	"""A made-up Base month and the slip lines that agree with it."""
	lark = {column: fake.amount(rng) for column in R.EARNINGS.values()}
	erp = {abbr: lark[column] for abbr, column in R.EARNINGS.items()}
	lark[R.OVERTIME] = erp["TC"] = fake.amount(rng)
	gross = sum(erp.values())
	lark[R.GROSS] = gross
	lark[R.EMPLOYEE_INSURANCE] = fake.amount(rng)
	erp["BHXH"] = lark[R.EMPLOYEE_INSURANCE]
	lark[R.ADVANCE] = erp["TU"] = fake.amount(rng)
	return lark, erp, gross


def test_a_slip_that_agrees_with_the_base_differs_on_no_line():
	lark, erp, gross = _month_of_the_base(random.Random(5))
	rows = R.compare_slip(lark, erp, gross)
	assert [row["line"] for row in rows if row["differs"]] == []
	assert {"LTC", "TC", R.GROSS_LINE, R.INSURANCE_LINE, R.ADVANCE_LINE, R.NET_LINE} <= {
		r["line"] for r in rows
	}


def test_what_erp_does_not_hold_shows_as_a_difference():
	lark, erp, gross = _month_of_the_base(random.Random(6))
	lark[R.GROSS] += fake.amount(random.Random(7))  # a bonus of the Base that ERP has no row for
	rows = R.compare_slip(lark, erp, gross)
	assert {row["line"] for row in rows if row["differs"]} == {R.GROSS_LINE, R.NET_LINE}
	del erp["TU"]  # an advance ERP has not recorded
	rows = R.compare_slip(lark, erp, gross)
	assert {row["line"] for row in rows if row["differs"]} == {R.GROSS_LINE, R.ADVANCE_LINE, R.NET_LINE}


def test_overtime_over_the_legal_limit_counts_with_the_exempt_part():
	lark, erp, gross = _month_of_the_base(random.Random(8))
	part = erp["TC"] // 2
	erp["TC"], erp["TCVG"] = part, lark[R.OVERTIME] - part
	assert [row["line"] for row in R.compare_slip(lark, erp, gross) if row["differs"]] == []


def test_a_clawback_only_one_side_holds_shows_in_the_net():
	lark, erp, gross = _month_of_the_base(random.Random(9))
	lark[R.CLAWBACK] = fake.amount(random.Random(10))
	assert {row["line"] for row in R.compare_slip(lark, erp, gross) if row["differs"]} == {
		R.CLAWBACK_LINE,
		R.NET_LINE,
	}
	erp[R.CLAWBACK_LINE] = lark[R.CLAWBACK]
	assert [row["line"] for row in R.compare_slip(lark, erp, gross) if row["differs"]] == []


def test_a_copied_month_gives_no_slip_to_a_split_or_a_joiner_it_cannot_count():
	start = date(2026, 3, 1)
	people = [
		("A", date(2026, 1, 5), False),  # a row from before the month: the total is enough
		("B", date(2026, 3, 10), False),  # a joiner and no day rows: its days would count 0
		("C", date(2026, 3, 10), True),  # a joiner with day rows (an engine month)
		("D", date(2026, 1, 5), False),  # a second salary row inside the month
	]
	skipped, problems = month.past_skips(people, start, ["D"])
	assert skipped == {"B", "D"}
	assert problems == {"joiner_without_day_rows": ["B"]}
	assert month.past_skips(people[:1], start, []) == (set(), {})
