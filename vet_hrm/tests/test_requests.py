"""Requests and salary advances on made-up people (`fake_requests`): who files, who reads, what a save may change, and
that an advance amount reaches only its readers. Each test is rolled back to a savepoint."""

import json

import frappe
from frappe.desk.form.load import getdoc
from frappe.permissions import add_permission
from frappe.tests import IntegrationTestCase

from vet_hrm.requests import approval, rules
from vet_hrm.requests import leave_types as masters
from vet_hrm.tests import fake_requests as fake

REQUEST, ADVANCE = approval.REQUEST, approval.ADVANCE
NOTE = "VET HR Request Health Note"
REQUESTER = "req-requester@example.test"
OTHER = "req-other@example.test"
MANAGER = "req-manager@example.test"
HR = "req-hr@example.test"
HR_MANAGER = "req-hr-manager@example.test"
BOARD = "req-board@example.test"
LEVEL_0 = "req-level0@example.test"
LEVEL_0_ROLE = "VET HRM Test Level 0"


class RequestsCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()
		masters.install()
		fake.make_user(REQUESTER, "Employee")
		fake.make_user(OTHER, "Employee")
		fake.make_user(MANAGER, "Employee")
		fake.make_user(HR, "HR User", "Employee")
		fake.make_user(HR_MANAGER, "HR Manager", "Employee")
		fake.make_user(BOARD, rules.VIEWER)
		fake.make_user(LEVEL_0, fake.ensure_role(LEVEL_0_ROLE))
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the users of the many classes on this one are made once
		cls.manager = fake.make_employee("Test Manager", MANAGER)
		cls.requester = fake.make_employee("Test Requester", REQUESTER, leave_approver=MANAGER)
		cls.other = fake.make_employee("Test Other", OTHER)
		cls.hr = fake.make_employee("Test HR", HR)

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("requests_test")
		self.addCleanup(frappe.db.rollback, save_point="requests_test")
		self.addCleanup(frappe.set_user, "Administrator")

	def request(self, as_user: str = REQUESTER, kind: str = "Giải trình công", **values):
		frappe.set_user(as_user)
		doc = frappe.get_doc(
			{
				"doctype": REQUEST,
				"request_type": kind,
				"session": rules.MORNING,
				"start_at": "2027-01-04 07:30:00",
				"end_at": "2027-01-04 11:30:00",
				**values,
			}
		).insert()
		frappe.set_user("Administrator")
		return doc

	def read_back(self, doctype: str, name: str) -> str:
		"""What `getdoc` (the form, Version rows included) hands the session user, as text."""
		frappe.local.response = frappe._dict(docs=[])
		getdoc(doctype, name)
		return frappe.as_json(frappe.local.response)

	def decide(self, doc, **values):
		"""Change status fields as the approval actions do."""
		doc.reload()
		doc.update(values)
		doc.flags[approval.DECISION_FLAG] = approval._DECISION_TOKEN
		doc.save(ignore_permissions=True, ignore_version=False)
		return doc


class TestMasters(RequestsCase):
	def test_request_types_leave_types_and_leave_application_fields(self):
		masters.install()  # safe to run again
		seeded = {t["request_type"] for t in rules.REQUEST_TYPES}
		self.assertLessEqual(seeded, set(frappe.get_all("VET Request Type", pluck="name")))
		self.assertEqual(frappe.db.get_value("VET Request Type", "Tăng ca", "is_overtime"), 1)
		self.assertEqual(
			frappe.db.get_value("VET Request Type", rules.OVER_3_DAYS, "approval_chain"), rules.CHAINS[2]
		)
		self.assertEqual(frappe.db.get_value("Leave Type", rules.ANNUAL_LEAVE, "allow_negative"), 1)
		self.assertEqual(frappe.db.get_value("Leave Type", rules.UNPAID, "is_lwp"), 1)
		meta = frappe.get_meta("Leave Application")
		self.assertEqual(meta.get_field("custom_request_type").options, "VET Request Type")
		self.assertEqual(meta.get_field("custom_session").fieldtype, "Select")

	def test_an_hr_edit_of_a_request_type_is_kept(self):
		frappe.db.set_value("VET Request Type", "Đi trễ", "may_use_annual_leave", 0)
		masters.install()
		self.assertEqual(frappe.db.get_value("VET Request Type", "Đi trễ", "may_use_annual_leave"), 0)

	def test_the_advance_amount_is_pay_data_and_kept_out_of_versions_and_lists(self):
		meta = frappe.get_meta(ADVANCE)
		amount = meta.get_field("amount")
		self.assertEqual((amount.permlevel, amount.in_list_view, amount.in_standard_filter), (8, 0, 0))
		self.assertEqual(meta.track_changes, 0)
		self.assertEqual(
			{p.role for p in meta.permissions if p.permlevel == 8} - {"Employee"},
			{*rules.HR_ROLES, rules.VIEWER},
		)


