"""Annual leave filed in parts, on the made-up people of `fake_requests`: the part filed last asks for the chain of the
whole run, and the parts filed before it are decided and submitted as they were filed. Where no part asked for that
chain, none of them passes. January 2027, the 4th is a Monday."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe

from vet_hrm.requests import approval, guards, rules
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_request_screens import HR_POSTER, ScreensCase
from vet_hrm.tests.test_requests import BOARD, HR, MANAGER, REQUEST, REQUESTER

HALF, SHORT, LONG = rules.ANNUAL_LEAVE_TYPES
MONDAY = ("2027-01-04", "2027-01-04")
TO_THURSDAY = ("2027-01-05", "2027-01-07")
DAYS = ("from_date", "to_date")
APPROVERS = {SHORT: (MANAGER,), HALF: (MANAGER,), LONG: (MANAGER, HR, BOARD)}


class TestAdjoiningLeave(ScreensCase):
	def setUp(self):
		super().setUp()
		fake.open_annual_leave(self.requester)

	def ask(
		self, kind: str, days: tuple, session: str = rules.FULL_DAY, user: str = REQUESTER, **values
	) -> str:
		times = {"start_at": f"{days[0]} 00:00:00", "end_at": f"{days[1]} 23:59:59"}
		return self.file(user, kind, session=session, uses_annual_leave=1, **times, **values)

	@contextmanager
	def one(self, *args, **kwargs):
		"""A subtest that leaves nothing behind for the next one, failed or not."""
		with self.subTest(*args, **kwargs):
			frappe.db.savepoint("one")
			try:
				yield
			finally:
				frappe.db.rollback(save_point="one")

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
		fake.make_user(HR_POSTER, "HR User")
		first = self.ask(SHORT, MONDAY, user=HR_POSTER, employee=self.requester)
		self.refused(self.ask, SHORT, TO_THURSDAY, user=HR_POSTER, employee=self.requester)
		self.ask(LONG, TO_THURSDAY)
		self.decide_and_submit(first)

	def test_three_parts_each_longer_than_the_one_before(self):
		"""The second covers the first and itself but not the third: the third asked for the chain of all."""
		first = self.ask(HALF, MONDAY, rules.AFTERNOON)
		second = self.ask(SHORT, ("2027-01-05", "2027-01-05"))
		third = self.ask(LONG, ("2027-01-06", "2027-01-08"))
		for request in (first, second, third):
			self.decide_and_submit(request)

	def change(self, request: str, **values) -> None:
		leave = self.leave_of(request)
		leave.update(values)
		leave.save()

	def move(self, request: str, day: str) -> None:
		self.change(request, from_date=day, to_date=day)

	def test_a_leave_that_left_and_comes_back_counts_what_was_filed_meanwhile(self):
		"""Its first approval fits it again once it is back, but the leave beside it was checked without it."""
		half = {"half_day": 1, "half_day_date": MONDAY[0], "custom_session": rules.AFTERNOON}
		whole = {"half_day": 0, "half_day_date": None, "custom_session": rules.FULL_DAY}
		ways = {
			"rejected": ({"status": "Rejected"}, {"status": "Open"}),
			"cancelled": ({"status": "Cancelled"}, {"status": "Open"}),
			"toggled on the Desk": ({"status": "Rejected"}, {"status": "Approved"}),
			"moved": (dict.fromkeys(DAYS, "2027-01-18"), dict.fromkeys(DAYS, MONDAY[0])),
			"another type": ({"custom_request_type": LONG}, {"custom_request_type": SHORT}),
			"half a day": (half, whole),
		}
		for way, (leaves, returns) in ways.items():
			with self.one(way):
				first = self.ask(SHORT, MONDAY)
				self.change(first, **leaves)
				beside = self.ask(LONG, TO_THURSDAY)
				self.refused(self.change, first, **returns)
				self.decide_and_submit(beside)
				self.refused(self.change, first, **returns)

	def test_a_leave_rejected_on_the_desk_does_not_come_back_with_its_approval(self):
		"""The approval sets the leave to approved without a save of it."""
		first = self.ask(SHORT, MONDAY)
		self.change(first, status="Rejected")
		self.ask(LONG, TO_THURSDAY)
		self.refused(self.as_user, MANAGER, approval.approve, REQUEST, first)

	def test_saves_that_change_nothing_of_the_leave_keep_its_type(self):
		for kind, days, later, session in (
			(SHORT, MONDAY, TO_THURSDAY, rules.FULL_DAY),
			(SHORT, TO_THURSDAY, MONDAY, rules.FULL_DAY),
			(HALF, MONDAY, TO_THURSDAY, rules.AFTERNOON),
		):
			with self.one(kind=kind, days=days):
				first = self.ask(kind, days, session)
				self.ask(LONG, later)
				self.change(first, description="made-up reason")
				self.change(first, status="Approved")
				self.change(first, status="Open")
				self.decide_and_submit(first)

	def test_a_third_leave_on_the_long_chain_does_not_let_the_moved_one_back(self):
		"""Taking that third one back would leave two short leaves side by side that were never checked together."""
		moved = self.ask(SHORT, MONDAY)
		self.move(moved, "2027-01-18")
		self.ask(SHORT, TO_THURSDAY)
		self.ask(LONG, ("2027-01-08", "2027-01-08"))
		self.refused(self.move, moved, MONDAY[0])

	def test_a_longer_type_nobody_asked_approval_for_covers_nothing(self):
		moved = self.ask(SHORT, MONDAY)
		self.move(moved, "2027-01-18")
		beside = self.leave_of(self.ask(SHORT, TO_THURSDAY))
		beside.custom_request_type = LONG
		beside.save()
		self.refused(self.move, moved, MONDAY[0])

	def test_a_leave_carried_from_lark_always_counts(self):
		"""The carry-over checks no run: Lark approved each leave as it is, whatever its type."""
		number = "VHRQ-T-RUN"
		frappe.db.set_value("Employee", self.requester, "employee_number", number)
		first = self.ask(SHORT, MONDAY)
		times = ("2027-01-05T07:30", "2027-01-07T16:30")
		for kind in (SHORT, LONG):
			with self.one(kind):
				report = self.carry([fake.lark_request("recRun1", number, kind, *times, annual=True)])
				carried = frappe.db.get_value(
					REQUEST, {"lark_legacy_key": ["like", "%recRun1"]}, "leave_application"
				)
				self.assertEqual(frappe.db.get_value("Leave Application", carried, "docstatus"), 1, report)
				self.refused(self.as_user, MANAGER, approval.approve, REQUEST, first)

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

	def unseen(self):
		"""What runs in here sees no leave beside its own, as one of two requests at the same moment."""
		return patch.object(guards, "_run", lambda doc, *_: (0.0, []))

	def refused_at_every_step(self, *requests: str) -> None:
		for request in requests:
			with self.one(request):
				self.refused(self.as_user, MANAGER, approval.approve, REQUEST, request)
				with self.unseen():
					self.as_user(MANAGER, approval.approve, REQUEST, request)
				leave = self.leave_of(request)
				leave.status = "Approved"
				self.refused(leave.submit)

	def test_a_long_leave_beside_two_short_ones_that_missed_each_other_covers_neither(self):
		"""Taken back once both are approved, it would leave four days in a row on the chain of the short type."""
		first = self.ask(SHORT, TO_THURSDAY)
		with self.unseen():
			second = self.ask(SHORT, ("2027-01-08", "2027-01-08"))
		self.refused_at_every_step(first, second)
		long = self.ask(LONG, MONDAY)
		self.refused_at_every_step(first, second)
		self.decide_and_submit(long)
		self.refused_at_every_step(first, second)

	def test_a_long_leave_beside_two_short_ones_a_later_holiday_joined_covers_neither(self):
		first, second = self.ask(SHORT, TO_THURSDAY), self.ask(SHORT, ("2027-01-11", "2027-01-11"))
		holidays = frappe.get_doc("Holiday List", fake.HOLIDAY_LIST)
		for day in ("2027-01-08", "2027-01-09"):
			holidays.append("holidays", {"holiday_date": day, "description": "made up"})
		holidays.save(ignore_permissions=True)
		self.ask(LONG, MONDAY)
		self.refused_at_every_step(first, second)

	def test_two_half_days_that_missed_each_other_are_not_covered_by_a_short_leave(self):
		first = self.ask(HALF, MONDAY, rules.AFTERNOON)
		with self.unseen():
			second = self.ask(HALF, ("2027-01-05", "2027-01-05"), rules.MORNING)
		self.ask(SHORT, ("2027-01-06", "2027-01-06"))
		self.refused_at_every_step(first, second)

	def test_half_a_day_stands_on_its_own_once_the_leave_beside_it_is_taken_back(self):
		half = self.ask(HALF, MONDAY, rules.AFTERNOON)
		short = self.ask(SHORT, ("2027-01-05", "2027-01-05"))
		self.ask(LONG, ("2027-01-06", "2027-01-08"))
		with self.one("beside both"):
			self.decide_and_submit(half)
		self.as_user(REQUESTER, approval.cancel, REQUEST, short)
		self.decide_and_submit(half)
