"""The methods behind the request screens of the Workspace (`requests.self_service`) and the ToDo of My Work
(`requests.my_work`), on the made-up people of `fake_requests`: a person reads and files only their own, only the
decider of the current step decides, a health type and its reason stay with HR and the requester, and no amount is
ever answered. Each test is rolled back to a savepoint."""

import json
import re
from datetime import date
from unittest.mock import patch

import frappe
import frappe.client
from frappe.desk.form.load import getdoc
from frappe.utils import add_days, getdate, nowdate
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on
from hrms.hr.doctype.leave_ledger_entry import leave_ledger_entry

from vet_hrm import checkin, leave_ledger, leave_opening, leave_payout, portal, workspace
from vet_hrm import lark_fields as F
from vet_hrm.attendance import workday
from vet_hrm.requests import approval, my_work, private, rules
from vet_hrm.requests import self_service as screens
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_request_approvals import ApprovalCase
from vet_hrm.tests.test_requests import BOARD, HR, HR_MANAGER, MANAGER, OTHER, REQUEST, REQUESTER

HEALTH = "Nghỉ khám sức khoẻ định kỳ"
# HR as provisioning leaves it: no Employee of their own, so no User Permission narrows the Leave Applications they post
# (a bound HR user is refused here as in the Desk).
HR_POSTER = "req-hr-poster@example.test"
LEAVE_DAY = {"start_at": "2027-01-05 00:00:00", "end_at": "2027-01-05 23:59:59", "session": rules.FULL_DAY}
MORNING = {"start_at": "2027-01-04 07:30:00", "end_at": "2027-01-04 11:30:00", "session": rules.MORNING}


class ScreensCase(ApprovalCase):
	def as_user(self, user: str, method, *args, **kwargs):
		frappe.set_user(user)
		try:
			return method(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def file(self, user: str = REQUESTER, kind: str = "Giải trình công", **values) -> str:
		return self.as_user(user, screens.file_request, kind, **(MORNING | values))["name"]

	def several(self, count: int) -> list[str]:
		"""Explanations of as many days: the same one is not sent twice."""
		days = [f"2027-01-{4 + n:02} 00:00:00" for n in range(count)]
		return [self.file(start_at=day, end_at=day) for day in days]

	def todos(self, name: str) -> set[str]:
		return set(
			frappe.get_all(
				"ToDo",
				filters={"reference_name": name, "status": "Open"},
				pluck="allocated_to",
			)
		)


class TestOwnRequests(ScreensCase):
	def test_a_person_files_and_reads_only_their_own(self):
		name = self.file()
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.PENDING)
		mine = self.as_user(REQUESTER, screens.my_requests)
		self.assertTrue(mine["employee"])
		self.assertEqual([row["name"] for row in mine["rows"]], [name])
		self.assertEqual(mine["rows"][0]["waiting_on"], rules.QLTT)
		self.assertEqual(mine["rows"][0]["progress"], {"step": 1, "steps": 2})
		self.assertNotIn(name, [row["name"] for row in self.as_user(OTHER, screens.my_requests)["rows"]])
		with self.assertRaises(frappe.PermissionError):
			self.as_user(OTHER, screens.request_detail, name)
		detail = self.as_user(REQUESTER, screens.request_detail, name)
		self.assertEqual((detail["mine"], detail["can_withdraw"], detail["can_decide"]), (True, True, False))
		states = [step["state"] for step in detail["steps"]]
		self.assertEqual((states[0], set(states[1:]) <= {"next"}), ("current", True))

	def test_a_person_files_only_for_themselves_and_hr_files_for_others(self):
		with self.assertRaises(frappe.PermissionError):
			self.file(employee=self.other)
		name = self.file(HR, employee=self.other)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "employee"), self.other)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(REQUESTER, screens.request_types, self.other)
		types = self.as_user(REQUESTER, screens.request_types)
		self.assertEqual(types["employee"], self.requester)
		self.assertIn("Tăng ca", {row.name for row in types["types"]})

	def test_a_login_without_an_employee_files_nothing(self):
		self.assertEqual(self.as_user(BOARD, screens.my_requests)["employee"], False)
		with self.assertRaises(frappe.PermissionError):
			self.file(BOARD)

	def test_the_requester_withdraws_a_pending_request_and_its_todo_closes(self):
		name = self.file()
		self.assertEqual(self.todos(name), {MANAGER})
		self.as_user(REQUESTER, approval.cancel, REQUEST, name)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.CANCELLED)
		self.assertEqual(self.todos(name), set())


class TestAnnualLeaveSwitch(ScreensCase):
	def file_leave(self, kind: str = rules.SHORT_LEAVE, **values) -> str:
		return self.as_user(REQUESTER, screens.file_request, kind, **(LEAVE_DAY | values))["name"]

	def leave_type(self, name: str) -> str:
		return frappe.db.get_value(
			"Leave Application", frappe.db.get_value(REQUEST, name, "leave_application"), "leave_type"
		)

	def test_a_leave_takes_annual_leave_by_default_and_when_the_switch_is_on(self):
		self.assertEqual(self.leave_type(self.file_leave()), rules.ANNUAL_LEAVE)
		self.assertEqual(
			self.leave_type(
				self.file_leave(
					start_at="2027-01-06 00:00:00", end_at="2027-01-06 23:59:59", uses_annual_leave=1
				)
			),
			rules.ANNUAL_LEAVE,
		)

	def test_with_the_switch_off_the_leave_is_unpaid_and_keeps_its_chain_and_limit(self):
		name = self.file_leave(rules.OVER_3_DAYS, uses_annual_leave=0, end_at="2027-01-12 23:59:59")
		self.assertEqual(self.leave_type(name), rules.UNPAID)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "approval_chain"), rules.CHAINS[2])
		self.assertEqual(frappe.db.get_value(REQUEST, name, "uses_annual_leave"), 0)
		with self.assertRaisesRegex(
			frappe.ValidationError, "covers at most"
		):  # five days are not a short leave
			self.file_leave(
				rules.SHORT_LEAVE,
				uses_annual_leave=0,
				start_at="2027-01-18 00:00:00",
				end_at="2027-01-22 23:59:59",
			)

	def test_an_employee_marked_without_annual_leave_files_only_unpaid(self):
		frappe.db.set_value("Employee", self.requester, "custom_no_annual_leave", 1)
		with self.assertRaises(frappe.ValidationError):
			self.file_leave()  # the annual Leave Type may go below zero, so hrms alone would pay it
		with self.assertRaises(frappe.ValidationError):
			self.file(kind="Đi trễ", uses_annual_leave=1)
		self.assertEqual(self.leave_type(self.file_leave(uses_annual_leave=0)), rules.UNPAID)
		self.assertTrue(self.file(kind="Đi trễ", uses_annual_leave=0))

	def test_the_form_lists_the_switch_and_hides_the_unpaid_type(self):
		types = {row.name: row for row in self.as_user(REQUESTER, screens.request_types)["types"]}
		self.assertNotIn(rules.UNPAID_LEAVE, types)
		self.assertEqual(types["Đi trễ"].steps_with_annual_leave, [rules.QLTT, rules.HCNS])
		self.assertTrue(types["Đi trễ"].at_one_time)
		self.assertIsNone(types[rules.SHORT_LEAVE].steps_with_annual_leave)

	def test_a_late_arrival_names_a_morning_or_an_afternoon_and_ends_where_it_starts(self):
		values = {"start_at": "2027-01-05 00:00:00", "end_at": "2027-01-06 00:00:00"}
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, screens.file_request, "Đi trễ", session=rules.FULL_DAY, **values)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, screens.file_request, "Đi trễ", **values)
		name = self.as_user(REQUESTER, screens.file_request, "Đi trễ", session=rules.AFTERNOON, **values)[
			"name"
		]
		self.assertEqual(
			frappe.db.get_value(REQUEST, name, ["start_at", "end_at"]),
			(frappe.utils.get_datetime(values["start_at"]),) * 2,
		)

	def test_an_explanation_of_the_punches_is_one_day_that_may_take_the_whole_day(self):
		types = {row.name: row for row in self.as_user(REQUESTER, screens.request_types)["types"]}
		self.assertTrue(types["Giải trình công"].at_one_time)
		name = self.as_user(
			REQUESTER,
			screens.file_request,
			"Giải trình công",
			start_at="2027-01-05 00:00:00",
			end_at="2027-01-08 00:00:00",
		)["name"]
		start, end, session = frappe.db.get_value(REQUEST, name, ["start_at", "end_at", "session"])
		self.assertEqual((start, session), (end, rules.FULL_DAY))

	def test_the_decider_is_told_of_leave_beyond_the_balance_and_the_requester_is_not(self):
		name = self.as_user(
			REQUESTER,
			screens.file_request,
			"Đi trễ",
			session=rules.MORNING,
			uses_annual_leave=1,
			start_at="2027-01-05 00:00:00",
			end_at="2027-01-05 00:00:00",
		)["name"]
		seen = self.as_user(MANAGER, screens.request_detail, name)["annual_leave"]
		# The made-up employee has no annual leave opened: nothing to take from, told as such and not as 0 days.
		self.assertEqual(seen, {"balance": None, "asked": 0.25, "over": True})
		self.assertIsNone(self.as_user(REQUESTER, screens.request_detail, name)["annual_leave"])

	def test_the_decider_and_hr_read_the_days_left_beside_the_days_asked(self):
		name = self.file_leave(end_at="2027-01-06 23:59:59")
		for left, over in ((5.0, False), (2.0, False), (1.5, True)):
			with patch.object(screens, "annual_left", return_value=left):
				for user in (MANAGER, HR):
					self.assertEqual(
						self.as_user(user, screens.request_detail, name)["annual_leave"],
						{"balance": left, "asked": 2.0, "over": over},
					)
				self.assertIsNone(self.as_user(REQUESTER, screens.request_detail, name)["annual_leave"])
		unpaid = self.file_leave(
			uses_annual_leave=0, start_at="2027-01-12 00:00:00", end_at="2027-01-12 23:59:59"
		)
		self.assertIsNone(self.as_user(MANAGER, screens.request_detail, unpaid)["annual_leave"])
		self.as_user(MANAGER, screens.decide, name, "approve")
		self.assertIsNone(self.as_user(HR, screens.request_detail, name)["annual_leave"])  # decided

	def test_the_decider_is_told_the_days_a_leave_takes_once_its_saturday_is_given_back(self):
		name = self.as_user(
			REQUESTER,
			screens.file_request,
			rules.SHORT_LEAVE,
			uses_annual_leave=1,
			start_at="2026-12-31 00:00:00",
			end_at="2027-01-02 23:59:59",
		)["name"]  # one day in the old year: the leave names no half day, and hrms counts the Saturday whole
		leave = frappe.db.get_value(REQUEST, name, "leave_application")
		days, half_day = frappe.db.get_value("Leave Application", leave, ["total_leave_days", "half_day"])
		self.assertEqual(half_day, 0)
		seen = self.as_user(MANAGER, screens.request_detail, name)["annual_leave"]
		self.assertEqual(seen["asked"], days - 0.5)
		self.as_user(MANAGER, screens.decide, name, "approve")
		self.assertEqual(self.days_to_post(leave), days - 0.5)

	def test_hr_reads_the_whole_days_of_a_paid_personal_leave(self):
		"""Its first Saturday is its half day already, and the ledger gives no other one back."""
		name = self.as_user(
			REQUESTER,
			screens.file_request,
			"Nghỉ việc riêng có hưởng lương",
			start_at="2027-01-08 00:00:00",
			end_at="2027-01-16 23:59:59",
		)["name"]  # two Saturdays
		self.as_user(MANAGER, screens.decide, name, "approve")
		leave = frappe.db.get_value(REQUEST, name, "leave_application")
		days, half_day = frappe.db.get_value("Leave Application", leave, ["total_leave_days", "half_day"])
		self.assertEqual((half_day, self.days_to_post(leave)), (1, days))

	def days_to_post(self, leave: str) -> float:
		"""The days HR reads for a leave in the list of the leaves to post."""
		fake.make_user(HR_POSTER, "HR User")
		return {row["name"]: row["days"] for row in self.as_user(HR_POSTER, screens.leave_to_submit)}[leave]


