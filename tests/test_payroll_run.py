import io
import random
import re
from datetime import date
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

from vet_hrm import vn_payroll
from vet_hrm.payroll import bank_file, month, overtime
from vet_hrm.payroll import sheet as pay_sheet
from vet_hrm.tests import fake_run as fake

DAYS = 22.5  # the month's standard days (a half Saturday)


def float_pay(base, month_days, day_minutes, night_minutes, factor_day, factor_night):
	"""The same pay with floats and the rates written out, to compare the exact fractions with."""
	hourly = base / month_days / overtime.HOURS_PER_DAY
	return hourly * (day_minutes * factor_day + night_minutes * factor_night) / 60


# ---------------------------------------------------------------- overtime pay


@pytest.mark.parametrize(
	("day_type", "day_factor", "night_factor"), [("NT", 1.5, 2.1), ("CN", 2.0, 2.7), ("NL", 3.0, 3.9)]
)
def test_day_and_night_overtime_pay_the_legal_multiples(day_type, day_factor, night_factor):
	rng = random.Random(1)
	base = fake.base(rng)
	hourly = overtime.hourly_wage(base, DAYS)
	assert float(overtime.minute_factor(day_type, False)) == pytest.approx(day_factor)
	assert float(overtime.minute_factor(day_type, True)) == pytest.approx(night_factor)
	pay = overtime.entry_pay(90, 30, day_type, hourly)
	assert float(pay) == pytest.approx(float_pay(base, DAYS, 90, 30, day_factor, night_factor))


def test_overtime_within_the_limit_is_all_exempt_and_nothing_is_over():
	rng = random.Random(2)
	base = fake.base(rng)
	entries = fake.overtime_entries(rng, 12, night_share=0.25)
	within, over = overtime.overtime_pay(entries, base, DAYS)
	assert over == 0
	hourly = overtime.hourly_wage(base, DAYS)
	total = sum(overtime.entry_pay(d, n, kind, hourly) for _day, d, n, kind in entries)
	assert within == overtime.half_up(total)


def test_hours_above_the_monthly_limit_are_taxable_and_the_two_parts_add_up():
	rng = random.Random(3)
	base = fake.base(rng)
	entries = fake.overtime_entries(rng, 52)
	within, over = overtime.overtime_pay(entries, base, DAYS)
	hourly = overtime.hourly_wage(base, DAYS)
	total = overtime.half_up(sum(overtime.entry_pay(d, n, kind, hourly) for _day, d, n, kind in entries))
	assert within + over == total
	assert over > 0
	# All entries of one rate: the over-limit share is the minutes above 40 hours.
	minutes = sum(d + n for _day, d, n, _kind in entries)
	assert over == pytest.approx(total * (minutes - overtime.MONTH_LIMIT_MINUTES) / minutes, abs=1)


def test_an_entry_crossing_the_limit_is_split_by_its_minutes():
	base = fake.base(random.Random(4))
	hourly = overtime.hourly_wage(base, DAYS)
	entries = [
		(date(2027, 1, 4), overtime.MONTH_LIMIT_MINUTES - 60, 0, "NT"),
		(date(2027, 1, 5), 120, 0, "NT"),
	]
	pay_first = overtime.entry_pay(entries[0][1], 0, "NT", hourly)
	pay_second = overtime.entry_pay(120, 0, "NT", hourly)
	within, over = overtime.overtime_pay(entries, base, DAYS)
	assert within == overtime.half_up(pay_first + pay_second / 2)
	assert over == overtime.half_up(pay_first + pay_second) - within


def test_the_yearly_limit_takes_the_room_left_of_the_year():
	rng = random.Random(5)
	base = fake.base(rng)
	entries = fake.overtime_entries(rng, 10)
	minutes = sum(d + n for _day, d, n, _kind in entries)
	hourly = overtime.hourly_wage(base, DAYS)
	total = sum(overtime.entry_pay(d, n, kind, hourly) for _day, d, n, kind in entries)
	room = 5 * 60  # five hours left of the year's 200
	within, over = overtime.overtime_pay(entries, base, DAYS, overtime.YEAR_LIMIT_MINUTES - room)
	assert within == pytest.approx(float(total) * room / minutes, abs=1)
	assert within + over == overtime.half_up(total)
	# A year already used up: all of it is over the limit.
	assert overtime.overtime_pay(entries, base, DAYS, overtime.YEAR_LIMIT_MINUTES) == (
		0,
		overtime.half_up(total),
	)


