"""The opening of a leave year (`leave_rules`) on made-up rows: no real person or record."""

from datetime import date

import pytest

from vet_hrm import leave_rules as L


def _row(record: str, employee: str | None, created: str, **fields) -> dict:
	cells = {"1F_Thời gian tạo": f"{created} 08:00:00", **fields}
	if employee:
		cells["NV-ID"] = [employee]
	return {"record_id": record, "fields": cells}


def test_seniority_follows_the_base_and_never_falls_below_the_labour_code():
	# Base: one day when the calendar years since joining exceed five, fixed on 1 January.
	assert L.seniority_days(date(2021, 6, 1), 2027) == 1
	# The fifth anniversary falls inside 2027: nothing until 2028, as in the Base.
	assert L.seniority_days(date(2022, 3, 1), 2027) == 0
	assert L.seniority_days(date(2022, 3, 1), 2028) == 1
	# Five full years on 1 January: the Base gives none (2027 - 2022 = 5), the Labour Code one.
	assert L.seniority_days(date(2022, 1, 1), 2027) == 1
	# Ten full years: the Base stays at one day, the Labour Code gives two.
	assert L.seniority_days(date(2016, 12, 31), 2027) == 2
	assert L.seniority_days(date(2017, 1, 2), 2027) == 1
	assert L.seniority_days(date(2026, 7, 1), 2027) == 0
	assert L.seniority_days(None, 2027) == 0


def test_the_carried_days_expire_after_31_march():
	assert L.carry_until(2027) == date(2027, 3, 31)


def test_the_archive_wins_over_the_live_balance_and_other_years_are_ignored():
	records = [
		_row("recLvA", "recEmpA", "2026-01-02", **{L.ARCHIVED: 3, L.BALANCE: 5}),
		_row("recLvB", "recEmpB", "2026-07-01", **{L.BALANCE: "4,5"}),
		_row("recLvC", "recEmpC", "2026-01-02"),
		_row("recLvA25", "recEmpA", "2025-01-02", **{L.ARCHIVED: 9}),
		_row("recLvX", None, "2026-01-02", **{L.BALANCE: 2}),
	]
	rows_of, orphans = L.closing_balances(records, 2026)
	assert rows_of == {
		"recEmpA": [{"record": "recLvA", "balance": 3.0}],
		"recEmpB": [{"record": "recLvB", "balance": 4.5}],
		"recEmpC": [{"record": "recLvC", "balance": None}],
	}
	assert orphans == ["recLvX"]


def test_an_archived_zero_is_a_balance_not_a_missing_one():
	rows_of, _ = L.closing_balances(
		[_row("recLvA", "recEmpA", "2026-01-02", **{L.ARCHIVED: 0, L.BALANCE: 5})], 2026
	)
	assert rows_of["recEmpA"][0]["balance"] == 0.0


def _employee(employee: str, joined: date, lark_id: str | None) -> dict:
	return {"employee": employee, "joined": joined, "lark_id": lark_id}


def test_the_opening_of_each_kind_of_employee():
	rows_of = {
		"recEmpA": [{"record": "recLvA", "balance": 4.5}],
		# A joiner of July 2026: the Base accrued from the contract month, so the balance is already pro rata.
		"recEmpJ": [{"record": "recLvJ", "balance": 2.0}],
		"recEmpN": [{"record": "recLvN", "balance": -1.5}],
		"recEmpS": [{"record": "recLvS1", "balance": 1.0}, {"record": "recLvS2", "balance": 2.0}],
		"recEmpE": [{"record": "recLvE", "balance": None}],
		"recEmpR": [{"record": "recLvR", "balance": 500.0}],
		"recEmpB": [{"record": "recLvB", "balance": 3.0}],
	}
	employees = [
		_employee("EMP-A", date(2020, 6, 1), "recEmpA"),
		_employee("EMP-J", date(2026, 7, 1), "recEmpJ"),
		_employee("EMP-N", date(2025, 1, 1), "recEmpN"),
		_employee("EMP-S", date(2025, 1, 1), "recEmpS"),
		_employee("EMP-E", date(2025, 1, 1), "recEmpE"),
		_employee("EMP-R", date(2025, 1, 1), "recEmpR"),
		_employee("EMP-OLD", date(2015, 3, 1), None),  # made in ERP: no Base row
		_employee("EMP-NEW", date(2027, 2, 1), None),
		_employee("EMP-BACK", date(2027, 2, 1), "recEmpB"),  # rejoins in 2027 with a 2026 row
	]
	out = L.opening(2027, employees, rows_of)
	by_employee = {row["employee"]: row for row in out["open"]}
	assert by_employee["EMP-A"] == {
		"employee": "EMP-A",
		"from_date": date(2027, 1, 1),
		"to_date": date(2027, 12, 31),
		"carry": 4.5,
		"seniority": 1,
	}
	assert (by_employee["EMP-J"]["carry"], by_employee["EMP-J"]["seniority"]) == (2.0, 0)
	assert (by_employee["EMP-N"]["carry"], by_employee["EMP-N"]["seniority"]) == (0.0, 0)
	assert (by_employee["EMP-OLD"]["carry"], by_employee["EMP-OLD"]["seniority"]) == (0.0, 2)
	assert by_employee["EMP-NEW"]["from_date"] == date(2027, 2, 1)
	assert out["negative"] == {"EMP-N": 1.5}
	assert sorted(out["no_previous_row"]) == ["EMP-NEW", "EMP-OLD"]
	assert out["skipped"] == {
		"several_previous_rows": ["EMP-S"],
		"no_balance": ["EMP-E"],
		"balance_out_of_range": ["EMP-R"],
		"previous_row_but_joins_later": ["EMP-BACK"],
	}


