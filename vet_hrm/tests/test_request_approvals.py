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
	# Test classes derive from this base only, never from another test class: Frappe's IntegrationTestCase skips its
	# class set-up (the rollback at the class end included) when a parent class already ran it, so a subclass of a
	# test class would leave its fixtures for the next class's set-up to commit.

	def act(self, user: str, action, doctype: str, name: str, **kwargs) -> str:
		frappe.set_user(user)
		try:
			return action(doctype, name, **kwargs)
		finally:
			frappe.set_user("Administrator")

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

	def holiday(self, day: str) -> None:
		frappe.get_doc(
			{
				"doctype": "Holiday",
				"parent": fake.HOLIDAY_LIST,
				"parenttype": "Holiday List",
				"parentfield": "holidays",
				"holiday_date": day,
				"description": "Test holiday",
			}
		).db_insert()

	def approved_leave(self, kind: str = rules.SHORT_LEAVE, **values):
		"""A Leave Application of the requester with its approval decided through the chain of `kind`."""
		leave = self.leave(custom_request_type=kind, status="Approved", **values).insert(
			ignore_permissions=True
		)
		frappe.set_user(REQUESTER)
		name = approval.request_leave_approval(leave.name)
		frappe.set_user("Administrator")
		for user in {rules.QLTT: MANAGER, rules.HCNS: HR, rules.CEO: BOARD}.values():
			if frappe.db.get_value(REQUEST, name, "status") == rules.PENDING:
				self.act(user, approval.approve, REQUEST, name)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.APPROVED)
		leave.reload()
		return leave, name

	def carry(self, records: list, deducted: list | None = None, apply: int = 1) -> dict:
		root = Path(tempfile.mkdtemp())
		dump = fake_lark_dump.write_dump(root / "dump", fake_lark_dump.TABLES | {F.REQUESTS: records})
		deducted_path = None
		if deducted is not None:
			deducted_path = root / "deducted.json"
			deducted_path.write_text(json.dumps(deducted), encoding="utf-8")
		return lark_carry_over.run(
			str(dump),
			str(root / "report.json"),
			apply=apply,
			confirm=frappe.local.site if apply else None,
			deducted_path=str(deducted_path) if deducted_path else None,
		)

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
			self.assertEqual(list(frappe.allowed_http_methods_for_whitelisted_func[action]), ["POST"])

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
			from_date="2027-01-16",
			to_date="2027-01-19",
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
				"type": "Nghỉ phép (≤ 3 ngày)",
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
		doc = self.request(as_user=HR, kind=RESIGN, employee=self.hr)
		self.act(HR, approval.send, REQUEST, doc.name)
		frappe.db.set_value(REQUEST, doc.name, "waiting_on", rules.HCNS)
		frappe.set_user(HR)
		advance = frappe.get_doc(
			{
				"doctype": ADVANCE,
				"employee": self.hr,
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
		doc = self.request(kind="Đi trễ")  # one step: the direct manager
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		frappe.db.set_value("User", MANAGER, "enabled", 0)
		self.act(HR, approval.approve, REQUEST, doc.name)
		with self.assertRaises(frappe.ValidationError):
			self.act(HR, approval.approve, REQUEST, doc.name)


class TestNativeLeaveSafety(ApprovalCase):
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
		self.holiday("2027-01-09")
		self.leave(from_date="2027-01-08", to_date="2027-01-11").insert(ignore_permissions=True)


class TestLeaveInvariants(ApprovalCase):
	def ask(self, leave) -> str:
		frappe.set_user(REQUESTER)
		try:
			return approval.request_leave_approval(leave.name)
		finally:
			frappe.set_user("Administrator")

	def test_a_short_type_refuses_a_longer_leave(self):
		# Refused at save already (the leave guard checks the type), so no approval can be asked for.
		with self.assertRaisesRegex(frappe.ValidationError, "covers at most"):
			self.leave(from_date="2027-01-11", to_date="2027-01-15").insert(ignore_permissions=True)
		self.holiday("2027-01-20")
		with self.assertRaisesRegex(frappe.ValidationError, "covers at most"):
			self.leave(
				custom_request_type=rules.HALF_DAY_LEAVE,
				from_date="2027-01-18",
				to_date="2027-01-21",
				half_day=1,
				half_day_date="2027-01-21",
				custom_session=rules.MORNING,
			).insert(ignore_permissions=True)

	def test_a_leave_at_the_limit_of_its_type_is_accepted(self):
		three = self.leave(from_date="2027-01-11", to_date="2027-01-13").insert(ignore_permissions=True)
		self.assertEqual(three.total_leave_days, 3)
		self.assertTrue(self.ask(three))
		half = self.leave(
			custom_request_type=rules.HALF_DAY_LEAVE,
			from_date="2027-01-14",
			to_date="2027-01-14",
			half_day=1,
			half_day_date="2027-01-14",
			custom_session=rules.MORNING,
		).insert(ignore_permissions=True)
		self.assertEqual(half.total_leave_days, 0.5)
		self.assertTrue(self.ask(half))

	def test_a_stricter_type_for_a_short_leave_keeps_its_three_steps(self):
		leave = self.leave(
			custom_request_type=rules.OVER_3_DAYS, from_date="2027-01-18", to_date="2027-01-19"
		).insert(ignore_permissions=True)
		name = self.ask(leave)
		self.assertEqual(len(rules.steps(frappe.db.get_value(REQUEST, name, "approval_chain"))), 3)

	def test_a_holiday_added_after_approval_blocks_the_submit(self):
		leave, _name = self.approved_leave(from_date="2027-01-18", to_date="2027-01-20")
		self.holiday("2027-01-19")
		with self.assertRaisesRegex(frappe.ValidationError, "needs approval"):
			leave.submit()

	def test_asking_again_after_an_edit_leaves_one_live_approval(self):
		leave = self.leave(from_date="2027-01-11", to_date="2027-01-12", status="Approved").insert(
			ignore_permissions=True
		)
		frappe.set_user(REQUESTER)
		first = approval.request_leave_approval(leave.name)
		frappe.set_user("Administrator")
		leave.to_date = "2027-01-13"
		leave.save(ignore_permissions=True)
		frappe.set_user(REQUESTER)
		second = approval.request_leave_approval(leave.name)
		frappe.set_user("Administrator")
		self.act(MANAGER, approval.approve, REQUEST, second)
		leave.reload()
		leave.to_date = "2027-01-12"
		leave.save(ignore_permissions=True)
		frappe.set_user(REQUESTER)
		third = approval.request_leave_approval(leave.name)
		frappe.set_user("Administrator")
		status = {n: frappe.db.get_value(REQUEST, n, "status") for n in (first, second, third)}
		self.assertEqual(status, {first: rules.CANCELLED, second: rules.CANCELLED, third: rules.PENDING})
		live = frappe.db.count(
			REQUEST,
			{"leave_application": leave.name, "status": ["in", [rules.DRAFT, rules.PENDING, rules.APPROVED]]},
		)
		self.assertEqual(live, 1)
		with self.assertRaisesRegex(frappe.ValidationError, "needs approval"):
			leave.reload()
			leave.submit()

	def test_a_cancelled_approval_blocks_the_submit(self):
		leave, name = self.approved_leave(from_date="2027-01-11", to_date="2027-01-12")
		self.act(HR, approval.cancel, REQUEST, name)
		with self.assertRaisesRegex(frappe.ValidationError, "needs approval"):
			leave.submit()

	def test_an_approved_leave_counts_nothing_until_hr_submits_it(self):
		leave, _name = self.approved_leave(from_date="2027-01-11", to_date="2027-01-12")
		days = {row["date"] for row in api.month_requests(self.requester, "2027-01")}
		self.assertFalse(days & {frappe.utils.getdate("2027-01-11"), frappe.utils.getdate("2027-01-12")})
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": leave.name}), 0)
		frappe.set_user(HR)
		self.assertIn(leave.name, [row.name for row in approval.leave_awaiting_submit()])
		frappe.set_user(REQUESTER)
		with self.assertRaises(frappe.PermissionError):
			approval.leave_awaiting_submit()
		frappe.set_user("Administrator")
		self.assertNotIn(
			"POST", frappe.allowed_http_methods_for_whitelisted_func[approval.leave_awaiting_submit]
		)
		leave.submit()
		self.assertTrue(frappe.db.count("Leave Ledger Entry", {"transaction_name": leave.name}))

	def test_nobody_approves_their_own_request_at_any_step(self):
		doc = self.request(as_user=HR, kind=RESIGN, session=rules.FULL_DAY, employee=self.hr)
		self.act(HR, approval.send, REQUEST, doc.name)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "waiting_on"), rules.QLTT)
		with self.assertRaises(frappe.PermissionError):
			self.act(
				HR, approval.approve, REQUEST, doc.name
			)  # HR decides a step nobody is named for, not its own
		self.decide(frappe.get_doc(REQUEST, doc.name), waiting_on=rules.HCNS)
		with self.assertRaises(frappe.PermissionError):
			self.act(HR, approval.approve, REQUEST, doc.name)
		board = fake.make_employee("Test Board", BOARD)
		own = self.request(as_user=HR, kind=RESIGN, session=rules.FULL_DAY, employee=board)
		self.act(HR, approval.send, REQUEST, own.name)
		self.decide(frappe.get_doc(REQUEST, own.name), waiting_on=rules.CEO)
		with self.assertRaises(frappe.PermissionError):
			self.act(BOARD, approval.approve, REQUEST, own.name)

	def test_a_late_arrival_on_annual_leave_earns_its_session(self):
		doc = self.request(kind="Đi trễ", uses_annual_leave=1)
		self.decide(doc, status=rules.APPROVED)
		rows = [r for r in api.month_requests(self.requester, "2027-01") if r["type"] == "Đi trễ"]
		self.assertEqual(
			[(r["date"], r["uses_annual_leave"], r["cong"]) for r in rows],
			[(frappe.utils.getdate("2027-01-04"), 1, 0.5)],
		)


