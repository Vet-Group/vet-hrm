"""The approval actions, the bell, the Saturday guard on leave, the month interfaces and the Lark carry-over, on the
made-up people of `fake_requests`. Each test is rolled back to a savepoint."""

import json
import re
import tempfile
from pathlib import Path
from unittest import mock

import frappe

from vet_hrm import lark_fields as F
from vet_hrm import lark_import
from vet_hrm.patches import overtime_leader_then_hr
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

	def carry(self, records: list, apply: int = 1, **options) -> dict:
		root = Path(tempfile.mkdtemp())
		dump = fake_lark_dump.write_dump(root / "dump", fake_lark_dump.TABLES | {F.REQUESTS: records})
		return lark_carry_over.run(
			str(dump),
			str(root / "report.json"),
			apply=apply,
			confirm=frappe.local.site if apply else None,
			**options,
		)

	def notices(self) -> dict:
		return {doctype: frappe.db.count(doctype) for doctype in ("Notification Log", "ToDo", "Email Queue")}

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

	def test_the_last_decider_still_reads_what_they_decided(self):
		def readers(name: str) -> set[str]:
			found = set()
			for user in (MANAGER, OTHER, BOARD):
				listed = name in self.act(
					user, lambda doctype, _name: frappe.get_list(doctype, pluck="name"), REQUEST, name
				)
				self.assertEqual(listed, frappe.has_permission(REQUEST, "read", doc=name, user=user))
				self.assertFalse(frappe.has_permission(REQUEST, "write", doc=name, user=user))
				if listed:
					found.add(user)
			return found

		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.act(MANAGER, approval.approve, REQUEST, doc.name)
		self.assertEqual(readers(doc.name), {MANAGER})
		self.act(HR, approval.approve, REQUEST, doc.name)  # HR decided last, and it waits on the board
		self.assertEqual(readers(doc.name), {BOARD})
		self.act(BOARD, approval.reject, REQUEST, doc.name, note="Chưa đủ hồ sơ")
		self.assertEqual(readers(doc.name), {BOARD})

	def test_overtime_goes_to_the_leader_then_hr(self):
		doc = self.request(
			kind="Tăng ca", session=None, start_at="2027-01-04 18:00:00", end_at="2027-01-04 20:00:00"
		)
		self.assertEqual(self.act(REQUESTER, approval.send, REQUEST, doc.name), rules.PENDING)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "waiting_on"), rules.QLTT)
		with self.assertRaises(frappe.PermissionError):
			self.act(HR, approval.approve, REQUEST, doc.name)  # the leader decides first
		self.assertEqual(self.act(MANAGER, approval.approve, REQUEST, doc.name), rules.PENDING)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "waiting_on"), rules.HCNS)
		self.assertEqual(self.act(HR, approval.approve, REQUEST, doc.name), rules.APPROVED)

	def test_the_overtime_patch_replaces_only_the_old_default(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("VET Request Type", "Tăng ca", "approval_chain", rules.QLTT)
		overtime_leader_then_hr.execute()
		self.assertEqual(
			frappe.db.get_value("VET Request Type", "Tăng ca", "approval_chain"), rules.CHAINS[1]
		)
		frappe.db.set_value("VET Request Type", "Tăng ca", "approval_chain", rules.CHAINS[2])
		overtime_leader_then_hr.execute()
		self.assertEqual(
			frappe.db.get_value("VET Request Type", "Tăng ca", "approval_chain"), rules.CHAINS[2]
		)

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

	def test_the_requester_is_told_when_someone_else_cancels(self):
		def told(name):
			return [text for text in self.bells(REQUESTER, name) if "đã bị huỷ" in text]

		own, other = self.request(), self.request(session=rules.AFTERNOON)
		for doc in (own, other):
			self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.act(REQUESTER, approval.cancel, REQUEST, own.name)
		self.act(HR, approval.cancel, REQUEST, other.name)
		self.assertEqual((len(told(own.name)), len(told(other.name))), (0, 1))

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

	def versions(self, name: str) -> int:
		return frappe.db.count("Version", {"ref_doctype": REQUEST, "docname": name})

	def test_one_approver_of_two_consecutive_steps_completes_both_and_keeps_the_audit(self):
		both = fake.make_user("req-both@example.test", "HR User", "Employee")  # the manager is also HR
		frappe.db.set_value("Employee", self.requester, "leave_approver", both)
		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		sent = self.versions(doc.name)
		self.assertEqual(self.act(both, approval.approve, REQUEST, doc.name), rules.PENDING)
		doc.reload()
		self.assertEqual((doc.waiting_on, doc.decided_by), (rules.CEO, both))
		self.assertEqual(doc.decision_note, "Same approver as the previous step")
		self.assertEqual(self.versions(doc.name) - sent, 2)  # one saved version per step
		with self.assertRaises(frappe.PermissionError):
			self.act(both, approval.approve, REQUEST, doc.name)  # the board still holds the CEO step
		self.assertEqual(self.act(BOARD, approval.approve, REQUEST, doc.name), rules.APPROVED)

	def test_a_later_step_that_is_not_consecutive_still_waits(self):
		# The manager holds the board role: the first and the last step are theirs, the HR step between is not.
		both = fake.make_user("req-qltt-board@example.test", rules.VIEWER, "Employee")
		frappe.db.set_value("Employee", self.requester, "leave_approver", both)
		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.assertEqual(self.act(both, approval.approve, REQUEST, doc.name), rules.PENDING)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "waiting_on"), rules.HCNS)
		self.assertEqual(self.act(HR, approval.approve, REQUEST, doc.name), rules.PENDING)
		self.assertEqual(self.act(both, approval.approve, REQUEST, doc.name), rules.APPROVED)

	def test_a_late_arrival_on_annual_leave_goes_to_the_leader_then_hr(self):
		doc = self.request(kind="Đi trễ", uses_annual_leave=1)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "approval_chain"), rules.CHAINS[1])
		self.assertEqual(self.act(MANAGER, approval.approve, REQUEST, doc.name), rules.PENDING)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "waiting_on"), rules.HCNS)
		self.assertEqual(self.act(HR, approval.approve, REQUEST, doc.name), rules.APPROVED)

	def test_an_early_leave_without_annual_leave_stops_at_the_leader(self):
		doc = self.request(kind="Về sớm")
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.assertEqual(self.act(MANAGER, approval.approve, REQUEST, doc.name), rules.APPROVED)

	def test_the_direct_manager_is_the_leave_approver_else_the_login_of_reports_to(self):
		frappe.db.set_value("Employee", self.requester, "reports_to", self.other)
		self.assertEqual(approval.first_approver(self.requester), MANAGER)  # the leave approver comes first
		frappe.db.set_value("Employee", self.requester, {"leave_approver": None, "reports_to": self.manager})
		self.assertEqual(approval.first_approver(self.requester), MANAGER)
		frappe.db.set_value("User", MANAGER, "enabled", 0)
		self.assertNotEqual(
			approval.first_approver(self.requester), MANAGER
		)  # a disabled login is never named

	def test_a_waiting_request_follows_a_new_approver_of_the_employee(self):
		waiting, passed, draft = (
			self.request(
				kind=RESIGN,
				session=rules.FULL_DAY,
				start_at=f"2027-01-0{day} 07:30:00",
				end_at=f"2027-01-0{day} 11:30:00",
			)
			for day in (4, 5, 6)
		)
		for doc in (waiting, passed):
			self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.act(MANAGER, approval.approve, REQUEST, passed.name)

		def todos(name):
			return set(
				frappe.get_all("ToDo", {"reference_name": name, "status": "Open"}, pluck="allocated_to")
			)

		self.assertEqual(todos(waiting.name), {MANAGER})
		frappe.db.set_value("Employee", self.requester, "leave_approver", OTHER)
		approval.move_to_new_approver(self.requester)
		waiting.reload()
		self.assertEqual((waiting.waiting_on, waiting.current_approver), (rules.QLTT, OTHER))
		self.assertEqual(todos(waiting.name), {OTHER})
		self.assertEqual(len(self.bells(OTHER, waiting.name)), 1)
		approval.move_to_new_approver(self.requester)  # nothing changed since: nobody is told twice
		self.assertEqual(len(self.bells(OTHER, waiting.name)), 1)
		with self.assertRaises(frappe.PermissionError):
			self.act(MANAGER, approval.approve, REQUEST, waiting.name)
		passed.reload()
		draft.reload()
		self.assertEqual((passed.waiting_on, passed.current_approver), (rules.HCNS, None))
		self.assertEqual((draft.status, draft.current_approver), (rules.DRAFT, None))
		self.act(OTHER, approval.approve, REQUEST, waiting.name)
		waiting.reload()
		self.assertEqual(waiting.waiting_on, rules.HCNS)

	def test_a_waiting_request_goes_to_hr_when_the_employee_has_no_approver_left(self):
		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		frappe.db.set_value("Employee", self.requester, {"leave_approver": None, "reports_to": None})
		approval.move_to_new_approver(self.requester)
		doc.reload()
		self.assertEqual((doc.waiting_on, doc.current_approver), (rules.QLTT, None))
		self.assertEqual(self.act(HR, approval.approve, REQUEST, doc.name), rules.PENDING)

	def test_a_waiting_request_follows_a_change_of_the_managers_own_record(self):
		frappe.db.set_value("Employee", self.requester, {"leave_approver": None, "reports_to": self.manager})
		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "current_approver"), MANAGER)
		frappe.db.set_value("Employee", self.manager, "status", "Left")
		approval.move_to_new_approver(self.manager)
		self.assertIsNone(frappe.db.get_value(REQUEST, doc.name, "current_approver"))

	def test_a_waiting_request_follows_a_new_approver_of_a_department_above(self):
		def department(title, **values):
			values |= {"doctype": "Department", "department_name": title, "company": fake.COMPANY}
			return frappe.get_doc(values).insert(ignore_permissions=True)

		above = department("Req Above", is_group=1)
		below = department("Req Below", parent_department=above.name)
		frappe.db.set_value("Employee", self.requester, {"leave_approver": None, "department": below.name})
		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.assertIsNone(frappe.db.get_value(REQUEST, doc.name, "current_approver"))
		above.reload()
		above.append("leave_approvers", {"approver": OTHER})
		above.save(ignore_permissions=True)
		approval.move_department_to_new_approver(above.name)
		self.assertEqual(frappe.db.get_value(REQUEST, doc.name, "current_approver"), OTHER)

	def test_a_request_that_cannot_be_saved_holds_back_no_other(self):
		leave = self.leave(from_date="2027-02-08", to_date="2027-02-09").insert(ignore_permissions=True)
		frappe.set_user(REQUESTER)
		stale = approval.request_leave_approval(leave.name)
		frappe.set_user("Administrator")
		leave.to_date = "2027-02-10"
		leave.save(ignore_permissions=True)
		doc = self.request(kind=RESIGN, session=rules.FULL_DAY)
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		frappe.db.set_value("Employee", self.requester, "leave_approver", OTHER)
		approval.move_to_new_approver(self.requester)
		approvers = [frappe.db.get_value(REQUEST, name, "current_approver") for name in (stale, doc.name)]
		self.assertEqual(approvers, [MANAGER, OTHER])

	def test_saving_an_employee_queues_the_move_of_their_waiting_requests(self):
		with mock.patch.object(frappe, "enqueue") as enqueue:
			frappe.get_doc("Employee", self.requester).save(ignore_permissions=True)
		moves = [
			c
			for c in enqueue.call_args_list
			if c.args[:1] == ("vet_hrm.requests.approval.move_to_new_approver",)
		]
		self.assertEqual([c.kwargs["employee"] for c in moves], [self.requester])

	def test_saving_a_department_queues_the_move_of_its_waiting_requests(self):
		name = fake.department()
		with mock.patch.object(frappe, "enqueue") as enqueue:
			frappe.get_doc("Department", name).save(ignore_permissions=True)
		moves = [
			c
			for c in enqueue.call_args_list
			if c.args[:1] == ("vet_hrm.requests.approval.move_department_to_new_approver",)
		]
		self.assertEqual([c.kwargs["department"] for c in moves], [name])

	def test_sending_a_request_of_a_type_with_a_broken_chain_says_why(self):
		doc = self.request(kind="Đi trễ")
		frappe.db.set_value("VET Request Type", "Đi trễ", "approval_chain", "Nobody")
		with self.assertRaisesRegex(frappe.ValidationError, "no valid approval chain"):
			self.act(REQUESTER, approval.send, REQUEST, doc.name)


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
	def test_a_whole_saturday_alone_is_refused_and_a_range_may_span_one(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Thứ Bảy"):
			self.leave().insert(ignore_permissions=True)  # the Saturday 2027-01-02 as a full day
		self.leave(
			from_date="2027-01-01", to_date="2027-01-04", half_day=1, half_day_date="2027-01-04"
		).insert(ignore_permissions=True)
		self.leave(
			from_date="2027-01-09", to_date="2027-01-09", half_day=1, half_day_date="2027-01-09"
		).insert(ignore_permissions=True)
		self.leave(
			leave_type="Không lương",
			custom_request_type="Nghỉ việc riêng không hưởng lương",
			from_date="2027-01-16",
			to_date="2027-01-19",
		).insert(ignore_permissions=True)

	def test_a_full_day_range_over_saturdays_deducts_the_half_day_it_names(self):
		kind = rules.OVER_3_DAYS
		whole = self.leave(custom_request_type=kind, from_date="2027-01-11", to_date="2027-01-16").insert(
			ignore_permissions=True
		)
		half = self.leave(
			custom_request_type=kind,
			from_date="2027-01-18",
			to_date="2027-01-23",
			half_day=1,
			half_day_date="2027-01-23",
			custom_session=rules.MORNING,
		).insert(ignore_permissions=True)
		self.assertEqual((whole.total_leave_days, half.total_leave_days), (6, 5.5))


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
		# February: overtime nobody approved, and approved overtime below the minimum.
		self.request(
			kind="Tăng ca", session=None, start_at="2027-02-02 18:00:00", end_at="2027-02-02 20:00:00"
		)
		short = self.decide(
			self.request(
				kind="Tăng ca", session=None, start_at="2027-02-03 18:00:00", end_at="2027-02-03 20:00:00"
			),
			status=rules.APPROVED,
		)
		frappe.db.set_value(REQUEST, short.name, "end_at", "2027-02-03 18:20:00")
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
		fake.open_annual_leave(self.requester)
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
		self.assertEqual(api.month_overtime_employees("2027-01"), {self.requester})
		self.assertEqual(api.month_overtime_employees("2027-02"), set())
		self.assertEqual(
			api.overtime_of_months(["2027-01", "2027-02"]),
			[(self.requester, frappe.utils.getdate("2027-01-04"), 660)],
		)
		self.assertEqual(api.month_requests(self.requester, "2027-02"), [])

	def test_the_requests_of_many_people_are_those_of_each(self):
		# One person has the holiday list of the company and a leave; the other a list of their own and a request that
		# began in the month before. The holidays are read once for the days of everybody's requests, and each person
		# keeps only their own.
		own = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": "VET HRM Requests Test Own List",
				"from_date": "2026-12-01",
				"to_date": "2027-12-31",
				"holidays": [
					{"holiday_date": day, "description": "Made-up holiday"}
					for day in ("2026-12-31", "2027-01-05")
				],
			}
		).insert(ignore_permissions=True)
		fake.assign_holiday_list(self.other, own.name, "2026-12-01")

		def approved(user: str, start: str, end: str, **values) -> None:
			remote = {"kind": "Làm việc từ xa / tại nhà", "session": rules.FULL_DAY}
			name = self.request(as_user=user, end_at="2027-01-04 16:30:00", **remote).name
			times = {"start_at": f"{start} 07:30:00", "end_at": f"{end} 16:30:00"}
			frappe.db.set_value(REQUEST, name, {"status": rules.APPROVED, **times, **values})

		approved(REQUESTER, "2027-01-01", "2027-01-02", override_cong=1)
		approved(REQUESTER, "2027-01-04", "2027-01-06")
		approved(OTHER, "2026-12-30", "2027-01-02", override_cong=2)
		approved(OTHER, "2027-01-04", "2027-01-06")
		leave = self.leave(from_date="2027-01-11", to_date="2027-01-11", status="Approved")
		leave.insert(ignore_permissions=True)
		frappe.db.set_value("Leave Application", leave.name, "docstatus", 1)
		many = api.month_requests_of([self.requester, self.other, self.manager], "2027-01")
		self.assertEqual(
			many, {who: api.month_requests(who, "2027-01") for who in (self.requester, self.other)}
		)

		def cong(who: str) -> list[tuple]:
			return [(row["date"].day, row["cong"]) for row in many[who]]

		# 1 January is a holiday of the company's list, so the 2nd holds the whole credit HR gave.
		self.assertEqual(cong(self.requester)[0], (2, 1.0))
		self.assertEqual([day for day, _ in cong(self.requester)], [2, 4, 5, 6, 11])
		# Not of the other list, which has 31 December: that credit is spread over three days.
		self.assertEqual(cong(self.other)[:2], [(1, 0.667), (2, 0.667)])
		self.assertEqual([day for day, _ in cong(self.other)], [1, 2, 4, 6])
		self.assertEqual(api.month_requests_of([], "2027-01"), {})
		self.assertEqual(api.month_requests_of([self.manager], "2027-01"), {})
		# Two months at once are the same as one after the other: a request over the new year is cut in each.
		december, january = api.requests_of_months([self.requester, self.other], ["2026-12", "2027-01"])
		self.assertEqual(january, many)
		self.assertEqual(december, {self.requester: [], **api.month_requests_of([self.other], "2026-12")})
		self.assertEqual([(row["date"].day, row["cong"]) for row in december[self.other]], [(30, 0.667)])


