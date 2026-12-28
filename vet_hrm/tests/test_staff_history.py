"""The history of one person (`vet_hrm.staff_history`) on a real site: what HR reads, that nobody without pay rights gets an
amount or a hint of one, and who is refused. Made-up people and amounts; each test is rolled back to a savepoint."""

from unittest.mock import patch

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_user_permission
from frappe.utils import getdate

from vet_hrm import access_fields as A
from vet_hrm import guards, staff_history
from vet_hrm.errors import VetHrmError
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
		self.department = frappe.db.get_value("Employee", self.requester, "department")
		self.positions(
			("2025-01-01", "2025-12-31", self.department, "Made-up title 1", None),
			("2026-01-01", None, self.department, "Made-up title 2", None),
		)
		self.old, self.new, self.lunch = fake_amount(), fake_amount(), fake_amount()
		# The later one first: the order of the answer is not the one they were made in.
		self.assignment(self.requester, "2026-01-01", base=self.new, custom_vn_lunch=self.lunch)
		self.assignment(self.requester, "2025-01-01", base=self.old)
		self.hidden = [fake_amount() for _ in range(3)]
		self.assignment(self.requester, "2025-06-01", docstatus=2, base=self.hidden[0])
		self.assignment(self.requester, "2026-06-01", docstatus=0, base=self.hidden[1])
		self.assignment(self.other, "2026-01-01", base=self.hidden[2])

	def positions(self, *rows: tuple) -> None:
		doc = frappe.get_doc("Employee", self.requester)
		doc.set(
			"internal_work_history",
			[dict(zip(staff_history.POSITION_FIELDS, row, strict=True)) for row in rows],
		)
		doc.flags.ignore_links = True  # Made-up departments, titles and branches.
		doc.save(ignore_permissions=True)

	def held(self, answer: dict) -> list[tuple]:
		return [
			(str(row["from_date"]), str(row["to_date"]), *(row[field] for field in staff_history.PLACE))
			for row in answer["positions"]
		]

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
		self.assertEqual(
			set(answer),
			{"employee", "employee_name", "positions", "pay", "positions_lark_until", "pay_lark_until"},
		)
		self.assertIsNone(answer["pay_lark_until"])
		self.assertEqual(len(answer["positions"]), 2)

	def test_hr_reads_the_positions_and_the_submitted_pay_newest_first(self):
		for user in (HR_MANAGER, HR_USER):
			answer = self.read(user)
			self.assertEqual(
				self.held(answer),
				[
					("2026-01-01", "None", self.department, "Made-up title 2", None),
					("2025-01-01", "2025-12-31", self.department, "Made-up title 1", None),
				],
			)
			self.assertEqual(set(answer["positions"][0]), {*staff_history.POSITION_FIELDS, "upcoming"})
			self.assertEqual(
				[(row["from_date"], row["base"], row["custom_vn_lunch"]) for row in answer["pay"]],
				[(getdate("2026-01-01"), self.new, self.lunch), (getdate("2025-01-01"), self.old, 0)],
			)
			self.assertEqual(set(answer["pay"][0]), {*staff_history.PAY_FIELDS, "to_date", "upcoming"})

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

	def test_hr_without_the_doctype_but_with_its_pay_level_gets_no_amount(self):
		self.drop_rules("HR User", (0,))
		self.assertTrue(
			frappe.db.exists(
				"Custom DocPerm",
				{"parent": staff_history.ASSIGNMENT, "role": "HR User", "permlevel": A.PAY, "read": 1},
			)
		)
		self.assert_no_pay(self.read(HR_USER))

	def test_a_user_permission_narrows_the_pay_or_the_whole_person(self):
		add_user_permission("Employee", self.other, HR_USER, applicable_for=staff_history.ASSIGNMENT)
		answer = self.read(HR_USER)
		self.assertEqual((len(answer["positions"]), answer["pay"]), (2, []))
		add_user_permission("Employee", self.other, HR_MANAGER)
		with self.assertRaises(frappe.PermissionError):
			self.read(HR_MANAGER)

	def test_a_failing_read_of_pay_tells_no_amount(self):
		get_list = frappe.get_list

		# Only the read of pay fails: Frappe itself lists the User Permissions.
		def failing(doctype, *args, **kwargs):
			if doctype == staff_history.ASSIGNMENT:
				raise Exception(f"row ({self.requester}, {self.new})")
			return get_list(doctype, *args, **kwargs)

		with (
			patch.object(staff_history.frappe, "get_list", failing),
			self.assertRaises(VetHrmError) as raised,
		):
			self.read(HR_MANAGER)
		self.assertEqual(str(raised.exception), f"Exception on Employee {self.requester}")
		self.assertEqual((raised.exception.__cause__, raised.exception.__context__), (None, None))

	def test_a_position_value_above_the_level_of_the_reader_is_left_out(self):
		child = "Employee Internal Work History"
		self.addCleanup(frappe.clear_cache, doctype=child)
		make_property_setter(child, "designation", "permlevel", A.PII, "Int")
		fake.make_user(STAFF_READER, STAFF_ROLE)
		self.rule("Employee", STAFF_ROLE)
		with patch.object(staff_history, "SPACE_ROLES", (*staff_history.SPACE_ROLES, STAFF_ROLE)):
			answer = self.read(STAFF_READER)
		self.assertNotIn("Made-up title", frappe.as_json(answer))
		self.assertEqual({row["department"] for row in answer["positions"]}, {self.department})

	def test_a_row_that_only_changes_the_pay_is_part_of_its_position(self):
		one, two = self.department, "Made-up department 2"
		self.positions(
			("2025-01-01", "2025-06-30", one, "Title 1", "Branch 1"),
			("2025-07-01", "2025-12-31", one, None, None),  # Pay only, the cells left empty.
			("2026-01-01", "2026-03-31", one, "Title 1", "Branch 1"),  # Pay only, all cells filled.
			("2026-04-01", "2026-06-30", one, "Title 2", None),
			(
				"2026-07-01",
				None,
				two,
				None,
				None,
			),  # Another department: the title and the branch are not known.
		)
		self.drop_rules("HR User", (A.PAY,))
		answer = self.read(HR_USER)
		self.assertEqual(
			self.held(answer),
			[
				("2026-07-01", "None", two, None, None),
				("2026-04-01", "2026-06-30", one, "Title 2", "Branch 1"),
				("2025-01-01", "2026-03-31", one, "Title 1", "Branch 1"),
			],
		)
		# The day the pay changed shows nowhere for who may not read pay.
		self.assertIsNone(answer["pay"])
		self.assertNotRegex(frappe.as_json(answer), "2025-0[67]|2025-12|2026-01")

	def test_a_return_to_the_same_position_shows_the_time_away(self):
		self.positions(
			("2025-01-01", "2025-06-30", self.department, "Title 1", None),
			("2026-01-01", None, self.department, "Title 1", None),
		)
		self.assertEqual(
			self.held(self.read(HR_MANAGER)),
			[
				("2026-01-01", "None", self.department, "Title 1", None),
				("2025-01-01", "2025-06-30", self.department, "Title 1", None),
			],
		)

	def test_a_stored_end_after_the_next_start_is_cut(self):
		self.positions(
			("2025-01-01", "2026-12-31", self.department, "Title 1", None),
			("2026-01-01", None, self.department, "Title 2", None),
		)
		self.assertEqual(self.held(self.read(HR_MANAGER))[1][:2], ("2025-01-01", "2025-12-31"))

	def test_a_row_replaced_on_the_day_it_started_was_never_held(self):
		self.positions(
			("2025-01-01", "2025-12-31", self.department, "Title 1", None),
			("2026-01-01", "2025-12-31", self.department, "Title 2", None),
			("2026-01-01", None, self.department, "Title 3", None),
		)
		self.assertEqual(
			self.held(self.read(HR_MANAGER)),
			[
				("2026-01-01", "None", self.department, "Title 3", None),
				("2025-01-01", "2025-12-31", self.department, "Title 1", None),
			],
		)

	def test_one_row_at_most_reads_as_the_current_one(self):
		self.positions(
			("2025-01-01", None, self.department, "Title 1", None),
			("2026-01-01", None, self.department, "Title 2", None),
		)

		def days(today: str) -> list:
			with patch.object(staff_history, "nowdate", return_value=today):
				answer = self.read(HR_MANAGER)
			shown = [
				[(str(row["from_date"]), str(row["to_date"]), row["upcoming"]) for row in answer[block]]
				for block in ("positions", "pay")
			]
			self.assertEqual(*shown)
			return shown[0]

		first = ("2025-01-01", "2025-12-31", False)
		self.assertEqual(days("2025-12-31"), [("2026-01-01", "None", True), first])
		self.assertEqual(days("2026-01-01"), [("2026-01-01", "None", False), first])
		leaving = {"status": "Left", "relieving_date": "2026-03-31"}
		frappe.db.set_value("Employee", self.requester, leaving)
		self.assertEqual(days("2026-05-01"), [("2026-01-01", "2026-03-31", False), first])

	def test_who_is_outside_the_space_or_may_not_read_the_employee_is_refused(self):
		reader = fake.make_user("history-payroll-reader@example.test", "VET Payroll Reader")
		# The person themselves, a pay reader who does not open the space, and the board, which reads no Employee.
		for user in (REQUESTER, reader, BOARD, "Guest"):
			with self.assertRaises(frappe.PermissionError):
				self.read(user)

	def transfer(self, employee: str, date: str, cutover: str = "2025-01-01", **new):
		"""A submitted Employee Transfer of HR, its rows as the form makes them. hrms submits none of a day to come."""
		meta, held = frappe.get_meta("Employee"), frappe.get_doc("Employee", employee)
		doc = frappe.get_doc(
			{
				"doctype": "Employee Transfer",
				"employee": employee,
				"company": held.company,
				"transfer_date": date,
				"transfer_details": [
					{
						"property": meta.get_field(field).label,
						"fieldname": field,
						"current": held.get(field),
						"new": value,
					}
					for field, value in new.items()
				],
			}
		)
		frappe.set_user(HR_USER)
		try:
			with patch.object(guards, "CUTOVER", getdate(cutover)):
				doc.insert()
				doc.submit()
		finally:
			frappe.set_user("Administrator")
		return doc

	def test_a_transfer_moves_the_person_and_adds_the_position(self):
		old, title = frappe.get_doc("Employee", self.requester), self.title("Made-up title 3")
		self.titled(self.requester)
		approver = fake.make_user("history-approver@example.test", "Leave Approver")
		self.transfer(
			self.requester, "2026-06-01", designation=title, reports_to=self.other, leave_approver=approver
		)
		new = frappe.get_doc("Employee", self.requester)
		self.assertEqual((new.designation, new.reports_to, new.leave_approver), (title, self.other, approver))
		self.assertEqual((new.department, new.status, new.user_id), (old.department, old.status, old.user_id))
		self.assertEqual(
			self.held(self.read(HR_MANAGER))[:2],
			[
				("2026-06-01", "None", self.department, title, None),
				("2026-01-01", "2026-05-31", self.department, self.title("Made-up title 2"), None),
			],
		)

	def test_a_transfer_of_the_department_alone_keeps_the_title_and_the_branch(self):
		self.titled(self.requester)
		other = frappe.db.get_value("Department", {"name": ["!=", self.department], "is_group": 0})
		title = self.title("Made-up title 3")
		self.transfer(self.requester, "2026-12-01", designation=title)
		with patch.object(staff_history, "CUTOVER", getdate("2026-12-01")):
			self.transfer(self.requester, "2026-12-10", department=other)
			self.assertEqual(
				self.held(self.read(HR_MANAGER))[:2],
				[
					("2026-12-10", "None", other, title, None),
					("2026-12-01", "2026-12-09", self.department, title, None),
				],
			)
			# A correction on the same day names the title only and keeps the new department.
			self.transfer(self.requester, "2026-12-10", designation=self.title("Made-up title 4"))
			self.assertEqual(
				self.held(self.read(HR_MANAGER))[:2],
				[
					("2026-12-10", "None", other, "Made-up title 4", None),
					("2026-12-01", "2026-12-09", self.department, title, None),
				],
			)

	def test_a_transfer_that_could_not_be_undone_is_refused(self):
		self.titled(self.requester)
		title = self.title("Made-up title 3")
		with self.assertRaisesRegex(VetHrmError, "already has a position"):
			self.transfer(self.requester, "2025-12-31", designation=title)
		for field, value in (("create_new_employee_id", 1), ("new_company", "Another made-up company")):
			doc = frappe.new_doc("Employee Transfer")
			doc.update({"employee": self.requester, "company": fake.COMPANY, field: value})
			with self.assertRaisesRegex(VetHrmError, "keeps the employee number", msg=field):
				guards.refuse_position_change_that_cannot_be_undone(doc)
		with self.assertRaisesRegex(VetHrmError, "Lark Base"):
			self.transfer(self.requester, "2026-12-01", cutover="2027-01-01", reports_to=self.other)
		# A draft made before the cutover for the day itself is fine, as is a position on the day of the newest one.
		draft = frappe.new_doc("Employee Transfer")
		draft.update({"employee": self.requester, "company": fake.COMPANY, "transfer_date": "2027-01-01"})
		draft.append("transfer_details", {"fieldname": "designation", "new": title})
		guards.refuse_position_change_that_cannot_be_undone(draft)
		joined = frappe.db.get_value("Employee", self.other, "date_of_joining")
		frappe.db.delete("Employee Internal Work History", {"parent": self.other})
		for doctype, table, day in (
			("Employee Transfer", "transfer_details", "transfer_date"),
			("Employee Promotion", "promotion_details", "promotion_date"),
		):
			doc = frappe.new_doc(doctype)
			doc.update(
				{"employee": self.other, "company": fake.COMPANY, day: frappe.utils.add_days(joined, -1)}
			)
			row = doc.append(table, {"fieldname": "designation", "new": title})
			with (
				patch.object(guards, "CUTOVER", getdate("1990-01-01")),
				self.assertRaisesRegex(VetHrmError, "already has a position", msg=doctype),
			):
				guards.refuse_position_change_that_cannot_be_undone(doc)
			row.fieldname = "company"
			with self.assertRaisesRegex(VetHrmError, "keeps the employee number", msg=doctype):
				guards.refuse_position_change_that_cannot_be_undone(doc)
		# A new manager is no position: any day from the cutover on will do.
		self.transfer(self.requester, "2025-12-31", reports_to=self.other)
		self.assertEqual(frappe.db.get_value("Employee", self.requester, "reports_to"), self.other)

	def test_a_transfer_or_promotion_cannot_be_cancelled(self):
		"""hrms deletes the work history by value and not by employee: the rows of others with the same date go too."""
		title = self.title("Made-up title 3")
		self.titled(self.requester)
		first = self.transfer(self.requester, "2026-06-01", designation=title)
		self.transfer(self.other, "2026-06-01", designation=title)

		def rows() -> int:
			return frappe.db.count("Employee Internal Work History", {"parent": self.other})

		before = rows()
		with self.assertRaises(VetHrmError):
			first.reload().cancel()
		self.assertEqual(rows(), before)
		self.assertEqual(frappe.db.get_value("Employee", self.requester, "designation"), title)

	def test_a_copy_of_a_pay_row_keeps_every_amount_and_not_its_lark_key(self):
		"""What "Duplicate" of the Desk makes: how HR writes the next row without typing every allowance again."""
		amounts = {field: fake_amount() for field in staff_history.AMOUNTS}
		self.assignment(self.requester, "2026-07-01", custom_lark_legacy_key="made-up-key", **amounts)
		row = frappe.get_last_doc(
			staff_history.ASSIGNMENT, {"employee": self.requester, "from_date": "2026-07-01"}
		)
		copy = frappe.copy_doc(row, ignore_no_copy=False)
		self.assertEqual({field: copy.get(field) for field in amounts}, amounts)
		self.assertIsNone(copy.custom_lark_legacy_key)

	def title(self, name: str) -> str:
		if not frappe.db.exists("Designation", name):
			frappe.get_doc({"doctype": "Designation", "designation_name": name}).insert()
		return name

	def titled(self, employee: str) -> None:
		"""The titles of the made-up rows exist, as they do for a real person: a transfer saves the whole Employee."""
		for row in frappe.get_doc("Employee", employee).internal_work_history:
			self.title(row.designation)

	def test_someone_without_history_gets_empty_lists(self):
		answer = self.read(HR_MANAGER, self.manager)
		self.assertEqual((answer["positions"], answer["pay"]), ([], []))

	def test_pay_moves_to_erp_after_its_last_copy_and_positions_at_the_cutover(self):
		position, pay = getdate("2026-12-31"), getdate("2026-12-30")
		for today, expected in (
			("2026-12-30", (position, pay)),
			("2026-12-31", (position, None)),
			("2027-01-01", (None, None)),
		):
			with patch.object(staff_history, "nowdate", return_value=today):
				answer = self.read(HR_MANAGER)
				self.assertEqual((answer["positions_lark_until"], answer["pay_lark_until"]), expected)