class TestFilingTraps(ScreensCase):
	def test_one_day_of_a_type_that_counts_part_of_a_day_names_its_session(self):
		part_day = ("Ra ngoài trong giờ làm việc", "Làm việc theo phân công của cấp trên")
		types = self.as_user(REQUESTER, screens.request_types)["types"]
		self.assertEqual(
			{row.name: row.part_day_cong for row in types if row.part_day_cong},
			dict.fromkeys(part_day, 0.5),
		)
		before = frappe.db.count(REQUEST)
		for kind in part_day:
			for blank in (None, ""):
				with self.assertRaisesRegex(frappe.ValidationError, "Sáng hoặc Chiều"):
					self.file(kind=kind, session=blank)
		self.assertEqual(frappe.db.count(REQUEST), before)
		for day, session in enumerate((rules.MORNING, rules.AFTERNOON, rules.FULL_DAY), start=4):
			times = {"start_at": f"2027-01-0{day} 07:30:00", "end_at": f"2027-01-0{day} 16:30:00"}
			name = self.file(kind=part_day[0], session=session, **times)
			self.assertEqual(frappe.db.get_value(REQUEST, name, "session"), session)
		# Several days need no session.
		self.file(kind=part_day[1], session=None, end_at="2027-01-05 16:30:00")

	def test_no_overtime_is_filed_over_a_pending_or_approved_one(self):
		def overtime(start: str, end: str, user: str = REQUESTER, **values) -> str:
			times = {"start_at": f"2027-01-04 {start}:00", "end_at": f"2027-01-04 {end}:00"}
			return self.file(user, "Tăng ca", session=None, **times, **values)

		first = overtime("18:00", "20:00")
		employee = frappe.db.get_value(REQUEST, first, "employee")
		refused = "18:00 04/01/2027.*20:00 04/01/2027"
		for start, end in (("18:00", "20:00"), ("19:00", "21:00"), ("17:00", "18:30"), ("17:00", "22:00")):
			with self.assertRaisesRegex(frappe.ValidationError, refused):
				overtime(start, end)
		with self.assertRaisesRegex(frappe.ValidationError, refused):
			overtime("19:00", "21:00", HR, employee=employee)
		overtime("20:00", "21:00")  # touching ends are no overlap
		overtime("17:00", "18:00")
		overtime("18:00", "20:00", OTHER)
		self.as_user(MANAGER, screens.decide, first, "approve")
		self.as_user(HR, screens.decide, first, "approve")
		with self.assertRaisesRegex(frappe.ValidationError, refused):
			overtime("19:00", "19:45")
		# A cancelled one holds its hours no more.
		self.as_user(HR, approval.cancel, REQUEST, first)
		overtime("19:00", "19:45")

	def test_of_two_overtimes_that_wait_over_the_same_hours_only_the_first_is_approved(self):
		"""Two that already waited, or whose hours HR changed: the second approval would pay the hours twice."""
		names = [
			self.file(
				REQUESTER,
				"Tăng ca",
				session=None,
				start_at=f"2027-01-04 {start}:00",
				end_at=f"2027-01-04 {end}:00",
			)
			for start, end in (("18:00", "19:00"), ("19:00", "20:00"))
		]
		frappe.db.set_value(REQUEST, names[1], "start_at", "2027-01-04 18:30:00")
		self.as_user(MANAGER, screens.decide, names[0], "approve")
		self.as_user(HR, screens.decide, names[0], "approve")
		with self.assertRaisesRegex(frappe.ValidationError, "18:00 04/01/2027.*19:00 04/01/2027"):
			self.as_user(MANAGER, screens.decide, names[1], "approve")
		self.assertEqual(frappe.db.get_value(REQUEST, names[1], "status"), rules.PENDING)

	def test_the_same_request_is_not_sent_twice(self):
		"""Both would count: two quarter days of annual leave, half a day of work twice, the same half day of leave twice."""
		day = {"start_at": "2027-01-05 00:00:00", "end_at": "2027-01-05 00:00:00"}
		leave = {"start_at": "2027-01-06 00:00:00", "end_at": "2027-01-06 23:59:59"}
		remote = {"start_at": "2027-01-07 08:00:00", "end_at": "2027-01-07 12:00:00"}
		fake.make_user(HR_POSTER, "HR User")
		for kind, values, stored in (
			("Đi trễ", day | {"uses_annual_leave": 1}, "Đi trễ"),
			(rules.EXPLANATION, day, rules.EXPLANATION),
			("Làm việc từ xa / tại nhà", remote, "Làm việc từ xa / tại nhà"),
			(HEALTH, remote, HEALTH),
			# The days of both would make the second one another annual leave type.
			(rules.ANNUAL_CHOICE, leave, rules.HALF_DAY_LEAVE),
			(
				rules.SHORT_LEAVE,
				leave | {"start_at": "2027-01-11", "end_at": "2027-01-11"},
				rules.SHORT_LEAVE,
			),
		):
			with self.subTest(kind):
				shown = "/".join(reversed(values["start_at"][:10].split("-")))
				refused = re.escape(f"Trùng với đơn {stored} ngày {shown} đang chờ duyệt")
				values = {"kind": kind, **values}
				self.file(session=rules.MORNING, **values)
				before = frappe.db.count(REQUEST)
				for user, whose in ((REQUESTER, {}), (HR_POSTER, {"employee": self.requester})):
					frappe.db.savepoint("refused")
					with self.assertRaisesRegex(frappe.ValidationError, refused):
						self.file(user, session=rules.MORNING, **values, **whose)
					frappe.db.rollback(save_point="refused")
				self.assertEqual(frappe.db.count(REQUEST), before)
				self.file(OTHER, session=rules.MORNING, **values)
				self.file(session=rules.AFTERNOON, **values)  # the other half of the day

	def test_two_leaves_of_one_half_day_are_refused_whatever_their_types(self):
		"""hrms takes a second leave of the same half of a day, and both would count."""
		day = {"start_at": "2027-01-06 00:00:00", "end_at": "2027-01-06 23:59:59"}
		first = self.file(kind=rules.HALF_DAY_LEAVE, session=rules.MORNING, **day)
		refused = re.escape(f"Trùng với đơn {rules.HALF_DAY_LEAVE} ngày 06/01/2027")
		fake.make_user(HR_POSTER, "HR User")
		for user in (REQUESTER, HR_POSTER):
			frappe.db.savepoint("refused")
			with self.assertRaisesRegex(approval.SameRequest, refused):
				self.file(user, TestPrivacy.SICK, session=rules.MORNING, employee=self.requester, **day)
			frappe.db.rollback(save_point="refused")
		sick = self.file(kind=TestPrivacy.SICK, session=rules.AFTERNOON, **day)
		frappe.db.set_value(REQUEST, first, "session", rules.AFTERNOON)  # sent before the rule
		for user in (MANAGER, HR):
			self.as_user(user, screens.decide, sick, "approve")
		self.assertEqual(
			self.refusal(MANAGER, first), "Đơn này trùng với một đơn khác của người này. Hãy hỏi HR."
		)

	def test_the_whole_day_holds_both_its_halves(self):
		for day, first, second in (
			(5, rules.FULL_DAY, rules.MORNING),
			(6, rules.AFTERNOON, rules.FULL_DAY),
			(7, None, rules.AFTERNOON),
		):
			times = {"start_at": f"2027-01-0{day} 08:00:00", "end_at": f"2027-01-0{day} 17:30:00"}
			self.file(kind=rules.BUSINESS_TRIP, session=first, **times)
			with self.assertRaisesRegex(frappe.ValidationError, f"Trùng với đơn.*0{day}/01/2027"):
				self.file(kind=rules.BUSINESS_TRIP, session=second, **times)

	def test_going_out_twice_in_one_morning_is_two_requests(self):
		def out(start: str, end: str) -> str:
			times = {"start_at": f"2027-01-05 {start}:00", "end_at": f"2027-01-05 {end}:00"}
			return self.file(kind="Ra ngoài trong giờ làm việc", **times)

		out("08:30", "09:30")
		out("09:30", "10:00")
		out("10:30", "11:30")
		with self.assertRaisesRegex(frappe.ValidationError, "Trùng với đơn"):
			out("11:00", "12:00")

	def test_a_request_is_filed_again_once_the_first_one_is_refused_or_taken_back(self):
		day = {"start_at": "2027-01-05 00:00:00", "end_at": "2027-01-05 00:00:00"}
		self.as_user(MANAGER, screens.decide, self.file(**day), "reject", "Sai buổi")
		again = self.file(**day)
		self.as_user(REQUESTER, approval.cancel, REQUEST, again)
		self.file(**day)

	def test_leave_is_filed_again_once_hr_cancelled_the_posted_one(self):
		half = {"kind": rules.SHORT_LEAVE, "uses_annual_leave": 0, **(LEAVE_DAY | {"session": rules.MORNING})}
		first = self.file(**half)
		self.as_user(MANAGER, screens.decide, first, "approve")
		with self.assertRaisesRegex(frappe.ValidationError, "Trùng với đơn.*đã được duyệt"):
			self.file(**half)
		frappe.db.rollback(save_point="requests_test")
		first = self.file(**half)
		self.as_user(MANAGER, screens.decide, first, "approve")
		fake.make_user(HR_POSTER, "HR User")
		leave = frappe.db.get_value(REQUEST, first, "leave_application")
		self.as_user(HR_POSTER, screens.submit_leave, leave)
		frappe.get_doc("Leave Application", leave).cancel()  # its approval stays approved
		self.file(**half)

	def test_the_question_before_filing_tells_the_same_refusal(self):
		day = "2027-01-05 00:00:00"
		half = ("2027-01-06 00:00:00", "2027-01-06 23:59:59", rules.MORNING, 1)
		self.file(start_at=day, end_at=day)
		self.file(
			kind=rules.ANNUAL_CHOICE,
			**dict(zip(("start_at", "end_at", "session", "uses_annual_leave"), half, strict=True)),
		)
		for asked, stored in (
			((rules.EXPLANATION, day, day, rules.MORNING), rules.EXPLANATION),
			((rules.ANNUAL_CHOICE, *half), rules.HALF_DAY_LEAVE),
		):
			refusal = self.as_user(REQUESTER, screens.if_filed, self.requester, *asked)["refusal"]
			self.assertIn(f"Trùng với đơn {stored} ngày", (refusal or {}).get("message", ""))
			self.assertEqual(refusal["field"], "dates")
		self.assertIsNone(
			self.as_user(
				REQUESTER, screens.if_filed, self.requester, rules.EXPLANATION, day, day, rules.AFTERNOON
			)["refusal"]
		)

	def test_of_two_same_requests_that_wait_only_the_first_is_approved(self):
		"""The second approval, one by one or from the list, says which request it clashes with."""
		first, second = self.two_waiting("Đi trễ")
		refused = "Trùng với đơn Đi trễ ngày 05/01/2027 đã được duyệt. Cần sửa đơn đó thì nhờ HR huỷ trước."
		with patch.object(frappe.db, "commit"):  # it would keep the made-up requests
			answer = self.as_user(MANAGER, screens.approve_many, [first, second])
		self.assertEqual(
			{row["name"]: (row["approved"], row["reason"]) for row in answer["results"]},
			{first: (True, None), second: (False, refused)},
		)
		with self.assertRaisesRegex(frappe.ValidationError, refused):
			self.as_user(MANAGER, screens.decide, second, "approve")
		self.assertEqual(frappe.db.get_value(REQUEST, second, "status"), rules.PENDING)

	def two_waiting(self, kind: str) -> list[str]:
		"""Two requests that ask the same, both sent before the rule."""
		names = [
			self.file(kind=kind, start_at=f"2027-01-0{day} 00:00:00", end_at=f"2027-01-0{day} 00:00:00")
			for day in (5, 6)
		]
		at = {"start_at": "2027-01-05 00:00:00", "end_at": "2027-01-05 00:00:00"}
		frappe.db.set_value(REQUEST, names[1], at)
		return names

	def refusal(self, user: str, name: str) -> str:
		with self.assertRaises(approval.SameRequest) as caught:
			self.as_user(user, screens.decide, name, "approve")
		return str(caught.exception)

	def test_the_approver_of_a_health_request_is_told_nothing_of_the_one_it_clashes_with(self):
		first, second = self.two_waiting(HEALTH)
		self.as_user(MANAGER, screens.decide, first, "approve")
		self.as_user(HR, screens.decide, first, "approve")
		private = "Đơn này trùng với một đơn khác của người này. Hãy hỏi HR."
		self.assertEqual(self.refusal(MANAGER, second), private)
		# Private when the type, this request or the other one is marked: HR may unmark a type after a request was sent.
		marks = [("VET Request Type", HEALTH), (REQUEST, second), (REQUEST, first)]
		for marked in marks:
			for record in marks:
				frappe.db.set_value(*record, "is_health", int(record == marked))
			with self.subTest(marked=marked):
				self.assertEqual(self.refusal(MANAGER, second), private)
		frappe.db.set_value(*marks[-1], "is_health", 0)
		self.assertIn(f"{HEALTH} ngày 05/01/2027", self.refusal(MANAGER, second))

	def test_the_requester_is_told_which_health_request_theirs_clashes_with(self):
		day = {"start_at": "2027-01-05 00:00:00", "end_at": "2027-01-05 00:00:00"}
		self.file(kind=HEALTH, **day)
		refused = f"Trùng với đơn {HEALTH} ngày 05/01/2027 đang chờ duyệt."
		with self.assertRaisesRegex(approval.SameRequest, re.escape(refused)):
			self.file(kind=HEALTH, **day)

	def test_hr_is_told_which_health_request_the_one_they_decide_clashes_with(self):
		first, second = self.two_waiting(HEALTH)
		for name in (second, first):
			self.as_user(MANAGER, screens.decide, name, "approve")
		self.as_user(HR, screens.decide, first, "approve")
		self.assertEqual(
			self.refusal(HR, second),
			f"Trùng với đơn {HEALTH} ngày 05/01/2027 đã được duyệt. Cần sửa đơn đó thì nhờ HR huỷ trước.",
		)

	def test_hr_is_sent_to_the_submitted_leave_that_keeps_an_approval_from_being_cancelled(self):
		name = self.file(kind=rules.SHORT_LEAVE, uses_annual_leave=0, **LEAVE_DAY)
		self.as_user(MANAGER, screens.decide, name, "approve")
		detail = self.as_user(HR, screens.request_detail, name)
		self.assertEqual((detail["can_cancel"], detail["leave_submitted"]), (True, False))
		fake.make_user(HR_POSTER, "HR User")
		self.as_user(HR_POSTER, screens.submit_leave, detail["leave_application"])
		detail = self.as_user(HR, screens.request_detail, name)
		self.assertEqual((detail["can_cancel"], detail["leave_submitted"]), (False, True))
		own = self.as_user(REQUESTER, screens.request_detail, name)
		self.assertEqual(
			(own["can_cancel"], own["leave_submitted"], own["leave_application"]), (False, False, None)
		)


