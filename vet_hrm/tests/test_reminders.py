"""The check-in reminders on a real site: who is told and what stops a reminder. What is due at which minute is tested
without a site in `tests/test_day_plan.py`. The nudge of vet_erp is replaced by a recorder: nothing is sent to anyone."""

from datetime import datetime
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.utils import getdate

from vet_hrm import notices, portal, reminders
from vet_hrm.attendance import workday
from vet_hrm.requests import approval, rules
from vet_hrm.tests.test_request_approvals import ApprovalCase
from vet_hrm.tests.test_requests import HR, REQUEST, REQUESTER

DAY = "2027-01-05"  # a Tuesday


class TestReminders(ApprovalCase):
	def setUp(self):
		super().setUp()
		for target, name, value in (
			(reminders, "nudge", mock.Mock(return_value=True)),
			(portal, "_is_open", mock.Mock(return_value=True)),
		):
			patched = mock.patch.object(target, name, value)
			setattr(self, name, patched.start())
			self.addCleanup(patched.stop)
		self.forget()
		self.addCleanup(self.forget)  # Redis keeps the claims, which a test's rollback does not reach
		frappe.db.set_single_value(notices.SETTINGS, notices.PUNCH, 1)

	def forget(self) -> None:
		frappe.cache.delete_keys("vet_hrm:punch")

	def at(self, clock: str, day: str = DAY):
		"""(title, body, url, tag) each person was told at `clock`."""
		self.nudge.reset_mock()
		for employee in self.looked(clock, day):
			self.tell(employee, clock, day)
		return {call.args[0]: call.args[1:] for call in self.nudge.call_args_list}

	def looked(self, clock: str, day: str = DAY) -> list[str]:
		"""The people `send` queued a job for at `clock`."""
		now = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M")
		with (
			mock.patch("frappe.enqueue") as enqueue,
			mock.patch.object(reminders, "now_datetime", return_value=now),
		):
			self.assertEqual(reminders.send(), enqueue.call_count)
		return [call.kwargs["employee"] for call in enqueue.call_args_list]

	def tell(self, employee: str, clock: str, day: str = DAY) -> bool:
		now = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M")
		with mock.patch.object(reminders, "now_datetime", return_value=now):
			return reminders.tell(employee)

	def punch(self, clock: str, day: str = DAY, source: str = "self", place: int = 1) -> None:
		doc = frappe.new_doc("Employee Checkin")
		doc.update(
			{
				"name": frappe.generate_hash(length=10),
				"employee": self.requester,
				"time": f"{day} {clock}:00",
				workday.CHECKIN_SOURCE: source,
				workday.CHECKIN_LOCATION_VALID: place,
			}
		)
		doc.db_insert()

	def filed(
		self, kind: str, status: str = rules.PENDING, session: str | None = rules.FULL_DAY, **hours
	) -> str:
		hours = {"start_at": f"{DAY} 00:00:00", "end_at": f"{DAY} 23:59:59"} | hours
		name = self.request(kind=kind, session=session, **hours).name
		frappe.db.set_value(REQUEST, name, "status", status)
		return name

	def test_everyone_who_has_not_punched_is_told_once_for_each_minute_it_is_due(self):
		title, _body, url, tag = self.at("07:15")[REQUESTER]
		self.assertEqual((url, tag), (notices.HOME, reminders.TAG))
		self.assertEqual(title, "Đến giờ chấm công vào ca sáng")
		self.assertEqual(self.at("07:15"), {})  # a replay of the finished job
		self.assertEqual(self.at("07:20"), {})  # not due yet
		self.assertEqual(self.at("07:25")[REQUESTER][0], "Bạn chưa chấm công vào ca sáng")

	def test_a_punch_on_any_device_ends_the_reminders_and_one_that_does_not_count_does_not(self):
		self.punch("07:20", source="hr")
		self.punch("07:21", place=0)
		self.assertIn(REQUESTER, self.at("07:25"))
		self.punch("07:26")
		self.assertNotIn(REQUESTER, self.at("07:35"))
		self.assertNotIn(REQUESTER, self.at("08:05"))
		self.assertIn(REQUESTER, self.at("11:30"))  # the check-out is another punch

	def test_a_punch_between_the_look_and_the_job_ends_the_reminder_and_sends_the_receipt(self):
		self.assertIn(self.requester, self.looked("07:15"))
		self.punch("07:16")
		with mock.patch("frappe.enqueue") as enqueue:
			reminders.punched(self.requester, REQUESTER, "IN", datetime(2027, 1, 5, 7, 16))
		enqueue.assert_called_once()
		self.assertFalse(self.tell(self.requester, "07:16"))
		self.nudge.assert_not_called()

	def test_too_late_to_come_in_offers_the_explanation_and_the_leave(self):
		self.assertEqual(self.at("08:05")[REQUESTER][0], "Đã quá giờ chấm công vào ca sáng")
		actions = self.nudge.call_args.kwargs["actions"]
		self.assertEqual([action["title"] for action in actions], [rules.EXPLANATION, "Gửi đơn xin nghỉ"])
		self.assertIn(f"day={DAY}", actions[0]["url"])

	def test_a_waiting_or_approved_request_silences_the_sessions_it_covers_and_a_refused_one_nothing(self):
		covering = [row["request_type"] for row in rules.REQUEST_TYPES if row["voids_punch"]]
		self.assertIn(rules.BUSINESS_TRIP, covering)
		name = self.filed(rules.BUSINESS_TRIP)
		for kind in covering:  # every type that stands for the punches, whatever else it is
			frappe.db.set_value(REQUEST, name, "request_type", kind)
			for status, silent in (
				(rules.DRAFT, False),
				(rules.PENDING, True),
				(rules.APPROVED, True),
				(rules.REJECTED, False),
				(rules.CANCELLED, False),
			):
				self.forget()
				frappe.db.set_value(REQUEST, name, "status", status)
				self.assertEqual(REQUESTER not in self.at("07:15"), silent, (kind, status))
		frappe.db.set_value(REQUEST, name, {"session": rules.MORNING, "status": rules.PENDING})
		self.forget()
		self.assertNotIn(REQUESTER, self.at("11:30"))
		self.assertIn(REQUESTER, self.at("12:45"))

	def test_a_leave_silences_its_days_from_the_request_on_until_it_is_turned_down(self):
		leave, name = self.approved_leave(from_date=DAY, to_date=DAY)
		# The portal files the draft as Open, and it stays so until HR posts it: only its request says it is approved.
		frappe.db.set_value("Leave Application", leave.name, "status", "Open")
		self.assertNotIn(REQUESTER, self.at("07:15"))
		frappe.db.set_value(REQUEST, name, "status", rules.PENDING)
		self.assertNotIn(REQUESTER, self.at("07:25"))
		frappe.db.set_value("Leave Application", leave.name, "status", "Rejected")  # HR turned the draft down
		self.assertIn(REQUESTER, self.at("07:35"))
		frappe.db.set_value("Leave Application", leave.name, {"status": "Approved", "docstatus": 1})
		self.assertNotIn(REQUESTER, self.at("07:45"))
		half = {"half_day": 1, "half_day_date": DAY, "custom_session": rules.AFTERNOON}
		frappe.db.set_value("Leave Application", leave.name, half)
		self.assertIn(REQUESTER, self.at("07:55"))
		self.assertNotIn(REQUESTER, self.at("12:45"))

	def test_a_cancelled_request_brings_the_reminders_back(self):
		leave, name = self.approved_leave(from_date=DAY, to_date=DAY)
		frappe.db.set_value("Leave Application", leave.name, "status", "Open")
		self.assertNotIn(REQUESTER, self.at("07:15"))
		self.act(HR, approval.cancel, REQUEST, name)
		self.assertIn(REQUESTER, self.at("07:25"))

	def test_overtime_moves_the_check_out_and_a_late_arrival_the_check_in(self):
		self.punch("12:50")
		self.filed("Tăng ca", session=None, start_at=f"{DAY} 16:30:00", end_at=f"{DAY} 19:00:00")
		self.assertNotIn(REQUESTER, self.at("16:30"))
		self.assertIn(REQUESTER, self.at("19:00"))
		self.filed("Đi trễ", session=rules.MORNING, end_at=f"{DAY} 00:00:00")
		self.assertNotIn(REQUESTER, self.at("07:15"))
		self.assertIn(REQUESTER, self.at("07:30"))

	def test_who_need_not_punch_or_does_not_work_here_that_day_is_not_told(self):
		for values, told in (
			({"relieving_date": "2027-01-04"}, False),
			({"relieving_date": DAY}, True),
			({"relieving_date": None, "date_of_joining": "2027-01-06"}, False),
			({"date_of_joining": "2026-01-02", workday.WORK_STATUS: workday.ON_MATERNITY}, False),
			({workday.WORK_STATUS: None}, True),
		):
			frappe.db.set_value("Employee", self.requester, values)
			self.forget()
			self.assertEqual(REQUESTER in self.at("07:15"), told, values)
		self.forget()
		with mock.patch.object(workday, "full_cong", return_value=[{self.requester}]):
			self.assertNotIn(REQUESTER, self.at("07:15"))
		self.holiday(DAY)
		self.assertNotIn(REQUESTER, self.at("07:15"))

	def test_nobody_is_told_with_the_switch_off_while_check_in_is_closed_on_a_sunday_or_before_it_opens(self):
		self.assertEqual(self.at("07:15", "2027-01-10"), {})
		self.assertEqual(self.at("07:15", "2026-12-31"), {})
		self._is_open.return_value = False
		self.assertEqual(self.at("07:15"), {})
		self._is_open.return_value = True
		frappe.db.set_single_value(notices.SETTINGS, notices.PUNCH, 0)
		self.assertEqual(self.at("07:15"), {})

	def test_a_person_turns_today_off_for_themselves_and_tomorrow_is_on_again(self):
		reminders.set_quiet(self.requester, getdate(DAY), True)
		told = self.at("07:15")
		self.assertNotIn(REQUESTER, told)
		self.assertTrue(told)  # the others are
		self.assertIn(REQUESTER, self.at("07:15", "2027-01-06"))
		reminders.set_quiet(self.requester, getdate(DAY), False)
		self.assertIn(REQUESTER, self.at("07:25"))

	def test_the_missing_punches_of_the_last_working_day_are_told_once_at_ten(self):
		self.punch("07:20", "2027-01-04")
		self.punch("11:31", "2027-01-04")
		self.punch("12:50", "2027-01-04")
		self.punch("07:20")
		title, body, url, tag = self.at("10:00")[REQUESTER]
		self.assertEqual(title, "Ngày 04/01 còn thiếu lượt chấm công")
		self.assertIn("ra ca chiều", body)
		self.assertNotIn("sáng", body)
		self.assertIn("day=2027-01-04", url)
		self.assertEqual(parse_qs(urlsplit(url).query)["session"], [rules.AFTERNOON])
		self.assertNotEqual(tag, reminders.TAG)
		self.assertNotIn(REQUESTER, self.at("10:05"))
		self.forget()
		leave = self.filed(rules.BUSINESS_TRIP)
		self.assertNotIn(REQUESTER, self.at("10:00"))  # away today: the card says it when they are back
		frappe.db.set_value(REQUEST, leave, "status", rules.REJECTED)
		self.filed(rules.EXPLANATION, start_at="2027-01-04 00:00:00", end_at="2027-01-04 23:59:59")
		self.assertNotIn(REQUESTER, self.at("10:00"))

	def test_an_arrival_too_late_to_count_is_among_the_missing_punches_the_next_day(self):
		for clock in ("08:20", "11:31", "12:50", "16:31"):
			self.punch(clock, "2027-01-04")
		_day, missed = reminders.gap_before(self.requester, getdate(DAY))
		self.assertEqual([step.slot for step in missed], ["morning_in"])

	def test_the_last_working_day_is_looked_for_over_a_weekend_and_holidays(self):
		self.holiday("2027-01-05")
		day, missed = reminders.gap_before(self.requester, getdate("2027-01-06"))
		self.assertEqual((str(day), len(missed)), ("2027-01-04", 4))
		day, missed = reminders.gap_before(self.requester, getdate("2027-01-11"))
		self.assertEqual((str(day), len(missed)), ("2027-01-09", 2))  # a half Saturday
		self.assertIsNone(
			reminders.gap_before(self.requester, getdate("2027-01-01"))
		)  # nothing before the start

	def test_a_punch_closes_what_the_other_devices_still_show(self):
		moment = datetime(2027, 1, 5, 7, 26)
		with mock.patch("frappe.enqueue") as enqueue:
			reminders.punched(self.requester, REQUESTER, "IN", moment)
			enqueue.assert_not_called()  # nothing was told today
		self.at("07:15")
		with mock.patch("frappe.enqueue") as enqueue:
			reminders.punched(self.requester, REQUESTER, "IN", moment)
		(call,) = enqueue.call_args_list
		self.assertTrue(call.kwargs["enqueue_after_commit"])
		self.nudge.reset_mock()
		reminders.send_punched(**{key: call.kwargs[key] for key in ("user", "way", "clock")})
		self.assertEqual(self.nudge.call_args.args[:2], (REQUESTER, "Đã chấm công vào lúc 07:26"))
		self.assertTrue(self.nudge.call_args.kwargs["quiet"])
		self.at("11:30")
		with mock.patch("frappe.enqueue", side_effect=frappe.QueueOverloaded):
			reminders.punched(self.requester, REQUESTER, "OUT", moment)  # never undoes a punch

	def test_a_look_is_queued_only_while_the_switch_is_on_and_check_in_has_opened(self):
		with mock.patch("frappe.enqueue") as enqueue:
			for now, on, queued in (
				(datetime(2026, 12, 31, 7, 15), 1, 0),
				(datetime(2027, 1, 5, 7, 15), 0, 0),
				(datetime(2027, 1, 5, 7, 15), 1, 1),
			):
				frappe.db.set_single_value(notices.SETTINGS, notices.PUNCH, on)
				with mock.patch.object(reminders, "now_datetime", return_value=now):
					reminders.tick()
				self.assertEqual(enqueue.call_count, queued)
		self.assertEqual(enqueue.call_args.kwargs["queue"], "notify")
		self.assertTrue(enqueue.call_args.kwargs["deduplicate"])

	def test_the_card_shows_the_day_the_reminders_see(self):
		self.punch("07:20")
		now = datetime(2027, 1, 5, 11, 35)
		stands = reminders.day_of(self.requester, now)
		self.assertEqual([one.state for one in stands], ["done", "now", "next", "next"])
		self.filed(rules.BUSINESS_TRIP, session=rules.AFTERNOON)
		stands = reminders.day_of(self.requester, now)
		self.assertEqual([one.state for one in stands], ["done", "now", "off", "off"])
		self.holiday(DAY)
		self.assertEqual(reminders.day_of(self.requester, now), [])

	def test_the_card_offers_the_reminders_ahead_of_the_first_day_and_only_to_who_has_to_punch(self):
		def offered(clock: str):
			return portal._home(self.requester, datetime.strptime(clock, "%Y-%m-%d %H:%M"))["checkin"][
				"reminders"
			]

		self.assertEqual(offered("2026-12-30 09:00"), {"quiet": False})  # check-in opens on 2027-01-01
		self.assertEqual(offered("2027-01-03 09:00"), {"quiet": False})  # a Sunday
		reminders.set_quiet(self.requester, datetime(2027, 1, 5).date(), True)
		self.assertEqual(offered(f"{DAY} 07:20"), {"quiet": True})
		frappe.db.set_value("Employee", self.requester, workday.WORK_STATUS, workday.ON_MATERNITY)
		self.assertIsNone(offered(f"{DAY} 07:20"))
		frappe.db.set_value("Employee", self.requester, workday.WORK_STATUS, None)
		frappe.db.set_single_value(notices.SETTINGS, notices.PUNCH, 0)
		self.assertIsNone(offered(f"{DAY} 07:20"))
