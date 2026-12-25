"""Pure checks of the report of a month: its window, who is employed at the end of a month, the sums of a month and of its
departments, what is not known, the bands of the staff, and the shape of the endpoint read from its source (no site
needed). Made-up people."""

import ast
from datetime import date
from pathlib import Path

from vet_hrm import access_fields
from vet_hrm import hr_report_rules as report
from vet_hrm.requests import rules

TREE = ast.parse(
	(Path(__file__).resolve().parents[1] / "vet_hrm" / "hr_report.py").read_text(encoding="utf-8")
)
LEAVE = (rules.SHORT_LEAVE, rules.UNPAID_LEAVE)
NOVEMBER, DECEMBER = "2026-11", "2026-12"


def person(joined=date(2025, 1, 1), last_day=None, department="Kho", status="Active"):
	return {
		"department": department,
		"date_of_joining": joined,
		"relieving_date": last_day,
		"status": status,
	}


def staff(someone, *months):
	"""The figures of the staff in each month for one person."""
	rows = report.by_month(report.staff_entries({"A": someone}, list(months)), list(months))
	return [(row["people"], row["joined"], row["left"]) for row in rows]


def request_day(day, session=rules.FULL_DAY, kind=rules.SHORT_LEAVE):
	return {"date": day, "session": session, "type": kind}


def test_the_window_is_the_month_and_the_eleven_before_it_over_a_new_year():
	months = report.window("2027-02")
	assert len(months) == 12
	assert months[0] == "2026-03"
	assert months[-3:] == ["2026-12", "2027-01", "2027-02"]


def test_a_last_working_day_at_the_end_of_the_month_counts_in_it_and_not_in_the_next():
	assert staff(person(last_day=date(2026, 11, 30)), NOVEMBER, DECEMBER) == [(1, 0, 1), (0, 0, 0)]
	assert staff(person(last_day=date(2026, 11, 29)), NOVEMBER, DECEMBER) == [(0, 0, 1), (0, 0, 0)]


def test_who_joined_and_left_in_the_same_month_is_counted_in_both_and_not_at_its_end():
	assert staff(person(date(2026, 11, 2), date(2026, 11, 20)), "2026-10", NOVEMBER) == [(0, 0, 0), (0, 1, 1)]


def test_a_first_day_at_the_end_of_the_month_counts_in_it():
	assert staff(person(date(2026, 11, 30)), "2026-10", NOVEMBER, DECEMBER) == [
		(0, 0, 0),
		(1, 1, 0),
		(1, 0, 0),
	]


def test_who_left_without_a_date_is_in_no_month():
	assert staff(person(status="Left"), NOVEMBER) == [(0, 0, 0)]


def test_a_leave_day_weighs_as_its_session_does_paid_or_not():
	asked = {
		NOVEMBER: {
			"A": [
				request_day(date(2026, 11, 2)),
				request_day(date(2026, 11, 3), rules.MORNING),
				request_day(date(2026, 11, 4), kind=rules.UNPAID_LEAVE),
				request_day(date(2026, 11, 7)),  # a Saturday, half a day from this month on
				request_day(date(2026, 11, 5), kind=rules.BUSINESS_TRIP),
			]
		}
	}
	entries = report.leave_entries(asked, {"A": person()}, LEAVE)
	assert report.by_month(entries, [NOVEMBER])[0]["leave_days"] == 3


def test_leave_and_overtime_outside_the_employment_do_not_count():
	people = {"A": person(date(2026, 11, 3), date(2026, 11, 5))}
	days = [date(2026, 11, day) for day in (2, 3, 5, 6)]
	leave = report.leave_entries({NOVEMBER: {"A": [request_day(day) for day in days]}}, people, LEAVE)
	overtime = report.overtime_entries([("A", day, 90) for day in days], people)
	row = report.by_month([*leave, *overtime], [NOVEMBER])[0]
	assert (row["leave_days"], row["overtime_hours"]) == (2, 3)


def test_a_month_without_any_record_is_not_known_and_a_month_with_one_is_zero():
	people = {"A": person(), "B": person(department="Thiết kế")}
	entries = [*report.staff_entries(people, [NOVEMBER, DECEMBER]), (DECEMBER, "A", "paid_days", 20.5)]
	entries += report.zero_entries(entries, people)
	november, december = report.by_month(entries, [NOVEMBER, DECEMBER])
	known = dict.fromkeys(report.FIGURES) | {"people": 2, "joined": 0, "left": 0}
	assert november == {"month": NOVEMBER, **known}
	assert december == {"month": DECEMBER, **known, "paid_days": 20.5, "leave_days": 0, "overtime_hours": 0}


def test_a_total_without_its_days_has_no_flags():
	entries = [(NOVEMBER, name, "paid_days", 20) for name in "AB"]
	entries += [(NOVEMBER, "A", "late", 3.0), (NOVEMBER, "B", "late", None), (NOVEMBER, "A", "early", 0.0)]
	row = report.by_month(entries, [NOVEMBER])[0]
	assert (row["paid_days"], row["late"], row["early"], row["forgot_out"]) == (40, None, 0, None)


def test_the_departments_add_up_to_the_month_and_who_has_none_comes_last():
	people = {
		"A": person(department=None),
		"B": person(department=""),
		"C": person(department="Đóng gói"),
		"D": person(department="Kho"),
		"E": person(department="Kho", last_day=date(2026, 11, 10)),
		"F": person(department="Phòng cũ", last_day=date(2025, 6, 30)),
	}
	entries = report.staff_entries(people, [NOVEMBER, DECEMBER])
	entries += [(NOVEMBER, name, "paid_days", 20.25) for name in "ABCD"] + [(DECEMBER, "D", "paid_days", 9)]
	rows = report.by_department(entries, NOVEMBER, people)
	assert [row["department"] for row in rows] == ["Đóng gói", "Kho", None]
	assert [(row["people"], row["left"], row["paid_days"]) for row in rows] == [
		(1, 0, 20.25),
		(1, 1, 20.25),
		(2, 0, 40.5),
	]
	month = report.by_month(entries, [NOVEMBER])[0]
	for figure in ("people", "joined", "left", "paid_days"):
		assert sum(row[figure] for row in rows) == month[figure]