class TestDecisions(ScreensCase):
	def test_only_the_decider_of_the_current_step_decides_and_my_work_follows(self):
		name = self.file(
			kind="Tăng ca", start_at="2027-01-04 18:00:00", end_at="2027-01-04 20:00:00", session=None
		)
		self.assertEqual(self.todos(name), {MANAGER})
		for intruder in (OTHER, REQUESTER, HR):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(intruder, screens.decide, name, "approve")
		detail = self.as_user(MANAGER, screens.request_detail, name)
		self.assertTrue(detail["can_decide"])
		self.assertEqual(detail["overtime"], {"day": 120, "night": 0})
		answer = self.as_user(MANAGER, screens.decide, name, "approve")
		self.assertEqual(answer["status"], rules.PENDING)
		self.assertIn("HR", answer["message"])
		self.assertNotIn(MANAGER, self.todos(name))
		self.assertIn(HR, self.todos(name))
		self.assertFalse(
			self.as_user(MANAGER, screens.request_detail, name)["can_decide"]
		)  # decided it: reads only
		with self.assertRaises(frappe.PermissionError):
			self.as_user(OTHER, screens.decide, name, "reject")  # refused before any reason is asked
		self.assertEqual(self.as_user(HR, screens.decide, name, "approve")["status"], rules.APPROVED)
		self.assertEqual(self.todos(name), set())
		with self.assertRaises(frappe.PermissionError):
			self.as_user(MANAGER, screens.request_detail, name)  # HR decided last
		history = self.as_user(REQUESTER, screens.request_detail, name)["history"]
		self.assertEqual([event["action"] for event in history], ["created", "sent", "approved", "approved"])

	def recompute_requester_only(self) -> None:
		"""Let the real recompute and lock run here, on the requester's record alone."""
		workday.install()
		employee = frappe.db.get_value(REQUEST, {"name": self.explanation}, "employee")
		employees = workday._employees
		stubs = (
			patch.object(workday, "assert_trusted_ingress"),
			patch.object(workday, "get_system_timezone", lambda: workday.TIMEZONE),
			patch.object(workday, "_holidays", lambda employee, start, end: []),
			patch.object(
				workday, "_employees", lambda *month: [e for e in employees(*month) if e.name == employee]
			),
			patch.object(workday, "is_scheduler_inactive", lambda verbose: False),
			patch.object(workday, "is_recomputed_tonight", lambda month: month in self.open_months),
		)
		for stub in stubs:
			stub.start()
			self.addCleanup(stub.stop)

	def approve_explanation(self) -> None:
		self.as_user(MANAGER, screens.decide, self.explanation, "approve")
		answer = self.as_user(HR, screens.decide, self.explanation, "approve")
		self.assertEqual(answer["status"], rules.APPROVED)

	def tonight(self) -> bool:
		return self.as_user(REQUESTER, screens.request_detail, self.explanation)["workday_tonight"]

	def test_an_approved_explanation_waits_until_a_run_has_read_its_approval(self):
		self.explanation, self.open_months = self.file(), ["2027-01"]
		self.recompute_requester_only()
		workday.recompute("2027-01")  # a run before the approval brings nothing of it
		self.assertFalse(self.tonight())  # still waiting
		self.approve_explanation()
		self.assertTrue(self.tonight())
		# No run since: the day after, it still waits.
		frappe.db.set_value(REQUEST, self.explanation, "decided_on", add_days(nowdate(), -1))
		self.assertTrue(self.tonight())
		self.open_months = []
		self.assertFalse(self.tonight())  # locked, or too old for the nightly run
		self.open_months = ["2027-01"]
		workday.recompute("2027-01")
		self.assertFalse(self.tonight())
		frappe.db.set_value(REQUEST, self.explanation, "decided_on", None)  # carried over from Lark
		self.assertFalse(self.tonight())

	def test_an_explanation_locked_into_its_month_does_not_wait_after_an_unlock(self):
		self.explanation, self.open_months = self.file(), ["2027-01"]
		self.recompute_requester_only()
		workday.recompute("2027-01")
		self.approve_explanation()
		workday.lock("2027-01")
		workday.unlock("2027-01", "made-up reason")
		self.assertFalse(self.tonight())

	def test_days_over_two_months_wait_for_the_run_of_either(self):
		self.explanation, self.open_months = self.file(), ["2027-01", "2027-02"]
		self.recompute_requester_only()
		self.approve_explanation()
		employee, since = frappe.db.get_value(REQUEST, self.explanation, ["employee", "decided_on"])

		def waits() -> bool:
			return workday.awaits_tonight(employee, "2027-01-31", "2027-02-01", since)

		workday.recompute("2027-01")
		self.assertTrue(waits())  # February has not read the approval
		workday.recompute("2027-02")
		self.assertFalse(waits())

	def test_a_rejection_needs_a_reason(self):
		name = self.file()
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER, screens.decide, name, "reject", "  ")
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER, approval.reject, REQUEST, name)
		answer = self.as_user(MANAGER, screens.decide, name, "reject", "made-up reason")
		self.assertEqual(answer["status"], rules.REJECTED)
		self.assertEqual(self.todos(name), set())
		# The requester's bell says it was rejected, never why.
		self.assertFalse([s for s in self.bells(REQUESTER, name) if "made-up reason" in s])

	def test_an_unknown_action_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER, screens.decide, self.file(), "delete")


class TestQueue(ScreensCase):
	def waiting(self) -> list[str]:
		"""Three requests that wait on the manager, the first the oldest."""
		names = [
			self.file(start_at=f"2027-01-0{day} 00:00:00", end_at=f"2027-01-0{day} 00:00:00")
			for day in (5, 6, 7)
		]
		for minute, name in enumerate(names):
			frappe.db.set_value(
				REQUEST, name, "creation", f"2027-01-04 08:0{minute}:00", update_modified=False
			)
		return names

	def test_a_decider_sees_the_place_and_the_neighbours_and_moves_on_to_the_next(self):
		first, second, third = self.waiting()
		queue = self.as_user(MANAGER, screens.request_detail, second)["queue"]
		self.assertEqual(queue, {"position": 2, "total": 3, "previous": first, "next": third})
		queue = self.as_user(MANAGER, screens.request_detail, first)["queue"]
		self.assertEqual((queue["position"], queue["previous"], queue["next"]), (1, None, second))
		answer = self.as_user(MANAGER, screens.decide, second, "approve")
		self.assertEqual(answer["next"], third)
		self.assertIn("Test Requester", answer["message"])
		answer = self.as_user(MANAGER, screens.decide, third, "reject", "made-up reason")
		self.assertEqual(answer["next"], first)  # none is younger: back to the oldest left
		self.assertIsNone(self.as_user(MANAGER, screens.decide, first, "approve")["next"])

	def test_the_next_request_is_one_the_person_may_still_decide(self):
		first, second, third = self.waiting()
		frappe.db.set_value(REQUEST, third, "current_approver", OTHER)  # the ToDo of the manager stays behind
		self.assertIn(MANAGER, self.todos(third))
		queue = self.as_user(MANAGER, screens.request_detail, second)["queue"]
		self.assertEqual(queue, {"position": 2, "total": 2, "previous": first, "next": None})
		self.assertEqual(self.as_user(MANAGER, screens.decide, second, "approve")["next"], first)
		self.assertIsNone(self.as_user(MANAGER, screens.decide, first, "approve")["next"])

	def test_a_todo_closed_in_the_desk_takes_no_request_out_of_the_queue(self):
		first, second, third = self.waiting()
		frappe.db.set_value("ToDo", {"reference_name": ["in", (second, third)]}, "status", "Closed")
		queue = self.as_user(MANAGER, screens.request_detail, first)["queue"]
		self.assertEqual(queue, {"position": 1, "total": 3, "previous": None, "next": second})
		self.assertEqual(self.as_user(MANAGER, screens.decide, first, "approve")["next"], second)

	def test_only_who_may_decide_the_request_reads_the_queue(self):
		name = self.waiting()[0]
		for user in (REQUESTER, HR):  # it waits on the manager
			detail = self.as_user(user, screens.request_detail, name)
			self.assertEqual((detail["queue"], detail["team"]), (None, None))
		self.as_user(MANAGER, screens.decide, name, "approve")
		queue = self.as_user(HR, screens.request_detail, name)["queue"]
		self.assertEqual(
			(queue["previous"], queue["next"]), (None, None)
		)  # the two others wait on the manager

	def test_a_request_without_a_todo_of_the_reader_takes_its_place_by_age(self):
		first, second, third = self.waiting()
		frappe.db.delete("ToDo", {"reference_name": second})
		queue = self.as_user(MANAGER, screens.request_detail, second)["queue"]
		self.assertEqual(queue, {"position": 2, "total": 3, "previous": first, "next": third})


class TestToDecide(ScreensCase):
	SICK = "Nghỉ Ốm đau (Bản thân)"

	def rows(self, user: str) -> list[dict]:
		return self.as_user(user, screens.waiting_on_me)["rows"]

	def names(self, user: str) -> list[str]:
		return [row["name"] for row in self.rows(user)]

	def card(self, user: str) -> int:
		return self.as_user(user, portal.my_home)["to_decide"]

	def aged(self, *names: str) -> None:
		"""The first of `names` is the oldest."""
		for minute, name in enumerate(names):
			at = f"2027-01-04 08:{minute:02}:00"
			frappe.db.set_value(REQUEST, name, "creation", at, update_modified=False)

	def test_each_decider_reads_what_waits_on_them_and_nobody_else_does(self):
		young, old = self.several(2)
		self.aged(old, young)
		self.assertEqual(self.names(MANAGER), [old, young])
		for user in (REQUESTER, OTHER, HR, BOARD):
			self.assertFalse({old, young} & set(self.names(user)), user)
		self.as_user(MANAGER, screens.decide, old, "approve")
		self.assertEqual(self.names(MANAGER), [young])
		self.assertIn(old, self.names(HR))  # the next step

	def test_a_todo_left_behind_lists_nothing(self):
		moved, settled, left = self.several(3)
		frappe.db.set_value(REQUEST, moved, "current_approver", OTHER)
		frappe.db.set_value(REQUEST, settled, "status", rules.CANCELLED)
		for name in (moved, settled):
			self.assertIn(MANAGER, self.todos(name))
		self.assertEqual(self.names(MANAGER), [left])
		self.assertEqual(self.card(MANAGER), 1)

	def test_a_todo_closed_in_the_desk_hides_nothing(self):
		name = self.file()
		todo = frappe.get_doc("ToDo", {"reference_name": name, "allocated_to": MANAGER})
		todo.status = "Closed"
		todo.save(ignore_permissions=True)
		self.assertEqual((self.names(MANAGER), self.card(MANAGER)), ([name], 1))

	def test_a_row_is_the_row_of_the_list_of_hr_with_its_tick(self):
		late = self.file(kind="Đi trễ", start_at="2027-01-05 00:00:00", end_at="2027-01-05 00:00:00")
		home = self.file(kind="Làm việc từ xa / tại nhà", **LEAVE_DAY)
		self.assertEqual(
			{row["name"]: row["can_bulk"] for row in self.rows(MANAGER)}, {late: True, home: False}
		)
		frappe.db.set_value("User", MANAGER, "enabled", 0)  # the step of a disabled manager is HR's
		for name in (late, home):
			my_work.sync(frappe.get_doc(REQUEST, name))
		listed = {row["name"]: row for row in self.as_user(HR, workspace.request_list, "Pending")}
		rows = {row["name"]: row for row in self.rows(HR)}
		self.assertEqual([rows[name] for name in (late, home)], [listed[name] for name in (late, home)])

	def test_a_private_row_says_that_it_is_private_and_no_more(self):
		names = [
			self.file(kind=self.SICK, **LEAVE_DAY),
			self.file(kind=HEALTH, **LEAVE_DAY | {"start_at": "2027-01-05 07:30:00", "session": None}),
		]
		rows = self.rows(MANAGER)
		self.assertEqual({row.pop("name") for row in rows}, set(names))
		self.assertEqual(rows[0], rows[1])
		self.assertEqual((rows[0]["request_type"], rows[0]["can_bulk"]), (None, False))
		text = frappe.as_json(rows)
		for secret in (self.SICK, HEALTH, "is_health", "waiting_on", "07:30", self.requester):
			self.assertNotIn(secret, text)

	def test_the_board_reads_its_step_and_has_the_card_without_an_employee(self):
		name = self.file(kind=rules.MOTHERS_LEAVE, **LEAVE_DAY)
		before = self.card(BOARD)
		self.as_user(REQUESTER, screens.file_advance, "Ứng lương", "2027-01-10", fake.FAKE_AMOUNT)
		self.as_user(HR, screens.decide, name, "approve")
		rows = self.rows(BOARD)
		self.assertIn(name, [row["name"] for row in rows])
		self.assertEqual(self.card(BOARD), len(rows))
		self.assertEqual(self.card(BOARD), before + 1)
		self.assertNotIn(str(fake.FAKE_AMOUNT), frappe.as_json(rows))
		self.assertFalse(self.as_user(BOARD, portal.my_home)["employee"])

	def test_the_card_counts_the_rows_and_hr_has_none(self):
		names = self.several(2)
		self.assertEqual((self.card(MANAGER), self.card(REQUESTER)), (2, 0))
		for name in names:
			self.as_user(MANAGER, screens.decide, name, "approve")
		self.assertLessEqual(set(names), set(self.names(HR)))
		self.assertEqual(self.card(HR), 0)

	def test_a_step_its_requester_alone_could_decide_is_listed_and_has_no_tick(self):
		"""It goes to the other HR Managers, one at a time: `approve_many` refuses it."""
		name = self.file(kind="Đi trễ", start_at="2027-01-05 00:00:00", end_at="2027-01-05 00:00:00")
		board = fake.make_employee("Test Board", BOARD)
		frappe.db.set_value(REQUEST, name, {"employee": board, "waiting_on": rules.CEO})
		with patch.object(
			approval, "_enabled_holders", lambda role: [BOARD if role == rules.VIEWER else HR_MANAGER]
		):
			my_work.sync(frappe.get_doc(REQUEST, name))
			[row] = [row for row in self.rows(HR_MANAGER) if row["name"] == name]
			self.assertNotIn(name, self.names(BOARD))
		self.assertFalse(row["can_bulk"])

	def test_a_list_that_is_cut_keeps_the_oldest_and_says_so(self):
		old, young = self.several(2)
		self.aged(old, young)
		self.assertFalse(self.as_user(MANAGER, screens.waiting_on_me)["more"])
		with patch.object(screens, "MAX_ROWS", 1):
			answer = self.as_user(MANAGER, screens.waiting_on_me)
			self.assertEqual(self.card(MANAGER), 2)
		self.assertEqual(([row["name"] for row in answer["rows"]], answer["more"]), ([old], True))

	def queries(self) -> tuple[int, int]:
		"""Of the list and of the card, for the manager."""
		counts = []
		for method in (screens.waiting_on_me, screens.to_decide_count):
			self.as_user(MANAGER, method)  # fills the caches of roles and metadata
			with patch.object(frappe.db, "sql", wraps=frappe.db.sql) as sql:
				self.as_user(MANAGER, method)
			counts.append(sql.call_count)
		return tuple(counts)

	def copies(self, name: str, count: int, **values) -> None:
		"""`count` more requests like `name` with `values`, each with an open ToDo of the manager."""
		request = frappe.get_doc(REQUEST, name).update(values)
		todo = frappe.get_doc("ToDo", {"reference_name": name, "allocated_to": MANAGER})
		for number in range(count):
			request.name = todo.reference_name = f"VHR-MADE-UP-{number:02}"
			todo.name = f"todo-made-up-{number:02}"
			request.db_insert()
			todo.db_insert()

	def test_the_queries_do_not_grow_with_the_rows_and_the_answer_is_not_cached(self):
		name = self.file()
		one = self.queries()
		self.copies(name, 29)
		frappe.local.response_headers.clear()
		self.assertEqual(len(self.rows(MANAGER)), 30)
		self.assertEqual(frappe.local.response_headers["Cache-Control"], "private, no-store")
		thirty = self.queries()
		print(f"QUERIES of the list and of the card: {one} for 1 request, {thirty} for 30")
		self.assertEqual(one, thirty)

	def test_todos_left_behind_cost_no_query(self):
		name = self.file()
		before = self.queries()
		self.copies(name, 30, current_approver=OTHER)
		self.assertEqual(self.names(MANAGER), [name])
		after = self.queries()
		print(f"QUERIES of the list and of the card: {before} without an old ToDo, {after} with 30")
		self.assertEqual(before, after)


