"""The rows of the statutory rules screen come from the dated rules and name their legal source."""

from itertools import pairwise

from vet_hrm import vn_payroll, vn_pit
from vet_hrm.payroll import statutory


def test_every_row_names_its_source_and_a_dated_row_has_a_start():
	rows = statutory.rows()
	assert all(row["source"] for row in rows)
	assert all(row["from"] for row in rows if row["area"] in (statutory.PIT, statutory.POLICY))


def test_each_rule_row_of_the_code_is_on_the_screen_with_its_end_the_day_before_the_next():
	rows = statutory.rows()
	for rules, area, code in (
		(vn_pit.RULES, "pit", "self_deduction"),
		(vn_payroll.RULES, "insurance", "base_salary"),
	):
		got = [(r["from"], r["through"]) for r in rows if r["area"] == area and r["code"] == code]
		assert [start for start, _ in got] == [rule["from"].isoformat() for rule in rules]
		assert got[-1][1] is None
		assert all(end < following for (_, end), (following, _) in pairwise(got))


def test_a_figure_the_code_does_not_have_yet_stays_a_row_without_a_value():
	lunch = [r for r in statutory.rows() if r["code"] == "lunch_exempt"]
	assert [r["value"] is None for r in lunch] == [True, False]


def test_the_policies_are_the_reviewed_ones():
	rows = statutory.policies()
	assert {(r["code"], r["from"]) for r in rows} == {
		(kind, entry["from"].isoformat())
		for kind, entries in (("verified", vn_payroll.VERIFIED_POLICIES), ("past", vn_payroll.PAST_POLICIES))
		for entry in entries
	}


def test_the_overtime_rows_hold_the_rates_and_the_limits_of_the_rules():
	by = {r["code"]: r["value"] for r in statutory.overtime_rules()}
	assert (by["coefficient_NT"], by["coefficient_CN"], by["coefficient_NL"]) == (1.5, 2.0, 3.0)
	assert (by["month_limit"], by["year_limit"]) == (40, 200)


def test_the_overtime_rows_start_the_day_their_law_is_in_force():
	start = {r["code"]: r["from"] for r in statutory.overtime_rules()}
	assert start["month_limit"] == start["year_limit"] == "2021-01-01"  # Labour Code 45/2019/QH14
	assert start["coefficient_NT"] == start["night_premium"] == "2021-02-01"  # Decree 145/2020/ND-CP


def test_the_screen_shows_a_vietnamese_basis_and_no_note_of_the_code():
	rows = statutory.rows()
	assert not [r["source"] for r in rows if "TODO" in r["source"] or "Article" in r["source"]]
	unverified = [r for r in rows if r["source"] == statutory.UNVERIFIED]
	# Only a missing figure, and the base salary carried into 2028, have no verified basis.
	assert all(r["value"] is None or r["from"] == "2028-01-01" for r in unverified)
	assert all(r["source"] == statutory.UNVERIFIED for r in rows if r["value"] is None)
