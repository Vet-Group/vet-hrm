"""The staff notices (`vet_hrm.notices`): each behind its own switch of VET HR Settings, off by default, and the old
leave to pay out in March. The Web Push helper is replaced by a recorder: nothing is sent to anyone. Each test is rolled
back to a savepoint."""

from datetime import datetime
from unittest import mock

import frappe

from vet_hrm import leave_payout, notices
from vet_hrm import notice_rules as N
from vet_hrm.requests import approval, my_work, rules
from vet_hrm.tests.test_request_approvals import ApprovalCase
from vet_hrm.tests.test_requests import HR, HR_MANAGER, MANAGER, REQUEST, REQUESTER

SETTINGS = "VET HR Settings"


class NoticesCase(ApprovalCase):
	def setUp(self):
		super().setUp()
		patched = mock.patch.object(notices, "push", return_value=True)
		self.push = patched.start()
		self.addCleanup(patched.stop)

		for slot, *_ in N.PUNCH_SLOTS:  # the claims live in Redis, which a test's rollback does not reach
			for day in ("2027-01-05", "2027-01-06", "2027-01-07"):
				frappe.cache.delete(frappe.cache.make_key(notices.punch_job(slot, day)))
		frappe.cache.delete(frappe.cache.make_key(notices.payout_job(2027)))

	def late(self, **values):
		"""A request to come late, each one on the next day: the same one is not sent twice."""
		self.lates = getattr(self, "lates", 3) + 1
		day = f"2027-01-{self.lates:02} 00:00:00"
		return self.request(**{"kind": "Đi trễ", "start_at": day, "end_at": day} | values)

	def switch(self, name: str, on: int = 1) -> None:
		frappe.db.set_single_value(SETTINGS, name, on)

	def pushed_to(self) -> set[str]:
		return {call.args[0] for call in self.push.call_args_list}


class TestSwitches(NoticesCase):
	def test_every_switch_is_off_by_default(self):
		meta = frappe.get_meta(SETTINGS)
		for name in (notices.PUNCH, notices.DECISION, notices.WAITING, notices.PAYOUT):
			self.assertEqual(str(meta.get_field(name).default), "0", name)


class TestDecisionNotices(NoticesCase):
	def decide(self, action):
		doc = self.late()
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.act(MANAGER, action, REQUEST, doc.name, **({"note": "no"} if action is approval.reject else {}))
		return doc.name

	def test_nothing_goes_to_the_phone_while_the_switch_is_off(self):
		self.decide(approval.approve)
		self.push.assert_not_called()

	def test_the_requester_hears_of_an_approval_and_of_a_rejection_without_the_reason(self):
		self.switch(notices.DECISION)
		name = self.decide(approval.approve)
		self.push.assert_called_once_with(
			REQUESTER, "Đơn của bạn đã được duyệt", "Đi trễ", f"/workspace/hr/my/requests/{name}"
		)
		self.push.reset_mock()
		name = self.decide(approval.reject)
		user, title, body, url = self.push.call_args.args
		self.assertEqual((user, title, body), (REQUESTER, "Đơn của bạn bị từ chối", "Đi trễ"))
		self.assertEqual(url, f"/workspace/hr/my/requests/{name}")


