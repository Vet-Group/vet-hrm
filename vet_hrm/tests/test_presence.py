"""Who is at work today (`attendance.presence`), on the made-up people of `fake_requests` with the clock set: what a
person counts as through the day, whom nobody waits for, who may ask, and that the number of queries does not follow the
number of people. Each test is rolled back to a savepoint."""

from unittest.mock import patch

import frappe
from frappe.permissions import add_user_permission
from frappe.utils import get_datetime

from vet_hrm import portal
from vet_hrm.attendance import presence, workday
from vet_hrm.requests import rules
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_request_approvals import ApprovalCase
from vet_hrm.tests.test_requests import BOARD, HR, MANAGER, REQUEST, REQUESTER

MONDAY, SATURDAY = "2027-01-04", "2027-01-02"
HEALTH = "Nghỉ khám sức khoẻ định kỳ"
# An HR user with no Employee of their own: no User Permission narrows what they read.
HR_READER = "presence-hr@example.test"


class TestPresence(ApprovalCase):
	def setUp(self):
		super().setUp()
		workday.install()
		fake.make_user(HR_READER, "HR User")
		# Only the four people of the class: other classes may leave theirs.
		frappe.db.set_value(
			"Employee",
			{"name": ["not in", [self.manager, self.requester, self.other, self.hr]]},
			"status",
			"Inactive",
		)
		opened = patch.object(portal, "_is_open", return_value=True)
		self.opened = opened.start()
		self.addCleanup(opened.stop)

	def at(self, clock: str, day: str = MONDAY, user: str = HR_READER) -> dict:
		frappe.set_user(user)
		try:
			with patch.object(presence, "now_datetime", lambda: get_datetime(f"{day} {clock}")):
				return presence.today()
		finally:
			frappe.set_user("Administrator")

	def punch(
		self, employee: str, clock: str, day: str = MONDAY, source: str | None = "self", place: int = 1
	):
		doc = frappe.new_doc("Employee Checkin")
		doc.update(
			{
				"name": frappe.generate_hash(length=10),
				"employee": employee,
				"time": f"{day} {clock}",
				workday.CHECKIN_SOURCE: source,
				workday.CHECKIN_LOCATION_VALID: place,
			}
		)
		doc.db_insert()

	def approved(
		self, kind: str, session: str = rules.FULL_DAY, employee: str | None = None, day: str = MONDAY
	):
		name = self.request(as_user=HR, employee=employee or self.requester).name
		frappe.db.set_value(
			REQUEST,
			name,
			{
				"request_type": kind,
				"session": session,
				"status": rules.APPROVED,
				"start_at": f"{day} 00:00:00",
				"end_at": f"{day} 23:59:59",
			},
		)

	def counts(self, answer: dict) -> tuple:
		"""(expected, punched, waiting, away), whose parts always add up."""
		self.assertEqual(
			answer["expected"], answer["punched"] + answer["waiting"] + len(answer["missing"]), answer
		)
		return tuple(answer[key] for key in ("expected", "punched", "waiting", "away"))

	def group(self, answer: dict, key: str) -> dict:
		return {row["employee_name"]: row for row in answer[key]}

	def test_nobody_is_missing_until_the_minute_that_makes_an_arrival_late(self):
		self.punch(self.requester, "07:05:00")
		early = self.at("07:10:00")
		self.assertEqual((self.counts(early), early["starts_at"]), ((4, 1, 3, 0), "07:30"))
		self.assertEqual(self.counts(self.at("07:30:59")), (4, 1, 3, 0))
		late = self.at("07:45:00")
		self.assertEqual((self.counts(late), late["starts_at"]), ((4, 1, 0, 0), None))
		self.assertEqual(set(self.group(late, "missing")), {"Test Manager", "Test Other", "Test HR"})
		self.assertEqual(late["now"], f"{MONDAY} 07:45:00")

	def test_who_came_late_is_who_the_engine_says_came_late(self):
		self.punch(self.requester, "07:29:00")
		self.punch(self.requester, "09:45:00")  # the first punch of the session is the one that tells
		self.punch(self.other, "07:40:00")
		self.punch(self.hr, "08:20:00")
		self.punch(self.manager, "11:32:00")
		answer = self.at("11:40:00")
		self.assertEqual(self.counts(answer), (4, 4, 0, 0))
		late = self.group(answer, "late")
		self.assertEqual(
			{name: (row["time"], row["no_credit"]) for name, row in late.items()},
			{"Test Other": ("07:40", False), "Test HR": ("08:20", True)},
		)
		self.assertEqual(
			[(r["employee_name"], r["time"]) for r in answer["no_in"]], [("Test Manager", "11:32")]
		)
		self.assertEqual(
			set(late["Test HR"]), {"employee", "employee_name", "department", "time", "no_credit"}
		)

	def test_late_after_lunch_is_late_with_that_time(self):
		self.punch(self.requester, "07:20:00")
		self.punch(self.requester, "11:31:00")
		self.punch(self.requester, "13:10:00")
		self.assertEqual(self.group(self.at("13:15:00"), "late")["Test Requester"]["time"], "13:10")

	def test_an_approved_late_arrival_is_not_late_and_marks_who_is_not_in_yet(self):
		self.approved("Đi trễ", rules.MORNING)
		self.assertTrue(self.group(self.at("07:40:00"), "missing")["Test Requester"]["late_request"])
		self.punch(self.requester, "07:50:00")
		self.assertEqual(self.at("07:55:00")["late"], [])

	def test_a_punch_that_does_not_count_leaves_the_person_missing_with_a_mark(self):
		self.punch(self.requester, "07:20:00", place=0)
		self.punch(self.other, "07:20:00", source="hr")
		self.punch(self.hr, "07:20:00", source=None)
		answer = self.at("07:45:00")
		self.assertEqual(self.counts(answer), (4, 0, 0, 0))
		self.assertEqual(
			{name for name, row in self.group(answer, "missing").items() if row["uncounted_punch"]},
			{"Test Requester", "Test Other", "Test HR"},
		)

	def test_who_an_approved_leave_or_request_takes_off_the_day_is_away_and_no_type_is_told(self):
		leave, _ = self.approved_leave(from_date=MONDAY, to_date=MONDAY)  # approved, HR has not posted it yet
		frappe.db.set_value("Leave Application", leave.name, "status", "Open")
		self.approved("Làm việc từ xa / tại nhà", employee=self.other)
		self.approved(HEALTH, employee=self.hr)
		answer = self.at("08:00:00")
		self.assertEqual(self.counts(answer), (1, 0, 0, 3))
		self.assertNotIn("Nghỉ", frappe.as_json(answer))
		frappe.db.set_value("Leave Application", leave.name, {"status": "Approved", "docstatus": 1})
		self.assertEqual(self.counts(self.at("08:00:00")), (1, 0, 0, 3))

	def test_a_pending_request_takes_nobody_off(self):
		self.request(kind=rules.BUSINESS_TRIP, session=rules.FULL_DAY)
		self.assertEqual(self.counts(self.at("08:00:00")), (4, 0, 0, 0))

	def test_a_half_day_is_expected_for_the_other_half(self):
		self.approved(rules.BUSINESS_TRIP, rules.MORNING)
		self.approved(rules.BUSINESS_TRIP, rules.AFTERNOON, employee=self.other)
		morning = self.at("08:00:00")
		self.assertEqual(self.counts(morning), (4, 0, 1, 0))
		self.assertNotIn("Test Requester", self.group(morning, "missing"))
		self.assertIn("Test Requester", self.group(self.at("13:05:00"), "missing"))
		self.punch(self.requester, "12:55:00")
		answer = self.at("13:05:00")
		self.assertEqual([answer[key] for key in ("late", "no_in")], [[], []])

	def test_a_saturday_has_a_morning_only(self):
		self.approved(rules.BUSINESS_TRIP, rules.MORNING, day=SATURDAY)
		self.punch(self.other, "07:25:00", SATURDAY)
		answer = self.at("14:00:00", SATURDAY)
		self.assertEqual(self.counts(answer), (3, 1, 0, 1))
		self.assertEqual(answer["no_in"], [])

	def test_a_sunday_a_holiday_and_a_closed_check_in_have_no_figures(self):
		self.assertEqual(
			self.at("08:00:00", "2027-01-03"),
			{"now": "2027-01-03 08:00:00", "state": "sunday", "holiday": None},
		)
		holiday = self.at("08:00:00", "2027-01-01")
		self.assertEqual((holiday["state"], holiday["holiday"]), ("holiday", "Tết Dương lịch"))
		self.assertEqual(self.at("08:00:00", "2026-12-30")["state"], "closed")  # before the first day
		self.opened.return_value = False
		self.assertEqual(self.at("08:00:00")["state"], "closed")
		self.punch(self.requester, "07:20:00")  # it closed during the day: what was punched still counts
		self.assertEqual(self.at("08:00:00")["punched"], 1)

	def test_who_need_not_punch_or_does_not_work_here_today_is_not_expected(self):
		frappe.db.set_value("Employee", self.requester, "date_of_joining", "2027-01-05")
		frappe.db.set_value("Employee", self.other, "relieving_date", "2027-01-03")
		self.assertEqual(self.counts(self.at("08:00:00")), (2, 0, 0, 0))
		frappe.db.set_value("Employee", self.hr, workday.WORK_STATUS, workday.ON_MATERNITY)
		self.assertEqual(self.counts(self.at("08:00:00")), (1, 0, 0, 0))
		with patch.object(workday, "full_cong", lambda employees, months: [{self.manager}]):
			self.assertEqual(self.counts(self.at("08:00:00")), (0, 0, 0, 0))

	def test_the_holiday_of_one_person_takes_only_them_off(self):
		name = "VET HRM Presence Test"
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": name,
				"from_date": "2027-01-01",
				"to_date": "2027-12-31",
				"holidays": [{"holiday_date": MONDAY, "description": "Nghỉ riêng"}],
			}
		).insert(ignore_permissions=True)
		fake.assign_holiday_list(self.requester, name, "2027-01-01")
		self.assertEqual(self.counts(self.at("08:00:00")), (3, 0, 0, 0))

	def test_hr_and_the_board_may_ask_and_a_direct_manager_may_not(self):
		frappe.db.set_value("Employee", self.requester, "reports_to", self.manager)
		for user in (MANAGER, REQUESTER):
			with self.assertRaises(frappe.PermissionError):
				self.at("08:00:00", user=user)
		self.assertTrue(all(row["department"] for row in self.at("08:00:00")["missing"]))
		# The board reads no employee record, so no department, as on the attendance board.
		board = self.at("08:00:00", user=BOARD)
		self.assertEqual(self.counts(board), (4, 0, 0, 0))
		self.assertEqual({row["department"] for row in board["missing"]}, {None})

	def test_a_user_permission_leaves_nothing_of_the_other_people(self):
		self.punch(self.other, "07:40:00")
		self.approved(rules.BUSINESS_TRIP, employee=self.manager)
		self.assertEqual(self.counts(self.at("08:00:00")), (3, 1, 0, 1))
		add_user_permission("Employee", self.requester, HR_READER, ignore_permissions=True)
		# The HR user of the class is bound to their own Employee, so reads only that one.
		for user, name in ((HR_READER, "Test Requester"), (HR, "Test HR")):
			answer = self.at("08:00:00", user=user)
			self.assertEqual(self.counts(answer), (1, 0, 0, 0))
			self.assertEqual([set(self.group(answer, key)) for key in ("late", "missing")], [set(), {name}])
		self.opened.return_value = False
		self.assertEqual(self.at("08:00:00")["state"], "closed")  # the punch of another person does not show
		self.assertEqual(self.at("08:00:00", user=BOARD)["state"], "open")

	def test_the_queries_do_not_grow_with_the_people(self):
		def queries() -> int:
			counted, run = [], frappe.db.sql

			def sql(*args, **kwargs):
				counted.append(1)
				return run(*args, **kwargs)

			with patch.object(frappe.db, "sql", sql):
				self.at("08:00:00")
			return len(counted)

		self.approved(rules.BUSINESS_TRIP)
		self.punch(self.other, "07:40:00")
		frappe.clear_cache()
		few = queries()
		for number in range(8):
			employee = fake.make_employee(f"Test Presence {number}")
			self.punch(employee, "07:40:00")
		frappe.clear_cache()
		many, warm = queries(), queries()
		print(
			f"queries of presence: {few} with 4 people and {many} with 12 from empty caches, {warm} after that"
		)
		self.assertLessEqual(many, few)
		self.assertLessEqual(warm, 25)
