"""Annual leave filed in parts, on the made-up people of `fake_requests`: the part filed last carries the chain of the
whole run, and the parts filed before it are decided and submitted as they were filed. January 2027, the 4th is a Monday."""

import frappe

from vet_hrm.requests import approval, rules
from vet_hrm.requests.guards import leave_kind
from vet_hrm.tests.test_request_screens import ScreensCase
from vet_hrm.tests.test_requests import BOARD, HR, MANAGER, REQUEST, REQUESTER

HALF, SHORT, LONG = rules.ANNUAL_LEAVE_TYPES
MONDAY = ("2027-01-04", "2027-01-04")
TO_THURSDAY = ("2027-01-05", "2027-01-07")
APPROVERS = {SHORT: (MANAGER,), HALF: (MANAGER,), LONG: (MANAGER, HR, BOARD)}


class TestAdjoiningLeave(ScreensCase):
	def ask(
		self, kind: str, days: tuple, session: str = rules.FULL_DAY, user: str = REQUESTER, **values
	) -> str:
		times = {"start_at": f"{days[0]} 00:00:00", "end_at": f"{days[1]} 23:59:59"}
		return self.file(user, kind, session=session, uses_annual_leave=1, **times, **values)

	def refused(self, method, *args, **kwargs) -> None:
		frappe.db.savepoint("refused")
		with self.assertRaisesRegex(frappe.ValidationError, "covers at most|chỉ áp dụng tối đa"):
			method(*args, **kwargs)
		frappe.db.rollback(save_point="refused")
		frappe.clear_messages()

	def leave_of(self, request: str):
		return frappe.get_doc("Leave Application", frappe.db.get_value(REQUEST, request, "leave_application"))

	def decide_and_submit(self, request: str) -> None:
		kind = frappe.db.get_value(REQUEST, request, "request_type")
		for user in APPROVERS[kind]:
			self.as_user(user, approval.approve, REQUEST, request)
		self.assertEqual(frappe.db.get_value(REQUEST, request, "status"), rules.APPROVED)
		leave = self.leave_of(request)
		leave.status = "Approved"  # as HR sets it to post the leave
		leave.submit()
		self.assertEqual((leave.docstatus, leave.custom_request_type), (1, kind))

	def test_the_leave_filed_first_is_decided_as_it_was_filed(self):
		first = self.ask(SHORT, MONDAY)
		self.refused(self.ask, SHORT, TO_THURSDAY)
		later = self.ask(LONG, TO_THURSDAY)
		self.decide_and_submit(first)
		self.decide_and_submit(later)

	def test_the_later_leave_may_be_decided_first(self):
		first = self.ask(SHORT, MONDAY)
		self.decide_and_submit(self.ask(LONG, TO_THURSDAY))
		self.decide_and_submit(first)

	def test_the_order_is_that_of_filing_and_not_of_the_calendar(self):
		first = self.ask(SHORT, TO_THURSDAY)
		self.refused(self.ask, SHORT, MONDAY)
		later = self.ask(LONG, MONDAY)
		self.decide_and_submit(first)
		self.decide_and_submit(later)

	def test_half_a_day_and_the_full_day_after_it(self):
		first = self.ask(HALF, MONDAY, rules.AFTERNOON)
		self.refused(self.ask, HALF, ("2027-01-05", "2027-01-05"), rules.MORNING)
		later = self.ask(SHORT, ("2027-01-05", "2027-01-05"))
		self.decide_and_submit(first)
		self.decide_and_submit(later)

	def test_leave_hr_files_for_someone_keeps_the_same_order(self):
		first = self.ask(SHORT, MONDAY, user=HR, employee=self.requester)
		self.refused(self.ask, SHORT, TO_THURSDAY, user=HR, employee=self.requester)
		self.ask(LONG, TO_THURSDAY)
		self.decide_and_submit(first)

	def test_two_requests_of_one_instant_are_told_apart(self):
		first, later = self.ask(SHORT, MONDAY), self.ask(LONG, TO_THURSDAY)
		frappe.db.set_value(REQUEST, {"name": ["in", (first, later)]}, "creation", "2026-12-28 08:00:00")
		self.decide_and_submit(first)
		self.decide_and_submit(later)

	def test_a_later_leave_taken_back_or_refused_changes_nothing_for_the_first(self):
		first = self.ask(SHORT, MONDAY)
		self.as_user(REQUESTER, approval.cancel, REQUEST, self.ask(LONG, TO_THURSDAY))
		self.as_user(MANAGER, approval.reject, REQUEST, self.ask(LONG, TO_THURSDAY), "made-up note")
		self.refused(self.ask, SHORT, TO_THURSDAY)  # and frees nobody from the days of the first
		self.decide_and_submit(first)

	def test_once_the_first_is_taken_back_the_rest_is_a_leave_of_its_own(self):
		self.as_user(REQUESTER, approval.cancel, REQUEST, self.ask(SHORT, MONDAY))
		self.decide_and_submit(self.ask(SHORT, TO_THURSDAY))

	def test_a_day_that_joins_two_leaves_carries_the_chain_of_all(self):
		before, after = self.ask(SHORT, MONDAY), self.ask(SHORT, ("2027-01-06", "2027-01-08"))
		self.refused(self.ask, SHORT, ("2027-01-05", "2027-01-05"))
		between = self.ask(LONG, ("2027-01-05", "2027-01-05"))
		for request in (after, between, before):
			self.decide_and_submit(request)

	def test_drafts_asked_for_in_the_other_order_do_not_split_a_long_leave(self):
		"""A draft nobody asked approval for counts for nobody, so what counts is when its approval was asked."""
		made_first, made_later = (
			self.leave(from_date=start, to_date=end, custom_request_type=SHORT).insert(
				ignore_permissions=True
			)
			for start, end in (MONDAY, TO_THURSDAY)
		)
		approval.request_leave_approval(made_later.name)
		self.refused(approval.request_leave_approval, made_first.name)

	def test_a_filed_leave_moved_next_to_another_counts_all_of_them(self):
		moved = self.ask(SHORT, MONDAY)
		self.ask(SHORT, ("2027-01-06", "2027-01-08"))
		leave = self.leave_of(moved)
		leave.from_date = leave.to_date = "2027-01-05"
		self.refused(leave.save)

	def test_a_leave_is_not_counted_against_itself_after_an_edit_that_changes_no_day(self):
		first = self.ask(SHORT, MONDAY)
		self.ask(LONG, TO_THURSDAY)
		leave = self.leave_of(first)
		leave.description = "made-up reason"
		leave.save()
		self.assertEqual(leave_kind(leave).name, SHORT)