def test_buckets_count_employees_and_days_by_size():
	assert L.buckets([0.0, 0.0, 2.5, 5.0, 7.0, 12.0]) == {
		"0": {"employees": 2, "days": 0.0},
		"0-5": {"employees": 2, "days": 7.5},
		"5-10": {"employees": 1, "days": 7.0},
		"10+": {"employees": 1, "days": 12.0},
	}


def test_difference_label_sorts_a_gap_in_days_into_its_size_class():
	labels = [L.difference_label(gap) for gap in (0.25, 0.5, 0.75, 1, 2.5, 3.001, 40)]
	assert labels == ["up to 0.5", "up to 0.5", "up to 1", "up to 1", "up to 3", "over 3", "over 3"]


def test_a_request_filed_the_year_before_is_added_back_so_it_is_deducted_once():
	rows_of = {
		"recEmpA": [{"record": "recLvA", "balance": 4.5}],
		"recEmpN": [{"record": "recLvN", "balance": -1.5}],
		"recEmpM": [{"record": "recLvM", "balance": -0.5}],
	}
	employees = [
		_employee("EMP-A", date(2020, 6, 1), "recEmpA"),
		_employee("EMP-N", date(2025, 1, 1), "recEmpN"),
		_employee("EMP-M", date(2025, 1, 1), "recEmpM"),
		_employee("EMP-NEW", date(2020, 6, 1), None),  # no Base row: nothing to carry but the add-back
	]
	out = L.opening(2027, employees, rows_of, {"EMP-A": 1.5, "EMP-N": 0.5, "EMP-M": 1.0, "EMP-NEW": 2.0})
	by_employee = {row["employee"]: row for row in out["open"]}
	assert by_employee["EMP-A"]["carry"] == 6.0  # 4.5 + 1.5
	assert by_employee["EMP-N"]["carry"] == 0.0 and out["negative"]["EMP-N"] == 1.0  # still below zero
	assert by_employee["EMP-M"]["carry"] == 0.5 and "EMP-M" not in out["negative"]  # back above zero
	assert by_employee["EMP-NEW"]["carry"] == 2.0


def test_a_negative_balance_is_listed_with_its_days_and_carries_nothing():
	out = L.opening(
		2027,
		[_employee("EMP-N", date(2025, 1, 1), "recEmpN")],
		{"recEmpN": [{"record": "r", "balance": -2.0}]},
	)
	assert out["negative"] == {"EMP-N": 2.0}
	assert out["open"][0]["carry"] == 0.0


def test_a_saturday_of_a_leave_range_counts_half_a_day_in_the_base_from_november_2026():
	# 2026-12-05 to 2026-12-14: Saturdays 5 and 12. hrms takes the 5th as the half day (7.5 days), the Base 7.0.
	saturdays = [date(2026, 12, 5), date(2026, 12, 12)]
	assert L.saturday_credit(saturdays, date(2026, 12, 5)) == 0.5
	# A half day on a weekday leaves both Saturdays whole in hrms.
	assert L.saturday_credit(saturdays, date(2026, 12, 7)) == 1.0
	assert L.saturday_credit(saturdays, None) == 1.0
	# Before 2026-11-01 a Saturday is a whole day in the Base too.
	assert L.saturday_credit([date(2026, 10, 24), date(2026, 10, 31)], None) == 0
	assert L.saturday_credit([date(2026, 10, 31), date(2026, 11, 7)], None) == 0.5
	assert L.saturday_credit([], None) == 0


@pytest.mark.parametrize(
	("start", "end", "saturday", "named"),
	[
		(date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 9), True),
		(
			date(2026, 12, 30),
			date(2027, 1, 4),
			date(2027, 1, 2),
			True,
		),  # two days on each side of the year end
		(date(2026, 12, 31), date(2027, 1, 2), date(2027, 1, 2), False),  # one day in the old year
		(date(2026, 12, 26), date(2027, 1, 1), date(2026, 12, 26), False),  # one day in the new year
		(date(2027, 3, 31), date(2027, 4, 3), date(2027, 4, 3), False),  # one day before the carried days end
		(date(2027, 3, 27), date(2027, 4, 1), date(2027, 3, 27), False),  # one day after they end
		(date(2027, 3, 27), date(2027, 3, 31), date(2027, 3, 27), True),  # ends with them: one part
	],
)
def test_a_range_with_a_part_of_one_day_names_no_half_day(start, end, saturday, named):
	assert L.named_saturday([saturday], start, end) == (saturday if named else None)