class TestCarriedLeave(ApprovalCase):
	NUMBER = "VHRQ-T-LEAVE"

	def setUp(self):
		super().setUp()
		frappe.db.set_value("Employee", self.requester, "employee_number", self.NUMBER)

	def annual(self, record_id: str, start: str, end: str) -> dict:
		return fake.lark_request(record_id, self.NUMBER, rules.SHORT_LEAVE, start, end, annual=True)

	def test_proven_annual_leave_is_carried_with_its_days_and_no_ledger_row(self):
		report = self.carry(
			[self.annual("recLeaveT01", "2027-01-25T07:30", "2027-01-26T16:30")], ["recLeaveT01"]
		)
		self.assertEqual(report["created"], 1)
		rows = [r for r in api.month_requests(self.requester, "2027-01") if r["type"] == rules.SHORT_LEAVE]
		self.assertEqual(
			[(r["date"], r["uses_annual_leave"], r["cong"]) for r in rows],
			[(frappe.utils.getdate("2027-01-25"), 1, 1.0), (frappe.utils.getdate("2027-01-26"), 1, 1.0)],
		)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"employee": self.requester}), 0)

	def test_unproven_annual_leave_is_skipped_and_an_earlier_copy_cancelled(self):
		record = self.annual("recLeaveT02", "2027-01-25T07:30", "2027-01-25T16:30")
		self.assertEqual(self.carry([record], ["recLeaveT02"])["created"], 1)
		first = self.carry([record])
		self.assertEqual(
			(first["skipped"], first["cancelled"]), ({"annual_leave_unproven": ["recLeaveT02"]}, 1)
		)
		again = self.carry([record])
		self.assertEqual([again[k] for k in ("created", "updated", "unchanged", "cancelled")], [0, 0, 0, 0])
		key = f"{F.REQUESTS}:recLeaveT02"
		self.assertEqual(frappe.db.get_value(REQUEST, {"lark_legacy_key": key}, "status"), rules.CANCELLED)

	def test_a_native_leave_on_a_carried_day_is_refused_and_reported(self):
		record = self.annual("recLeaveT03", "2027-01-27T07:30", "2027-01-27T16:30")
		self.assertEqual(self.carry([record], ["recLeaveT03"])["overlaps_native_leave"], [])
		leave, _name = self.approved_leave(from_date="2027-01-27", to_date="2027-01-27")
		with self.assertRaisesRegex(frappe.ValidationError, "already carries leave"):
			leave.submit()
		self.assertEqual(self.carry([record], ["recLeaveT03"])["overlaps_native_leave"], ["recLeaveT03"])

	def test_a_carried_change_in_lark_updates_the_copy(self):
		record = fake.lark_request(
			"recLeaveT04", self.NUMBER, "Làm việc từ xa / tại nhà", "2027-01-04T07:30", "2027-01-04T16:30"
		)
		self.assertEqual(self.carry([record])["created"], 1)
		record["fields"]["4M_Ngày kết thúc"] = fake.lark_ms("2027-01-05T16:30")
		self.assertEqual(self.carry([record])["updated"], 1)
		key = f"{F.REQUESTS}:recLeaveT04"
		self.assertEqual(
			str(frappe.db.get_value(REQUEST, {"lark_legacy_key": key}, "end_at")), "2027-01-05 16:30:00"
		)

	def test_an_apply_failing_part_way_writes_nothing(self):
		good = fake.lark_request(
			"recLeaveT05", self.NUMBER, "Làm việc từ xa / tại nhà", "2027-01-04T07:30", "2027-01-04T16:30"
		)
		# This type may not use annual leave: its save fails after the first record was carried.
		bad = fake.lark_request(
			"recLeaveT06",
			self.NUMBER,
			"Làm việc từ xa / tại nhà",
			"2027-01-05T07:30",
			"2027-01-05T16:30",
			annual=True,
		)
		with self.assertRaises(frappe.ValidationError):
			self.carry([good, bad], ["recLeaveT06"])
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": ["is", "set"]}))