def test_the_exact_birthday_starts_the_next_band():
	def age(born, on=date(2026, 11, 30)):
		return report.band(born, on, report.AGE_BANDS)

	assert age(date(2001, 12, 1)) == "under_25"
	assert age(date(2001, 11, 30)) == "25_34"
	assert age(date(1991, 12, 1)) == "25_34"
	assert age(date(1991, 11, 30)) == "35_44"
	assert age(date(1981, 12, 1)) == "35_44"
	assert age(date(1981, 11, 30)) == "from_45"
	assert age(None) is None


def test_the_exact_anniversary_starts_the_next_band():
	def seniority(joined, on=date(2026, 11, 30)):
		return report.band(joined, on, report.SENIORITY_BANDS)

	assert seniority(date(2025, 12, 1)) == "under_1"
	assert seniority(date(2025, 11, 30)) == "1_3"
	assert seniority(date(2023, 12, 1)) == "1_3"
	assert seniority(date(2023, 11, 30)) == "3_5"
	assert seniority(date(2021, 12, 1)) == "3_5"
	assert seniority(date(2021, 11, 30)) == "from_5"


def test_an_empty_field_is_a_line_of_its_own_and_an_empty_band_stays():
	assert report.tally(["Nữ", "", "Nam", "Nữ", None]) == [
		{"value": "Nữ", "count": 2},
		{"value": "Nam", "count": 1},
		{"value": None, "count": 2},
	]
	assert report.tally(["from_45", None], report.AGE_BANDS) == [
		{"value": "under_25", "count": 0},
		{"value": "25_34", "count": 0},
		{"value": "35_44", "count": 0},
		{"value": "from_45", "count": 1},
		{"value": None, "count": 1},
	]
	assert report.tally([]) == []


def test_the_contract_in_force_is_the_newest_one_begun_and_not_over():
	trial = (date(2026, 1, 1), date(2026, 2, 28), "Thử việc")
	fixed = (date(2026, 3, 1), date(2026, 11, 30), "Có thời hạn")
	coming = (date(2026, 12, 1), date.max, "Không thời hạn")
	contracts = [coming, trial, fixed]
	assert report.in_force(contracts, date(2026, 2, 28)) == "Thử việc"
	assert report.in_force(contracts, date(2026, 11, 30)) == "Có thời hạn"
	assert report.in_force(contracts, date(2026, 12, 31)) == "Không thời hạn"
	assert report.in_force([trial, fixed], date(2026, 12, 31)) is None
	assert report.in_force(contracts, date(2025, 12, 31)) is None


def test_the_requests_are_one_row_for_each_type_the_most_asked_for_first():
	rows = [
		{"request_type": rules.EXPLANATION, "status": rules.PENDING, "n": 1},
		{"request_type": rules.DESIGN_OVERTIME, "status": rules.APPROVED, "n": 3},
		{"request_type": rules.SHORT_LEAVE, "status": rules.APPROVED, "n": 4},
		{"request_type": rules.SHORT_LEAVE, "status": rules.REJECTED, "n": 1},
	]
	assert report.requests_by_type(rows) == [
		{"request_type": rules.SHORT_LEAVE, "approved": 4, "pending": 0, "rejected": 1},
		{"request_type": rules.DESIGN_OVERTIME, "approved": 3, "pending": 0, "rejected": 0},
		{"request_type": rules.EXPLANATION, "approved": 0, "pending": 1, "rejected": 0},
	]


def test_the_types_a_reader_outside_hr_is_not_told_of_are_health_and_the_suspended_contract():
	health = {kind["request_type"] for kind in rules.REQUEST_TYPES if kind["is_health"]}
	assert {rules.MOTHERS_LEAVE, "Nghỉ Ốm đau (Bản thân)"} < health
	assert set(report.WITHHELD) == health | {"Tạm hoãn Hợp đồng lao động"}


def test_the_endpoint_is_one_typed_read_that_checks_the_role_first():
	(method,) = (
		node
		for node in TREE.body
		if isinstance(node, ast.FunctionDef)
		and any("whitelist" in ast.unparse(d) for d in node.decorator_list)
	)
	assert ast.unparse(method.decorator_list[0]) == "frappe.whitelist(methods=['GET'])"
	assert "rate_limit" in ast.unparse(method.decorator_list[1])
	assert all(arg.annotation for arg in method.args.args)
	assert ast.unparse(method.body[1]) == "frappe.only_for(workspace.SPACE_ROLES)"


def test_the_fields_read_for_everyone_are_neither_pay_nor_personal():
	fields = {
		node.targets[0].id: set(ast.literal_eval(node.value))
		for node in TREE.body
		if isinstance(node, ast.Assign) and node.targets[0].id in ("EMPLOYEE_FIELDS", "PERSONAL_FIELDS")
	}
	restricted = access_fields.FIELDS["Employee"]
	assert fields["EMPLOYEE_FIELDS"].isdisjoint(name for names in restricted.values() for name in names)
	assert fields["PERSONAL_FIELDS"] <= set(restricted[access_fields.PII])
	assert set(access_fields.LEVEL_ROLES[access_fields.PII]) == set(access_fields.HR)