def test_a_range_without_a_saturday_names_no_half_day():
	assert L.named_saturday([], date(2027, 1, 4), date(2027, 1, 5)) is None


@pytest.mark.parametrize(
	("carry", "taken", "credit", "reaches_new_days"),
	[
		(5, 3, 0.5, 0.0),  # carried days cover the leave with and without the extra half day
		(
			5,
			5.4,
			0.5,
			0.4,
		),  # the Base would have stayed 0.1 inside the carried days: only 0.4 falls on the new days
		(5, 6, 0.5, 0.5),  # beyond the carried days either way: the whole half day gives back
		(0, 3, 1.0, 1.0),  # nothing carried
		(5, 0, 0.0, 0.0),
	],
)
def test_a_saturday_in_the_carry_window_gives_back_only_what_the_carried_days_could_not_cover(
	carry, taken, credit, reaches_new_days
):
	assert L.window_credit(carry, taken, credit) == reaches_new_days


def test_changed_rows_are_removed_and_written_again_and_a_second_run_changes_nothing():
	row = (-0.25, date(2027, 2, 1), date(2027, 12, 31))
	existing = {"a": row, "b": row, "gone": row}
	wanted = {"a": row, "b": (-0.25, date(2027, 2, 2), date(2027, 12, 31)), "new": row}
	assert L.changed_rows(existing, wanted) == (["b", "gone"], ["b", "new"])
	assert L.changed_rows(wanted, wanted) == ([], [])


@pytest.mark.parametrize(
	("official", "as_of", "worked", "relieved", "months"),
	[
		# 31 days in March: from the 18th the contract month has 14 days left (the start day counted) and earns its day.
		(date(2027, 3, 18), date(2027, 4, 10), 13, None, 1),
		(date(2027, 3, 18), date(2027, 4, 10), 14, None, 2),
		(date(2027, 3, 19), date(2027, 4, 10), 14, None, 1),
		(date(2027, 3, 19), date(2027, 4, 10), 13, None, 0),
		# The contract month itself: nothing until its 14th workday.
		(date(2027, 3, 1), date(2027, 3, 20), 13, None, 0),
		(date(2027, 3, 1), date(2027, 3, 20), 14, None, 1),
		(date(2027, 3, 25), date(2027, 3, 31), 5, None, 0),
		# Official before the year: January to the month before, the current month by its workdays.
		(date(2025, 3, 1), date(2027, 3, 20), 14, None, 3),
		(date(2025, 3, 1), date(2027, 3, 20), 13, None, 2),
		(date(2025, 3, 1), date(2027, 1, 5), 2, None, 0),
		# Not official yet, or official in a later year.
		(date(2027, 6, 1), date(2027, 5, 20), 20, None, 0),
		(date(2028, 1, 1), date(2027, 5, 20), 20, None, 0),
		# A leaver earns to the month of the relieving day, by that month's workdays, and nothing after it.
		(date(2025, 3, 1), date(2027, 8, 10), 14, date(2027, 5, 31), 5),
		(date(2025, 3, 1), date(2027, 8, 10), 13, date(2027, 5, 31), 4),
		# A leaver has no short-first-month rule: official on 2027-03-25 (7 days left), relieved in May.
		(date(2027, 3, 25), date(2027, 8, 10), 14, date(2027, 5, 31), 3),
		# A leaver of the year before earns nothing in the new one.
		(date(2025, 3, 1), date(2027, 3, 10), 20, date(2026, 12, 31), 0),
	],
)
def test_the_months_of_annual_leave_follow_the_base_rule_of_14_days_and_14_workdays(
	official, as_of, worked, relieved, months
):
	assert L.accrued_months(official, 2027, as_of, worked, relieved) == months


def test_the_months_of_a_row_made_mid_year_start_at_its_creation_month():
	official, as_of = date(2025, 3, 1), date(2027, 9, 20)
	assert L.accrued_months(official, 2027, as_of, 14) == 9
	assert L.accrued_months(official, 2027, as_of, 14, created=date(2027, 7, 10)) == 3
	assert L.accrued_months(official, 2027, as_of, 13, created=date(2027, 7, 10)) == 2
	assert L.accrued_months(official, 2027, as_of, 14, created=date(2026, 7, 10)) == 9  # another year's row
	assert (
		L.accrued_months(date(2027, 5, 4), 2027, as_of, 14, created=date(2027, 2, 1)) == 5
	)  # official this year