class TestFiling(RequestsCase):
	def test_a_requester_files_for_their_own_employee_as_draft(self):
		doc = self.request()
		self.assertEqual((doc.employee, doc.status), (self.requester, rules.DRAFT))

	def test_a_requester_cannot_file_for_someone_else(self):
		with self.assertRaises(frappe.PermissionError):
			self.request(employee=self.other)

	def test_hr_files_for_an_employee(self):
		doc = self.request(as_user=HR, employee=self.other)
		self.assertEqual(doc.employee, self.other)

	def test_a_new_request_cannot_start_approved_or_carry_a_lark_number(self):
		with self.assertRaises(frappe.ValidationError):
			self.request(status=rules.APPROVED)
		with self.assertRaises(frappe.ValidationError):
			self.request(lark_request_no="RQ-FAKE-1")

	def test_status_changes_only_through_the_approval_actions(self):
		doc = self.request()
		frappe.set_user(HR)
		doc = frappe.get_doc(REQUEST, doc.name)
		doc.status = rules.APPROVED
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_a_sent_request_keeps_what_the_requester_typed(self):
		doc = self.decide(self.request(), status=rules.PENDING, waiting_on=rules.QLTT)
		frappe.set_user(REQUESTER)
		doc = frappe.get_doc(REQUEST, doc.name)
		doc.end_at = "2027-01-04 10:00:00"
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_a_health_request_carries_no_reason(self):
		with self.assertRaises(frappe.ValidationError):
			self.request(kind="Nghỉ khám sức khoẻ định kỳ", reason="made-up reason")
		self.request(kind="Nghỉ khám sức khoẻ định kỳ")

	def test_the_health_note_stays_with_hr_while_the_request_keeps_its_history(self):
		self.assertEqual(
			(frappe.get_meta(REQUEST).track_changes, frappe.get_meta(NOTE).track_changes), (1, 0)
		)
		self.assertEqual({p.role for p in frappe.get_meta(NOTE).permissions}, set(rules.HR_ROLES))
		note = "made-up health note"
		doc = self.request(kind="Nghỉ khám sức khoẻ định kỳ")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": NOTE, "request": self.request().name, "note": note}).insert()
		frappe.set_user(HR)
		frappe.get_doc({"doctype": NOTE, "request": doc.name, "note": note}).insert()
		self.assertIn(note, self.read_back(NOTE, doc.name))
		frappe.set_user("Administrator")
		self.decide(doc, status=rules.PENDING, waiting_on=rules.QLTT, current_approver=MANAGER)
		frappe.set_user(HR)
		hr_copy = frappe.get_doc(REQUEST, doc.name)
		hr_copy.override_cong = 0.5
		hr_copy.save(ignore_version=False)
		versions = frappe.get_all("Version", {"ref_doctype": REQUEST, "docname": doc.name}, pluck="data")
		self.assertTrue([v for v in versions if "override_cong" in v])
		self.assertTrue([v for v in versions if "current_approver" in v])
		self.assertNotIn(note, json.dumps(versions))
		frappe.set_user(REQUESTER)
		text = self.read_back(REQUEST, doc.name)
		self.assertIn(doc.name, text)
		self.assertNotIn(note, text)
		for reader, refused in ((REQUESTER, (NOTE,)), (MANAGER, (REQUEST, NOTE))):
			frappe.set_user(reader)
			for doctype in refused:
				with self.assertRaises(frappe.PermissionError):
					self.read_back(doctype, doc.name)

	def test_a_leave_type_is_filed_as_a_leave_application(self):
		with self.assertRaises(frappe.ValidationError):
			self.request(kind="Nghỉ phép (≤ 3 ngày)")

	def test_annual_leave_only_on_a_type_that_may_use_it(self):
		with self.assertRaises(frappe.ValidationError):
			self.request(kind="Giải trình công", uses_annual_leave=1)
		self.assertEqual(self.request(kind="Đi trễ", uses_annual_leave=1).uses_annual_leave, 1)

	def test_hr_overrides_are_hr_only(self):
		doc = self.request()
		frappe.set_user(REQUESTER)
		doc = frappe.get_doc(REQUEST, doc.name)
		doc.override_cong = 1
		doc.save()
		self.assertFalse(frappe.db.get_value(REQUEST, doc.name, "override_cong"))
		frappe.set_user(HR)
		doc = frappe.get_doc(REQUEST, doc.name)
		doc.override_cong = 1
		doc.save()
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "override_cong"), 1)


