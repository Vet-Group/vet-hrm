"""The approval actions, the bell, the Saturday guard on leave, the month interfaces and the Lark carry-over, on the
made-up people of `fake_requests`. Each test is rolled back to a savepoint."""

import json
import re
import tempfile
from pathlib import Path

import frappe

from vet_hrm import lark_fields as F
from vet_hrm.requests import api, approval, lark_carry_over, rules
from vet_hrm.tests import fake_lark_dump
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_requests import BOARD, HR, MANAGER, OTHER, REQUEST, REQUESTER, RequestsCase

ADVANCE = approval.ADVANCE
RESIGN = "Nghỉ việc"  # the three-step chain


class ApprovalCase(RequestsCase):
	def act(self, user: str, action, doctype: str, name: str, **kwargs) -> str:
		frappe.set_user(user)
		try:
			return action(doctype, name, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def bells(self, user: str, name: str) -> list[str]:
		return frappe.get_all(
			"Notification Log", filters={"for_user": user, "document_name": name}, pluck="subject"
		)


class TestChain(ApprovalCase):
	def test_the_three_step_chain_needs_each_role_in_turn(self):
		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.assertEqual(self.act(REQUESTER, approval.send, REQUEST, doc.name), rules.PENDING)
		doc.reload()
		self.assertEqual((doc.waiting_on, doc.current_approver), (rules.QLTT, MANAGER))
		self.assertTrue(self.bells(MANAGER, doc.name))
		for intruder in (OTHER, HR, BOARD, REQUESTER):
			with self.assertRaises(frappe.PermissionError):
				self.act(intruder, approval.approve, REQUEST, doc.name)
		self.act(MANAGER, approval.approve, REQUEST, doc.name)
		doc.reload()
		self.assertEqual(
			(doc.status, doc.waiting_on, doc.current_approver), (rules.PENDING, rules.HCNS, None)
		)
		with self.assertRaises(frappe.PermissionError):
			self.act(MANAGER, approval.approve, REQUEST, doc.name)
		self.act(HR, approval.approve, REQUEST, doc.name)
		doc.reload()
		self.assertEqual(doc.waiting_on, rules.CEO)
		with self.assertRaises(frappe.PermissionError):
			self.act(HR, approval.approve, REQUEST, doc.name)  # the board holds the CEO step
		self.assertEqual(self.act(BOARD, approval.approve, REQUEST, doc.name), rules.APPROVED)
		doc.reload()
		self.assertEqual((doc.waiting_on, doc.decided_by), (None, BOARD))
		self.assertTrue(self.bells(REQUESTER, doc.name))

	def test_reject_and_cancel(self):
		doc = self.request()
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.assertEqual(
			self.act(MANAGER, approval.reject, REQUEST, doc.name, note="made-up note"), rules.REJECTED
		)
		with self.assertRaises(frappe.PermissionError):
			self.act(REQUESTER, approval.cancel, REQUEST, doc.name)
		self.assertEqual(self.act(HR, approval.cancel, REQUEST, doc.name), rules.CANCELLED)
		pending = self.request()
		self.act(REQUESTER, approval.send, REQUEST, pending.name)
		self.assertEqual(self.act(REQUESTER, approval.cancel, REQUEST, pending.name), rules.CANCELLED)
		with self.assertRaises(frappe.PermissionError):
			self.act(OTHER, approval.cancel, REQUEST, pending.name)

	def test_actions_are_post_only_and_typed(self):
		for action in (approval.send, approval.approve, approval.reject, approval.cancel):
			self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[action], ["POST"])

	def test_department_approvers_name_the_direct_manager(self):
		frappe.set_user("Administrator")
		path = Path(tempfile.mkdtemp()) / "approvers.json"
		path.write_text(json.dumps({fake.department(): [MANAGER, "nobody@example.test"]}), encoding="utf-8")
		dry = approval.set_department_approvers(str(path))
		self.assertEqual((dry["changed"], dry["missing_user"]), (1, 1))
		self.assertEqual(approval.set_department_approvers(str(path), apply=1)["changed"], 1)
		self.assertEqual(approval.set_department_approvers(str(path), apply=1)["unchanged"], 1)
		self.assertEqual(approval.first_approver(self.other), MANAGER)
		self.assertIsNone(approval.first_approver(self.manager))  # never the requester: HR decides
		doc = self.request(as_user=MANAGER)
		self.act(MANAGER, approval.send, REQUEST, doc.name)
		doc.reload()
		self.assertIsNone(doc.current_approver)
		self.act(HR, approval.approve, REQUEST, doc.name)


