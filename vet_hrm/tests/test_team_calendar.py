"""The calendar of who is away (`requests.team_calendar`), on the made-up people of `fake_requests`: HR reads everyone or a
department, a direct manager their own reports only, nobody else anything; no answer differs by the type of an absence;
the number of queries does not follow the number of people. Each test is rolled back to a savepoint."""

from unittest.mock import patch

import frappe

from vet_hrm import portal
from vet_hrm.requests import rules, team_calendar
from vet_hrm.requests import self_service as screens
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_request_approvals import ApprovalCase
from vet_hrm.tests.test_requests import BOARD, HR, HR_MANAGER, MANAGER, OTHER, REQUEST, REQUESTER

MONTH = "2027-01"
# A last day before today, both on the clock and in `setUp`.
LONG_AGO = "2026-12-01"
HEALTH = "Nghỉ khám sức khoẻ định kỳ"
SICK = "Nghỉ Ốm đau (Bản thân)"
OTHER_MANAGER = "req-other-manager@example.test"


class TestTeamCalendar(ApprovalCase):
	def setUp(self):
		super().setUp()
		for employee in (self.requester, self.other):
			frappe.db.set_value("Employee", employee, "reports_to", self.manager)
		clock = patch.object(team_calendar, "nowdate", lambda: "2027-01-12")
		clock.start()
		self.addCleanup(clock.stop)

	def as_user(self, user: str, method, *args, **kwargs):
		frappe.set_user(user)
		try:
			return method(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def calendar(self, user: str, month: str = MONTH, **values) -> dict:
		return self.as_user(user, team_calendar.month_absences, month, **values)

	def absence(self, user: str, start: str, end: str, kind: str = rules.SHORT_LEAVE, **values) -> str:
		times = {"start_at": f"{start} 00:00:00", "end_at": f"{end} 23:59:59", "session": rules.FULL_DAY}
		return self.as_user(user, screens.file_request, kind, **(times | values))["name"]

	def stored(self, employee: str, start: str, end: str, kind: str = rules.SHORT_LEAVE, **values) -> None:
		"""A pending request written as it is, for what the form would refuse (months of leave, a new person)."""
		name = self.request(
			kind="Giải trình công", employee=employee, as_user=HR, start_at=f"{MONTH}-04 07:30:00"
		).name
		values = {"request_type": kind, "start_at": f"{start} 00:00:00", "end_at": f"{end} 23:59:59"} | values
		sent = {"status": rules.PENDING, "approval_chain": rules.QLTT, "session": None}
		frappe.db.set_value(REQUEST, name, sent | values)

	def names(self, calendar: dict) -> list[str]:
		return [row["employee_name"] for row in calendar["people"]]

	def absences(self, calendar: dict, name: str) -> list[tuple]:
		[person] = [row for row in calendar["people"] if row["employee_name"] == name]
		return [
			(str(row["from"]), str(row["to"]), row["session"], row["status"]) for row in person["absences"]
		]

	def test_a_direct_manager_sees_all_their_active_reports_and_nobody_else(self):
		self.absence(OTHER, "2027-01-06", "2027-01-07")
		self.absence(HR, "2027-01-06", "2027-01-06")  # reports to nobody
		calendar = self.calendar(MANAGER)
		self.assertEqual(self.names(calendar), ["Test Other", "Test Requester"])
		self.assertEqual(
			self.absences(calendar, "Test Other"), [("2027-01-06", "2027-01-07", None, "Pending")]
		)
		self.assertEqual(self.absences(calendar, "Test Requester"), [])
		self.assertEqual((calendar["size"], calendar["everyone"], calendar["more"]), (2, False, False))
		self.assertIsNone(calendar["departments"])
		self.assertEqual(self.calendar(MANAGER, department=fake.department()), calendar)
		frappe.db.set_value("Employee", self.other, "status", "Left")
		self.assertEqual(self.names(self.calendar(MANAGER)), ["Test Requester"])

	def test_the_manager_of_another_team_sees_that_team_alone(self):
		fake.make_user(OTHER_MANAGER, "Employee")
		other_manager = fake.make_employee("Test Other Manager", OTHER_MANAGER)
		fake.make_employee("Test Far", reports_to=other_manager)
		self.absence(OTHER, "2027-01-06", "2027-01-06")
		self.assertEqual(self.names(self.calendar(OTHER_MANAGER)), ["Test Far"])
		# The manager above both sees the manager who reports to them, not the people below.
		frappe.db.set_value("Employee", other_manager, "reports_to", self.manager)
		self.assertNotIn("Test Far", self.names(self.calendar(MANAGER)))

	def test_hr_sees_who_is_away_of_everyone_and_all_the_people_of_a_department(self):
		self.absence(OTHER, "2027-01-06", "2027-01-06")
		active = frappe.db.count("Employee", {"status": "Active"})
		for user in (HR, HR_MANAGER):
			calendar = self.calendar(user)
			self.assertEqual((calendar["everyone"], calendar["size"]), (True, active))
			self.assertIn("Test Other", self.names(calendar))
			self.assertNotIn("Test Requester", self.names(calendar))
			self.assertIn(fake.department(), calendar["departments"])
		calendar = self.calendar(HR, department=fake.department())
		self.assertFalse(calendar["everyone"])
		self.assertEqual(self.absences(calendar, "Test Requester"), [])
		self.assertLessEqual({"Test HR", "Test Manager", "Test Other"}, set(self.names(calendar)))
		self.assertEqual(calendar["size"], len(calendar["people"]))

	def test_everyone_else_is_refused(self):
		# The viewer, a person without a team, a login without an Employee.
		for user in (BOARD, REQUESTER, "Guest"):
			with self.assertRaises(frappe.PermissionError):
				self.calendar(user)

	def test_a_manager_who_no_longer_works_here_is_refused(self):
		self.calendar(MANAGER)
		for gone in (
			{"relieving_date": LONG_AGO},
			{"relieving_date": None, "status": "Suspended"},
			{"status": "Left"},
		):
			frappe.db.set_value("Employee", self.manager, gone)
			with self.assertRaises(frappe.PermissionError):
				self.calendar(MANAGER)

	def test_the_month_and_the_department_are_checked(self):
		for month in ("2027-13", "2027-1", "0000-01", "2027-01-05", ""):
			with self.assertRaises(frappe.ValidationError):
				self.calendar(HR, month)
		with self.assertRaises(frappe.ValidationError):
			self.calendar(HR, department="No such department")

	def test_a_manager_reads_last_month_to_three_months_ahead_and_hr_any_month(self):
		calendar = self.calendar(MANAGER)
		self.assertEqual((calendar["first_month"], calendar["last_month"]), ("2026-12", "2027-04"))
		for month in ("2026-12", "2027-04"):
			self.calendar(MANAGER, month)
		for month in ("2026-11", "2027-05", "2020-01"):
			with self.assertRaises(frappe.ValidationError):
				self.calendar(MANAGER, month)
			self.assertIsNone(self.calendar(HR, month)["first_month"])

	def test_a_manager_is_not_told_of_a_request_they_are_not_asked_before_it_is_approved(self):
		kind = rules.MOTHERS_LEAVE
		chain = frappe.db.get_value("VET Request Type", kind, "approval_chain")
		self.assertNotIn(rules.QLTT, chain)
		self.stored(self.other, "2027-01-04", "2027-06-30", kind, is_health=1, approval_chain=chain)
		away = [("2027-01-04", "2027-01-31", None, "Pending")]
		self.assertEqual(self.absences(self.calendar(MANAGER), "Test Other"), [])
		self.assertEqual(self.absences(self.calendar(HR), "Test Other"), away)
		# Beside a request for the same days that does wait on them.
		mine = self.absence(REQUESTER, "2027-01-05", "2027-01-05")
		self.assertEqual(self.as_user(MANAGER, screens.request_detail, mine)["team"]["away"], [])
		frappe.db.set_value(REQUEST, {"employee": self.other, "request_type": kind}, "status", rules.APPROVED)
		self.assertEqual(
			self.absences(self.calendar(MANAGER), "Test Other"),
			[("2027-01-04", "2027-01-31", None, "Approved")],
		)

	def test_hr_still_finds_who_has_left_in_the_months_they_worked(self):
		self.stored(self.other, "2027-01-06", "2027-01-06")
		frappe.db.set_value("Employee", self.other, {"status": "Left", "relieving_date": "2027-01-20"})
		self.assertIn("Test Other", self.names(self.calendar(HR)))
		self.assertIn("Test Other", self.names(self.calendar(HR, department=fake.department())))
		self.assertNotIn("Test Other", self.names(self.calendar(HR, "2027-02", department=fake.department())))
		self.assertNotIn("Test Other", self.names(self.calendar(MANAGER)))

	def test_nothing_in_the_answer_differs_by_type(self):
		spans = (
			("2027-01-05", "2027-01-05", rules.FULL_DAY),
			("2027-01-08", "2027-01-09", rules.MORNING),  # over a Saturday, as a paid leave stores it
			("2027-01-16", "2027-01-16", rules.MORNING),
			("2027-01-25", "2027-06-30", None),
		)
		for start, end, session in spans:
			self.stored(self.requester, start, end, session=session)
			for kind in (SICK, HEALTH):
				person = fake.make_employee(f"Test {kind[:8]} {start}", reports_to=self.manager)
				# A sick leave names no morning for its Saturday.
				self.stored(person, start, end, kind, session=None, is_health=1)
		calendar = self.calendar(MANAGER)
		annual = self.absences(calendar, "Test Requester")
		self.assertEqual(
			[row[:3] for row in annual],
			[
				("2027-01-05", "2027-01-05", None),
				("2027-01-08", "2027-01-09", None),
				("2027-01-16", "2027-01-16", None),
				("2027-01-25", "2027-01-31", None),
			],
		)
		others = [row for row in calendar["people"] if row["employee_name"].startswith("Test Ngh")]
		self.assertEqual(len(others), 2 * len(spans))
		for row in others:
			[absence] = self.absences(calendar, row["employee_name"])
			self.assertIn(absence, annual)
		keys = {key for row in calendar["people"] for absence in row["absences"] for key in absence}
		self.assertEqual(keys, {"from", "to", "session", "status"})
		self.assertEqual({key for row in calendar["people"] for key in row}, {"employee_name", "absences"})

	def test_neither_type_nor_reason_nor_request_name_is_told_to_hr_either(self):
		sick = self.absence(OTHER, "2027-01-06", "2027-01-06", SICK)
		leave = self.absence(REQUESTER, "2027-01-07", "2027-01-07", reason="made-up reason")
		for user in (HR, MANAGER):
			text = frappe.as_json(self.calendar(user))
			for secret in (SICK, rules.SHORT_LEAVE, "made-up reason", sick, leave, self.other):
				self.assertNotIn(secret, text)

	def test_only_absences_that_wait_or_are_approved_in_the_month_count(self):
		half = self.absence(OTHER, "2027-01-06", "2027-01-06", rules.HALF_DAY_LEAVE, session=rules.AFTERNOON)
		frappe.db.set_value(REQUEST, half, "status", rules.APPROVED)
		self.stored(self.other, "2027-01-12", "2027-01-12", status=rules.REJECTED)
		self.stored(self.other, "2027-01-13", "2027-01-13", status=rules.CANCELLED)
		self.stored(self.other, "2027-01-14", "2027-01-14", "Giải trình công")
		self.stored(self.other, "2026-12-30", "2026-12-31")
		self.stored(self.other, "2027-02-01", "2027-02-01")
		self.assertEqual(
			self.absences(self.calendar(MANAGER), "Test Other"),
			[("2027-01-06", "2027-01-06", rules.AFTERNOON, "Approved")],
		)

	def test_the_public_holidays_of_the_month_are_named(self):
		self.assertEqual(
			[(str(day["date"]), day["label"]) for day in self.calendar(MANAGER)["holidays"]],
			[("2027-01-01", "Tết Dương lịch")],
		)
		self.assertEqual(self.calendar(MANAGER, "2027-02")["holidays"], [])

	def test_a_list_that_is_cut_says_so_and_shows_nobody_as_not_away(self):
		self.absence(OTHER, "2027-01-06", "2027-01-06")
		self.absence(REQUESTER, "2027-01-06", "2027-01-06")
		with patch.object(team_calendar, "MAX_ROWS", 1):
			calendar = self.calendar(MANAGER)
		self.assertEqual(
			(self.names(calendar), calendar["more"], calendar["size"]), (["Test Other"], True, 2)
		)

	def test_the_card_of_the_home_counts_the_rows_the_calendar_opens_with(self):
		def card(user: str) -> int:
			return self.as_user(user, portal.my_home)["cards"]["team"]

		self.assertEqual(card(MANAGER), len(self.calendar(MANAGER)["people"]))
		self.assertEqual(card(REQUESTER), 0)
		frappe.db.set_value("Employee", self.other, "reports_to", self.hr)
		self.assertEqual(card(HR), 0)  # HR has the calendar of everyone
		frappe.db.set_value("Employee", self.manager, "relieving_date", LONG_AGO)
		self.assertEqual(card(MANAGER), 0)

	def queries(self, user: str) -> int:
		counted, run = [], frappe.db.sql

		def sql(*args, **kwargs):
			counted.append(1)
			return run(*args, **kwargs)

		frappe.clear_cache()
		self.calendar(user)  # the caches of the DocTypes and the roles are full, as on a running site
		with patch.object(frappe.db, "sql", sql):
			self.calendar(user)
		return len(counted)

	def test_the_queries_do_not_grow_with_the_people(self):
		frappe.db.set_value("Employee", self.other, "reports_to", None)
		self.stored(self.requester, "2027-01-06", "2027-01-06")
		few = {user: self.queries(user) for user in (MANAGER, HR)}
		for n in range(19):
			person = fake.make_employee(f"Test Team {n}", reports_to=self.manager)
			self.stored(person, "2027-01-06", "2027-01-07")
		self.assertEqual(len(self.calendar(MANAGER)["people"]), 20)
		many = {user: self.queries(user) for user in (MANAGER, HR)}
		print(
			f"queries of the calendar with 1 and 20 people: manager {few[MANAGER]} and {many[MANAGER]}, HR {few[HR]} and {many[HR]}"
		)
		self.assertEqual(many, few)
		self.assertLessEqual(max(many.values()), 8)