class TestReading(RequestsCase):
	def test_a_requester_reads_only_their_own_requests(self):
		mine = self.request()
		theirs = self.request(as_user=OTHER)
		frappe.set_user(REQUESTER)
		self.assertEqual(frappe.get_list(REQUEST, pluck="name"), [mine.name])
		self.assertFalse(frappe.has_permission(REQUEST, "read", doc=theirs.name))
		frappe.set_user(HR)
		self.assertEqual(set(frappe.get_list(REQUEST, pluck="name")), {mine.name, theirs.name})

	def test_an_approver_reads_a_request_only_while_it_waits_on_them(self):
		doc = self.decide(
			self.request(), status=rules.PENDING, waiting_on=rules.QLTT, current_approver=MANAGER
		)
		frappe.set_user(MANAGER)
		self.assertEqual(frappe.get_list(REQUEST, pluck="name"), [doc.name])
		self.assertTrue(frappe.has_permission(REQUEST, "read", doc=doc.name))
		self.assertFalse(frappe.has_permission(REQUEST, "write", doc=doc.name))
		frappe.set_user("Administrator")
		self.decide(doc, waiting_on=rules.HCNS, current_approver=None)
		frappe.set_user(MANAGER)
		self.assertEqual(frappe.get_list(REQUEST, pluck="name"), [])
		self.assertFalse(frappe.has_permission(REQUEST, "read", doc=doc.name))

	def test_a_named_manager_lists_only_what_waits_on_their_step(self):
		doc = self.decide(
			self.request(), status=rules.PENDING, waiting_on=rules.HCNS, current_approver=MANAGER
		)
		self.assertIsNone(doc.current_approver)  # a step other than the direct manager's names nobody
		frappe.db.set_value(REQUEST, doc.name, "current_approver", MANAGER)  # a stale name left in the table
		frappe.set_user(MANAGER)
		self.assertEqual(frappe.get_list(REQUEST, pluck="name"), [])
		self.assertFalse(frappe.has_permission(REQUEST, "read", doc=doc.name))

	def test_the_board_reads_a_request_only_at_the_ceo_step(self):
		doc = self.decide(self.request(kind="Nghỉ việc"), status=rules.PENDING, waiting_on=rules.HCNS)
		frappe.set_user(BOARD)
		self.assertEqual(frappe.get_list(REQUEST, pluck="name"), [])
		frappe.set_user("Administrator")
		self.decide(doc, waiting_on=rules.CEO)
		frappe.set_user(BOARD)
		self.assertEqual(frappe.get_list(REQUEST, pluck="name"), [doc.name])