class TestAdvanceBell(ApprovalCase):
	def test_an_advance_goes_to_hr_and_the_board_and_its_bell_holds_no_amount(self):
		frappe.set_user(REQUESTER)
		doc = frappe.get_doc(
			{
				"doctype": ADVANCE,
				"advance_date": "2027-01-10",
				"kind": "Ứng lương",
				"amount": fake.FAKE_AMOUNT,
			}
		).insert()
		frappe.set_user("Administrator")
		self.act(REQUESTER, approval.send, ADVANCE, doc.name)
		with self.assertRaises(frappe.PermissionError):
			self.act(MANAGER, approval.approve, ADVANCE, doc.name)
		self.act(BOARD, approval.approve, ADVANCE, doc.name)
		subjects = self.bells(HR, doc.name) + self.bells(BOARD, doc.name) + self.bells(REQUESTER, doc.name)
		self.assertEqual(len(subjects), 3)
		for subject in subjects:
			self.assertIsNone(re.search(r"\d{4,}", subject.replace(doc.name, "")))
		self.assertEqual(api.month_advances(self.requester, "2027-01"), [doc.name])
		self.assertEqual(api.month_advances(self.requester, "2027-02"), [])


class TestLeaveGuard(ApprovalCase):
	def leave(self, **values):
		return frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.requester,
				"leave_type": "Phép năm",
				"custom_request_type": "Nghỉ phép (≤ 3 ngày)",
				"company": fake.COMPANY,
				"from_date": "2027-01-02",
				"to_date": "2027-01-02",
				**values,
			}
		)

	def test_a_full_saturday_is_refused_and_a_half_one_accepted(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Thứ Bảy"):
			self.leave().insert(ignore_permissions=True)
		with self.assertRaisesRegex(frappe.ValidationError, "Thứ Bảy"):
			self.leave(
				from_date="2027-01-01", to_date="2027-01-04", half_day=1, half_day_date="2027-01-04"
			).insert(ignore_permissions=True)
		self.leave(half_day=1, half_day_date="2027-01-02").insert(ignore_permissions=True)
		self.leave(
			leave_type="Không lương",
			custom_request_type="Nghỉ việc riêng không hưởng lương",
			from_date="2027-01-02",
			to_date="2027-01-05",
		).insert(ignore_permissions=True)


class TestMonth(ApprovalCase):
	def test_month_requests_overtime_and_leave(self):
		remote = self.decide(
			self.request(
				kind="Làm việc từ xa / tại nhà", session=rules.FULL_DAY, end_at="2027-01-05 16:30:00"
			),
			status=rules.APPROVED,
		)
		self.decide(
			self.request(
				kind="Tăng ca", session=None, start_at="2027-01-04 20:00:00", end_at="2027-01-05 07:00:00"
			),
			status=rules.APPROVED,
		)
		self.request(
			kind="Giải trình công", start_at="2027-01-06 07:30:00", end_at="2027-01-06 11:30:00"
		)  # a draft
		leave = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.requester,
				"leave_type": "Phép năm",
				"custom_request_type": "Nghỉ phép (≤ 3 ngày)",
				"company": fake.COMPANY,
				"from_date": "2027-01-07",
				"to_date": "2027-01-07",
				"half_day": 1,
				"half_day_date": "2027-01-07",
				"custom_session": rules.AFTERNOON,
				"status": "Approved",
			}
		).insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			leave.submit()
		frappe.set_user(REQUESTER)
		companion = approval.request_leave_approval(leave.name)
		frappe.set_user("Administrator")
		self.act(MANAGER, approval.approve, REQUEST, companion)
		leave.reload()
		leave.submit()
		rows = api.month_requests(self.requester, "2027-01")
		kind = frappe.get_doc("VET Request Type", remote.request_type)
		expected = [
			(
				day,
				rules.session_cong(rules.FULL_DAY, kind.cong_per_shift, day)
				if kind.counts_as_workday
				else 0.0,
			)
			for day in (frappe.utils.getdate("2027-01-04"), frappe.utils.getdate("2027-01-05"))
		]
		self.assertEqual([(r["date"], r["cong"]) for r in rows[:2]], expected)
		self.assertEqual(
			{
				k: rows[2][k]
				for k in ("session", "type", "counts_as_workday", "voids_punch", "uses_annual_leave", "cong")
			},
			{
				"session": rules.AFTERNOON,
				"type": "Phép năm",
				"counts_as_workday": 1,
				"voids_punch": 1,
				"uses_annual_leave": 1,
				"cong": 0.5,
			},
		)
		self.assertEqual(len(rows), 3)  # no overtime, no draft
		self.assertEqual(
			api.month_overtime(self.requester, "2027-01"),
			[(frappe.utils.getdate("2027-01-04"), 180, 480, "NT")],
		)
		self.assertEqual(api.month_requests(self.requester, "2027-02"), [])


