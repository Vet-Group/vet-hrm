"""HR names the direct manager of a person (`vet_hrm.managers`) on made-up people: who may, whom, and where the requests go
then; and the work entry and the list of who has none (`vet_hrm.workspace`). Each test is rolled back to a savepoint."""

import frappe

from vet_hrm import managers, workspace
from vet_hrm.requests import approval
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_requests import BOARD, MANAGER, OTHER, REQUESTER, RequestsCase

# HR people who are not an Employee: a user who is one is narrowed by the User Permission of their own Employee.
HR_MANAGER = "managers-manager@example.test"
HR = "managers-hr@example.test"


class TestManagers(RequestsCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.make_user(HR_MANAGER, "HR Manager")
		fake.make_user(HR, "HR User")

	def named(self, as_user: str, method, *args):
		frappe.set_user(as_user)
		try:
			return method(*args)
		finally:
			frappe.set_user("Administrator")

	def above(self, employee: str) -> tuple:
		return tuple(frappe.db.get_value("Employee", employee, ["reports_to", "leave_approver"]))

	def test_hr_names_a_manager_and_the_requests_go_to_them(self):
		"""The approver from before is emptied: it would go on getting the requests (`approval.first_approver`)."""
		self.assertEqual(approval.first_approver(self.requester), MANAGER)
		for user, manager, shown, login in (
			(HR_MANAGER, self.other, "", OTHER),
			(HR, self.manager, self.other, MANAGER),
		):
			answer = self.named(user, managers.set_manager, self.requester, manager, shown)
			self.assertEqual((answer["name"], answer["has_account"]), (manager, True))
			self.assertEqual(self.above(self.requester), (manager, None))
			self.assertEqual(approval.first_approver(self.requester), login)
		options = self.named(HR, managers.manager_options, self.requester)
		self.assertEqual((options["manager"], options["manager_name"]), (self.manager, "Test Manager"))

	def test_nobody_without_an_hr_role_reads_or_names_one(self):
		for user in (REQUESTER, MANAGER, BOARD):
			for method, args in (
				(managers.manager_options, (self.requester,)),
				(managers.set_manager, (self.requester, self.other, "")),
			):
				with (
					self.subTest(user=user, method=method.__name__),
					self.assertRaises(frappe.PermissionError),
				):
					self.named(user, method, *args)
		self.assertEqual(self.above(self.requester), (None, MANAGER))

	def test_the_person_those_under_them_and_who_left_cannot_be_named(self):
		self.named(HR, managers.set_manager, self.other, self.requester, "")
		frappe.db.set_value("Employee", self.manager, "status", "Left")
		people = {row["name"] for row in self.named(HR, managers.manager_options, self.requester)["people"]}
		self.assertIn(self.hr, people)
		for refused in (self.requester, self.other, self.manager, "no such person"):
			self.assertNotIn(refused, people)
			with self.subTest(refused=refused), self.assertRaises(frappe.ValidationError):
				self.named(HR, managers.set_manager, self.requester, refused, "")
		self.assertEqual(self.above(self.requester), (None, MANAGER))

	def test_the_line_up_is_followed_through_a_person_who_is_not_active(self):
		self.named(HR, managers.set_manager, self.other, self.requester, "")
		self.named(HR, managers.set_manager, self.manager, self.other, "")
		frappe.db.set_value("Employee", self.other, "status", "Suspended")
		people = {row["name"] for row in self.named(HR, managers.manager_options, self.requester)["people"]}
		self.assertNotIn(self.manager, people)
		with self.assertRaises(frappe.ValidationError):
			self.named(HR, managers.set_manager, self.requester, self.manager, "")

	def test_hr_takes_a_choice_back(self):
		self.named(HR, managers.set_manager, self.requester, self.other, "")
		self.assertEqual(self.named(HR, managers.set_manager, self.requester, "", self.other)["name"], "")
		self.assertEqual(self.above(self.requester), (None, None))

	def test_another_approver_of_the_profile_is_told_until_the_manager_is_saved(self):
		def told() -> str:
			return self.named(HR, managers.manager_options, self.requester)["other_approver"]

		frappe.db.set_value("Employee", self.requester, "reports_to", self.other)
		self.assertEqual(told(), frappe.utils.get_fullname(MANAGER))
		self.named(HR, managers.set_manager, self.requester, self.other, self.other)
		self.assertEqual(told(), "")
		self.assertEqual(approval.first_approver(self.requester), OTHER)

	def test_a_loop_in_old_data_ends_the_walk_up(self):
		above = {"a": "b", "b": "a", "c": "a", "d": None}
		walked = [managers.reaches(who, "b", above) for who in ("b", "a", "c", "d", None)]
		self.assertEqual(walked, [True, True, True, False, False])
		self.assertFalse(managers.reaches("c", "d", above))

	def test_a_change_since_the_screen_was_read_is_refused(self):
		frappe.db.set_value("Employee", self.requester, "reports_to", self.other)
		with self.assertRaises(frappe.ValidationError):
			self.named(HR, managers.set_manager, self.requester, self.manager, "")
		self.assertEqual(self.above(self.requester)[0], self.other)

	def test_who_left_has_nobody_to_pick_and_cannot_be_changed(self):
		frappe.db.set_value("Employee", self.requester, "status", "Left")
		self.assertEqual(self.named(HR, managers.manager_options, self.requester)["people"], [])
		with self.assertRaises(frappe.ValidationError):
			self.named(HR, managers.set_manager, self.requester, self.manager, "")

	def test_a_manager_without_an_enabled_account_is_named_and_said_so(self):
		frappe.db.set_value("User", OTHER, "enabled", 0)
		self.assertFalse(self.named(HR, managers.set_manager, self.requester, self.other, "")["has_account"])
		self.assertNotEqual(approval.first_approver(self.requester), OTHER)

	def test_the_work_counts_the_rows_of_the_list_and_leaves_the_board_out(self):
		def missing() -> tuple[int, set]:
			work = [row for row in workspace.today()["work"] if row["key"] == "no_manager"]
			listed = workspace.employee_list(no_manager=True)
			self.assertEqual(listed["total"], work[0]["count"] if work else 0)
			return listed["total"], {row["name"] for row in listed["rows"]}

		count, names = self.named(HR, missing)
		self.assertLessEqual({self.requester, self.other, self.manager}, names)
		self.named(HR, managers.set_manager, self.requester, self.manager, "")
		frappe.db.set_value("Employee", self.other, "user_id", BOARD)
		after, names = self.named(HR, missing)
		self.assertEqual(after, count - 2)
		self.assertFalse({self.requester, self.other} & names)
		row = next(
			row for row in self.named(HR, workspace.employee_list)["rows"] if row["name"] == self.requester
		)
		self.assertEqual(row["manager_name"], "Test Manager")
		self.assertNotIn("reports_to", row)