def test_no_overtime_pays_nothing_and_a_month_without_days_is_refused():
	assert overtime.overtime_pay([], fake.base(random.Random(6)), DAYS) == (0, 0)
	with pytest.raises(ValueError, match="no standard days"):
		overtime.hourly_wage(fake.base(random.Random(6)), 0)


def test_the_hourly_wage_is_an_exact_fraction_rounded_once_at_the_end():
	assert overtime.hourly_wage(7, DAYS) == Fraction(7) / Fraction("22.5") / overtime.HOURS_PER_DAY
	base = fake.base(random.Random(10))
	one = [(date(2027, 1, 4), 60, 0, "NT")]
	assert overtime.overtime_pay(one, base, DAYS) == (
		overtime.half_up(overtime.hourly_wage(base, DAYS) * Fraction(3, 2)),
		0,
	)


# ---------------------------------------------------------------- months and statuses


def test_only_a_month_with_a_reviewed_policy_runs():
	for allowed in ("2027-01", "2027-02", "2027-03"):
		month.require_verified(allowed)
	for refused in ("2026-12", "2027-04", "2028-01"):
		with pytest.raises(vn_payroll.UnverifiedPayrollPolicy, match=refused):
			month.require_verified(refused)


def test_a_month_in_another_region_is_refused():
	with pytest.raises(vn_payroll.UnverifiedPayrollPolicy, match="region 1"):
		month.require_verified("2027-01", region=1)


def test_a_month_that_is_not_a_month_is_refused():
	with pytest.raises(ValueError, match="YYYY-MM"):
		month.require_verified("2027-1")


def test_a_policy_ending_inside_the_month_refuses_the_month(monkeypatch):
	short = vn_payroll.policy(date(2027, 1, 1), date(2027, 1, 20), (2,))
	monkeypatch.setattr(vn_payroll, "VERIFIED_POLICIES", (short,))
	with pytest.raises(vn_payroll.UnverifiedPayrollPolicy, match="crosses"):
		month.require_verified("2027-01")


def test_the_statuses_follow_one_line_with_a_way_back_to_the_inputs():
	line = [month.DRAFT, month.LOCKED, month.INPUTS, month.DRAFTED, month.PUBLISHED, month.CONFIRMED]
	assert month.STATUSES == (*line, month.PAID, month.CLOSED, month.LARK_CLOSED)
	main = month.STATUSES[:-1]  # `Closed by Lark` is the other end, of the months of 2026
	for here, there in pairwise(main):
		assert month.can_move(here, there), (here, there)
	assert month.MOVES[month.CLOSED] == ()
	for back in (month.DRAFTED, month.PUBLISHED, month.CONFIRMED):
		assert month.can_move(back, month.INPUTS)
	# Paid pay is never reopened and no step is skipped.
	assert not month.can_move(month.PAID, month.INPUTS)
	assert not month.can_move(month.DRAFT, month.INPUTS)
	assert not month.can_move(month.INPUTS, month.PUBLISHED)
	assert set(month.MOVES) == set(month.STATUSES)


# ---------------------------------------------------------------- slip fields


def test_a_full_month_of_official_staff_is_insured_and_paid_in_full():
	fields = month.slip_fields("2027-01", DAYS, "CT", DAYS, False)
	assert fields == {
		"custom_vn_payroll_region": vn_payroll.PAYROLL_REGION,
		"custom_vn_payroll_month": "2027-01",
		"custom_vn_month_days": DAYS,
		"custom_vn_standard_days": DAYS,
		"custom_vn_paid_days": DAYS,
		"custom_vn_new_ls_days": 0,
		"custom_vn_insured": 1,
	}


def test_a_stage_deduction_lowers_the_position_days_and_paid_days_stop_there():
	fields = month.slip_fields("2027-01", DAYS, "PT", DAYS, False)
	assert fields["custom_vn_standard_days"] == DAYS - 4
	assert fields["custom_vn_paid_days"] == DAYS - 4
	assert fields["custom_vn_insured"] == 0  # part-time staff are not official