class TestCarryOver(ApprovalCase):
	def test_a_second_run_changes_nothing_and_a_withdrawn_request_is_cancelled(self):
		frappe.set_user("Administrator")
		number = "VHRQ-T-REQ"
		frappe.db.set_value("Employee", self.requester, "employee_number", number)
		records = [
			fake.lark_request(
				"recReqT001", number, "Làm việc từ xa / tại nhà", "2027-01-04T07:30", "2027-01-04T16:30"
			),
			fake.lark_request(
				"recReqT002", number, "Nghỉ phép (> 3 ngày)", "2026-12-28T07:30", "2027-01-08T16:30"
			),
			fake.lark_request(
				"recReqT003", number, "Làm việc từ xa / tại nhà", "2026-12-21T07:30", "2026-12-21T16:30"
			),
			fake.lark_request(
				"recReqT004",
				number,
				"Làm việc từ xa / tại nhà",
				"2027-01-05T07:30",
				"2027-01-05T16:30",
				"Pending",
			),
			fake.lark_request(
				"recReqT005",
				"VHRQ-UNKNOWN",
				"Làm việc từ xa / tại nhà",
				"2027-01-04T07:30",
				"2027-01-04T16:30",
			),
			fake.lark_request("recReqT006", number, "A made-up type", "2027-01-04T07:30", "2027-01-04T16:30"),
		]
		root = Path(tempfile.mkdtemp())
		dump = fake_lark_dump.write_dump(root / "dump", fake_lark_dump.TABLES | {F.REQUESTS: records})
		report = str(root / "report.json")
		run = lark_carry_over.run

		dry = run(str(dump), report)
		self.assertEqual((dry["mode"], dry["created"]), ("dry-run", 2))
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": ["is", "set"]}))
		self.assertEqual(dry["skipped"], {"unknown_employee": ["recReqT005"], "unknown_type": ["recReqT006"]})
		with self.assertRaises(frappe.ValidationError):
			run(str(dump), report, apply=1, confirm="another-site")

		first = run(str(dump), report, apply=1, confirm=frappe.local.site)
		self.assertEqual((first["created"], first["unchanged"]), (2, 0))
		carried = frappe.get_doc(REQUEST, {"lark_legacy_key": f"{F.REQUESTS}:recReqT002"})
		self.assertEqual(
			(carried.status, carried.request_type, carried.employee),
			(rules.APPROVED, rules.OVER_3_DAYS, self.requester),
		)
		self.assertNotIn("VHRQ", Path(report).read_text(encoding="utf-8"))

		second = run(str(dump), report, apply=1, confirm=frappe.local.site)
		self.assertEqual((second["created"], second["updated"], second["unchanged"]), (0, 0, 2))
		self.assertEqual(frappe.db.count(REQUEST, {"lark_legacy_key": ["is", "set"]}), 2)

		records[0]["fields"]["2M_Status"] = "Withdrawn"
		fake_lark_dump.write_dump(root / "dump", fake_lark_dump.TABLES | {F.REQUESTS: records})
		third = run(str(dump), report, apply=1, confirm=frappe.local.site)
		self.assertEqual((third["cancelled"], third["unchanged"]), (1, 1))