class TestTeamAway(ScreensCase):
	SICK = "Nghỉ Ốm đau (Bản thân)"

	def absence(self, user: str, start: str, end: str, kind: str = rules.SHORT_LEAVE, **values) -> str:
		return self.file(
			user,
			kind,
			**(
				{"start_at": f"{start} 00:00:00", "end_at": f"{end} 23:59:59", "session": rules.FULL_DAY}
				| values
			),
		)

	def team(self, user: str, name: str) -> dict | None:
		return self.as_user(user, screens.request_detail, name)["team"]

	def test_the_decider_sees_who_of_the_team_is_away_on_those_days_and_never_why(self):
		sick = self.absence(OTHER, "2027-01-04", "2027-01-06", self.SICK)
		half = self.absence(HR, "2027-01-07", "2027-01-07", rules.HALF_DAY_LEAVE, session=rules.AFTERNOON)
		self.absence(OTHER, "2027-01-08", "2027-01-08")  # not on the days asked, but in the week shown
		self.absence(OTHER, "2027-01-11", "2027-01-11")  # the week after
		self.as_user(HR, screens.file_request, "Giải trình công", **MORNING)  # not an absence
		name = self.absence(REQUESTER, "2027-01-06", "2027-01-07", reason="made-up reason")
		team = self.team(MANAGER, name)
		self.assertEqual((str(team["from"]), str(team["to"]), team["size"]), ("2027-01-04", "2027-01-09", 4))
		self.assertEqual(
			[
				(row["employee_name"], str(row["from"]), str(row["to"]), row["session"], row["status"])
				for row in team["away"]
			],
			[
				("Test HR", "2027-01-07", "2027-01-07", rules.AFTERNOON, rules.PENDING),
				("Test Other", "2027-01-04", "2027-01-06", None, rules.PENDING),
				("Test Other", "2027-01-08", "2027-01-08", None, rules.PENDING),
			],
		)
		self.assertEqual(
			{key for row in team["away"] for key in row}, {"employee_name", "from", "to", "session", "status"}
		)
		# HR decides the request of the other one: a sick leave is not named to them here either.
		for text in (frappe.as_json(team), frappe.as_json(self.team(HR, sick))):
			for secret in (self.SICK, rules.SHORT_LEAVE, "made-up reason", sick, half, name):
				self.assertNotIn(secret, text)

	def test_a_sick_leave_over_a_saturday_reads_like_an_annual_one(self):
		names = [
			self.absence(user, start, end, kind)
			for user, kind in ((OTHER, rules.SHORT_LEAVE), (HR, self.SICK))
			for start, end in (("2027-01-08", "2027-01-09"), ("2027-01-16", "2027-01-16"))
		]
		self.assertEqual(
			[frappe.db.get_value(REQUEST, name, "session") for name in names],
			[rules.MORNING, rules.MORNING, rules.FULL_DAY, rules.FULL_DAY],
		)
		away = self.team(MANAGER, self.absence(REQUESTER, "2027-01-09", "2027-01-11"))["away"]
		annual, sick = (
			[row | {"employee_name": None} for row in away if row["employee_name"] == name]
			for name in ("Test Other", "Test HR")
		)
		self.assertEqual(len(annual), 2)
		self.assertEqual(annual, sick)

	def test_a_health_check_shows_as_away_like_any_absence(self):
		self.absence(OTHER, "2027-01-06", "2027-01-06", HEALTH)
		self.absence(HR, "2027-01-06", "2027-01-06")
		away = self.team(MANAGER, self.absence(REQUESTER, "2027-01-06", "2027-01-06"))["away"]
		self.assertEqual([row.pop("employee_name") for row in away], ["Test HR", "Test Other"])
		self.assertEqual(away[0], away[1])

	def test_a_team_with_more_absences_than_it_reads_says_so(self):
		for user in (OTHER, HR):
			self.absence(user, "2027-01-06", "2027-01-06")
		name = self.absence(REQUESTER, "2027-01-06", "2027-01-06")
		for rows, more in ((1, True), (2, False)):
			with patch.object(screens, "TEAM_AWAY_ROWS", rows):
				team = self.team(MANAGER, name)
			self.assertEqual((len(team["away"]), team["more"]), (rows, more))

	def test_a_leave_of_months_is_cut_to_the_days_shown(self):
		long = self.absence(OTHER, "2027-01-06", "2027-01-06")
		frappe.db.set_value(
			REQUEST, long, {"start_at": "2026-11-02 00:00:00", "end_at": "2027-05-01 23:59:59"}
		)
		row = self.team(MANAGER, self.absence(REQUESTER, "2027-01-06", "2027-01-06"))["away"][0]
		self.assertEqual((str(row["from"]), str(row["to"])), ("2027-01-04", "2027-01-09"))

	def test_the_team_is_the_people_of_the_same_manager_when_one_is_named(self):
		self.absence(OTHER, "2027-01-06", "2027-01-06")
		name = self.absence(REQUESTER, "2027-01-06", "2027-01-06")
		frappe.db.set_value("Employee", self.requester, "reports_to", self.manager)
		team = self.team(MANAGER, name)
		self.assertEqual((team["size"], team["away"]), (1, []))
		frappe.db.set_value("Employee", self.other, "reports_to", self.manager)
		team = self.team(MANAGER, name)
		self.assertEqual((team["size"], [row["employee_name"] for row in team["away"]]), (2, ["Test Other"]))
		frappe.db.set_value("Employee", self.other, "status", "Left")
		self.assertEqual(self.team(MANAGER, name)["size"], 1)

	def test_a_request_that_is_no_absence_has_no_team_and_a_private_one_does_not_tell_which_it_is(self):
		self.assertIsNone(self.team(MANAGER, self.file()))
		for kind in (HEALTH, self.SICK):
			day = "2027-01-05" if kind == HEALTH else "2027-01-06"
			detail = self.as_user(MANAGER, screens.request_detail, self.absence(REQUESTER, day, day, kind))
			self.assertIsNone(detail["label"])
			self.assertIsNotNone(detail["team"])


class TestPrivacy(ScreensCase):
	def test_a_health_type_and_reason_stay_with_hr_and_the_requester(self):
		with self.assertRaises(frappe.ValidationError):
			self.file(kind=HEALTH, reason="made-up symptom")
		name = self.file(kind=HEALTH)
		manager = self.as_user(MANAGER, screens.request_detail, name)
		self.assertIsNone(manager["label"])
		self.assertIsNone(manager["reason"])
		self.assertTrue(manager["can_decide"])
		self.assertEqual(self.as_user(REQUESTER, screens.request_detail, name)["label"], HEALTH)
		self.assertEqual(self.as_user(HR, screens.request_detail, name)["label"], HEALTH)
		self.assertTrue(self.bells(MANAGER, name))
		self.assertFalse([s for s in self.bells(MANAGER, name) if HEALTH in s])
		self.assertFalse(
			[t for t in frappe.get_all("ToDo", {"reference_name": name}, pluck="description") if HEALTH in t]
		)

	def test_an_advance_copied_from_lark_hides_the_key_of_the_import(self):
		name = self.as_user(REQUESTER, screens.file_advance, "Ứng lương", "2027-01-10", fake.FAKE_AMOUNT)[
			"name"
		]
		for stored, shown in (("lark38:recMadeUp", None), ("Chi ngày 10", "Chi ngày 10")):
			frappe.db.set_value(
				approval.ADVANCE,
				name,
				{"status": rules.APPROVED, "decision_note": stored},
			)
			detail = self.as_user(REQUESTER, screens.request_detail, name)
			self.assertEqual(detail["decision_note"], shown)
			self.assertEqual(detail["history"][-1]["note"], shown)

	SICK = "Nghỉ Ốm đau (Bản thân)"

	def read(self, user: str, name: str) -> dict:
		"""What `user` reads of a request, without what differs between any two requests."""
		detail = self.as_user(user, screens.request_detail, name)
		for key in ("name", "queue"):
			detail.pop(key)
		for event in detail["history"]:
			event.pop("at")
		return detail

	def test_a_decider_who_is_not_told_the_type_reads_the_same_of_every_health_request(self):
		sick = self.file(kind=self.SICK, **LEAVE_DAY)
		check = self.file(kind=HEALTH, **LEAVE_DAY | {"start_at": "2027-01-05 07:30:00", "session": None})
		read = self.read(MANAGER, sick)
		self.assertEqual(read, self.read(MANAGER, check))
		self.assertEqual((read["steps"], read["waiting_on"], read["approver_name"]), ([], None, None))
		self.assertEqual([event["action"] for event in read["history"]], ["created", "sent"])
		self.assertTrue(read["can_decide"])
		# The sentence after the decision is the same too, and does not say that HR is next.
		answers = [self.as_user(MANAGER, screens.decide, name, "approve") for name in (sick, check)]
		for answer in answers:
			self.assertEqual(
				(answer["status"], answer["message"]), (None, "Đã duyệt đơn của Test Requester.")
			)
		self.assertEqual(frappe.db.get_value(REQUEST, sick, "waiting_on"), rules.HCNS)

	def test_the_record_of_a_health_request_is_refused_to_who_decides_it(self):
		sick = self.file(kind=self.SICK, **LEAVE_DAY)
		birth = self.file(OTHER, kind=rules.MOTHERS_LEAVE, **LEAVE_DAY)
		self.as_user(HR, screens.decide, birth, "approve")
		for user, name in ((MANAGER, sick), (BOARD, birth)):
			for fields in (
				{},
				{"fields": ["name", "request_type"]},
				{"filters": {"request_type": self.SICK}},
			):
				rows = self.as_user(user, frappe.client.get_list, REQUEST, **fields, limit_page_length=0)
				self.assertNotIn(name, [row["name"] for row in rows])
			for method in (frappe.client.get, getdoc):
				with self.assertRaises(frappe.PermissionError):
					self.as_user(user, method, REQUEST, name)
			# The screens, the bell and the decision still work, and leave no reading right behind.
			self.assertTrue(self.bells(user, name))
			self.assertTrue(self.as_user(user, screens.request_detail, name)["can_decide"])
			self.assertIn(name, [r["name"] for r in self.as_user(user, screens.waiting_on_me)["rows"]])
			self.assertFalse(frappe.has_permission(REQUEST, "read", doc=name, user=user))
			self.as_user(user, screens.decide, name, "approve")
			with self.assertRaises(frappe.PermissionError):
				self.as_user(user, screens.request_detail, name)  # decided: closed on the screens too
		self.assertNotIn(birth, frappe.as_json(self.as_user(BOARD, workspace.request_list)))
		for user, name in ((HR, sick), (REQUESTER, sick), (HR, birth), (OTHER, birth)):
			self.assertEqual(self.as_user(user, frappe.client.get, REQUEST, name)["name"], name)

	def test_the_right_of_the_screens_ends_with_them(self):
		name = self.file(kind=self.SICK, **LEAVE_DAY)
		with self.assertRaises(ZeroDivisionError), private.without_type():
			self.assertTrue(frappe.has_permission(REQUEST, "read", doc=name, user=MANAGER))
			self.assertFalse(frappe.has_permission(REQUEST, "read", doc=name, user=BOARD))
			self.assertFalse(frappe.has_permission(REQUEST, "write", doc=name, user=MANAGER))
			1 / 0  # noqa: B018
		self.assertFalse(frappe.has_permission(REQUEST, "read", doc=name, user=MANAGER))

	def test_the_half_of_a_day_is_kept_and_the_hours_are_not(self):
		read = self.read(MANAGER, self.file(kind=HEALTH))
		self.assertEqual(
			(str(read["start"]), str(read["end"]), read["session"]),
			("2027-01-04 00:00:00", "2027-01-04 23:59:59", rules.MORNING),
		)

	def test_the_board_decides_a_maternity_leave_and_is_not_told_that_hr_came_first(self):
		name = self.file(kind=rules.MOTHERS_LEAVE, **LEAVE_DAY)
		self.as_user(HR, screens.decide, name, "approve")
		read = self.read(BOARD, name)
		self.assertTrue(read["can_decide"])
		self.assertNotIn("Test HR", frappe.as_json(read | {"team": None}))
		for told in (rules.MOTHERS_LEAVE, rules.HCNS, rules.CEO, "approved"):
			self.assertNotIn(f'"{told}"', json.dumps(read, default=str, ensure_ascii=False))
		[row] = [r for r in self.as_user(BOARD, workspace.request_list) if r["name"] == name]
		self.assertIsNone(row["request_type"])
		# HR and the requester keep the whole chain.
		for user in (HR, REQUESTER):
			detail = self.as_user(user, screens.request_detail, name)
			self.assertEqual([step["step"] for step in detail["steps"]], [rules.HCNS, rules.CEO])
			self.assertIn("approved", [event["action"] for event in detail["history"]])
		answer = self.as_user(BOARD, screens.decide, name, "approve")
		self.assertEqual((answer["status"], answer["message"]), (None, "Đã duyệt đơn của Test Requester."))
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.APPROVED)

	def test_an_advance_answers_no_amount(self):
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, screens.file_advance, "Ứng lương", "2027-01-10", 0)
		name = self.as_user(REQUESTER, screens.file_advance, "Ứng lương", "2027-01-10", fake.FAKE_AMOUNT)[
			"name"
		]
		self.assertEqual(frappe.db.get_value(approval.ADVANCE, name, "status"), rules.PENDING)
		mine = self.as_user(REQUESTER, screens.my_requests)
		detail = self.as_user(HR, screens.request_detail, name)
		self.assertTrue(detail["decide_in_desk"])
		self.assertFalse(detail["can_decide"])
		for answer in (mine, detail, self.as_user(REQUESTER, screens.request_detail, name)):
			self.assertNotIn(str(fake.FAKE_AMOUNT), frappe.as_json(answer))
			self.assertNotIn("amount", frappe.as_json(answer))
		# Its deciders find it in My Work too; the ToDo names no amount.
		self.assertIn(HR, self.todos(name))
		texts = frappe.get_all("ToDo", {"reference_name": name, "status": "Open"}, pluck="description")
		self.assertFalse([text for text in texts if str(fake.FAKE_AMOUNT) in text])
		self.as_user(REQUESTER, approval.cancel, approval.ADVANCE, name)
		self.assertEqual(self.todos(name), set())


