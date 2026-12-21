"""The opening of a leave year (`leave_rules`) on made-up rows: no real person or record."""

from datetime import date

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