class TestTransitionSafety(ApprovalCase):
	def test_pending_chain_is_frozen_and_unknown_steps_fail_closed(self):
		doc = self.request(kind=RESIGN)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		frappe.db.set_value("VET Request Type", RESIGN, "approval_chain", rules.QLTT)
		self.act(MANAGER, approval.approve, REQUEST, doc.name)
		doc.reload()
		self.assertEqual(doc.waiting_on, rules.HCNS)
		frappe.db.set_value(REQUEST, doc.name, "waiting_on", "invalid-step")
		with self.assertRaises(frappe.ValidationError):
			self.act(HR, approval.approve, REQUEST, doc.name)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "status"), rules.PENDING)

	def test_inactive_hr_cannot_approve_their_own_request_or_advance(self):
		doc = self.request(as_user=HR, kind=RESIGN)
		self.act(HR, approval.send, REQUEST, doc.name)
		frappe.db.set_value(REQUEST, doc.name, "waiting_on", rules.HCNS)
		frappe.set_user(HR)
		advance = frappe.get_doc(
			{
				"doctype": ADVANCE,
				"advance_date": "2027-01-10",
				"kind": "Ứng lương",
				"amount": fake.FAKE_AMOUNT,
			}
		).insert()
		self.act(HR, approval.send, ADVANCE, advance.name)
		frappe.db.set_value("Employee", self.hr, "status", "Inactive")
		for doctype, name in ((REQUEST, doc.name), (ADVANCE, advance.name)):
			with self.assertRaises(frappe.PermissionError):
				self.act(HR, approval.approve, doctype, name)

	def test_client_boolean_flag_cannot_authorize_a_status_change(self):
		doc = self.request()
		frappe.set_user(REQUESTER)
		forged = frappe.get_doc(REQUEST, doc.name)
		forged.status = rules.APPROVED
		forged.flags[approval.DECISION_FLAG] = True
		with self.assertRaises(frappe.ValidationError):
			forged.save()

	def test_disabled_manager_falls_back_to_hr_and_repeat_approval_is_refused(self):
		doc = self.request()
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		frappe.db.set_value("User", MANAGER, "enabled", 0)
		self.act(HR, approval.approve, REQUEST, doc.name)
		with self.assertRaises(frappe.ValidationError):
			self.act(HR, approval.approve, REQUEST, doc.name)


class TestNativeLeaveSafety(TestLeaveGuard):
	def test_native_leave_needs_matching_approval_and_edits_invalidate_it(self):
		leave = self.leave(
			from_date="2027-01-11",
			to_date="2027-01-15",
			custom_request_type=rules.OVER_3_DAYS,
			status="Approved",
		).insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			leave.submit()
		frappe.set_user(REQUESTER)
		name = approval.request_leave_approval(leave.name)
		frappe.set_user("Administrator")
		for user in (MANAGER, HR):
			self.act(user, approval.approve, REQUEST, name)
			with self.assertRaises(frappe.ValidationError):
				leave.reload().submit()
		self.act(BOARD, approval.approve, REQUEST, name)
		leave.reload()
		leave.to_date = "2027-01-14"
		leave.save(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			leave.submit()
		self.act(HR, approval.cancel, REQUEST, name)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.CANCELLED)

	def test_health_leave_rejects_description_before_any_version(self):
		kind = next(
			t
			for t in rules.REQUEST_TYPES
			if t.get("is_health") and t.get("target_doctype") == "Leave Application"
		)
		leave = self.leave(
			from_date="2027-01-11",
			to_date="2027-01-11",
			custom_request_type=kind["request_type"],
			leave_type=kind["leave_type"],
			description="made-up medical detail",
		)
		with self.assertRaisesRegex(frappe.ValidationError, "Health leave"):
			leave.insert(ignore_permissions=True)
		self.assertFalse(frappe.db.exists("Leave Application", leave.name))

	def test_saturday_public_holiday_does_not_require_half_day(self):
		frappe.get_doc(
			{
				"doctype": "Holiday",
				"parent": fake.HOLIDAY_LIST,
				"parenttype": "Holiday List",
				"parentfield": "holidays",
				"holiday_date": "2027-01-09",
				"description": "Test holiday",
			}
		).db_insert()
		self.leave(from_date="2027-01-08", to_date="2027-01-11").insert(ignore_permissions=True)