class TestFilters(ScreensCase):
	def names(self, user: str, **asked) -> set[str]:
		rows = self.as_user(user, workspace.request_list, limit=200, **asked)
		counts = self.as_user(user, workspace.request_summary, **asked)["by_status"]
		self.assertEqual(sum(counts.values()), len(rows))  # the chips count what the list shows
		return {row["name"] for row in rows}

	def test_a_request_that_holds_no_name_is_told_by_the_employee_code(self):
		name = self.file()
		frappe.db.set_value("VET HR Request", name, "employee_name", None)
		[row] = [r for r in self.as_user(HR, workspace.request_list, limit=200) if r["name"] == name]
		self.assertEqual(row["employee_name"], self.requester)

	def test_hr_narrows_the_list_by_type_department_and_name(self):
		mine, sick = self.file(), self.file(OTHER, TestPrivacy.SICK, **LEAVE_DAY)
		department = frappe.db.get_value("Employee", self.requester, "department")
		self.assertLessEqual({mine, sick}, self.names(HR, department=department))
		self.assertEqual(self.names(HR, department="No such department"), set())
		found = self.names(HR, request_type=TestPrivacy.SICK, department=department)
		self.assertTrue(sick in found and mine not in found)
		found = self.names(HR, search=" test REQ ")
		self.assertTrue(mine in found and sick not in found)
		choices = self.as_user(HR, workspace.request_filters)
		self.assertIn(TestPrivacy.SICK, choices["types"])
		self.assertIn(department, choices["departments"])

	def test_the_signs_of_a_name_are_text(self):
		name = self.file()
		frappe.db.set_value(REQUEST, name, "employee_name", "Made_up 50% \\ Person")
		for text in ("e_u", "50%", "\\ P"):
			self.assertEqual(self.names(HR, search=text), {name}, text)
		for text in ("M_de", "M%P", "'"):
			self.assertEqual(self.names(HR, search=text), set(), text)

	def test_a_step_already_decided_is_no_work_of_the_decider_while_the_next_one_waits(self):
		name = self.file(kind="Nghỉ việc", **LEAVE_DAY)
		waiting = self.file(OTHER, kind="Nghỉ việc", **LEAVE_DAY)
		# A member of the board who is the direct manager of both.
		frappe.db.set_value(REQUEST, {"name": ["in", [name, waiting]]}, "current_approver", BOARD)

		def work() -> int:
			return self.as_user(BOARD, workspace.request_summary)["by_status"].get(rules.PENDING, 0)

		before = work()
		self.assertLessEqual({name, waiting}, self.names(BOARD))
		self.as_user(BOARD, approval.approve, REQUEST, name)
		self.assertTrue(frappe.has_permission(REQUEST, "read", doc=name, user=BOARD))  # by its link
		for asked in ({}, {"status": rules.PENDING}):
			listed = {row["name"] for row in self.as_user(BOARD, workspace.request_list, limit=200, **asked)}
			self.assertNotIn(name, listed)
			self.assertIn(waiting, listed)  # nobody decided it yet
		self.assertEqual(work(), before - 1)
		self.assertIn(name, self.names(HR))
		self.as_user(HR, approval.reject, REQUEST, name, note="Chưa đủ hồ sơ")
		frappe.db.set_value(REQUEST, name, "decided_by", BOARD)
		self.assertIn(name, self.names(BOARD))  # decided for good: part of what they read again

	def test_the_board_cannot_ask_which_private_request_is_a_maternity_leave(self):
		private = self.file(kind=rules.MOTHERS_LEAVE, **LEAVE_DAY)
		plain = self.file(OTHER, kind="Nghỉ việc", **LEAVE_DAY)
		for name in (private, plain):
			frappe.db.set_value(REQUEST, name, {"waiting_on": rules.CEO, "current_approver": None})
		self.assertLessEqual({private, plain}, self.names(BOARD))
		self.assertFalse(
			set(self.as_user(BOARD, workspace.request_filters)["types"])
			& {row["request_type"] for row in rules.REQUEST_TYPES if row["is_health"]}
		)
		for method in (workspace.request_list, workspace.request_summary):
			told = set()
			for asked in (rules.MOTHERS_LEAVE, HEALTH, "No such type"):
				with self.assertRaises(frappe.ValidationError) as refused:
					self.as_user(BOARD, method, request_type=asked)
				told.add(str(refused.exception))
			self.assertEqual(len(told), 1)
		self.assertIn(plain, self.names(BOARD, request_type="Nghỉ việc"))
		frappe.db.set_value(REQUEST, plain, "is_health", 1)  # private by its own flag
		self.assertNotIn(plain, self.names(BOARD, request_type="Nghỉ việc"))