class TestWaitingNotices(NoticesCase):
	JOB = "vet_hrm.notices.send_waiting"

	def setUp(self):
		super().setUp()
		for user in (MANAGER, HR):
			self.window_ends(user)
		frappe.cache.delete(frappe.cache.make_key(notices.WAITING_LATER))

	def window_ends(self, user: str) -> None:
		frappe.cache.delete(frappe.cache.make_key(notices.waiting_job(user)))

	def sent(self, **values) -> str:
		"""A request that waits on MANAGER."""
		doc = self.late(**values)
		with mock.patch("frappe.enqueue"):
			self.act(REQUESTER, approval.send, REQUEST, doc.name)
		return doc.name

	def queued(self, action, *args, **kwargs) -> dict:
		"""user -> request of the pushes `action` queued for the end of its transaction."""
		with mock.patch("frappe.enqueue") as enqueue:
			action(*args, **kwargs)
		jobs = [call.kwargs for call in enqueue.call_args_list if call.args[:1] == (self.JOB,)]
		self.assertTrue(all(job["enqueue_after_commit"] and job["queue"] == "notify" for job in jobs))
		self.assertEqual(len({job["user"] for job in jobs}), len(jobs))
		return {job["user"]: job["request"] for job in jobs}

	def test_nothing_is_queued_while_the_switch_is_off(self):
		doc = self.request()
		self.assertEqual(self.queued(self.act, REQUESTER, approval.send, REQUEST, doc.name), {})
		self.switch(notices.WAITING)
		job = {"user": MANAGER, "request": doc.name}
		self.switch(notices.WAITING, 0)
		self.assertFalse(notices.send_waiting(**job))  # turned off after the job was queued
		self.push.assert_not_called()

	def test_each_new_decider_is_told_once_and_a_later_save_tells_nobody(self):
		self.switch(notices.WAITING)
		doc = self.request(
			kind="Tăng ca", session=None, start_at="2027-01-04 18:00:00", end_at="2027-01-04 20:00:00"
		)
		sent = self.queued(self.act, REQUESTER, approval.send, REQUEST, doc.name)
		self.assertEqual(sent, {MANAGER: doc.name})
		doc.reload()
		self.assertEqual(self.queued(my_work.sync, doc), {})
		step = self.queued(self.act, MANAGER, approval.approve, REQUEST, doc.name)
		self.assertEqual(step.get(HR), doc.name)
		self.assertNotIn(MANAGER, step)
		self.assertEqual(self.queued(self.act, HR, approval.approve, REQUEST, doc.name), {})

	def test_the_person_whose_own_action_made_it_wait_is_not_told(self):
		self.switch(notices.WAITING)
		doc = self.request(as_user=HR, employee=self.manager)  # no approver above: HR decides
		step = self.queued(self.act, HR, approval.send, REQUEST, doc.name)
		self.assertNotIn(HR, step)
		self.assertIn(HR_MANAGER, step)

	def test_the_text_is_the_same_for_a_health_request_and_several_at_once_are_one_push(self):
		self.switch(notices.WAITING)
		hours = {"start_at": "2027-01-04 07:30:00", "end_at": "2027-01-04 11:30:00"}
		health = self.sent(kind="Nghỉ khám sức khoẻ định kỳ", session=rules.FULL_DAY, **hours)
		other = self.sent()
		self.assertTrue(notices.send_waiting(MANAGER, health))
		self.push.assert_called_once_with(
			MANAGER,
			"Có đơn chờ bạn duyệt",
			"Mở để xem và quyết định.",
			f"/workspace/hr/requests/{health}",
		)
		self.assertFalse(notices.send_waiting(MANAGER, other))
		self.assertEqual(self.push.call_count, 1)
		frappe.db.set_value("ToDo", {"reference_name": other}, "allocated_to", HR)
		self.assertTrue(notices.send_waiting(HR, other))  # another person has their own
		self.assertEqual(self.pushed_to(), {MANAGER, HR})

	def test_a_queue_that_refuses_the_job_does_not_undo_the_request(self):
		self.switch(notices.WAITING)
		doc = self.request(kind="Đi trễ")
		with (
			mock.patch("frappe.enqueue", side_effect=frappe.QueueOverloaded),
			mock.patch.object(notices, "log_error_without_locals") as log,
		):
			notices.waiting(MANAGER, doc.name)
		log.assert_called_once()
		self.assertNotIn(MANAGER, log.call_args.args[0])

	def test_a_request_inside_the_window_is_one_push_once_it_is_over(self):
		self.switch(notices.WAITING)
		first, second, third = self.sent(), self.sent(), self.sent()
		self.assertTrue(notices.send_waiting(MANAGER, first))
		self.act(MANAGER, approval.approve, REQUEST, first)
		self.assertFalse(notices.send_waiting(MANAGER, second))
		self.assertFalse(notices.send_waiting(MANAGER, third))
		self.assertEqual(notices.remind_waiting(), 0)  # five minutes are not over
		self.assertEqual(self.push.call_count, 1)
		self.window_ends(MANAGER)
		self.assertEqual(notices.remind_waiting(), 1)
		self.assertEqual(self.push.call_count, 2)
		self.window_ends(MANAGER)
		self.assertEqual(notices.remind_waiting(), 0)  # told once

	def test_what_was_settled_inside_the_window_is_not_told_after_it(self):
		self.switch(notices.WAITING)
		first, second = self.sent(), self.sent()
		notices.send_waiting(MANAGER, first)
		notices.send_waiting(MANAGER, second)
		for name in (first, second):
			self.act(MANAGER, approval.approve, REQUEST, name)
		self.window_ends(MANAGER)
		self.assertEqual(notices.remind_waiting(), 0)
		self.assertEqual(self.push.call_count, 1)

	def test_a_settled_request_is_not_told_and_opens_no_window(self):
		self.switch(notices.WAITING)
		settled, waits = self.sent(), self.sent()
		self.act(MANAGER, approval.approve, REQUEST, settled)
		self.assertFalse(notices.send_waiting(MANAGER, settled))
		self.push.assert_not_called()
		self.assertTrue(notices.send_waiting(MANAGER, waits))

	def test_a_push_that_failed_opens_no_window(self):
		self.switch(notices.WAITING)
		first, second = self.sent(), self.sent()
		self.push.return_value = False
		self.assertFalse(notices.send_waiting(MANAGER, first))
		self.push.return_value = True
		self.assertTrue(notices.send_waiting(MANAGER, second))