class TestAdvance(RequestsCase):
	def advance(self, as_user: str = REQUESTER, **values):
		frappe.set_user(as_user)
		doc = frappe.get_doc(
			{
				"doctype": ADVANCE,
				"advance_date": "2027-01-10",
				"kind": "Ứng lương",
				"amount": fake.FAKE_AMOUNT,
				**values,
			}
		).insert()
		frappe.set_user("Administrator")
		return doc

	def test_the_requester_reads_their_own_amount_and_nobody_else_does(self):
		doc = self.advance()
		frappe.set_user(REQUESTER)
		self.assertIn(str(fake.FAKE_AMOUNT), self.read_back(ADVANCE, doc.name))
		frappe.set_user(OTHER)
		self.assertEqual(frappe.get_list(ADVANCE, pluck="name"), [])
		with self.assertRaises(frappe.PermissionError):
			self.read_back(ADVANCE, doc.name)
		frappe.set_user(MANAGER)
		self.assertFalse(frappe.has_permission(ADVANCE, "read", doc=doc.name))
		for reader in (HR, BOARD):
			frappe.set_user(reader)
			self.assertEqual(frappe.get_list(ADVANCE, pluck="name"), [doc.name])
		self.assertTrue(frappe.has_permission(ADVANCE, "print", doc=doc.name))
		self.assertFalse(frappe.has_permission(ADVANCE, "write", doc=doc.name))
		self.assertFalse(frappe.has_permission(ADVANCE, "delete", doc=doc.name))

	def test_a_level_0_reader_gets_no_amount(self):
		# The rule is gone with the rollback; the cached meta must follow it.
		self.addCleanup(frappe.clear_cache, doctype=ADVANCE)
		self.addCleanup(frappe.db.rollback, save_point="requests_test")
		add_permission(ADVANCE, LEVEL_0_ROLE, 0)
		employee = fake.make_employee("Test Level Zero", LEVEL_0)
		# Employee creation grants Employee: remove it to exercise a genuinely level-0 reader.
		user = frappe.get_doc("User", LEVEL_0)
		user.set("roles", [{"role": LEVEL_0_ROLE}])
		user.save(ignore_permissions=True)
		self.assertNotIn("Employee", frappe.get_roles(LEVEL_0))
		self.assertFalse(set(frappe.get_roles(LEVEL_0)) & {*rules.HR_ROLES, rules.VIEWER})
		doc = self.advance(as_user=HR, employee=employee)
		frappe.set_user(LEVEL_0)
		text = self.read_back(ADVANCE, doc.name)
		self.assertIn(doc.name, text)
		self.assertNotIn(str(fake.FAKE_AMOUNT), text)

	def test_an_advance_starts_as_draft_and_its_status_moves_only_by_a_decision(self):
		doc = self.advance()
		frappe.set_user(HR)
		doc = frappe.get_doc(ADVANCE, doc.name)
		doc.status = rules.APPROVED
		with self.assertRaises(frappe.ValidationError):
			doc.save()