def test_full_cong_pays_the_standard_days_whatever_was_worked():
	fields = month.slip_fields("2027-01", DAYS, "CT", 3, True)
	assert fields["custom_vn_paid_days"] == DAYS


def test_fourteen_unpaid_standard_days_carry_no_insurance():
	assert month.slip_fields("2027-01", DAYS, "CT", DAYS - 14, False)["custom_vn_insured"] == 0
	assert month.slip_fields("2027-01", DAYS, "CT", DAYS - 13.5, False)["custom_vn_insured"] == 1


def test_a_joiner_is_counted_on_the_days_of_the_first_salary_row():
	assert (
		month.slip_fields("2027-01", DAYS, "CT", 7, False, new_ls_days=7, joiner=True)["custom_vn_insured"]
		== 0
	)
	assert (
		month.slip_fields("2027-01", DAYS, "CT", 7, False, new_ls_days=7, joiner=False)["custom_vn_insured"]
		== 0
	)
	full = month.slip_fields("2027-01", DAYS, "CT", 20, False, new_ls_days=20, joiner=True)
	assert full["custom_vn_insured"] == 1


def test_every_slip_field_of_the_run_is_a_declared_custom_field():
	from vet_hrm.payroll.fields import SLIP_FIELDS

	declared = {field["fieldname"] for field in SLIP_FIELDS}
	assert set(month.slip_fields("2027-01", DAYS, "CT", DAYS, False)) <= declared


# ---------------------------------------------------------------- bank file


def slips(rng, *employees):
	return [{"employee": e, "net_pay": fake.net_pay(rng)} for e in employees]


def test_each_paid_employee_has_a_row_and_the_others_are_listed_by_id():
	rng = random.Random(7)
	banks = {e: fake.bank(rng, e) for e in ("E3", "E1")}
	banks["E4"] = {**fake.bank(rng, "E4"), "account": "  "}
	lines = [*slips(rng, "E3", "E1", "E2", "E4"), {"employee": "E5", "net_pay": 0}]
	banks["E5"] = fake.bank(rng, "E5")
	rows, problems = bank_file.rows(lines, banks)
	assert [r[bank_file.COLUMNS[0]] for r in rows] == ["E1", "E3"]
	assert problems == {"no_bank": ["E2", "E4"], "no_net_pay": ["E5"]}
	first = rows[0]
	assert first[bank_file.COLUMNS[4]] == lines[1]["net_pay"]
	assert first[bank_file.COLUMNS[2]] == banks["E1"]["account"]


def test_a_problem_never_carries_a_value():
	rng = random.Random(8)
	lines = slips(rng, "E1")
	_rows, problems = bank_file.rows(lines, {})
	assert str(lines[0]["net_pay"]) not in repr(problems)


def test_the_workbook_keeps_account_numbers_and_holders_as_text():
	openpyxl = pytest.importorskip("openpyxl")
	rng = random.Random(9)
	banks = {"E1": fake.bank(rng, "E1")}
	banks["E1"]["holder"] = "=1+1"
	lines = slips(rng, "E1")
	rows, _problems = bank_file.rows(lines, banks)
	sheet = openpyxl.load_workbook(io.BytesIO(bank_file.workbook_bytes(rows))).active
	assert [c.value for c in sheet[1]] == list(bank_file.COLUMNS)
	assert sheet.max_row == 2
	account, holder, amount = sheet["C2"], sheet["D2"], sheet["E2"]
	assert account.value == banks["E1"]["account"]
	assert account.value.startswith("0")
	assert (holder.value, holder.data_type) == ("=1+1", "s")
	assert amount.value == lines[0]["net_pay"]