class TestCarryOver(ApprovalCase):
	def test_a_second_run_changes_nothing_and_a_withdrawn_request_is_cancelled(self):
		frappe.set_user("Administrator")
		number = "VHRQ-T-REQ"
		frappe.db.set_value("Employee", self.requester, "employee_number", number)
		records = [
			fake.lark_request(
				"recReqT001", number, "Làm việc từ xa / tại nhà", "2026-12-31T07:30", "2027-01-04T16:30"
			),
			fake.lark_request(
				"recReqT002",
				number,
				"Nghỉ phép (> 3 ngày)",
				"2027-01-11T07:30",
				"2027-01-15T16:30",
				annual=True,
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

		records[0]["fields"]["2M_Status"] = "Recalled"
		fake_lark_dump.write_dump(root / "dump", fake_lark_dump.TABLES | {F.REQUESTS: records})
		third = run(str(dump), report, apply=1, confirm=frappe.local.site)
		self.assertEqual((third["cancelled"], third["unchanged"]), (1, 1))

	def test_a_request_for_february_is_carried_and_one_ended_in_december_is_not(self):
		number = "VHRQ-T-LATER"
		frappe.db.set_value("Employee", self.requester, "employee_number", number)
		remote = "Làm việc từ xa / tại nhà"
		report = self.carry(
			[
				fake.lark_request("recLater01", number, remote, "2027-02-03T07:30", "2027-02-05T16:30"),
				fake.lark_request("recLater02", number, remote, "2026-12-30T07:30", "2026-12-31T16:30"),
			]
		)
		self.assertEqual((report["created"], report["skipped"]), (1, {}))
		self.assertTrue(frappe.db.exists(REQUEST, {"lark_legacy_key": f"{F.REQUESTS}:recLater01"}))
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": f"{F.REQUESTS}:recLater02"}))

	def test_a_dump_without_a_carried_row_cancels_nothing_and_lists_it(self):
		number = "VHRQ-T-MISSING"
		frappe.db.set_value("Employee", self.requester, "employee_number", number)
		remote = "Làm việc từ xa / tại nhà"
		kept = fake.lark_request("recGone01", number, remote, "2027-01-05T07:30", "2027-01-05T16:30")
		self.carry([kept])
		report = self.carry([])
		self.assertEqual((report["cancelled"], report["skipped"]), (0, {"missing_from_dump": ["recGone01"]}))
		self.assertEqual(
			frappe.db.get_value(REQUEST, {"lark_legacy_key": f"{F.REQUESTS}:recGone01"}, "status"),
			rules.APPROVED,
		)

	def test_a_truncated_dump_is_refused_before_anything_is_written(self):
		root = Path(tempfile.mkdtemp())
		dump = fake_lark_dump.write_dump(root / "dump")
		meta = json.loads((dump / "_meta.json").read_text(encoding="utf-8"))
		meta["records"][F.REQUESTS] = 5
		(dump / "_meta.json").write_text(json.dumps(meta), encoding="utf-8")
		with self.assertRaisesRegex(ValueError, "_meta.json says"):
			lark_carry_over.run(str(dump), str(root / "report.json"))
		self.assertFalse((root / "report.json").exists())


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

	def test_a_step_the_requester_alone_could_decide_goes_to_an_hr_manager(self):
		manager = fake.make_user("req-hrmanager@example.test", "HR Manager")
		board = fake.make_employee("Test Board", BOARD)
		own = self.request(as_user=HR, kind=RESIGN, session=rules.FULL_DAY, employee=board)
		self.act(HR, approval.send, REQUEST, own.name)
		self.decide(frappe.get_doc(REQUEST, own.name), waiting_on=rules.CEO)
		deciders = approval.deciders(frappe.get_doc(REQUEST, own.name))
		self.assertIn(manager, deciders)
		self.assertNotIn(BOARD, deciders)
		with self.assertRaises(frappe.PermissionError):
			self.act(BOARD, approval.approve, REQUEST, own.name)
		self.assertEqual(self.act(manager, approval.approve, REQUEST, own.name), rules.APPROVED)

	def test_a_decided_request_or_advance_is_cancelled_not_deleted(self):
		request = self.decide(self.request(kind="Đi trễ"), status=rules.APPROVED)
		frappe.set_user(REQUESTER)
		advance = frappe.get_doc(
			{
				"doctype": ADVANCE,
				"advance_date": "2027-01-10",
				"kind": "Ứng lương",
				"amount": fake.FAKE_AMOUNT,
			}
		).insert()
		frappe.set_user("Administrator")
		self.decide(advance, status=rules.APPROVED)
		for doc in (request, advance):
			with self.assertRaisesRegex(frappe.ValidationError, "instead of deleting"):
				frappe.delete_doc(doc.doctype, doc.name, ignore_permissions=True)
		draft = self.request(kind="Đi trễ")
		frappe.delete_doc(REQUEST, draft.name, ignore_permissions=True)
		self.assertFalse(frappe.db.exists(REQUEST, draft.name))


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

	def test_a_health_leave_names_no_approver_whom_hrms_would_share_it_with(self):
		day = {"from_date": "2027-01-11", "to_date": "2027-01-11"}
		sick = next(t for t in rules.REQUEST_TYPES if t["request_type"] == "Nghỉ Ốm đau (Bản thân)")
		types = {"custom_request_type": sick["request_type"], "leave_type": sick["leave_type"]}
		with self.assertRaisesRegex(frappe.ValidationError, "riêng tư"):
			self.leave(**day, **types, leave_approver=MANAGER).insert(ignore_permissions=True)
		private = self.leave(**day, **types).insert(ignore_permissions=True)
		self.assertFalse(
			frappe.db.exists("DocShare", {"share_doctype": private.doctype, "share_name": private.name})
		)
		# The request of the leave still waits on the manager, who decides it on the screens.
		request = frappe.get_doc(REQUEST, approval.request_leave_approval(private.name))
		self.assertEqual(request.current_approver, MANAGER)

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
			from_date="2027-01-20",
			to_date="2027-01-20",
			half_day=1,
			half_day_date="2027-01-20",
			custom_session=rules.MORNING,
		).insert(ignore_permissions=True)
		self.assertEqual(half.total_leave_days, 0.5)
		self.assertTrue(self.ask(half))

	def test_the_limit_counts_a_saturday_as_the_half_day_the_ledger_takes(self):
		first = self.leave(from_date="2026-12-31", to_date="2027-01-02").insert(ignore_permissions=True)
		self.assertEqual(first.total_leave_days, 2)  # Thursday and the whole Saturday: 1 January is a holiday
		self.ask(first)
		second = self.leave(from_date="2027-01-04", to_date="2027-01-04").insert(ignore_permissions=True)
		self.ask(second)
		self.leave(
			from_date="2027-01-05",
			to_date="2027-01-05",
			half_day=1,
			half_day_date="2027-01-05",
			custom_session=rules.MORNING,
		).insert(ignore_permissions=True)  # 1.5 + 1 + 0.5: the three days of the type

	def test_a_forgotten_draft_does_not_count_against_the_limit_of_a_type(self):
		self.leave(from_date="2027-02-01", to_date="2027-02-03").insert(ignore_permissions=True)
		self.leave(from_date="2027-02-04", to_date="2027-02-05").insert(ignore_permissions=True)

	def test_an_approver_can_reject_a_request_whose_leave_was_edited(self):
		leave = self.leave(from_date="2027-02-08", to_date="2027-02-09").insert(ignore_permissions=True)
		name = self.ask(leave)
		leave.to_date = "2027-02-10"
		leave.save(ignore_permissions=True)
		self.assertEqual(
			self.act(MANAGER, approval.reject, REQUEST, name, note="made-up note"), rules.REJECTED
		)

	def test_short_leaves_back_to_back_over_the_limit_need_the_long_type(self):
		first = self.leave(from_date="2027-01-25", to_date="2027-01-27").insert(ignore_permissions=True)
		self.ask(first)
		with self.assertRaisesRegex(frappe.ValidationError, "covers at most"):
			self.leave(
				from_date="2027-01-28",
				to_date="2027-01-30",
				half_day=1,
				half_day_date="2027-01-30",
				custom_session=rules.MORNING,
			).insert(ignore_permissions=True)
		self.leave(
			custom_request_type=rules.OVER_3_DAYS,
			from_date="2027-01-28",
			to_date="2027-01-30",
			half_day=1,
			half_day_date="2027-01-30",
			custom_session=rules.MORNING,
		).insert(ignore_permissions=True)

	def test_a_saturday_afternoon_is_no_leave_half_day(self):
		saturday = {
			"from_date": "2027-01-09",
			"to_date": "2027-01-09",
			"half_day": 1,
			"half_day_date": "2027-01-09",
		}
		with self.assertRaisesRegex(frappe.ValidationError, "Chiều thứ Bảy"):
			self.leave(
				custom_request_type=rules.HALF_DAY_LEAVE, custom_session=rules.AFTERNOON, **saturday
			).insert(ignore_permissions=True)
		self.leave(custom_request_type=rules.HALF_DAY_LEAVE, custom_session=rules.MORNING, **saturday).insert(
			ignore_permissions=True
		)

	def test_nobody_rewrites_a_sent_request_from_the_form(self):
		doc = self.request(kind="Đi trễ")
		self.act(REQUESTER, approval.send, REQUEST, doc.name)
		self.act(MANAGER, approval.approve, REQUEST, doc.name)
		for user in (HR, MANAGER):
			frappe.set_user(user)
			form = frappe.get_doc(REQUEST, doc.name)
			form.end_at = "2027-01-04 11:00:00"
			with self.assertRaisesRegex(frappe.ValidationError, "cannot change after"):
				form.save(ignore_permissions=True)  # the rule holds whatever the permission
		frappe.set_user("Administrator")
		form = frappe.get_doc(REQUEST, doc.name)
		form.end_at = "2027-01-04 11:00:00"
		form.flags[approval.CARRY_FLAG] = approval._CARRY_TOKEN  # the carry token opens carried requests only
		with self.assertRaisesRegex(frappe.ValidationError, "cannot change after"):
			form.save(ignore_permissions=True)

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
		with self.assertRaises(frappe.TimestampMismatchError):
			leave.save(ignore_permissions=True)  # a form opened before the cancel cannot reopen the draft
		with self.assertRaisesRegex(frappe.ValidationError, "needs approval"):
			leave.reload().submit()

	def test_an_approved_leave_counts_nothing_until_hr_submits_it(self):
		leave, _name = self.approved_leave(from_date="2027-01-11", to_date="2027-01-12")
		days = {row["date"] for row in api.month_requests(self.requester, "2027-01")}
		self.assertFalse(days & {frappe.utils.getdate("2027-01-11"), frappe.utils.getdate("2027-01-12")})
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": leave.name}), 0)
		frappe.set_user(HR)
		listed = approval.leave_awaiting_submit()
		self.assertEqual([row["name"] for row in listed], [leave.name])
		self.assertEqual(set(listed[0]), {"name", "from_date", "to_date"})
		frappe.set_user(REQUESTER)
		with self.assertRaises(frappe.PermissionError):
			approval.leave_awaiting_submit()
		frappe.set_user("Administrator")
		self.assertNotIn(
			"POST", frappe.allowed_http_methods_for_whitelisted_func[approval.leave_awaiting_submit]
		)
		fake.open_annual_leave(self.requester)
		leave.submit()
		self.assertTrue(frappe.db.count("Leave Ledger Entry", {"transaction_name": leave.name}))

	def test_an_edited_leave_leaves_the_hr_list_until_approved_again(self):
		leave, _name = self.approved_leave(from_date="2027-01-11", to_date="2027-01-12")
		leave.to_date = "2027-01-13"
		leave.save(ignore_permissions=True)
		frappe.set_user(HR)
		self.assertEqual(approval.leave_awaiting_submit(), [])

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

	def test_a_late_arrival_on_annual_leave_carries_no_credit_of_its_own(self):
		doc = self.request(kind="Đi trễ", uses_annual_leave=1)
		self.decide(doc, status=rules.APPROVED)
		rows = [r for r in api.month_requests(self.requester, "2027-01") if r["type"] == "Đi trễ"]
		self.assertEqual(
			[(r["date"], r["uses_annual_leave"], r["cong"]) for r in rows],
			[(frappe.utils.getdate("2027-01-04"), 1, 0.0)],  # the engine pays the session once
		)


class TestCarriedLeave(ApprovalCase):
	NUMBER = "VHRQ-T-LEAVE"

	def setUp(self):
		super().setUp()
		frappe.db.set_value("Employee", self.requester, "employee_number", self.NUMBER)

	def annual(self, record_id: str, start: str, end: str, kind: str = rules.SHORT_LEAVE) -> dict:
		return fake.lark_request(record_id, self.NUMBER, kind, start, end, annual=True)

	def carried(self, record_id: str):
		return frappe.get_doc(REQUEST, {"lark_legacy_key": f"{F.REQUESTS}:{record_id}"})

	def ledger(self) -> list[float]:
		return frappe.get_all(
			"Leave Ledger Entry",
			filters={"employee": self.requester, "transaction_type": "Leave Application"},
			pluck="leaves",
		)

	def test_carried_leave_becomes_one_submitted_leave_and_one_deduction_and_a_rerun_changes_nothing(self):
		record = self.annual("recLeaveT01", "2027-01-25T07:30", "2027-01-26T16:30")
		self.assertEqual(self.carry([record])["created"], 1)
		carried = self.carried("recLeaveT01")
		leave = frappe.get_doc("Leave Application", carried.leave_application)
		self.assertEqual(
			(
				leave.docstatus,
				leave.leave_type,
				str(leave.from_date),
				str(leave.to_date),
				leave.total_leave_days,
			),
			(1, rules.ANNUAL_LEAVE, "2027-01-25", "2027-01-26", 2),
		)
		self.assertEqual(self.ledger(), [-2])
		again = self.carry([record])
		self.assertEqual([again[k] for k in ("created", "updated", "unchanged", "cancelled")], [0, 0, 1, 0])
		self.assertEqual(frappe.db.count("Leave Application", {"employee": self.requester}), 1)
		self.assertEqual(self.ledger(), [-2])

	def test_a_carried_leave_counts_its_days_once(self):
		self.carry([self.annual("recLeaveT02", "2027-01-25T07:30", "2027-01-26T16:30")])
		days = [r["date"] for r in api.month_requests(self.requester, "2027-01")]
		self.assertEqual(days, [frappe.utils.getdate("2027-01-25"), frappe.utils.getdate("2027-01-26")])

	def test_a_date_change_in_lark_replaces_the_leave_and_the_ledger_nets_to_one_deduction(self):
		record = self.annual("recLeaveT03", "2027-01-25T07:30", "2027-01-26T16:30")
		self.carry([record])
		old = self.carried("recLeaveT03").leave_application
		record["fields"]["4M_Ngày kết thúc"] = fake.lark_ms("2027-01-27T16:30")
		self.assertEqual(self.carry([record])["updated"], 1)
		new = self.carried("recLeaveT03").leave_application
		self.assertNotEqual(old, new)
		self.assertEqual(frappe.db.get_value("Leave Application", old, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("Leave Application", new, "docstatus"), 1)
		self.assertEqual(sum(self.ledger()), -3)

	def test_a_withdrawn_lark_row_cancels_the_leave_and_the_request_but_a_missing_one_does_not(self):
		kept = self.annual("recLeaveT04", "2027-01-25T07:30", "2027-01-25T16:30")
		gone = self.annual("recLeaveT05", "2027-01-27T07:30", "2027-01-27T16:30")
		self.carry([kept, gone])
		kept["fields"]["2M_Status"] = "Rejected"
		report = self.carry([kept])
		self.assertEqual(
			(report["cancelled"], report["skipped"]), (1, {"missing_from_dump": ["recLeaveT05"]})
		)
		carried = self.carried("recLeaveT04")
		self.assertEqual(carried.status, rules.CANCELLED)
		self.assertEqual(frappe.db.get_value("Leave Application", carried.leave_application, "docstatus"), 2)
		self.assertEqual(self.carried("recLeaveT05").status, rules.APPROVED)
		self.assertEqual(sum(self.ledger()), -1)

	def test_since_and_all_states_carry_the_decided_rows_of_the_year_in_progress(self):
		def row(record_id: str, day: str, status: str = "Approved") -> dict:
			return fake.lark_request(
				record_id, self.NUMBER, rules.SHORT_LEAVE, f"{day}T07:30", f"{day}T16:30", status, annual=True
			)

		records = [
			row("recLeaveT30", "2026-03-02"),
			row("recLeaveT31", "2026-03-10", "Rejected"),
			row("recLeaveT32", "2026-03-17", "Recalled"),
			row("recLeaveT35", "2026-03-30", "Deleted"),
			row("recLeaveT33", "2026-03-24", "Waiting"),
			row("recLeaveT34", "2025-12-29"),  # ended before `since`
		]
		options = {"since": "2026-01", "all_states": 1}
		told = self.notices()
		report = self.carry(records, **options)
		self.assertEqual(self.notices(), told)  # a sync tells nobody: no bell, ToDo or e-mail
		self.assertEqual((report["created"], report["from"]), (4, "2026-01-01"))
		self.assertEqual(report["skipped"], {"undecided": ["recLeaveT33"]})
		self.assertEqual(
			report["lark_states"], {"Approved": 2, "Rejected": 1, "Waiting": 1, "Recalled": 1, "Deleted": 1}
		)
		self.assertEqual(
			[self.carried(r).status for r in ("recLeaveT30", "recLeaveT31", "recLeaveT32", "recLeaveT35")],
			[rules.APPROVED, rules.REJECTED, rules.CANCELLED, rules.CANCELLED],
		)
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": f"{F.REQUESTS}:recLeaveT34"}))
		self.assertEqual(frappe.db.count("Leave Application", {"employee": self.requester}), 1)
		self.assertEqual(self.ledger(), [-1])
		self.assertFalse(self.carried("recLeaveT31").leave_application)

		self.assertEqual(self.carry(records, **options)["unchanged"], 4)
		records[0]["fields"]["2M_Status"] = "Recalled"
		changed = self.carry(records, **options)
		self.assertEqual((changed["updated"], changed["unchanged"]), (1, 3))
		self.assertEqual(self.carried("recLeaveT30").status, rules.CANCELLED)
		self.assertEqual(sum(self.ledger()), 0)

		records[0]["fields"]["2M_Status"] = "Approved"
		self.assertEqual(self.carry(records, **options)["updated"], 1)
		self.assertEqual(sum(self.ledger()), -1)
		records[0]["fields"]["2M_Status"] = "Waiting"  # Lark took the approval back
		reopened = self.carry(records, **options)
		self.assertEqual(
			(reopened["cancelled"], sorted(reopened["skipped"]["undecided"])),
			(1, ["recLeaveT30", "recLeaveT33"]),
		)
		self.assertEqual(sum(self.ledger()), 0)

	def test_a_lark_leave_that_does_not_use_annual_leave_is_carried_as_leave_without_pay(self):
		record = fake.lark_request(
			"recLeaveT16", self.NUMBER, rules.SHORT_LEAVE, "2027-01-26T07:30", "2027-01-27T16:30"
		)  # "use annual leave" is No
		report = self.carry([record])
		self.assertEqual((report["created"], report["skipped"]), (1, {}))
		carried = self.carried("recLeaveT16")
		leave = frappe.get_doc("Leave Application", carried.leave_application)
		self.assertEqual(
			(carried.request_type, carried.uses_annual_leave, leave.leave_type, leave.docstatus),
			(rules.UNPAID_LEAVE, 0, rules.UNPAID, 1),
		)
		self.assertFalse(
			frappe.db.exists(
				"Leave Ledger Entry", {"employee": self.requester, "leave_type": rules.ANNUAL_LEAVE}
			)
		)

	def test_a_request_voids_the_punches_it_covers_only_when_it_pays_cong_and_leave_without_pay_never(self):
		def record(record_id: str, day: int, kind: str, annual: bool = False) -> dict:
			return fake.lark_request(
				record_id, self.NUMBER, kind, f"2027-01-{day}T07:30", f"2027-01-{day}T16:30", annual=annual
			)

		records = [
			record("recVoidT01", 11, "Ra ngoài trong giờ làm việc"),
			record("recVoidT02", 12, rules.SHORT_LEAVE),  # annual leave not used: leave without pay
			record("recVoidT03", 13, "Nghỉ Ốm đau (Bản thân)"),
			record("recVoidT04", 14, rules.SHORT_LEAVE, annual=True),
		]
		self.assertEqual(self.carry(records)["created"], 4)
		voids = {row["date"].day: row["voids_punch"] for row in api.month_requests(self.requester, "2027-01")}
		self.assertEqual(voids, {11: 1, 12: 0, 13: 0, 14: 1})

	def test_a_leave_over_a_saturday_deducts_the_saturday_as_a_half_day(self):
		week = self.annual("recLeaveT11", "2027-01-11T07:30", "2027-01-16T16:30", kind=rules.OVER_3_DAYS)
		single = self.annual("recLeaveT12", "2027-01-23T07:30", "2027-01-23T16:30")
		report = self.carry([week, single])
		self.assertEqual((report["created"], report["skipped"]), (2, {}))
		for record_id, days in (("recLeaveT11", 5.5), ("recLeaveT12", 0.5)):
			leave = frappe.get_doc("Leave Application", self.carried(record_id).leave_application)
			self.assertEqual(
				(leave.half_day, leave.custom_session, leave.total_leave_days), (1, "Sáng", days)
			)
		self.assertEqual(sorted(self.ledger()), [-5.5, -0.5])

	def test_a_saturday_before_november_2026_is_carried_as_the_whole_workday_it_was(self):
		records = [
			self.annual("recLeaveT41", "2026-09-07T07:30", "2026-09-12T16:30", kind=rules.OVER_3_DAYS),
			self.annual("recLeaveT42", "2026-09-19T07:30", "2026-09-19T16:30"),
			self.annual("recLeaveT43", "2026-09-26T13:00", "2026-09-26T16:30", kind=rules.HALF_DAY_LEAVE),
		]
		records[2]["fields"]["4M_Ca làm việc"] = rules.AFTERNOON
		report = self.carry(records, since="2026-01")
		self.assertEqual((report["created"], report["skipped"]), (3, {}))
		self.assertEqual(sorted(self.ledger()), [-6, -1, -0.5])
		cong = {row["date"].day: row["cong"] for row in api.month_requests(self.requester, "2026-09")}
		self.assertEqual((cong[12], cong[19], cong[26]), (1, 1, 0.5))

		# A leave made under another day rule is made again; the next run changes nothing.
		leave = self.carried("recLeaveT41").leave_application
		frappe.db.set_value("Leave Application", leave, {"half_day": 1, "half_day_date": "2026-09-12"})
		again = self.carry(records, since="2026-01")
		self.assertEqual((again["updated"], again["unchanged"]), (1, 2))
		self.assertEqual(self.carry(records, since="2026-01")["unchanged"], 3)

	def test_a_request_finds_its_employee_whatever_the_zeros_of_the_staff_code(self):
		def filed(record_id: str, number: str) -> dict:
			return fake.lark_request(
				record_id, number, rules.SHORT_LEAVE, "2027-01-25T07:30", "2027-01-25T16:30", annual=True
			)

		frappe.db.set_value("Employee", self.requester, "employee_number", "VHRQ9071")
		report = self.carry([filed("recCodeT01", "VHRQ09071"), filed("recCodeT02", "VHRQ9072")])
		self.assertEqual((report["created"], report["skipped"]), (1, {"unknown_employee": ["recCodeT02"]}))
		self.assertEqual(self.carried("recCodeT01").employee, self.requester)

		# Two employees under one code: no guess.
		frappe.db.set_value("Employee", {"name": ["!=", self.requester]}, "employee_number", "VHRQ009071")
		report = self.carry([filed("recCodeT03", "VHRQ9071")])
		self.assertEqual((report["created"], report["skipped"]["unknown_employee"]), (0, ["recCodeT03"]))

	def test_half_days_lark_approved_side_by_side_are_all_carried(self):
		records = [
			self.annual("recLeaveT51", "2027-01-25T07:30", "2027-01-25T11:30", kind=rules.HALF_DAY_LEAVE),
			self.annual("recLeaveT52", "2027-01-25T13:00", "2027-01-25T16:30", kind=rules.HALF_DAY_LEAVE),
			self.annual("recLeaveT53", "2027-01-26T07:30", "2027-01-26T11:30", kind=rules.HALF_DAY_LEAVE),
			self.annual("recLeaveT54", "2027-01-26T07:30", "2027-01-26T11:30", kind=rules.HALF_DAY_LEAVE),
		]
		for record, session in zip(records, ("MORNING", "AFTERNOON", "MORNING", "MORNING"), strict=True):
			record["fields"]["4M_Ca làm việc"] = getattr(rules, session)
		report = self.carry(records)
		self.assertEqual((report["created"], report["skipped"]), (3, {"leave_refused": ["recLeaveT54"]}))
		self.assertEqual(self.ledger(), [-0.5, -0.5, -0.5])

	def test_a_later_since_does_not_cut_a_leave_that_spans_it(self):
		record = self.annual("recLeaveT60", "2027-01-28T07:30", "2027-02-02T16:30", kind=rules.OVER_3_DAYS)
		self.assertEqual(self.carry([record])["created"], 1)
		leave, taken = self.carried("recLeaveT60").leave_application, self.ledger()
		self.assertEqual(self.carry([record], since="2027-02")["unchanged"], 1)
		self.assertEqual((self.carried("recLeaveT60").leave_application, self.ledger()), (leave, taken))

	def test_a_carried_leave_may_be_longer_than_its_type_covers(self):
		report = self.carry([self.annual("recLeaveT61", "2027-01-25T07:30", "2027-01-29T16:30")])
		self.assertEqual((report["created"], report["skipped"]), (1, {}))
		self.assertEqual(self.ledger(), [-5])

	def test_a_carried_range_and_an_afternoon_of_another_date_inside_it_are_not_both_taken(self):
		afternoon = self.annual(
			"recLeaveT62", "2027-01-13T13:00", "2027-01-13T16:30", kind=rules.HALF_DAY_LEAVE
		)
		afternoon["fields"]["4M_Ca làm việc"] = rules.AFTERNOON
		# Monday to Saturday: its half day is the Saturday morning, not the Wednesday.
		week = self.annual("recLeaveT63", "2027-01-11T07:30", "2027-01-16T16:30", kind=rules.OVER_3_DAYS)
		report = self.carry([afternoon, week])
		self.assertEqual((report["created"], report["skipped"]), (1, {"leave_refused": ["recLeaveT63"]}))

	def test_a_half_day_of_a_leave_that_began_before_the_month_is_listed_for_hr(self):
		afternoon = self.annual("recLeaveT13", "2026-12-31T13:30", "2027-01-04T16:30", kind=rules.OVER_3_DAYS)
		afternoon["fields"]["4M_Ca làm việc"] = rules.AFTERNOON
		report = self.carry([afternoon])
		self.assertEqual((report["created"], report["skipped"]), (0, {"leave_refused": ["recLeaveT13"]}))
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": ["is", "set"]}))

	def test_insufficient_balance_is_skipped_whole_and_listed(self):
		frappe.db.set_value("Leave Type", rules.ANNUAL_LEAVE, "allow_negative", 0)
		# Half a day allocated, a whole day asked (without any allocation hrms refuses the period instead).
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"from_date": "2027-01-01",
				"to_date": "2027-12-31",
				"new_leaves_allocated": 0.5,
			}
		).submit()
		report = self.carry([self.annual("recLeaveT06", "2027-01-25T07:30", "2027-01-25T16:30")])
		self.assertEqual(
			(report["created"], report["skipped"]), (0, {"insufficient_balance": ["recLeaveT06"]})
		)
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": ["is", "set"]}))
		self.assertFalse(frappe.db.exists("Leave Application", {"employee": self.requester}))

	def test_a_carried_late_arrival_on_annual_leave_is_left_to_the_close(self):
		late = self.annual("recLeaveT07", "2027-01-25T07:30", "2027-01-25T08:30", kind="Đi trễ")
		self.assertEqual(self.carry([late])["created"], 1)
		self.assertFalse(self.carried("recLeaveT07").leave_application)
		rows = api.month_requests(self.requester, "2027-01")
		# The close's contract: 0.25 day per late-arrival or early-leave row that uses annual leave.
		close = sum(0.25 for r in rows if r["type"] in ("Đi trễ", "Về sớm") and r["uses_annual_leave"])
		self.assertEqual(close, 0.25)
		self.assertEqual(self.ledger(), [])

	def test_a_separate_native_leave_on_a_carried_day_is_refused_and_reported(self):
		record = self.annual("recLeaveT08", "2027-01-27T07:30", "2027-01-27T16:30")
		self.assertEqual(self.carry([record])["overlaps_native_leave"], [])
		with self.assertRaises(frappe.ValidationError):  # hrms: the carried Leave Application holds the day
			self.approved_leave(from_date="2027-01-27", to_date="2027-01-27")
		# With that Leave Application cancelled by hand, the carried request still holds the day.
		frappe.get_doc("Leave Application", self.carried("recLeaveT08").leave_application).cancel()
		leave, _name = self.approved_leave(from_date="2027-01-27", to_date="2027-01-27")
		fake.open_annual_leave(self.requester)
		with self.assertRaisesRegex(frappe.ValidationError, "already carries leave"):
			leave.submit()
		report = self.carry([record])
		self.assertEqual(
			(report["overlaps_native_leave"], report["skipped"]),
			(["recLeaveT08"], {"leave_refused": ["recLeaveT08"]}),
		)

	def test_a_leave_the_import_already_reduced_is_listed_and_a_later_since_is_refused(self):
		record = self.annual("recLeaveT36", "2026-03-02T07:30", "2026-03-02T16:30")
		options = {"since": "2026-01", "all_states": 1}
		allocation = frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"new_leaves_allocated": 12,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		adjustment = frappe.get_doc(
			{
				"doctype": "Leave Adjustment",
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"leave_allocation": allocation.name,
				"from_date": allocation.from_date,
				"to_date": allocation.to_date,
				"allocated_leaves": 12,
				"posting_date": allocation.from_date,
				"adjustment_type": "Reduce",
				"leaves_to_adjust": 1,
				"reason_for_adjustment": lark_import.USED_REASON,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		report = self.carry([record], **options)
		self.assertEqual((report["created"], report["skipped"]), (0, {"used_days_adjusted": ["recLeaveT36"]}))
		adjustment.cancel()  # what the import does once its switch is `leave_applications`
		self.assertEqual(self.carry([record], **options)["created"], 1)
		with self.assertRaisesRegex(frappe.ValidationError, "keep the `since` of the site"):
			self.carry([record])  # the default `since` would give the 2026 days back

	def test_a_rejected_carried_leave_does_not_hold_its_day_for_a_native_leave(self):
		record = fake.lark_request(
			"recLeaveT35",
			self.NUMBER,
			rules.SHORT_LEAVE,
			"2027-01-27T07:30",
			"2027-01-27T16:30",
			"Rejected",
			True,
		)
		self.assertEqual(self.carry([record], since="2027-01", all_states=1)["created"], 1)
		leave, _name = self.approved_leave(from_date="2027-01-27", to_date="2027-01-27")
		fake.open_annual_leave(self.requester)
		leave.submit()
		self.assertEqual(leave.docstatus, 1)

	def test_a_refused_row_is_listed_and_the_others_are_carried_in_a_dry_run_too(self):
		good = fake.lark_request(
			"recLeaveT09", self.NUMBER, "Làm việc từ xa / tại nhà", "2027-01-04T07:30", "2027-01-04T16:30"
		)
		# This type may not use annual leave: its save is refused.
		bad = fake.lark_request(
			"recLeaveT10",
			self.NUMBER,
			"Làm việc từ xa / tại nhà",
			"2027-01-05T07:30",
			"2027-01-05T16:30",
			annual=True,
		)
		# The end lies before the start.
		backwards = fake.lark_request(
			"recLeaveT14", self.NUMBER, "Làm việc từ xa / tại nhà", "2027-01-07T07:30", "2027-01-06T16:30"
		)
		undated = fake.lark_request(
			"recLeaveT15", self.NUMBER, "Đi trễ", "2027-01-07T07:30", "2027-01-07T08:30"
		)
		undated["fields"].pop("4M_Ngày bắt đầu")
		undated["fields"].pop("4M_Ngày kết thúc")
		expected = {
			"request_refused": ["recLeaveT10", "recLeaveT14"],
			"missing_dates": ["recLeaveT15"],
		}
		dry = self.carry([good, bad, backwards, undated], apply=0)
		self.assertEqual((dry["created"], dry["skipped"]), (1, expected))
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": ["is", "set"]}))
		applied = self.carry([good, bad, backwards, undated])
		self.assertEqual((applied["created"], applied["skipped"]), (1, expected))
		self.assertEqual(frappe.db.count(REQUEST, {"lark_legacy_key": ["is", "set"]}), 1)

	def test_an_unexpected_error_part_way_writes_nothing(self):
		records = [
			fake.lark_request(
				f"recLeaveT{n}",
				self.NUMBER,
				"Làm việc từ xa / tại nhà",
				f"2027-01-{n}T07:30",
				f"2027-01-{n}T16:30",
			)
			for n in (18, 19)
		]
		real = lark_carry_over._save
		calls = []

		def second_one_fails(doc, values):
			calls.append(doc)
			if len(calls) == 2:
				raise RuntimeError("boom")
			real(doc, values)

		with mock.patch.object(lark_carry_over, "_save", side_effect=second_one_fails):
			with self.assertRaises(RuntimeError):
				self.carry(records)
		self.assertFalse(frappe.db.exists(REQUEST, {"lark_legacy_key": ["is", "set"]}))