class TestDesignOvertime(RequestsCase):
	RATE, PRICE = "VET Designer OT Rate", "VET Designer OT Price"
	ITEM = "VET Test Design Item"

	def setUp(self):
		super().setUp()
		frappe.get_doc({"doctype": self.RATE, "item": self.ITEM}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": self.PRICE, "item": self.ITEM, "unit_price": fake.FAKE_AMOUNT}).insert(
			ignore_permissions=True
		)

	def design(self, items, **values):
		return self.request(kind=rules.DESIGN_OVERTIME, design_items=items, **values)

	def test_the_type_is_a_leader_then_hr_request_and_not_overtime_by_the_hour(self):
		masters.install()
		self.assertEqual(
			frappe.db.get_value("VET Request Type", rules.DESIGN_OVERTIME, ["approval_chain", "is_overtime"]),
			(rules.CHAINS[1], 0),
		)

	def test_a_request_lists_items_with_quantities(self):
		doc = self.design([{"item": self.ITEM, "quantity": 3}])
		self.assertEqual([(row.item, row.quantity) for row in doc.design_items], [(self.ITEM, 3)])

	def test_items_are_required_positive_and_listed_once(self):
		for items in (
			[],
			[{"item": self.ITEM, "quantity": 0}],
			[{"item": self.ITEM, "quantity": 1}, {"item": self.ITEM, "quantity": 2}],
		):
			with self.assertRaises(frappe.ValidationError):
				self.design(items)

	def test_a_quantity_has_a_ceiling(self):
		self.design([{"item": self.ITEM, "quantity": 1000}])
		with self.assertRaises(frappe.ValidationError):
			self.design([{"item": self.ITEM, "quantity": 1001}])

	def test_another_type_has_no_items(self):
		with self.assertRaises(frappe.ValidationError):
			self.request(design_items=[{"item": self.ITEM, "quantity": 1}])

	def test_the_items_freeze_once_the_request_is_sent(self):
		doc = self.decide(
			self.design([{"item": self.ITEM, "quantity": 1}]), status=rules.PENDING, waiting_on=rules.QLTT
		)
		doc.reload()
		doc.design_items[0].quantity = 2
		doc.flags[approval.DECISION_FLAG] = approval._DECISION_TOKEN
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)

	def test_a_disabled_item_is_not_picked_for_a_new_request(self):
		frappe.db.set_value(self.RATE, self.ITEM, "disabled", 1)
		with self.assertRaises(frappe.ValidationError):
			self.design([{"item": self.ITEM, "quantity": 1}])

	def test_the_unit_price_is_for_hr_only(self):
		self.assertIsNone(frappe.get_meta(self.RATE).get_field("unit_price"))
		self.assertEqual(frappe.get_meta(self.PRICE).get_field("unit_price").permlevel, 8)
		doc = self.design([{"item": self.ITEM, "quantity": 1}])
		for user in (REQUESTER, BOARD, LEVEL_0):
			frappe.set_user(user)
			self.assertFalse(frappe.has_permission(self.PRICE, "read"), user)
			with self.assertRaises(frappe.PermissionError, msg=user):
				self.read_back(self.PRICE, self.ITEM)
		frappe.set_user(REQUESTER)
		self.assertTrue(frappe.has_permission(self.RATE, "read", doc=self.ITEM))  # to pick the item
		self.assertNotIn(str(fake.FAKE_AMOUNT), self.read_back(self.RATE, self.ITEM))
		self.assertNotIn(str(fake.FAKE_AMOUNT), self.read_back(REQUEST, doc.name))
		frappe.set_user(HR)
		self.assertIn(str(fake.FAKE_AMOUNT), self.read_back(self.PRICE, self.ITEM))
		self.assertFalse(frappe.has_permission(self.PRICE, "write", doc=self.ITEM))
		frappe.set_user(HR_MANAGER)
		self.assertTrue(frappe.has_permission(self.PRICE, "write", doc=self.ITEM))

	def test_a_rate_row_is_disabled_never_deleted(self):
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc(self.RATE, self.ITEM, ignore_permissions=True)

	def test_a_price_row_is_deleted_by_nobody_and_never_copied_to_deleted_documents(self):
		for user in (HR, HR_MANAGER):
			frappe.set_user(user)
			self.assertFalse(frappe.has_permission(self.PRICE, "delete", doc=self.ITEM), user)
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc(self.PRICE, self.ITEM, ignore_permissions=True)
		self.assertTrue(frappe.db.exists(self.PRICE, self.ITEM))
		self.assertFalse(frappe.db.exists("Deleted Document", {"deleted_doctype": self.PRICE}))

	def test_an_employee_cannot_filter_sort_or_select_the_unit_price(self):
		frappe.set_user(REQUESTER)
		for kwargs in (
			{"filters": [["unit_price", ">", 0]]},
			{"order_by": "unit_price asc"},
			{"fields": ["name", "unit_price"]},
			{},
		):
			with self.assertRaises(frappe.PermissionError, msg=str(kwargs)):
				frappe.get_list(self.PRICE, **kwargs)
		# The item list has no price column at all.
		rows = frappe.get_list(self.RATE, fields=["*"])
		self.assertTrue(rows)
		self.assertTrue(all("unit_price" not in row for row in rows))
		frappe.set_user(HR)
		self.assertEqual(
			frappe.get_list(
				self.PRICE,
				filters=[["item", "=", self.ITEM], ["unit_price", ">", 0]],
				fields=["item", "unit_price"],
			),
			[{"item": self.ITEM, "unit_price": fake.FAKE_AMOUNT}],
		)