def test_the_workbook_names_the_unconfirmed_employees_on_a_second_sheet_and_only_then():
	openpyxl = pytest.importorskip("openpyxl")
	rng = random.Random(10)
	banks = {"E1": fake.bank(rng, "E1")}
	rows, _problems = bank_file.rows(slips(rng, "E1"), banks)
	plain = openpyxl.load_workbook(io.BytesIO(bank_file.workbook_bytes(rows)))
	assert plain.sheetnames == [bank_file.SHEET]
	marked = openpyxl.load_workbook(io.BytesIO(bank_file.workbook_bytes(rows, ["E2", "E7"])))
	assert marked.sheetnames == [bank_file.SHEET, bank_file.UNCONFIRMED_SHEET]
	assert marked.active.title == bank_file.SHEET  # the bank reads the first sheet, unchanged
	assert [c.value for row in marked[bank_file.UNCONFIRMED_SHEET].iter_rows() for c in row] == [
		bank_file.COLUMNS[0],
		"E2",
		"E7",
	]
	held = openpyxl.load_workbook(io.BytesIO(bank_file.workbook_bytes(rows, ["E2"], ["E8"])))
	assert held.sheetnames == [bank_file.SHEET, bank_file.UNCONFIRMED_SHEET, bank_file.WITHHELD_SHEET]
	assert [c.value for row in held[bank_file.WITHHELD_SHEET].iter_rows() for c in row] == [
		bank_file.COLUMNS[0],
		"E8",
	]


# ---------------------------------------------------------------- the check before the bank file


def transfer(employee, amount=1000, account="0123456789", bank="Bank A"):
	"""A row of the transfer sheet with round made-up values."""
	return dict(zip(bank_file.COLUMNS, (employee, bank, account, "Holder", amount), strict=True))


def test_two_records_of_one_employee_give_no_row_and_a_reason_of_their_own():
	rng = random.Random(11)
	records = [(employee, fake.bank(rng, employee)) for employee in ("E1", "E2", "E1")]
	rows, problems = bank_file.transfers(slips(rng, "E1", "E2", "E3"), records)
	assert [r[bank_file.COLUMNS[0]] for r in rows] == ["E2"]
	assert problems == {"no_bank": ["E3"], "duplicate_bank": ["E1"]}


def test_a_person_with_pay_on_one_of_two_slips_is_not_listed_without_pay():
	paid = {"bank": "Bank A", "account": "0123456789", "holder": "Holder"}
	lines = [
		{"employee": employee, "net_pay": net}
		for employee, net in (("E1", 0), ("E1", 1000), ("E2", 0), ("E3", 0), ("E3", 1000))
	]
	rows, problems = bank_file.rows(lines, {"E1": paid, "E2": paid})
	assert [row[bank_file.COLUMNS[0]] for row in rows] == ["E1"]
	assert problems == {"no_net_pay": ["E2"], "no_bank": ["E3"]}


def test_one_account_is_shared_however_it_is_typed_and_each_account_is_a_group_of_its_own():
	rows = [
		transfer("E1", account="0123 456.789"),
		transfer("E2", account="55-55"),
		transfer("E3", account="0123-456-789", bank="Bank A, city branch"),
		transfer("E4", account="5555"),
	]
	assert bank_file.shared_accounts(rows) == [["E1", "E3"], ["E2", "E4"]]


def test_two_slips_of_one_person_and_accounts_without_a_digit_are_no_shared_account():
	rows = [
		transfer("E1"),
		transfer("E1"),
		transfer("E2", account="123456789"),  # a leading zero is part of the number
		transfer("E3", account="-"),
		transfer("E4", account="none"),
	]
	assert bank_file.shared_accounts(rows) == []


def test_an_account_number_with_another_character_or_no_digit_is_odd():
	accounts = {
		"E1": "0123 456.789-0",
		"E2": "0123456789 (old)",
		"E3": "O123456789",
		"E4": "0123\u2013456789",
		"E5": "-",
	}
	rows = [transfer(employee, account=account) for employee, account in accounts.items()]
	assert bank_file.odd_accounts(rows) == ["E2", "E3", "E4", "E5"]


def test_a_changed_pay_is_the_one_the_pay_sheet_flags():
	now = {"E1": 1099, "E2": 1100, "E3": 901, "E4": 900, "E5": 1500, "E6": 1500, "E7": 1500, "E8": 0}
	flags = {employee: [] for employee in now} | {
		"E5": [pay_sheet.NEW_JOINER],
		"E6": [pay_sheet.LEAVER, pay_sheet.NO_BANK],
		"E7": [pay_sheet.RAISE],
		"E8": [pay_sheet.NO_BANK],
	}
	# E8 has no row in the file: the sheet flags them all the same.
	rows = [transfer(employee, net) for employee, net in now.items() if net]
	got = bank_file.changes(rows, now, dict.fromkeys(now, 1000), flags, set(now))
	assert got == {"net_changed": ["E2", "E4", "E8"], "first_pay": []}


