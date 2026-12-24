"""The panel "Hạn sắp tới" of the HR space (`vet_hrm.workspace.upcoming`) on a real site: which contract of a person counts,
who left while the profile is still active, the year without a holiday list, and who reads it. Made-up people only; each
test is rolled back to a savepoint. The windows are in `tests/test_workspace.py`."""

import frappe
from frappe.utils import add_days, getdate, nowdate

from vet_hrm import workspace
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_requests import BOARD, RequestsCase

# An HR user with no Employee of their own: no User Permission narrows what they read.
HR_READER = "req-upcoming-hr@example.test"
FIXED, OPEN_ENDED = "Có thời hạn", "Không thời hạn"
LABOUR, ADDENDUM = "Hợp đồng lao động", "Phụ lục hợp đồng"


class TestUpcoming(RequestsCase):
	def setUp(self):
		super().setUp()
		fake.make_user(HR_READER, "HR User")

	def upcoming(self) -> dict:
		frappe.set_user(HR_READER)
		try:
			return workspace.upcoming()
		finally:
			frappe.set_user("Administrator")

	def days(self, group: str) -> dict:
		"""employee -> days of the made-up people of this test in `group`."""
		people = {self.requester, self.other, self.manager, self.hr}
		return {row["name"]: row["days"] for row in self.upcoming()[group] if row["name"] in people}

	def contract(self, employee: str, start: int, end: int | None, kind=FIXED, document=LABOUR) -> None:
		"""A contract that starts and ends `start` and `end` days from today."""
		frappe.get_doc(
			{
				"doctype": "VET Employment Contract",
				"employee": employee,
				"contract_type": kind,
				"document_kind": document,
				"start_date": add_days(nowdate(), start),
				"end_date": None if end is None else add_days(nowdate(), end),
			}
		).insert(ignore_permissions=True)

	def test_the_newest_contract_of_each_person_tells_when_it_ends(self):
		self.contract(self.requester, -700, -345)
		self.contract(self.requester, -345, 20)
		self.contract(self.requester, -5, None, "Thay đổi mức đóng BHXH", ADDENDUM)  # hides nothing
		self.contract(self.other, -375, -10)  # ended, and nothing follows it
		self.contract(self.manager, -375, -10)
		self.contract(self.manager, -9, None, OPEN_ENDED)
		self.assertEqual(self.days("contract"), {self.requester: 20, self.other: -10})
		row = next(row for row in self.upcoming()["contract"] if row["name"] == self.requester)
		self.assertEqual(set(row), {"name", "employee_name", "department", "date", "days"})
		self.assertEqual(getdate(row["date"]), getdate(add_days(nowdate(), 20)))
		frappe.db.set_value("Employee", self.other, "status", "Left")
		self.assertEqual(self.days("contract"), {self.requester: 20})

	def test_a_fixed_term_contract_can_be_saved_without_an_end_date_and_is_listed(self):
		self.contract(self.requester, -345, None)
		self.assertEqual(self.days("contract"), {self.requester: None})

	def test_the_board_which_may_not_read_contracts_gets_none_and_no_error(self):
		self.contract(self.requester, -345, 20)
		self.assertFalse(frappe.has_permission("VET Employment Contract", "read", user=BOARD))
		frappe.set_user(BOARD)
		try:
			self.assertIsNone(workspace._contract_ends(getdate()))
		finally:
			frappe.set_user("Administrator")

	def test_someone_past_the_last_working_day_with_an_active_profile_is_listed(self):
		for employee, days in ((self.requester, -1), (self.other, 0), (self.manager, 1), (self.hr, -40)):
			frappe.db.set_value("Employee", employee, "relieving_date", add_days(nowdate(), days))
		frappe.db.set_value("Employee", self.hr, "status", "Left")
		self.assertEqual(self.days("left_active"), {self.requester: -1})
		self.assertEqual(frappe.db.get_value("Employee", self.requester, "status"), "Active")

	def test_the_year_without_a_holiday_list_is_read_from_the_lists_in_force(self):
		# Only the made-up company: another company of the bench may have no list at all.
		others = frappe.get_all(
			"Employee", {"company": ["!=", fake.COMPANY], "status": "Active"}, pluck="name"
		)
		for name in others:
			frappe.db.set_value("Employee", name, "status", "Inactive")
		self.assertIsNone(workspace._holiday_year(getdate("2027-11-30")))
		self.assertEqual(workspace._holiday_year(getdate("2027-12-01")), 2028)
		self.assertEqual(workspace._holiday_year(getdate("2028-01-05")), 2028)