class TestApproveMany(ScreensCase):
	GONE, OPEN = "Đơn không còn chờ bạn duyệt.", "Cần mở đơn để duyệt riêng."
	MINE, OVER = "Bạn đã duyệt đơn này rồi.", "Vượt phép năm còn lại."
	OPENS = "The annual leave of {0} of this person is not opened yet: it opens after the pay of December is paid."
	CLOSED = (
		"The annual leave of {0} is closed, so this request takes no day of it. Reject or cancel the request; HR asks the "
		"administrator to take the days off the annual leave of the next year."
	)

	def setUp(self):
		super().setUp()
		# The method ends the read snapshot with a commit; here that would keep the made-up requests.
		patcher = patch.object(frappe.db, "commit")
		self.commit = patcher.start()
		self.addCleanup(patcher.stop)

	def approve(self, user: str, *names: str) -> dict:
		"""name -> the reason it was not approved, None when it was."""
		self.answer = self.as_user(user, screens.approve_many, list(names))
		self.assertEqual([row["name"] for row in self.answer["results"]], sorted(set(names)))
		for row in self.answer["results"]:
			self.assertEqual(row["approved"], row["reason"] is None)
		return {row["name"]: row["reason"] for row in self.answer["results"]}

	def left(self, days: float | None):
		return patch.object(screens, "annual_left", return_value=days)

	def status(self, name: str) -> str:
		return frappe.db.get_value(REQUEST, name, "status")

	def allocate(self, year: int, days: float) -> None:
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"from_date": f"{year}-01-01",
				"to_date": f"{year}-12-31",
				"new_leaves_allocated": days,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)

	def leave(self, first: str, last: str) -> str:
		return self.file(
			kind=rules.SHORT_LEAVE,
			start_at=f"{first} 00:00:00",
			end_at=f"{last} 23:59:59",
			session=rules.FULL_DAY,
		)

	def shown(self, name: str) -> tuple:
		"""What the manager reads of the annual leave on the page of a request."""
		leave = self.as_user(MANAGER, screens.request_detail, name)["annual_leave"]
		return leave["balance"], leave["asked"], leave["over"]

	def late(self, user: str = REQUESTER, day: int = 5, **values) -> str:
		at = f"2027-01-{day:02} 00:00:00"
		return self.file(user, "Đi trễ", start_at=at, end_at=at, **values)

	def annual(self, name: str) -> dict:
		return self.as_user(MANAGER, screens.request_detail, name)["annual_leave"]

	def test_a_leave_over_the_year_end_is_compared_with_the_balance_of_each_year(self):
		self.allocate(2026, 1)
		self.allocate(2027, 10)
		# Thursday, the New Year holiday and a half Saturday: 1 day of the old year, half a day of the new one.
		name = self.leave("2026-12-31", "2027-01-02")
		self.assertEqual(
			self.annual(name),
			{
				"balance": 1.0,
				"asked": 1.5,
				"over": False,
				"years": [
					{"year": 2026, "balance": 1.0, "asked": 1.0},
					{"year": 2027, "balance": 10.0, "asked": 0.5},
				],
			},
		)
		self.assertEqual(self.approve(MANAGER, name), {name: None})

	def test_an_approved_leave_over_the_year_end_is_off_each_year_before_hr_books_it_and_after(self):
		self.allocate(2026, 3)
		self.allocate(2027, 10)
		# The Saturday is the half day the leave names: 2 days of the old year, half a day of the new one.
		crossing = self.leave("2026-12-30", "2027-01-02")
		december, january = self.leave("2026-12-28", "2026-12-28"), self.leave("2027-01-05", "2027-01-05")
		self.assertEqual(self.approve(MANAGER, crossing), {crossing: None})
		figures = [(1.0, 1.0, False), (9.5, 1.0, False)]
		self.assertEqual([self.shown(december), self.shown(january)], figures)
		leave_ledger.set_opened(self.other, 2027)
		fake.make_user(HR_POSTER, "HR User")
		self.as_user(
			HR_POSTER, screens.submit_leave, frappe.db.get_value(REQUEST, crossing, "leave_application")
		)
		self.assertEqual([self.shown(december), self.shown(january)], figures)

	def test_a_leave_over_the_year_end_is_over_when_the_new_year_is_short(self):
		self.allocate(2026, 5)
		self.allocate(2027, 0.25)
		name = self.leave("2026-12-31", "2027-01-02")
		seen = self.annual(name)
		self.assertEqual((seen["balance"], seen["asked"], seen["over"]), (5.0, 1.5, True))
		self.assertEqual(self.approve(MANAGER, name), {name: self.OVER})

	def test_a_leave_into_a_year_that_is_not_opened_waits_for_it(self):
		self.allocate(2026, 5)
		name = self.leave("2026-12-31", "2027-01-02")
		seen = self.annual(name)
		self.assertEqual((seen["balance"], seen["asked"], seen["over"]), (None, 1.5, True))
		self.assertEqual(
			seen["years"],
			[{"year": 2026, "balance": 5.0, "asked": 1.0}, {"year": 2027, "balance": None, "asked": 0.5}],
		)
		# in January too, until the pay of December is paid
		for today in ("2026-12-28", "2027-01-04"):
			with patch.object(screens, "nowdate", return_value=today):
				self.assertEqual(self.approve(MANAGER, name), {name: frappe._(self.OPENS).format(2027)})
		# Opened for the others: this person was left out.
		frappe.db.set_value("Employee", self.requester, "final_confirmation_date", "2020-01-01")
		leave_ledger.set_opened(self.other, 2027)
		with patch.object(screens, "nowdate", return_value="2027-01-04"):
			self.assertEqual(
				self.approve(MANAGER, name),
				{
					name: frappe._("The annual leave of {0} of this person is not opened in ERP yet.").format(
						2027
					)
				},
			)

	def test_a_new_year_holiday_takes_nothing_of_a_year_that_is_not_opened(self):
		self.allocate(2026, 1)
		name = self.leave("2026-12-31", "2027-01-01")
		self.assertEqual(self.annual(name), {"balance": 1.0, "asked": 1.0, "over": False})
		self.assertEqual(self.approve(MANAGER, name), {name: None})

	def assert_not_compared(self, name: str, new_year: float) -> None:
		seen = {
			"balance": 1.0,
			"asked": 1.5,
			"over": False,
			"years": [
				{"year": 2026, "balance": 1.0, "asked": 1.0, "closed": True},
				{"year": 2027, "balance": new_year, "asked": 0.5},
			],
		}
		self.assertEqual(
			(self.annual(name), self.approve(MANAGER, name)),
			(seen, {name: frappe._(self.CLOSED).format(2026)}),
		)

	def test_a_waiting_leave_over_the_year_end_is_not_compared_once_the_old_year_is_closed(self):
		self.allocate(2026, 1)
		name = self.leave("2026-12-31", "2027-01-02")
		# As the opening does it: the 1 day left of 2026 is carried, and hrms closes that year with a row of 31 December,
		# which the balance of that day does not count.
		row = {"employee": self.requester, "from_date": "2027-01-01", "to_date": "2027-12-31"}
		leave_opening._create(row | {"seniority": 0, "carry": 1}, None, "made up")
		self.assert_not_compared(name, 1.0)

	def test_a_leave_over_the_year_end_is_not_compared_once_days_are_carried_into_an_open_year(self):
		self.allocate(2026, 1)
		self.allocate(2027, 0.5)
		name = self.leave("2026-12-31", "2027-01-02")
		# As the opening does it for a year that was open already: the old one is not closed.
		filters = {"employee": self.requester, "leave_type": rules.ANNUAL_LEAVE, "from_date": "2027-01-01"}
		leave_opening._set_carry(frappe.db.get_value("Leave Allocation", filters), 1.0, "2027-03-31")
		self.assert_not_compared(name, 1.5)

	def open_year(self, year: int, carry: float, new: float = 0) -> str:
		"""The annual leave of `year` as the opening makes it, with `carry` days brought in until 31 March."""
		row = {"employee": self.requester, "from_date": f"{year}-01-01", "to_date": f"{year}-12-31"}
		leave_opening._create(row | {"seniority": new, "carry": carry}, None, "made up")
		leave_ledger.set_opened(self.other, year)
		filters = {"employee": self.requester, "docstatus": 1, "from_date": f"{year}-01-01"}
		return frappe.db.get_value("Leave Allocation", filters)

	def assert_closed(self, name: str, year: int, asked: float) -> None:
		seen = {
			"balance": 1.0,
			"asked": asked,
			"over": False,
			"years": [{"year": year, "balance": 1.0, "asked": asked, "closed": True}],
		}
		self.assertEqual(
			(self.annual(name), self.approve(MANAGER, name)),
			(seen, {name: frappe._(self.CLOSED).format(year)}),
		)

	def test_a_waiting_leave_of_the_last_day_is_not_compared_once_its_year_is_closed(self):
		self.allocate(2026, 1)
		name = self.leave("2026-12-31", "2026-12-31")
		self.open_year(2027, carry=1)
		self.assert_closed(name, 2026, 1.0)

	def test_a_waiting_late_arrival_is_not_compared_once_its_year_is_closed(self):
		self.allocate(2027, 1)
		at = "2027-12-31 00:00:00"
		name = self.file(REQUESTER, "Đi trễ", start_at=at, end_at=at, uses_annual_leave=1)
		self.open_year(2028, carry=1)
		self.assert_closed(name, 2027, 0.25)

	def decide(self, user: str, action, name: str, **values) -> str:
		"""One request alone, as its page decides it."""
		return self.as_user(user, action, REQUEST, name, **values)

	def leave_of(self, name: str) -> str:
		return frappe.db.get_value(REQUEST, name, "leave_application")

	def post(self, name: str) -> None:
		fake.make_user(HR_POSTER, "HR User")
		self.as_user(HR_POSTER, screens.submit_leave, self.leave_of(name))

	def taken(self, name: str) -> dict:
		"""The ledger rows of a request: the leave's own, or its quarter day. First day -> days."""
		sources = [f"{leave_ledger.MARK}:{leave_ledger.LATE}:{name}", self.leave_of(name) or name]
		filters = {"transaction_name": ["in", sources], "docstatus": 1}
		rows = frappe.get_all("Leave Ledger Entry", filters, ["from_date", "leaves"])
		return {str(row.from_date): row.leaves for row in rows}

	def assert_refused(self, year: int, method, *args) -> None:
		reason = re.escape(frappe._(self.CLOSED).format(year))
		with self.assertRaisesRegex(frappe.ValidationError, reason):
			method(*args)
		frappe.clear_messages()

	def test_a_leave_over_the_year_end_is_not_approved_once_the_old_year_is_closed(self):
		self.allocate(2026, 3)
		before = self.leave("2026-12-31", "2027-01-02")
		self.open_year(2027, carry=3)
		self.assert_refused(2026, self.decide, MANAGER, approval.approve, before)
		self.assertEqual(self.status(before), rules.PENDING)
		self.decide(MANAGER, approval.reject, before, note="made up")
		self.assertEqual(self.status(before), rules.REJECTED)
		after = self.leave("2026-12-31", "2027-01-02")
		self.assert_refused(2026, self.decide, MANAGER, approval.approve, after)
		self.decide(REQUESTER, approval.cancel, after)
		self.assertEqual(self.status(after), rules.CANCELLED)

	def test_a_leave_approved_before_its_old_year_was_closed_is_not_posted(self):
		self.allocate(2026, 3)
		name = self.leave("2026-12-31", "2027-01-02")
		self.decide(MANAGER, approval.approve, name)
		self.open_year(2027, carry=3)
		self.assert_refused(2026, self.post, name)
		# The Desk submits without the method of the screen.
		leave = frappe.get_doc("Leave Application", self.leave_of(name))
		leave.status = "Approved"
		self.assert_refused(2026, leave.submit)
		self.assertEqual(frappe.db.get_value("Leave Application", leave.name, "docstatus"), 0)
		self.assertEqual(self.taken(name), {})
		self.decide(HR_POSTER, approval.cancel, name)
		self.assertEqual(self.status(name), rules.CANCELLED)

	def test_a_leave_inside_a_closed_year_is_not_approved(self):
		self.allocate(2026, 3)
		first, second = self.leave("2026-12-30", "2026-12-30"), self.leave("2026-12-31", "2026-12-31")
		self.open_year(2027, carry=3)
		for name in (first, second):
			self.assert_refused(2026, self.decide, MANAGER, approval.approve, name)
			self.assertEqual(self.status(name), rules.PENDING)
		self.decide(MANAGER, approval.reject, first, note="made up")
		self.decide(REQUESTER, approval.cancel, second)
		self.assertEqual([self.status(first), self.status(second)], [rules.REJECTED, rules.CANCELLED])

	def test_a_late_arrival_of_a_closed_year_takes_no_quarter_day(self):
		self.allocate(2027, 3)

		def late(day: int) -> str:
			at = f"2027-12-{day} 00:00:00"
			return self.file(REQUESTER, "Đi trễ", start_at=at, end_at=at, uses_annual_leave=1)

		done, half_way, waiting = late(29), late(30), late(31)
		for name, users in ((done, (MANAGER, HR)), (half_way, (MANAGER,))):
			for user in users:
				self.decide(user, approval.approve, name)
		self.open_year(2028, carry=2.75)
		self.assert_refused(2027, self.decide, HR, approval.approve, half_way)
		self.assert_refused(2027, self.decide, MANAGER, approval.approve, waiting)
		leave_ledger.sync(self.requester)
		# The day taken before the year was closed was not carried: it stays, and goes when HR cancels the request.
		self.assertEqual(self.taken(done), {"2027-12-29": -0.25})
		self.assertEqual([self.taken(half_way), self.taken(waiting)], [{}, {}])
		self.decide(HR, approval.reject, half_way, note="made up")
		self.decide(REQUESTER, approval.cancel, waiting)
		self.decide(HR, approval.cancel, done)
		self.assertEqual(self.taken(done), {})

	def test_what_takes_no_annual_leave_of_a_closed_year_is_approved_and_posted(self):
		self.allocate(2026, 3)
		at = "2026-12-29 00:00:00"
		late = self.file(REQUESTER, "Đi trễ", start_at=at, end_at=at, uses_annual_leave=0)
		self.open_year(2027, carry=3, new=2)
		unpaid = self.file(
			kind=rules.SHORT_LEAVE,
			start_at="2026-12-31 00:00:00",
			end_at="2027-01-02 23:59:59",
			session=rules.FULL_DAY,
			uses_annual_leave=0,
		)
		of_the_new_year = self.leave("2027-01-05", "2027-01-05")
		for name in (late, unpaid, of_the_new_year):
			self.decide(MANAGER, approval.approve, name)
			self.assertEqual(self.status(name), rules.APPROVED)
		self.post(unpaid)
		self.post(of_the_new_year)
		self.assertEqual(self.taken(of_the_new_year), {"2027-01-05": -1.0})

	def test_a_leave_whose_days_of_the_closed_year_are_all_off_is_approved_and_posted(self):
		self.allocate(2027, 1)
		fake.give_holiday_lists(2028)
		holidays = frappe.get_doc("Holiday List", fake.HOLIDAY_LIST)
		holidays.append("holidays", {"holiday_date": "2027-12-31", "description": "made up"})
		holidays.save(ignore_permissions=True)
		self.open_year(2028, carry=1, new=5)
		name = self.leave("2027-12-31", "2028-01-03")
		self.decide(MANAGER, approval.approve, name)
		self.post(name)
		self.assertEqual(list(self.taken(name)), ["2028-01-01"])

	def test_a_person_marked_without_annual_leave_takes_no_day_of_a_closed_year(self):
		self.allocate(2027, 3)
		fake.give_holiday_lists(2028)
		self.open_year(2028, carry=3)
		frappe.db.set_value("Employee", self.requester, "custom_no_annual_leave", 1)
		# The save guard still finds the days of 2027 in the old balance, so the request is filed.
		leave = self.leave("2027-12-31", "2028-01-01")
		at = "2027-12-30 00:00:00"
		late = self.file(REQUESTER, "Đi trễ", start_at=at, end_at=at, uses_annual_leave=1)
		for name in (leave, late):
			self.assert_refused(2027, self.decide, MANAGER, approval.approve, name)

	def carried_and_new(self) -> tuple[float, float]:
		"""The carried days the March payroll pays out, and the days left of 2027 once the carried ones have expired."""
		paid = {row["employee"]: row["days"] for row in leave_payout.rows(2027)}
		end = "2027-12-31"
		left = get_leave_balance_on(self.requester, rules.ANNUAL_LEAVE, end, to_date=end)
		return paid.get(self.requester, 0), left

	def test_a_refused_day_comes_off_the_carried_days_by_a_manual_ledger_row(self):
		"""The way of the README: the day is not paid out in March, and the new days stay."""
		if changes := leave_opening._leave_type_changes(2027):
			frappe.get_doc("Leave Type", rules.ANNUAL_LEAVE).update(changes).save(ignore_permissions=True)
		self.allocate(2026, 3)
		first, second = self.leave("2026-12-30", "2026-12-30"), self.leave("2026-12-31", "2026-12-31")
		self.open_year(2027, carry=3, new=2)
		self.assertEqual(self.carried_and_new(), (3, 2))
		for name, carried in ((first, 2), (second, 1)):
			self.assert_refused(2026, self.decide, MANAGER, approval.approve, name)
			self.decide(MANAGER, approval.reject, name, note="made up")
			for _run in range(2):  # the same request again takes nothing more
				leave_ledger.set_manual(self.requester, f"closed-year:{name}", 1, "2027-01-01")
			leave_ledger.sync(self.requester)
			self.assertEqual(self.carried_and_new(), (carried, 2))
		leave_ledger.set_manual(self.requester, f"closed-year:{second}", 0, "2027-01-01")  # taken back
		with patch.object(leave_ledger_entry, "today", return_value="2027-04-05"):
			leave_ledger_entry.process_expired_allocation()
		self.assertEqual(self.carried_and_new(), (2, 2))

	def test_a_year_that_closed_below_zero_is_closed(self):
		self.allocate(2026, 2)
		posted, waiting = self.leave("2026-12-30", "2026-12-30"), self.leave("2026-12-31", "2026-12-31")
		self.decide(MANAGER, approval.approve, posted)
		# As the opening does it: the days below zero are a row of the new year, also for who gets no allocation of it, and the
		# mark comes with it.
		leave_ledger.set_negative(self.requester, 2027, 2)
		leave_ledger.set_opened(self.requester, 2027)
		self.assert_refused(2026, self.decide, MANAGER, approval.approve, waiting)
		self.open_year(2027, carry=0, new=3)
		self.assert_refused(2026, self.decide, MANAGER, approval.approve, waiting)
		self.assert_refused(2026, self.post, posted)
		of_the_new_year = self.leave("2027-01-05", "2027-01-05")
		self.decide(MANAGER, approval.approve, of_the_new_year)
		self.post(of_the_new_year)

	def test_a_year_is_not_closed_by_an_allocation_that_the_monthly_accrual_makes(self):
		"""The accrual may run before the opening and gives its allocation the same description, so an allocation without
		carried days does not tell that the year before is closed."""
		self.allocate(2026, 3)
		first, second = self.leave("2026-12-30", "2026-12-30"), self.leave("2026-12-31", "2026-12-31")
		self.decide(MANAGER, approval.approve, first)  # no allocation of 2027 at all
		row = {"employee": self.requester, "from_date": "2027-01-01", "to_date": "2027-12-31"}
		leave_opening._create(row | {"seniority": 1, "carry": 0}, None, leave_opening.note(2027))
		self.decide(MANAGER, approval.approve, second)
		self.post(second)
		self.assertEqual(self.taken(second), {"2026-12-31": -1.0})

	def open_by_the_command(self) -> dict:
		"""The real opening of 2027 from ERP's own closing balances, on 5 January."""
		with patch.object(leave_opening, "_today", return_value=date(2027, 1, 5)):
			report = leave_opening.run(year=2027, source="erp", apply=1, confirm=frappe.local.site)
		self.assertNotIn(self.requester, [row["employee"] for row in report["errors"]])
		return report

	def take(self, days: float, year: int = 2026) -> None:
		"""`days` of the year are taken by hand, instead of those taken by hand before."""
		leave_ledger.set_manual(self.requester, "made-up", days, f"{year}-01-01")

	def ended_at_zero(self) -> tuple[str, str]:
		"""All days of 2026 are taken. Left over: a leave that is approved and not posted, and one that waits, both filed
		while days were left (`early` too)."""
		self.allocate(2026, 4)
		self.early, posted, approved, waiting = (
			self.leave(f"2026-12-{day}", f"2026-12-{day}") for day in (22, 29, 30, 31)
		)
		for name in (posted, approved):
			self.decide(MANAGER, approval.approve, name)
		self.post(posted)
		self.take(3)
		end = "2026-12-31"
		self.assertEqual(get_leave_balance_on(self.requester, rules.ANNUAL_LEAVE, end, to_date=end), 0)
		return approved, waiting

	def assert_year_closed(self, approved: str, waiting: str) -> None:
		self.assertTrue(self.annual(waiting)["years"][0].get("closed"))
		self.assert_refused(2026, self.decide, MANAGER, approval.approve, waiting)
		self.assert_refused(2026, self.post, approved)
		self.assertEqual((self.status(waiting), self.taken(approved)), (rules.PENDING, {}))

	def test_a_year_that_ended_at_zero_is_closed_for_who_gets_no_allocation_of_the_next(self):
		approved, waiting = self.ended_at_zero()
		self.assertIn(self.requester, self.open_by_the_command()["skipped"]["nothing_to_open"])
		self.assert_year_closed(approved, waiting)

	def test_a_year_that_ended_at_zero_is_closed_for_who_gets_an_allocation_of_the_next(self):
		frappe.db.set_value("Employee", self.requester, "date_of_joining", "2015-01-01")
		approved, waiting = self.ended_at_zero()
		self.assertIn(self.requester, self.open_by_the_command()["create"])
		self.assert_year_closed(approved, waiting)
		of_the_new_year = self.leave("2027-01-05", "2027-01-05")
		self.decide(MANAGER, approval.approve, of_the_new_year)
		self.post(of_the_new_year)
		self.assertEqual(self.taken(of_the_new_year), {"2027-01-05": -1.0})

	def test_a_year_that_ended_at_zero_is_closed_by_the_opening_and_not_by_the_accrual_before_it(self):
		approved, waiting = self.ended_at_zero()
		row = {"employee": self.requester, "from_date": "2027-01-01", "to_date": "2027-12-31"}
		leave_opening._create(row | {"seniority": 1, "carry": 0}, None, leave_opening.note(2027))
		self.assertFalse(self.annual(waiting).get("years"))
		self.take(0)
		self.decide(MANAGER, approval.approve, self.early)
		self.take(3)
		self.assertIn(self.requester, self.open_by_the_command()["unchanged"])
		self.assert_year_closed(approved, waiting)

	def test_a_closed_year_is_open_again_once_the_leave_tables_are_restored(self):
		"""The undo of an opening puts whole tables back: what closes a year has to be in them."""
		approved, waiting = self.ended_at_zero()
		tables = ("Leave Allocation", "Leave Ledger Entry")
		before = {table: frappe.get_all(table, pluck="name") for table in tables}
		self.open_by_the_command()
		self.assert_year_closed(approved, waiting)
		for table, names in before.items():
			frappe.db.delete(table, {"name": ["not in", names]})
		self.take(0)
		self.decide(MANAGER, approval.approve, waiting)
		self.post(approved)
		self.assertEqual(self.taken(approved), {"2026-12-30": -1.0})

	def test_the_lark_carry_over_still_posts_what_lark_approved_in_a_closed_year(self):
		number = "VHRQ-T-CLOSED"
		frappe.db.set_value("Employee", self.requester, "employee_number", number)
		self.allocate(2026, 3)
		self.open_year(2027, carry=1, new=5)
		records = [
			fake.lark_request(
				"recClosed01", number, rules.SHORT_LEAVE, "2026-12-31T07:30", "2027-01-02T16:30", annual=True
			),
			fake.lark_request(
				"recClosed02", number, "Đi trễ", "2026-12-30T07:30", "2026-12-30T09:30", annual=True
			),
		]
		first = self.carry(records, since="2026-01", all_states=1)
		self.assertEqual((first["created"], first["skipped"]), (2, {}))
		key = f"{F.REQUESTS}:recClosed01"
		carried = frappe.db.get_value(REQUEST, {"lark_legacy_key": key})
		self.assertEqual(frappe.db.get_value("Leave Application", self.leave_of(carried), "docstatus"), 1)
		self.assertEqual(self.taken(carried)["2026-12-31"], -1.0)
		second = self.carry(records, since="2026-01", all_states=1)
		self.assertEqual((second["unchanged"], second["skipped"]), (2, {}))

	def test_an_open_year_with_carried_days_is_compared_as_before(self):
		if changes := leave_opening._leave_type_changes(2027):
			frappe.get_doc("Leave Type", rules.ANNUAL_LEAVE).update(changes).save(ignore_permissions=True)
		allocation = self.open_year(2027, carry=2, new=3)
		february = self.leave("2027-02-02", "2027-02-02")
		self.assertEqual(self.annual(february), {"balance": 5.0, "asked": 1.0, "over": False})
		self.assertEqual(self.approve(MANAGER, february), {february: None})
		# Once 31 March has passed, hrms writes off the carried days: the year itself stays open.
		with patch.object(leave_ledger_entry, "today", return_value="2027-04-05"):
			leave_ledger_entry.process_expired_allocation()
		expired = {"transaction_name": allocation, "is_carry_forward": 1, "is_expired": 1}
		self.assertTrue(frappe.db.exists("Leave Ledger Entry", expired))
		self.assertFalse(frappe.db.get_value("Leave Allocation", allocation, "expired"))
		april, late = self.leave("2027-04-06", "2027-04-06"), self.late(day=7, uses_annual_leave=1)
		# The leave of February is approved and not posted: it is off the figure of either.
		self.assertEqual(
			[self.annual(april), self.annual(late)],
			[{"balance": 2.0, "asked": 1.0, "over": False}, {"balance": 4.0, "asked": 0.25, "over": False}],
		)
		self.assertEqual(self.approve(MANAGER, april, late), {april: None, late: None})

	def next_year_carrying(self, docstatus: int):
		"""A 2027 allocation that carries forward, made by hand: hrms marks the one of 2026 as it validates it."""
		if changes := leave_opening._leave_type_changes(2027):
			frappe.get_doc("Leave Type", rules.ANNUAL_LEAVE).update(changes).save(ignore_permissions=True)
		return frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"from_date": "2027-01-01",
				"to_date": "2027-12-31",
				"new_leaves_allocated": 2,
				"carry_forward": 1,
				"docstatus": docstatus,
			}
		).insert(ignore_permissions=True)

	def assert_still_open(self, name: str) -> None:
		self.assertEqual(
			(self.annual(name), self.approve(MANAGER, name)),
			({"balance": 1.0, "asked": 1.0, "over": False}, {name: None}),
		)

	def test_a_year_stays_open_after_a_draft_that_carries_forward_is_deleted(self):
		self.allocate(2026, 1)
		name = self.leave("2026-12-31", "2026-12-31")
		self.next_year_carrying(docstatus=0).delete(ignore_permissions=True)
		self.assert_still_open(name)

	def test_a_year_stays_open_after_the_allocation_that_carried_is_cancelled(self):
		self.allocate(2026, 1)
		name = self.leave("2026-12-31", "2026-12-31")
		allocation = self.next_year_carrying(docstatus=1)
		allocation.flags.ignore_permissions = True
		allocation.cancel()
		self.assert_still_open(name)

	def test_a_leave_whose_old_year_days_are_all_off_names_the_new_year(self):
		self.allocate(2027, 1)
		fake.give_holiday_lists(2028)
		holidays = frappe.get_doc("Holiday List", fake.HOLIDAY_LIST)
		holidays.append("holidays", {"holiday_date": "2027-12-31", "description": "made up"})
		holidays.save(ignore_permissions=True)
		name = self.leave("2027-12-31", "2028-01-03")
		year = {"year": 2028, "balance": None, "asked": 2.0}
		self.assertEqual(self.annual(name), {"balance": None, "asked": 2.0, "over": True, "years": [year]})

	def test_a_part_of_a_leave_never_takes_less_than_nothing(self):
		# hrms counts a part of one day with a half day named elsewhere as half a day, less the New Year holiday.
		leave = frappe._dict(
			employee=self.requester,
			leave_type=rules.ANNUAL_LEAVE,
			from_date="2026-12-30",
			to_date="2027-01-01",
			half_day=1,
			half_day_date="2026-12-30",
			total_leave_days=1.5,
		)
		self.assertEqual(leave_ledger.days_taken(leave, getdate("2027-01-01"), getdate("2027-12-31")), 0.0)

	def test_the_simple_kinds_are_approved_each_with_its_own_notice(self):
		names = [
			self.file(kind=rules.SHORT_LEAVE, **LEAVE_DAY),
			self.file(
				kind=rules.HALF_DAY_LEAVE,
				**LEAVE_DAY
				| {
					"start_at": "2027-01-13 00:00:00",
					"end_at": "2027-01-13 23:59:59",
					"session": rules.MORNING,
				},
			),
			self.late(day=7),
			self.file(kind="Về sớm", start_at="2027-01-08 00:00:00", end_at="2027-01-08 00:00:00"),
		]
		explanation = self.file()  # goes on to HR
		listed = {row["name"]: row for row in self.as_user(HR, workspace.request_list, "Pending", limit=200)}
		self.assertFalse(any(listed[name]["can_bulk"] for name in (*names, explanation)))  # the manager's
		with self.left(5.0):
			reasons = self.approve(MANAGER, *names, explanation, names[0])
		self.assertEqual(reasons, dict.fromkeys([*names, explanation]))
		self.assertEqual(self.answer["message"], "Đã duyệt 5 đơn. 1 đơn chuyển sang bước duyệt tiếp theo.")
		for name in names:
			self.assertEqual(self.status(name), rules.APPROVED)
			self.assertEqual(len(self.bells(REQUESTER, name)), 1)
			self.assertEqual(self.todos(name), set())
		self.assertEqual(frappe.db.get_value(REQUEST, explanation, "waiting_on"), rules.HCNS)
		self.assertEqual(self.bells(REQUESTER, explanation), [])
		listed = {row["name"]: row for row in self.as_user(HR, workspace.request_list, "Pending", limit=200)}
		self.assertTrue(listed[explanation]["can_bulk"])
		self.assertEqual(self.approve(HR, explanation), {explanation: None})
		self.assertEqual(self.status(explanation), rules.APPROVED)

	def test_every_other_kind_is_opened_to_be_decided_and_the_reason_never_tells_which(self):
		evening = {"start_at": "2027-01-04 18:00:00", "end_at": "2027-01-04 20:00:00", "session": None}
		week = LEAVE_DAY | {"end_at": "2027-01-12 23:59:59"}
		names = [
			self.file(kind="Tăng ca", **evening),
			self.file(kind="Nghỉ việc", **LEAVE_DAY),
			self.file(OTHER, rules.OVER_3_DAYS, **week),
			self.file(HR, rules.SHORT_LEAVE, uses_annual_leave=0, **LEAVE_DAY),
			self.file(HR, HEALTH, start_at="2027-01-07 07:30:00", end_at="2027-01-07 11:30:00"),
			self.file(kind=TestPrivacy.SICK, **LEAVE_DAY),
		]
		for name in names:
			frappe.db.set_value(REQUEST, name, {"waiting_on": rules.QLTT, "current_approver": MANAGER})
		with self.left(50.0):
			self.assertEqual(self.approve(MANAGER, *names), dict.fromkeys(names, self.OPEN))
		self.assertEqual({self.status(name) for name in names}, {rules.PENDING})
		self.assertEqual(self.answer["message"], "6 đơn chưa duyệt được.")
		# Nor are they marked in the list, for HR who decides them now.
		frappe.db.set_value(
			REQUEST, {"name": ["in", names]}, {"waiting_on": rules.HCNS, "current_approver": None}
		)
		listed = {row["name"]: row for row in self.as_user(HR, workspace.request_list, "Pending", limit=200)}
		self.assertEqual({listed[name]["can_bulk"] for name in names}, {False})

	def test_a_leave_grown_past_its_limit_is_opened(self):
		name = self.file(kind=rules.SHORT_LEAVE, **LEAVE_DAY)
		leave = frappe.db.get_value(REQUEST, name, "leave_application")
		frappe.db.set_value("Leave Application", leave, "total_leave_days", 4)
		with self.left(50.0):
			self.assertEqual(self.approve(MANAGER, name), {name: self.OPEN})

	def test_what_is_not_theirs_own_decided_or_missing_is_refused_alike_and_stops_nothing(self):
		good, done, theirs, private = (
			self.late(),
			self.late(day=6),
			self.file(OTHER),
			self.file(OTHER, HEALTH, **MORNING),
		)
		for name in (theirs, private):
			frappe.db.set_value(REQUEST, name, "current_approver", OTHER)
		self.as_user(MANAGER, screens.decide, done, "approve")
		frappe.db.set_value(REQUEST, done, "decided_by", OTHER)  # someone was quicker
		own = self.late(MANAGER)
		frappe.db.set_value(REQUEST, own, "current_approver", MANAGER)
		refused = (done, theirs, private, own, "VHR-MADE-UP")
		self.assertEqual(
			self.approve(MANAGER, *refused, good), {**dict.fromkeys(refused, self.GONE), good: None}
		)
		self.assertEqual(self.status(good), rules.APPROVED)
		self.assertEqual({self.status(name) for name in (theirs, private, own)}, {rules.PENDING})
		self.assertEqual(len(self.bells(REQUESTER, done)), 1)

	def test_who_approved_a_request_already_is_told_so_and_nobody_else(self):
		done, forwarded, cancelled = self.late(), self.file(), self.late(day=6)
		names = (done, forwarded, cancelled)
		self.assertEqual(self.approve(MANAGER, *names), dict.fromkeys(names))
		frappe.db.set_value(REQUEST, cancelled, "status", rules.CANCELLED)
		fresh = self.late(day=7)
		self.assertEqual(
			self.approve(MANAGER, *names, fresh),
			{done: self.MINE, forwarded: self.MINE, cancelled: self.GONE, fresh: None},
		)
		self.assertEqual(
			self.answer["message"], "Đã duyệt 1 đơn. 2 đơn bạn đã duyệt trước đó. 1 đơn chưa duyệt được."
		)
		self.assertEqual(len(self.bells(REQUESTER, done)), 1)
		self.assertEqual(self.approve(OTHER, *names), dict.fromkeys(names, self.GONE))
		self.assertEqual(self.approve(HR, done, forwarded), {done: self.GONE, forwarded: None})
		self.assertEqual(self.approve(MANAGER, forwarded), {forwarded: self.GONE})  # HR decided it since

	def test_a_request_that_moved_on_after_the_first_look_is_refused(self):
		name = self.late()
		decided_by = approval.decided_by

		def then_withdrawn(rows):
			mine = decided_by(rows)
			frappe.db.set_value(REQUEST, name, "status", rules.CANCELLED)
			return mine

		with patch.object(approval, "decided_by", then_withdrawn):
			self.assertEqual(self.approve(MANAGER, name), {name: self.GONE})
		self.assertEqual(self.status(name), rules.CANCELLED)

	def test_one_that_fails_is_undone_alone(self):
		first, second, third = (self.late(day=day) for day in (5, 6, 7))
		sync = approval._sync_todo

		def fail(doc):
			sync(doc)
			if doc.name == second:
				frappe.throw("made-up failure")

		with patch.object(approval, "_sync_todo", fail):
			reasons = self.approve(MANAGER, first, second, third)
		self.assertEqual(reasons, {first: None, second: "Chưa duyệt được, mở đơn để xem.", third: None})
		self.assertEqual(self.status(second), rules.PENDING)
		self.assertEqual(self.todos(second), {MANAGER})
		self.assertEqual(self.bells(REQUESTER, second), [])
		self.assertEqual(frappe.get_message_log(), [])
		self.assertEqual(self.answer["message"], "Đã duyệt 2 đơn. 1 đơn chưa duyệt được.")

	def test_a_deadlock_ends_the_whole_call(self):
		name = self.late()
		with patch.object(approval, "approve_in_turn", side_effect=frappe.QueryDeadlockError):
			with self.assertRaises(frappe.QueryDeadlockError):
				self.as_user(MANAGER, screens.approve_many, [name])

	def test_the_leaves_of_one_person_share_the_days_left(self):
		first = self.file(kind=rules.SHORT_LEAVE, **LEAVE_DAY)
		second = self.file(
			kind=rules.SHORT_LEAVE,
			**LEAVE_DAY | {"start_at": "2027-01-06 00:00:00", "end_at": "2027-01-06 23:59:59"},
		)
		late = self.late(day=7, uses_annual_leave=1)
		with patch.object(screens, "nowdate", return_value="2026-12-28"):
			self.assertEqual(self.approve(MANAGER, second), {second: frappe._(self.OPENS).format(2027)})
		self.allocate(2027, 1.5)
		self.assertEqual(
			self.approve(MANAGER, first, second, late), {first: None, second: self.OVER, late: None}
		)
		self.assertEqual(self.status(second), rules.PENDING)

	def test_an_approved_leave_is_off_the_days_left_before_hr_books_it_and_once_after(self):
		self.allocate(2027, 3)
		first, second = self.leave("2027-01-05", "2027-01-07"), self.leave("2027-01-12", "2027-01-14")
		for name in (first, second):  # one that only waits takes nothing yet
			self.assertEqual(self.shown(name), (3.0, 3.0, False))
		self.assertEqual(self.approve(MANAGER, first), {first: None})
		self.assertEqual(self.shown(second), (0.0, 3.0, True))
		self.assertEqual(self.approve(MANAGER, second), {second: self.OVER})
		leave_ledger.set_opened(self.other, 2027)
		fake.make_user(HR_POSTER, "HR User")
		self.as_user(
			HR_POSTER, screens.submit_leave, frappe.db.get_value(REQUEST, first, "leave_application")
		)
		self.assertEqual(self.shown(second), (0.0, 3.0, True))

	def test_an_approved_leave_that_was_cancelled_since_gives_its_days_back(self):
		self.allocate(2027, 3)
		first, second = self.leave("2027-01-05", "2027-01-07"), self.leave("2027-01-12", "2027-01-14")
		self.assertEqual(self.approve(MANAGER, first), {first: None})
		self.as_user(HR, approval.cancel, REQUEST, first)
		self.assertEqual(self.shown(second), (3.0, 3.0, False))

	def test_a_leave_is_counted_in_the_year_it_starts_in(self):
		self.allocate(2026, 2)
		self.allocate(2027, 1)
		december = self.leave("2026-12-29", "2026-12-30")
		january, later = self.leave("2027-01-05", "2027-01-05"), self.leave("2027-01-12", "2027-01-12")
		for today in ("2026-12-28", "2027-01-04"):
			with patch.object(screens, "nowdate", return_value=today):
				self.assertEqual(self.shown(december), (2.0, 2.0, False))
				self.assertEqual(self.shown(january), (1.0, 1.0, False))
		self.assertEqual(
			self.approve(MANAGER, december, january, later), {december: None, january: None, later: self.OVER}
		)

	def test_it_takes_a_list_of_names_no_longer_than_the_limit(self):
		for names in ([], "[]", "VHR-1", '{"name": "VHR-1"}', '[["in", "x"]]', [""]):
			with self.assertRaises(frappe.ValidationError):
				self.as_user(MANAGER, screens.approve_many, names)
		many = [f"VHR-MADE-UP-{n}" for n in range(rules.BULK_LIMIT + 1)]
		with self.assertRaisesRegex(frappe.ValidationError, str(rules.BULK_LIMIT)):
			self.as_user(MANAGER, screens.approve_many, many)
		reasons = self.approve(MANAGER, *many[1:], many[1])
		self.assertEqual(set(reasons.values()), {self.GONE})
		self.commit.assert_not_called()  # nothing of theirs: nothing is locked
		name = self.late()
		answer = self.as_user(MANAGER, screens.approve_many, json.dumps([name]))
		self.assertTrue(answer["results"][0]["approved"])

	def test_the_list_marks_its_rows_with_the_same_queries_for_five_rows_as_for_fifty(self):
		name = self.file()
		copy = frappe.get_doc(REQUEST, name)
		approvers = [MANAGER, OTHER, HR]
		for number in range(60):
			copy.name = f"VHR-MADE-UP-{number:02}"
			copy.waiting_on = rules.QLTT if number % 2 else rules.HCNS
			copy.current_approver = approvers[number % 3] if number % 2 else None
			if number % 4 == 0:  # a leave keeps its reason on its Leave Application
				copy.update({"request_type": rules.SHORT_LEAVE, "uses_annual_leave": 1})
				copy.leave_application = f"HR-LAP-MADE-UP-{number}"
			else:
				copy.update({"request_type": "Giải trình công", "leave_application": None})
			copy.db_insert()

		def queries(limit: int) -> int:
			with patch.object(frappe.db, "sql", wraps=frappe.db.sql) as sql:
				rows = self.as_user(HR, workspace.request_list, "Pending", limit=limit)
			self.assertEqual(len(rows), limit)
			return sql.call_count

		queries(50)  # fills the caches of roles and metadata
		few, fifty = queries(5), queries(50)
		with patch.object(workspace, "_mark_bulk"):
			before = queries(50)
		print(f"QUERIES of a page of 50: {before} without can_bulk, {fifty} with it; {few} for 5 rows")
		self.assertEqual(few, fifty)
		self.assertLessEqual(fifty - before, 3)

	def test_a_row_to_approve_from_the_list_tells_what_its_page_tells(self):
		half = self.file(
			kind=rules.HALF_DAY_LEAVE,
			reason="Việc gia đình",
			**LEAVE_DAY | {"end_at": "2027-01-05 23:59:59", "session": rules.AFTERNOON},
		)
		frappe.db.set_value(REQUEST, half, "current_approver", HR)
		explained = self.file(OTHER, reason="Quên chấm công")
		theirs = self.file(MANAGER, reason="Máy hỏng")
		private = self.file(OTHER, HEALTH, start_at="2027-01-07 07:30:00", end_at="2027-01-07 11:30:00")
		for name in (explained, private):
			frappe.db.set_value(REQUEST, name, {"waiting_on": rules.HCNS, "current_approver": None})
		frappe.db.set_value(REQUEST, theirs, "current_approver", OTHER)
		listed = {row["name"]: row for row in self.as_user(HR, workspace.request_list, "Pending", limit=200)}
		told = {
			name: (listed[name]["session"], listed[name].get("uses_annual_leave"), listed[name].get("reason"))
			for name in (half, explained, theirs, private)
		}
		self.assertEqual(
			told,
			{
				half: (rules.AFTERNOON, True, "Việc gia đình"),
				explained: (rules.MORNING, False, "Quên chấm công"),
				theirs: (rules.MORNING, None, None),
				private: (rules.MORNING, None, None),
			},
		)
		for name in (half, explained):
			detail = self.as_user(HR, screens.request_detail, name)
			self.assertEqual(
				(detail["session"], detail["uses_annual_leave"], detail["reason"]), told[name], name
			)

	def test_the_mark_of_a_row_is_what_the_approval_checks(self):
		for user in (REQUESTER, OTHER, MANAGER):
			self.file(user)
		self.late()
		frappe.db.set_value("User", MANAGER, "enabled", 0)  # the step of a disabled manager is HR's
		rows = frappe.get_all(
			REQUEST,
			filters={"status": rules.PENDING},
			fields=["name", "employee", "status", "waiting_on", "current_approver"],
		)
		for user in (REQUESTER, OTHER, HR, HR_MANAGER, BOARD):
			frappe.set_user(user)
			expected = {row.name for row in rows if approval.waits_on(frappe.get_doc(REQUEST, row.name))}
			self.assertEqual(approval.decided_by(rows), expected, user)
		frappe.set_user("Administrator")