def test_who_had_no_slip_the_month_before_is_a_first_pay_and_not_a_change():
	rows, now = (
		[transfer("back"), transfer("new"), transfer("same")],
		dict.fromkeys(("back", "new", "same"), 1000),
	)
	flags = {employee: [] for employee in now}
	got = bank_file.changes(rows, now, {"same": 1000}, flags, paid_earlier={"back", "same"})
	assert got == {"net_changed": [], "first_pay": ["back", "new"]}
	# With no month to compare only a pay that is the first of all is told.
	got = bank_file.changes(rows, now, {}, flags, paid_earlier={"back", "same"})
	assert got == {"net_changed": [], "first_pay": ["new"]}


def test_who_works_in_the_month_without_a_slip_is_named_once():
	now = {"paid": 1000, "zero": 0}
	before = {"paid": 1000, "gone": 1000, "both": 1000, "left": 1000, "unpaid": 0}
	staff = {"paid", "zero", "new", "both", "leaver"}
	employed = {"paid", "zero", "new", "both", "gone", "unpaid"}
	assert bank_file.without_slip(now, before, staff, employed) == ["both", "gone", "leaver", "new"]


def test_the_total_is_set_beside_the_file_of_the_month_before():
	rows = [transfer("E1", 1000), transfer("E1", 200), transfer("E2", 800)]
	before = [transfer("E1", 900), transfer("E3", 1400)]
	assert bank_file.summary(rows, before) == {
		"people": 2,
		"total": 2000,
		"previous_total": 2300,
		"change": -300,
	}
	assert bank_file.summary(rows, None) == {
		"people": 2,
		"total": 2000,
		"previous_total": None,
		"change": None,
	}


def test_the_screen_has_words_for_every_reason_of_the_check():
	screen = Path(__file__).parents[1] / "frontend/src/lib/payrun.ts"
	labels = screen.read_text(encoding="utf-8").split("BANK_FILE_LABEL", 1)[1]
	reasons = (*bank_file.BLOCKERS, *bank_file.WARNINGS)
	assert [reason for reason in reasons if f"\n  {reason}: '" not in labels] == []
	# Who has no row in the file: the screen names them all, as the server refuses a file that misses one of them. It takes
	# every blocker, so its own list is the rest of them.
	without_row = {
		"no_bank",
		"duplicate_bank",
		"no_net_pay",
		"no_slip",
		"on_leave",
		"withheld",
		"in_statement",
	}
	left_out = re.search(r"const withoutRow = .*", labels)[0]
	assert set(re.findall(r"'(\w+)'", left_out)) == without_row - set(bank_file.BLOCKERS)
	assert without_row <= set(reasons)
	# A reason that moves to the warnings is no longer asked about before the download: that is a decision, not a tidy-up.
	assert set(bank_file.BLOCKERS) == {"no_bank", "duplicate_bank", "no_net_pay"}


def test_a_held_cycle_counts_for_its_month_and_says_when_it_reaches_into_another():
	def cycle(first, last, released=0):
		return SimpleNamespace(from_date=first, to_date=last, is_salary_released=released)

	start, end = date(2027, 2, 1), date(2027, 2, 28)
	whole = cycle(start, end)
	assert month.held_cycles([whole], start, end) == ([whole], False)
	part = cycle(date(2027, 2, 10), date(2027, 2, 20))
	assert month.held_cycles([part], start, end) == ([part], False)
	for wider in (cycle(date(2027, 1, 10), date(2027, 2, 9)), cycle(date(2027, 2, 10), date(2027, 3, 9))):
		assert month.held_cycles([wider], start, end) == ([wider], True)
	released, other = cycle(start, end, released=1), cycle(date(2027, 3, 1), date(2027, 3, 31))
	assert month.held_cycles([released, other], start, end) == ([], False)