class TestPunchReminders(NoticesCase):
	DAY = "2027-01-05"  # a Tuesday

	def test_a_working_day_reminds_every_confirmed_employee_once_each(self):
		self.switch(notices.PUNCH)
		sent = notices.send_reminder("morning_in", self.DAY)
		self.assertEqual(sent, len(self.push.call_args_list))
		self.assertIn(REQUESTER, self.pushed_to())
		for call in self.push.call_args_list:
			self.assertEqual(call.args[2:], (N.PUNCH_TEXT["morning_in"], notices.HOME))
		self.push.reset_mock()
		self.assertEqual(
			notices.send_reminder("morning_in", self.DAY), 0
		)  # a replay of the finished job sends nothing
		self.push.assert_not_called()

	def test_someone_on_approved_leave_or_a_business_trip_is_not_reminded(self):
		self.switch(notices.PUNCH)
		leave, _ = self.approved_leave(from_date=self.DAY, to_date=self.DAY)
		frappe.db.set_value("Leave Application", leave.name, "docstatus", 1)  # HR submits it
		notices.send_reminder("morning_in", self.DAY)
		self.assertNotIn(REQUESTER, self.pushed_to())
		trip = self.request(
			kind=notices.BUSINESS_TRIP,
			session=rules.FULL_DAY,
			start_at="2027-01-06 00:00:00",
			end_at="2027-01-06 23:59:59",
		)
		frappe.db.set_value(REQUEST, trip.name, "status", rules.APPROVED)
		notices.send_reminder("morning_in", "2027-01-06")
		self.assertNotIn(REQUESTER, self.pushed_to())
		notices.send_reminder("morning_in", "2027-01-07")  # the next day, nothing keeps them away
		self.assertIn(REQUESTER, self.pushed_to())

	def test_someone_outside_their_employment_dates_is_not_reminded(self):
		self.switch(notices.PUNCH)
		for slot, values, reminded in (
			("morning_in", {"relieving_date": "2027-01-04"}, False),
			("morning_out", {"relieving_date": self.DAY}, True),
			("afternoon_in", {"relieving_date": None, "date_of_joining": "2027-01-06"}, False),
			("afternoon_out", {"date_of_joining": self.DAY}, True),
		):
			frappe.db.set_value("Employee", self.requester, values)
			self.push.reset_mock()
			notices.send_reminder(slot, self.DAY)
			self.assertEqual(REQUESTER in self.pushed_to(), reminded, slot)

	def test_someone_whose_approved_leave_hr_has_not_posted_yet_is_not_reminded(self):
		self.switch(notices.PUNCH)
		leave, name = self.approved_leave(from_date=self.DAY, to_date=self.DAY)
		# The portal files the draft as Open, and it stays so until HR posts it: only its request says it is approved.
		frappe.db.set_value("Leave Application", leave.name, "status", "Open")
		notices.send_reminder("morning_in", self.DAY)
		self.assertTrue(self.pushed_to())  # the others are reminded
		self.assertNotIn(REQUESTER, self.pushed_to())
		frappe.db.set_value("Leave Application", leave.name, "status", "Rejected")  # HR turned the draft down
		notices.send_reminder("morning_out", self.DAY)
		self.assertIn(REQUESTER, self.pushed_to())
		self.push.reset_mock()
		frappe.db.set_value("Leave Application", leave.name, "status", "Open")
		self.act(HR, approval.cancel, REQUEST, name)
		notices.send_reminder("afternoon_in", self.DAY)
		self.assertIn(REQUESTER, self.pushed_to())

	def test_no_reminder_with_the_switch_off_on_a_sunday_a_holiday_or_before_check_in_opens(self):
		self.assertEqual(notices.send_reminder("morning_in", self.DAY), 0)
		self.switch(notices.PUNCH)
		self.assertEqual(notices.send_reminder("morning_in", "2027-01-10"), 0)
		self.assertEqual(notices.send_reminder("morning_in", "2026-12-31"), 0)
		self.holiday(self.DAY)
		notices.send_reminder("morning_in", self.DAY)
		self.assertNotIn(REQUESTER, self.pushed_to())  # a holiday of the employee's list

	def test_a_reminder_is_queued_once_a_day_and_only_while_the_switch_is_on(self):
		on_time = datetime(2027, 1, 5, 16, 31)
		with (
			mock.patch("vet_hrm.notices.nowdate", return_value=self.DAY),
			mock.patch("vet_hrm.notices.now_datetime", return_value=on_time),
			mock.patch("frappe.enqueue") as enqueue,
		):
			notices.remind_afternoon_out()
			enqueue.assert_not_called()  # the switch is off
			self.switch(notices.PUNCH)
			notices.remind_morning_in()
			enqueue.assert_not_called()  # 07:15 at 16:31 is too late to be of use
			notices.remind_afternoon_out()
			(call,) = enqueue.call_args_list
		self.assertEqual(call.kwargs["queue"], "notify")
		self.assertEqual(call.kwargs["job_id"], f"vet_hrm:punch:{self.DAY}:afternoon_out")
		self.assertTrue(call.kwargs["deduplicate"])