class TestLeave(ScreensCase):
	def test_a_leave_is_filed_with_its_approval_and_hr_posts_it(self):
		name = self.file(
			kind=rules.SHORT_LEAVE,
			start_at="2027-01-05 00:00:00",
			end_at="2027-01-05 23:59:59",
			session=rules.FULL_DAY,
		)
		leave = frappe.db.get_value(REQUEST, name, "leave_application")
		self.assertTrue(leave)
		self.assertEqual(
			frappe.db.get_value("Leave Application", leave, "custom_request_type"), rules.SHORT_LEAVE
		)
		self.as_user(MANAGER, screens.decide, name, "approve")
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.APPROVED)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(MANAGER, screens.leave_to_submit)
		fake.make_user(HR_POSTER, "HR User")
		listed = self.as_user(HR_POSTER, screens.leave_to_submit)
		self.assertEqual([row["name"] for row in listed], [leave])
		self.assertEqual(listed[0]["request_type"], rules.SHORT_LEAVE)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(REQUESTER, screens.submit_leave, leave)
		fake.open_annual_leave(self.requester)
		self.as_user(HR_POSTER, screens.submit_leave, leave)
		self.assertEqual(frappe.db.get_value("Leave Application", leave, "docstatus"), 1)
		self.assertEqual(self.as_user(HR_POSTER, screens.leave_to_submit), [])

	def test_a_withdrawn_or_rejected_leave_frees_its_days(self):
		span = {"kind": rules.SHORT_LEAVE, "start_at": "2027-01-12 00:00:00", "end_at": "2027-01-12 23:59:59"}
		first = self.file(session=rules.FULL_DAY, **span)
		self.as_user(REQUESTER, approval.cancel, REQUEST, first)
		leave = frappe.db.get_value(REQUEST, first, "leave_application")
		self.assertEqual(frappe.db.get_value("Leave Application", leave, "status"), "Cancelled")
		second = self.file(session=rules.FULL_DAY, **span)  # hrms counts an Open draft as an overlap
		self.as_user(MANAGER, screens.decide, second, "reject", "Trùng lịch kiểm kê")
		leave = frappe.db.get_value(REQUEST, second, "leave_application")
		self.assertEqual(frappe.db.get_value("Leave Application", leave, "status"), "Rejected")
		self.assertTrue(self.file(session=rules.FULL_DAY, **span))

	def test_a_span_over_a_year_is_refused_before_anything_is_built(self):
		leaves = frappe.db.count("Leave Application")
		requests = frappe.db.count(REQUEST)
		for kind in (rules.SHORT_LEAVE, "Tăng ca"):  # an explanation is one day whatever the end says
			with self.assertRaises(frappe.ValidationError):
				self.file(
					kind=kind, start_at="1900-01-01 00:00:00", end_at="9999-12-31 23:59:59", session=None
				)
		self.assertEqual((frappe.db.count("Leave Application"), frappe.db.count(REQUEST)), (leaves, requests))

	def test_a_full_day_range_over_a_saturday_takes_its_morning_only(self):
		name = self.file(
			kind=rules.SHORT_LEAVE, start_at="2027-01-08 00:00:00", end_at="2027-01-09 23:59:59", session=None
		)  # Friday and Saturday
		leave = frappe.db.get_value(
			"Leave Application",
			frappe.db.get_value(REQUEST, name, "leave_application"),
			["half_day", "half_day_date", "custom_session", "total_leave_days"],
			as_dict=True,
		)
		self.assertEqual(
			(leave.half_day, str(leave.half_day_date), leave.custom_session, leave.total_leave_days),
			(1, "2027-01-09", rules.MORNING, 1.5),
		)

	def test_a_leave_shows_its_reason_to_the_requester_and_the_decider(self):
		name = self.file(
			kind=rules.SHORT_LEAVE,
			start_at="2027-01-05 00:00:00",
			end_at="2027-01-05 23:59:59",
			session=None,
			reason="Việc gia đình",
		)
		for user in (REQUESTER, MANAGER):
			self.assertEqual(self.as_user(user, screens.request_detail, name)["reason"], "Việc gia đình")

	def test_a_half_day_is_one_day(self):
		with self.assertRaises(frappe.ValidationError):
			self.file(
				kind=rules.SHORT_LEAVE,
				start_at="2027-01-05 00:00:00",
				end_at="2027-01-06 23:59:59",
				session=rules.MORNING,
			)


