"""The history of one person (`vet_hrm.staff_history`) on a real site: what HR reads, that nobody without pay rights gets an
amount or a hint of one, and who is refused. Made-up people and amounts; each test is rolled back to a savepoint."""

from unittest.mock import patch

import frappe
from frappe.utils import getdate

from vet_hrm import access_fields as A
from vet_hrm import staff_history
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.fake_pay import fake_amount
from vet_hrm.tests.test_requests import BOARD, REQUESTER, RequestsCase

# HR people with no Employee of their own: no User Permission narrows what they read.
HR_MANAGER, HR_USER = "history-hr-manager@example.test", "history-hr-user@example.test"
VIEWER = "history-viewer@example.test"
# Reads employees and nothing of pay; the space is opened to it in the tests that use it.
STAFF_ROLE, STAFF_READER = "Test Staff Reader", "history-staff-reader@example.test"


class TestStaffHistory(RequestsCase):
	def setUp(self):
		super().setUp()
		fake.make_user(HR_MANAGER, "HR Manager")
		fake.make_user(HR_USER, "HR User")
		self.addCleanup(frappe.clear_cache, doctype=staff_history.ASSIGNMENT)
		self.addCleanup(frappe.clear_cache, doctype="Employee")
		doc = frappe.get_doc("Employee", self.requester)
		self.department = doc.department
		doc.append(
			"internal_work_history",
			{"from_date": "2025-01-01", "to_date": "2025-12-31", "department": self.department},
		)
		doc.append("internal_work_history", {"from_date": "2026-01-01", "department": self.department})
		doc.save(ignore_permissions=True)
		self.old, self.new, self.lunch = fake_amount(), fake_amount(), fake_amount()
		self.assignment(self.requester, "2025-01-01", base=self.old)
		self.assignment(self.requester, "2026-01-01", base=self.new, custom_vn_lunch=self.lunch)
		self.hidden = [fake_amount() for _ in range(3)]
		self.assignment(self.requester, "2025-06-01", docstatus=2, base=self.hidden[0])
		self.assignment(self.requester, "2026-06-01", docstatus=0, base=self.hidden[1])
		self.assignment(self.other, "2026-01-01", base=self.hidden[2])

	def assignment(self, employee: str, from_date: str, docstatus: int = 1, **pay) -> None:
		doc = frappe.get_doc(
			{
				"doctype": staff_history.ASSIGNMENT,
				"employee": employee,
				"company": fake.COMPANY,
				"salary_structure": "Made-up structure",
				"from_date": from_date,
				"docstatus": docstatus,
				**pay,
			}
		)
		doc.set_new_name()
		doc.db_insert()

	def rule(self, doctype: str, role: str, permlevel: int = 0) -> None:
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": doctype,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": permlevel,
				"read": 1,
			}
		).insert(ignore_permissions=True)
		frappe.clear_cache(doctype=doctype)

	def drop_rules(self, role: str, permlevels: tuple[int, ...]) -> None:
		where = {"parent": staff_history.ASSIGNMENT, "role": role, "permlevel": ["in", permlevels]}
		self.assertTrue(frappe.db.count("Custom DocPerm", where))
		frappe.db.delete("Custom DocPerm", where)
		frappe.clear_cache(doctype=staff_history.ASSIGNMENT)

	def read(self, user: str, employee: str | None = None) -> dict:
		frappe.set_user(user)
		try:
			return staff_history.employee_history(employee or self.requester)
		finally:
			frappe.set_user("Administrator")

	def assert_no_pay(self, answer: dict) -> None:
		"""`pay` is null and nothing in the answer tells there is any."""
		self.assertIsNone(answer["pay"])
		text = frappe.as_json(answer)
		for amount in (self.old, self.new, self.lunch, *self.hidden):
			self.assertNotIn(str(amount), text)
		self.assertEqual(set(answer), {"employee", "employee_name", "positions", "pay", "lark_until"})
		self.assertEqual(len(answer["positions"]), 2)

	def test_hr_reads_the_positions_and_the_submitted_pay_newest_first(self):
		for user in (HR_MANAGER, HR_USER):
			answer = self.read(user)
			self.assertEqual(
				[(row["from_date"], row["to_date"], row["department"]) for row in answer["positions"]],
				[
					(getdate("2026-01-01"), None, self.department),
					(getdate("2025-01-01"), getdate("2025-12-31"), self.department),
				],
			)
			self.assertEqual(set(answer["positions"][0]), set(staff_history.POSITION_FIELDS))
			self.assertEqual(
				[(row["from_date"], row["base"], row["custom_vn_lunch"]) for row in answer["pay"]],
				[(getdate("2026-01-01"), self.new, self.lunch), (getdate("2025-01-01"), self.old, 0)],
			)
			self.assertEqual(set(answer["pay"][0]), set(staff_history.PAY_FIELDS))

	def test_a_read_of_pay_is_logged_and_not_cached_and_one_without_pay_is_not_logged(self):
		reads = {"reference_document": self.requester, "method": "Pay history read"}
		frappe.local.response_headers.clear()
		self.read(HR_USER)
		self.assertEqual(frappe.db.count("Access Log", {**reads, "user": HR_USER}), 1)
		self.assertEqual(frappe.local.response_headers["Cache-Control"], "private, no-store")
		self.drop_rules("HR User", (A.PAY,))
		self.read(HR_USER)
		self.assertEqual(frappe.db.count("Access Log", reads), 1)

	def test_a_person_of_the_space_outside_the_pay_readers_gets_no_amount(self):
		fake.make_user(STAFF_READER, STAFF_ROLE)
		self.rule("Employee", STAFF_ROLE)
		with patch.object(staff_history, "SPACE_ROLES", (*staff_history.SPACE_ROLES, STAFF_ROLE)):
			self.assert_no_pay(self.read(STAFF_READER))
			# Not even with a rule on the DocType: the readers are those of the pay screens.
			self.rule(staff_history.ASSIGNMENT, STAFF_ROLE)
			self.rule(staff_history.ASSIGNMENT, STAFF_ROLE, A.PAY)
			self.assert_no_pay(self.read(STAFF_READER))

	def test_the_viewer_reads_pay_only_while_the_site_lets_the_role(self):
		fake.make_user(VIEWER, A.VIEWER, STAFF_ROLE)
		self.rule("Employee", STAFF_ROLE)
		self.assertEqual([row["base"] for row in self.read(VIEWER)["pay"]], [self.new, self.old])
		self.drop_rules(A.VIEWER, (A.PAY,))
		self.assert_no_pay(self.read(VIEWER))

	def test_hr_without_the_pay_level_or_the_doctype_gets_no_amount(self):
		self.drop_rules("HR User", (A.PAY,))
		self.assert_no_pay(self.read(HR_USER))
		self.drop_rules("HR User", (0,))
		self.assert_no_pay(self.read(HR_USER))
		self.assertEqual(len(self.read(HR_MANAGER)["pay"]), 2)

	def test_who_is_outside_the_space_or_may_not_read_the_employee_is_refused(self):
		reader = fake.make_user("history-payroll-reader@example.test", "VET Payroll Reader")
		# The person themselves, a pay reader who does not open the space, and the board, which reads no Employee.
		for user in (REQUESTER, reader, BOARD, "Guest"):
			with self.assertRaises(frappe.PermissionError):
				self.read(user)

	def test_someone_without_history_gets_empty_lists(self):
		answer = self.read(HR_MANAGER, self.manager)
		self.assertEqual((answer["positions"], answer["pay"]), ([], []))

	def test_changes_are_made_in_lark_until_the_day_before_the_cutover(self):
		for today, until in (("2026-12-31", getdate("2026-12-31")), ("2027-01-01", None)):
			with patch.object(staff_history, "nowdate", return_value=today):
				self.assertEqual(self.read(HR_MANAGER)["lark_until"], until)