class TestLeavePayout(NoticesCase):
	def ledger(self, **values):
		frappe.get_doc(
			{
				"doctype": "Leave Ledger Entry",
				"name": frappe.generate_hash(length=12),
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"company": "VET HRM Requests Test Company",
				"docstatus": 1,
				"transaction_name": "test-allocation",
				"is_expired": 0,
				**values,
			}
		).db_insert()

	def test_the_days_left_of_the_carry_are_listed_and_the_reminder_goes_to_hr_only(self):
		self.ledger(
			transaction_type="Leave Allocation",
			is_carry_forward=1,
			leaves=5,
			from_date="2027-01-01",
			to_date="2027-03-31",
		)
		self.ledger(
			transaction_type="Leave Application",
			is_carry_forward=0,
			leaves=-2,
			from_date="2027-01-11",
			to_date="2027-01-12",
			transaction_name="test-leave",
		)
		ours = [row for row in leave_payout.rows(2027) if row["employee"] == self.requester]
		self.assertEqual([(row["carried"], row["days"]) for row in ours], [(5.0, 3.0)])
		self.assertEqual([row for row in leave_payout.rows(2028) if row["employee"] == self.requester], [])
		self.switch(notices.PAYOUT)
		with mock.patch("vet_hrm.notices.nowdate", return_value="2027-03-25"):
			self.assertTrue(notices.send_leave_payout())
			sent = self.push.call_count
			self.assertEqual(notices.send_leave_payout(), 0)  # once a year, even when the job is replayed
		self.assertEqual(self.push.call_count, sent)
		self.assertTrue(self.pushed_to())
		self.assertNotIn(REQUESTER, self.pushed_to())
		self.assertNotIn(HR, self.pushed_to())  # a HR User is not an HR Manager: only the managers are told