class TestBackfill(ScreensCase):
	def test_the_patch_gives_a_waiting_request_its_todo_once(self):
		from vet_hrm.patches import request_todos

		name = self.file()
		frappe.db.delete("ToDo", {"reference_name": name})  # sent before My Work had its ToDo
		request_todos.execute()
		request_todos.execute()
		self.assertEqual(self.todos(name), {MANAGER})
		self.assertEqual(frappe.db.count("ToDo", {"reference_name": name, "status": "Open"}), 1)


class TestCheckinCard(ScreensCase):
	def test_the_card_reads_the_own_consent_and_punches_only(self):
		self.assertEqual(self.as_user(BOARD, screens.checkin_today)["employee"], False)
		card = self.as_user(REQUESTER, screens.checkin_today)
		self.assertEqual((card["employee"], card["consent"], card["punches"]), (True, False, 0))
		frappe.get_doc(
			{
				"doctype": checkin.CONSENT,
				"employee": self.requester,
				"user": REQUESTER,
				"notice_version": checkin.NOTICE_VERSION,
				"consented_on": frappe.utils.now_datetime(),
			}
		).insert(ignore_permissions=True)
		self.assertTrue(self.as_user(REQUESTER, screens.checkin_today)["consent"])
		self.assertFalse(self.as_user(OTHER, screens.checkin_today)["consent"])


class TestDesignerOvertime(ScreensCase):
	ITEM = "VET Test Portal Design Item"

	def setUp(self):
		super().setUp()
		frappe.get_doc({"doctype": "VET Designer OT Rate", "item": self.ITEM}).insert(ignore_permissions=True)
		frappe.get_doc(
			{"doctype": "VET Designer OT Price", "item": self.ITEM, "unit_price": fake.FAKE_AMOUNT}
		).insert(ignore_permissions=True)

	def design(self, items) -> str:
		return self.file(kind=rules.DESIGN_OVERTIME, items=items, session=None)

	def assert_no_price(self, answer) -> None:
		def keys(value):
			if isinstance(value, dict):
				for key, inner in value.items():
					yield key
					yield from keys(inner)
			elif isinstance(value, list):
				for inner in value:
					yield from keys(inner)

		self.assertFalse(
			[key for key in keys(answer) if any(w in key for w in ("price", "amount", "total", "rate"))]
		)
		self.assertNotIn(str(fake.FAKE_AMOUNT), json.dumps(answer, default=str, ensure_ascii=False))

	def test_no_answer_to_staff_holds_a_price(self):
		types = self.as_user(REQUESTER, screens.request_types)
		self.assertIn(rules.DESIGN_OVERTIME, {row.name for row in types["types"] if row.has_items})
		self.assertIn(self.ITEM, types["design_items"])  # names only
		self.assert_no_price(types)
		name = self.design([{"item": self.ITEM, "quantity": 3, "unit_price": 1}])
		items = [{"item": self.ITEM, "quantity": 3}]
		for user, may_decide in ((REQUESTER, False), (MANAGER, True)):
			detail = self.as_user(user, screens.request_detail, name)
			self.assertEqual((detail["items"], detail["can_decide"]), (items, may_decide), user)
			self.assertFalse(detail["decide_in_desk"], user)
			# `total` of the queue counts the waiting requests; its keys are fixed here, so no price hides behind it.
			queue = detail.pop("queue")
			self.assertEqual(
				set(queue or ()), {"position", "total", "previous", "next"} if may_decide else set()
			)
			self.assert_no_price(detail)
		self.assert_no_price(self.as_user(REQUESTER, screens.my_requests))
		listed = self.as_user(HR, workspace.request_list)
		self.assertEqual([row["items"] for row in listed if row["name"] == name], [items])
		self.assert_no_price(listed)
		# Decided in the portal: the leader, then HR.
		for user in (MANAGER, HR):
			self.assert_no_price(self.as_user(user, screens.decide, name, "approve"))
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.APPROVED)

	def test_the_same_work_is_not_paid_twice(self):
		"""A second job on the same day is another request; the same items with the same quantities are the first one again."""
		other = "VET Test Portal Design Item 2"
		frappe.get_doc({"doctype": "VET Designer OT Rate", "item": other}).insert(ignore_permissions=True)
		rows = [{"item": self.ITEM, "quantity": 3}, {"item": other, "quantity": 1}]
		self.design(rows)
		for same in (rows, rows[::-1]):
			with self.assertRaisesRegex(
				frappe.ValidationError, "Trùng với đơn Tăng ca thiết kế ngày 04/01/2027"
			):
				self.design(same)
		self.design(rows[:1])
		self.design([{**rows[0], "quantity": 2}, rows[1]])
		day = {"start_at": "2027-01-05 00:00:00", "end_at": "2027-01-05 23:59:59"}
		self.file(kind=rules.DESIGN_OVERTIME, items=rows, session=None, **day)

	def test_the_portal_files_one_day(self):
		with self.assertRaises(frappe.ValidationError):
			self.file(
				kind=rules.DESIGN_OVERTIME,
				items=[{"item": self.ITEM, "quantity": 1}],
				session=None,
				end_at="2027-01-06 23:59:59",
			)

	def test_items_go_through_the_save_rules(self):
		row = {"item": self.ITEM, "quantity": 1}
		for items in (
			None,
			[],
			[row, row],
			[{**row, "quantity": 0}],
			[{**row, "quantity": 1001}],
			[{**row, "quantity": 1.5}],
			[{**row, "quantity": "2"}],
			[{"quantity": 1}],
			"not a list",
		):
			with self.assertRaises(frappe.ValidationError, msg=items) as refused:
				self.design(items)
			self.assertNotIn(str(fake.FAKE_AMOUNT), str(refused.exception))


class TestVerbs(ScreensCase):
	def test_reads_are_get_and_writes_are_post(self):
		verbs = frappe.allowed_http_methods_for_whitelisted_func
		for method in (
			screens.my_requests,
			screens.request_types,
			screens.request_detail,
			screens.waiting_on_me,
			screens.leave_to_submit,
			screens.checkin_today,
			workspace.request_list,
			workspace.request_filters,
		):
			# Frappe adds QUERY, a read verb, to every GET method.
			self.assertIn("GET", verbs[method], method.__name__)
			self.assertNotIn("POST", verbs[method], method.__name__)
		for method in (
			screens.file_request,
			screens.file_advance,
			screens.decide,
			screens.approve_many,
			screens.submit_leave,
		):
			self.assertEqual(list(verbs[method]), ["POST"], method.__name__)
