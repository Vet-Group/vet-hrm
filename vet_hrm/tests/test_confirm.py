"""The staff confirmation of a workday month and of a payslip, the complaint, and the monthly cards (`vet_hrm.confirm`,
`vet_hrm.notices`) on the made-up people of `fake_requests`: a person confirms and reads their own records and nobody
else's, a month that is not published shows nothing, every read of a slip writes an Access Log row and tells how its own
figures were reached, and the cards go out only behind their switch and carry no amount. The Web Push helper is replaced
by a recorder. Each test is rolled back to a savepoint."""

import random
from datetime import date, datetime
from unittest import mock

import frappe
from frappe.permissions import add_user_permission

from vet_hrm import access_fields as A
from vet_hrm import complaints, confirm, guards, notices, portal, vn_payroll
from vet_hrm.attendance import workday
from vet_hrm.payroll import run
from vet_hrm.requests import self_service
from vet_hrm.setup import SALARY_COMPONENTS
from vet_hrm.tests import fake_payroll
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.fake_pay import fake_amount
from vet_hrm.tests.test_access import raw_insert
from vet_hrm.tests.test_requests import LEVEL_0, OTHER, REQUESTER, RequestsCase

MONTH, FEBRUARY = "2027-01", "2027-02"
AFTER = "2027-02-03"  # the month is over
PAYER_USER = "req-payer@example.test"
SWITCH = notices.MONTHLY
CLAIMS = (
	"workday-notice:{0}",
	"payslip:{0}:published",
	"payslip:{0}:day5",
	"payslip:{0}:day6",
	"payslip:{0}:all",
)


class ConfirmCase(RequestsCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.make_user(PAYER_USER, A.PAYER)
		scope = mock.patch.dict(frappe.conf, {"vet_hrm_payroll_companies": [fake.COMPANY]})
		scope.start()
		cls.addClassCleanup(scope.stop)

	def setUp(self):
		super().setUp()
		workday.install()
		self.today = mock.patch.object(confirm, "nowdate", return_value=AFTER)
		self.today.start()
		self.addCleanup(self.today.stop)
		patched = mock.patch.object(notices, "push", return_value=True)
		self.push = patched.start()
		self.addCleanup(patched.stop)
		for claim in CLAIMS:  # the claims live in Redis, which a test's rollback does not reach
			frappe.cache.delete(frappe.cache.make_key(f"vet_hrm:{claim.format(MONTH)}"))
		self.paid = {self.requester: fake_amount(), self.other: fake_amount()}
		for employee in self.paid:
			self.workday(employee)
		frappe.get_doc({"doctype": confirm.PAYROLL_MONTH, "month": MONTH, "company": fake.COMPANY}).insert(
			ignore_permissions=True
		)
		self.status("Published")
		self.slips = {employee: self.slip(employee, net) for employee, net in self.paid.items()}

	def workday(self, employee: str) -> None:
		doc = frappe.get_doc(
			{
				"doctype": confirm.WORKDAY,
				"employee": employee,
				"month": MONTH,
				"day_total": 20,
				"punch_total": 20,
				"holiday_credit": 0,
				"days": [{"date": f"{MONTH}-04", "morning": 0.5, "afternoon": 0.5, "day_final": 1}],
			}
		)
		doc.flags.workday_calculation = True
		doc.insert(ignore_permissions=True)

	def slip(self, employee: str, net: int) -> str:
		return raw_insert(
			{
				"doctype": "Salary Slip",
				"employee": employee,
				"company": fake.COMPANY,
				"posting_date": f"{MONTH}-31",
				"start_date": f"{MONTH}-01",
				"end_date": f"{MONTH}-31",
				"currency": "VND",
				"exchange_rate": 1,
				"gross_pay": net,
				"net_pay": net,
				"custom_vn_payroll_month": MONTH,
				"earnings": [{"salary_component": "Luong theo cong", "abbr": "LTC", "amount": net}],
			}
		)

	def status(self, status: str) -> None:
		frappe.db.set_value(confirm.PAYROLL_MONTH, MONTH, "status", status)

	def as_user(self, user: str, method, *args, **kwargs):
		frappe.set_user(user)
		try:
			return method(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def confirmed(self, doctype: str, name: str) -> bool:
		field = "employee_confirmed_on" if doctype == confirm.WORKDAY else "custom_vn_confirmed_on"
		return bool(frappe.db.get_value(doctype, name, field))

	def record(self, employee: str) -> str:
		return frappe.db.get_value(confirm.WORKDAY, {"employee": employee, "month": MONTH})

	def pushed_to(self) -> set[str]:
		return {call.args[0] for call in self.push.call_args_list}

	def switch(self, on: int = 1) -> None:
		frappe.db.set_single_value("VET HR Settings", SWITCH, on)


class TestConfirmWorkday(ConfirmCase):
	def test_a_person_confirms_their_own_month_and_nobody_elses(self):
		self.as_user(REQUESTER, confirm.my_confirm_workday, MONTH)
		self.assertTrue(self.confirmed(confirm.WORKDAY, self.record(self.requester)))
		self.assertFalse(self.confirmed(confirm.WORKDAY, self.record(self.other)))

	def test_a_month_that_is_not_over_locked_missing_or_confirmed_is_refused(self):
		with mock.patch.object(confirm, "nowdate", return_value=f"{MONTH}-20"):
			with self.assertRaises(frappe.ValidationError):
				self.as_user(REQUESTER, confirm.my_confirm_workday, MONTH)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, confirm.my_confirm_workday, "2027-02")  # no record
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, confirm.my_confirm_workday, "January")
		self.as_user(REQUESTER, confirm.my_confirm_workday, MONTH)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, confirm.my_confirm_workday, MONTH)  # twice
		frappe.db.set_value(confirm.WORKDAY, self.record(self.other), "locked", 1)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(OTHER, confirm.my_confirm_workday, MONTH)
		self.assertFalse(self.confirmed(confirm.WORKDAY, self.record(self.other)))

	def test_an_account_without_an_employee_confirms_nothing(self):
		with self.assertRaises(frappe.PermissionError):
			self.as_user(LEVEL_0, confirm.my_confirm_workday, MONTH)

	def test_the_portal_tells_what_the_person_may_do(self):
		answer = self.as_user(REQUESTER, portal.my_workday, MONTH)["confirm"]
		self.assertEqual(
			(answer["can_confirm"], answer["can_complain"], answer["confirmed_on"]), (True, True, None)
		)
		self.as_user(REQUESTER, confirm.my_confirm_workday, MONTH)
		answer = self.as_user(REQUESTER, portal.my_workday, MONTH)["confirm"]
		self.assertEqual((answer["can_confirm"], answer["can_complain"]), (False, False))
		self.assertTrue(answer["confirmed_on"])

	def test_hr_changes_a_confirmed_month_only_with_a_new_reason_and_the_confirmation_goes(self):
		name = self.record(self.requester)
		hr = frappe.get_doc(confirm.WORKDAY, name)
		hr.update({"manual_extra": 1, "adjustment_reason": "first reason"})
		hr.save(ignore_permissions=True)
		self.as_user(REQUESTER, confirm.my_confirm_workday, MONTH)
		doc = frappe.get_doc(confirm.WORKDAY, name)
		doc.manual_extra = 2
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)  # the reason is the one the employee saw
		doc = frappe.get_doc(confirm.WORKDAY, name)
		doc.update({"manual_extra": 2, "adjustment_reason": "second reason"})
		doc.save(ignore_permissions=True)
		self.assertFalse(self.confirmed(confirm.WORKDAY, name))  # the total changed: confirm again


class TestStaleHrSave(ConfirmCase):
	"""A form HR opened before the confirmation cannot be saved over it: the confirmation survives or the save fails."""

	def test_a_stale_hr_copy_of_the_workday_month_cannot_wipe_the_confirmation(self):
		name = self.record(self.requester)
		stale = frappe.get_doc(confirm.WORKDAY, name)
		self.as_user(REQUESTER, confirm.my_confirm_workday, MONTH)
		stale.update({"manual_extra": 1, "adjustment_reason": "HR reason"})
		with self.assertRaises(frappe.TimestampMismatchError):
			stale.save(ignore_permissions=True)
		self.assertTrue(self.confirmed(confirm.WORKDAY, name))

	def test_a_stale_hr_copy_of_the_slip_cannot_wipe_the_confirmation(self):
		name = self.slips[self.requester]
		stale = frappe.get_doc("Salary Slip", name)
		self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		with self.assertRaises(frappe.TimestampMismatchError):
			stale.save(ignore_permissions=True)
		self.assertTrue(self.confirmed("Salary Slip", name))


class TestConfirmedSlipIsNotEdited(ConfirmCase):
	def test_hr_cannot_change_the_figures_of_a_slip_the_employee_confirmed(self):
		name = self.slips[self.requester]
		self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		slip = frappe.get_doc("Salary Slip", name)
		slip.load_doc_before_save()  # what a save does before its validate hooks run
		guards.refuse_confirmed_slip_change(slip)  # unchanged: no refusal
		slip.net_pay = fake_amount()
		with self.assertRaises(frappe.ValidationError):
			guards.refuse_confirmed_slip_change(slip)

	def test_a_confirmation_copied_to_an_amended_slip_does_not_count(self):
		self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		old = self.slips[self.requester]
		copied = frappe.db.get_value("Salary Slip", old, "custom_vn_confirmed_on")
		frappe.db.set_value("Salary Slip", old, "docstatus", 2)
		amended = self.slip(self.requester, fake_amount())
		frappe.db.set_value("Salary Slip", amended, "custom_vn_confirmed_on", copied)  # as Desk's Amend does
		month = frappe.get_doc(confirm.PAYROLL_MONTH, MONTH)
		self.assertEqual(run.unconfirmed(month), sorted([self.requester, self.other]))
		self.assertEqual(notices._unconfirmed(MONTH), {self.requester, self.other})
		[row] = self.as_user(REQUESTER, confirm.my_payslips)["slips"]
		self.assertEqual((row["confirmed_on"], row["can_confirm"], row["can_complain"]), (None, True, True))
		self.as_user(REQUESTER, confirm.my_file_complaint, "payslip", MONTH, "The amended line is wrong")
		slip = frappe.get_doc("Salary Slip", amended)
		slip.load_doc_before_save()
		slip.net_pay = fake_amount()
		guards.refuse_confirmed_slip_change(slip)  # nobody confirmed this one
		self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		self.assertEqual(run.unconfirmed(month), [self.other])


class TestPayslips(ConfirmCase):
	def test_a_person_reads_only_their_own_published_slip_and_every_read_is_logged(self):
		logged = frappe.db.count("Access Log", {"reference_document": self.requester})
		answer = self.as_user(REQUESTER, confirm.my_payslips)
		self.assertEqual([row["month"] for row in answer["slips"]], [MONTH])
		self.assertEqual(answer["slips"][0]["net"], self.paid[self.requester])
		self.assertNotIn(str(self.paid[self.other]), frappe.as_json(answer))
		self.assertEqual(frappe.db.count("Access Log", {"reference_document": self.requester}), logged + 1)
		self.as_user(REQUESTER, confirm.my_payslips)
		self.assertEqual(frappe.db.count("Access Log", {"reference_document": self.requester}), logged + 2)
		self.assertEqual(
			[row["can_confirm"] for row in answer["slips"]]
			+ [row["can_complain"] for row in answer["slips"]],
			[True, True],
		)

	def test_an_unpublished_month_shows_nothing_and_writes_no_log(self):
		self.status("Slips drafted")
		logged = frappe.db.count("Access Log", {"reference_document": self.requester})
		self.assertEqual(self.as_user(REQUESTER, confirm.my_payslips)["slips"], [])
		self.assertEqual(frappe.db.count("Access Log", {"reference_document": self.requester}), logged)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, confirm.my_file_complaint, "payslip", MONTH, "Wrong")

	def test_an_account_without_an_employee_reads_nothing(self):
		self.assertEqual(
			self.as_user(LEVEL_0, confirm.my_payslips), {"employee": False, "slips": [], "kpi": []}
		)

	def test_a_person_confirms_their_own_slip_once_and_never_after_the_submit(self):
		self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		self.assertTrue(self.confirmed("Salary Slip", self.slips[self.requester]))
		self.assertFalse(self.confirmed("Salary Slip", self.slips[self.other]))
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		frappe.db.set_value("Salary Slip", self.slips[self.other], "docstatus", 1)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(OTHER, confirm.my_confirm_payslip, MONTH)
		self.assertFalse(self.confirmed("Salary Slip", self.slips[self.other]))

	def test_hr_sees_who_has_not_confirmed(self):
		self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		self.assertEqual(run.unconfirmed(frappe.get_doc(confirm.PAYROLL_MONTH, MONTH)), [self.other])


class TestPayslipWhy(ConfirmCase):
	"""How the figures of the own slip were reached: January's slips have no salary row behind them, February's are stored as
	the payroll run stores them."""

	def setUp(self):
		super().setUp()
		frappe.get_doc({"doctype": confirm.PAYROLL_MONTH, "month": FEBRUARY, "company": fake.COMPANY}).insert(
			ignore_permissions=True
		)
		frappe.db.set_value(confirm.PAYROLL_MONTH, FEBRUARY, "status", "Published")
		self.pay = {employee: self.made_slip(employee, seed) for seed, employee in enumerate(self.paid)}

	def made_slip(self, employee: str, seed: int) -> dict:
		"""A slip of February with the amounts of its structure's formulas, and its salary row, whose pay it returns."""
		end, region = date(2027, 2, 28), vn_payroll.PAYROLL_REGION
		structure = vn_payroll.structure_name("progressive", end, "VHRQ", region)
		pay = fake_payroll.assignment(random.Random(seed))
		fields = {
			"custom_vn_month_days": 20,
			"custom_vn_standard_days": 20,
			"custom_vn_paid_days": 18.5,
			"custom_vn_insured": 1,
			"custom_vn_dependants": 1,
		}
		amounts = vn_payroll.evaluate("progressive", end, {**pay, **fields}, region=region)
		tables, total = {"earnings": [], "deductions": []}, {"earnings": 0, "deductions": 0}
		for name, abbr, kind, extra in SALARY_COMPONENTS:
			if amounts.get(abbr):
				table, memo = f"{kind.lower()}s", int(bool(extra.get("do_not_include_in_total")))
				tables[table].append(
					{
						"salary_component": name,
						"abbr": abbr,
						"amount": amounts[abbr],
						"do_not_include_in_total": memo,
					}
				)
				total[table] += 0 if memo else amounts[abbr]
		record = {"employee": employee, "company": fake.COMPANY, "salary_structure": structure}
		raw_insert(
			{
				"doctype": "Salary Slip",
				**record,
				"posting_date": end,
				"start_date": f"{FEBRUARY}-01",
				"end_date": end,
				"currency": "VND",
				"exchange_rate": 1,
				"payment_days": 28,
				"gross_pay": total["earnings"],
				"total_deduction": total["deductions"],
				"net_pay": total["earnings"] - total["deductions"],
				"custom_vn_payroll_month": FEBRUARY,
				"custom_vn_payroll_region": region,
				**fields,
				**tables,
			}
		)
		raw_insert(
			{
				"doctype": "Salary Structure Assignment",
				**record,
				"from_date": f"{MONTH}-01",
				"docstatus": 1,
				**pay,
			}
		)
		return pay

	def read(self, user: str) -> dict:
		"""month -> the slip `user` is shown."""
		return {slip["month"]: slip for slip in self.as_user(user, confirm.my_payslips)["slips"]}

	def test_the_own_slip_comes_with_how_each_figure_was_reached(self):
		slip = self.read(REQUESTER)[FEBRUARY]
		steps = {step["step"]: step for step in slip["why"]}
		self.assertEqual([step["step"] for step in slip["why"] if not step["explained"]], [])
		self.assertEqual(steps["wage"]["monthly"], self.pay[self.requester]["base"])
		self.assertEqual(steps["insurance"]["wage"], self.pay[self.requester]["custom_vn_si_base"])
		self.assertEqual((steps["gross"]["amount"], steps["net"]["amount"]), (slip["gross"], slip["net"]))
		self.assertEqual(
			steps["days"]["amount"], 18.5
		)  # the pay follows these, not the payment days hrms counts

	def test_nobody_gets_the_explanation_of_another(self):
		for user, own, other in (
			(REQUESTER, self.requester, self.other),
			(OTHER, self.other, self.requester),
		):
			answer = frappe.as_json(self.as_user(user, confirm.my_payslips))
			self.assertIn(str(self.pay[own]["base"]), answer)
			self.assertNotIn(str(self.pay[other]["base"]), answer)

	def test_a_slip_without_its_salary_row_still_answers(self):
		january = self.read(REQUESTER)[MONTH]
		self.assertIsNone(january["why"])
		self.assertEqual(january["net"], self.paid[self.requester])
		frappe.db.delete(confirm.ASSIGNMENT, {"employee": self.requester})
		february = self.read(REQUESTER)[FEBRUARY]
		self.assertIsNone(february["why"])
		self.assertTrue(february["earnings"] and february["net"])

	def test_an_amount_changed_on_the_slip_comes_without_a_formula(self):
		name = frappe.db.get_value(
			"Salary Slip", {"employee": self.requester, "custom_vn_payroll_month": FEBRUARY}
		)
		changed = fake_amount()
		frappe.db.set_value("Salary Detail", {"parent": name, "abbr": "LTC"}, "amount", changed)
		steps = {step["step"]: step for step in self.read(REQUESTER)[FEBRUARY]["why"]}
		self.assertEqual({key for key, step in steps.items() if not step["explained"]}, {"wage", "gross"})
		self.assertEqual(steps["wage"], {"step": "wage", "amount": changed, "explained": False})

	def test_a_failure_to_explain_shows_the_slips_and_logs_once_without_an_amount(self):
		secret = fake_amount()
		for place, name in ((confirm.payslip_why, "facts"), (confirm, "_behind")):
			with (
				self.subTest(name),
				mock.patch.object(place, name, side_effect=TypeError(f"amount {secret}")),
				mock.patch.object(frappe, "log_error") as log,
			):
				slips = self.read(REQUESTER)
				self.assertEqual([slip["why"] for slip in slips.values()], [None, None])
				self.assertEqual(slips[MONTH]["net"], self.paid[self.requester])
				log.assert_called_once()
				self.assertNotIn(str(secret), repr(log.call_args_list))

	def test_the_salary_rows_are_read_once_for_all_the_slips(self):
		with mock.patch.object(frappe, "get_all", wraps=frappe.get_all) as read:
			self.assertEqual(len(self.read(REQUESTER)), 2)
		self.assertEqual([call.args[:1] for call in read.call_args_list].count((confirm.ASSIGNMENT,)), 1)


class TestComplaint(ConfirmCase):
	def grievances(self, employee: str) -> list:
		return frappe.get_all(
			confirm.GRIEVANCE, {"raised_by": employee}, ["name", "associated_document", "subject", "status"]
		)

	def test_a_complaint_of_the_month_names_the_record_and_waits_for_hr(self):
		answer = self.as_user(REQUESTER, confirm.my_file_complaint, "workday", MONTH, "Missing a day")
		[row] = self.grievances(self.requester)
		self.assertEqual(
			(row.name, row.associated_document, row.status),
			(answer["name"], self.record(self.requester), "Open"),
		)
		self.assertEqual(self.grievances(self.other), [])
		with self.assertRaises(frappe.ValidationError):  # one open complaint per record
			self.as_user(REQUESTER, confirm.my_file_complaint, "workday", MONTH, "Again")

	def test_a_complaint_of_the_slip_is_filed_before_the_confirmation_only(self):
		self.as_user(REQUESTER, confirm.my_file_complaint, "payslip", MONTH, "Wrong line")
		[row] = self.grievances(self.requester)
		self.assertEqual(row.associated_document, self.slips[self.requester])
		self.as_user(OTHER, confirm.my_confirm_payslip, MONTH)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(OTHER, confirm.my_file_complaint, "payslip", MONTH, "Too late")
		self.as_user(OTHER, confirm.my_confirm_workday, MONTH)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(OTHER, confirm.my_file_complaint, "workday", MONTH, "Too late")

	def close_complaint(self, name: str) -> None:
		grievance = frappe.get_doc(confirm.GRIEVANCE, name)
		grievance.status = "Invalid"
		grievance.save()
		grievance.submit()

	def test_a_user_permission_keeps_hr_from_the_complaint_of_another(self):
		self.as_user(REQUESTER, confirm.my_file_complaint, "payslip", MONTH, "Wrong line")
		[row] = self.grievances(self.requester)
		clerk = fake.make_user("req-hruser@example.test", "HR User")
		self.addCleanup(
			frappe.cache.hdel, "user_permissions", clerk
		)  # Redis, which the rollback does not reach
		add_user_permission("Employee", self.other, clerk, ignore_permissions=True)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(clerk, complaints.unlink_gone_slip, row.name)

	def test_hr_closes_a_complaint_whose_slip_was_deleted_or_cancelled(self):
		self.as_user(REQUESTER, confirm.my_file_complaint, "payslip", MONTH, "Wrong line")
		self.as_user(OTHER, confirm.my_file_complaint, "payslip", MONTH, "Wrong line")
		[deleted], [cancelled] = self.grievances(self.requester), self.grievances(self.other)
		self.assertFalse(complaints.unlink_gone_slip(deleted.name))  # the slip is there
		# As `back_to_inputs` deletes a draft.
		frappe.delete_doc("Salary Slip", self.slips[self.requester], force=True, ignore_permissions=True)
		frappe.db.set_value("Salary Slip", self.slips[self.other], "docstatus", 2)
		for row in (deleted, cancelled):
			with self.assertRaises(frappe.LinkValidationError):
				self.close_complaint(row.name)
			with self.assertRaises(frappe.PermissionError):
				self.as_user(REQUESTER, complaints.unlink_gone_slip, row.name)
			self.assertTrue(complaints.unlink_gone_slip(row.name))
			self.close_complaint(row.name)

	def test_an_empty_or_unknown_complaint_is_refused(self):
		for kind, text in (("workday", "  "), ("workday", "x" * (confirm.MAX_TEXT + 1)), ("bank", "Wrong")):
			with self.assertRaises(frappe.ValidationError):
				self.as_user(REQUESTER, confirm.my_file_complaint, kind, MONTH, text)
		self.assertEqual(self.grievances(self.requester), [])

	def test_the_complaint_is_read_by_hr_and_not_by_staff(self):
		self.as_user(REQUESTER, confirm.my_file_complaint, "workday", MONTH, "Missing a day")
		[row] = self.grievances(self.requester)
		manager = fake.make_user("req-hrmanager@example.test", "HR Manager")
		self.assertTrue(frappe.has_permission(confirm.GRIEVANCE, "read", row.name, user=manager))
		self.assertFalse(frappe.has_permission(confirm.GRIEVANCE, "read", row.name, user=OTHER))


class TestCards(ConfirmCase):
	def test_every_card_is_off_by_default_and_a_switched_off_site_sends_nothing(self):
		self.assertEqual(str(frappe.get_meta("VET HR Settings").get_field(SWITCH).default), "0")
		self.assertEqual(notices.send_workday_notice(MONTH), 0)
		self.assertEqual(notices.send_payslip_notice(MONTH, "published"), 0)
		self.assertEqual(notices.send_payslip_notice(MONTH, "day6"), 0)
		self.assertEqual(notices.send_all_confirmed(MONTH), 0)
		self.push.assert_not_called()

	def test_the_workday_card_goes_once_to_those_who_have_not_confirmed_and_names_no_figure(self):
		self.switch()
		self.as_user(OTHER, confirm.my_confirm_workday, MONTH)
		self.assertTrue(notices.send_workday_notice(MONTH))
		self.assertIn(REQUESTER, self.pushed_to())
		self.assertNotIn(OTHER, self.pushed_to())
		for call in self.push.call_args_list:
			self.assertNotRegex(" ".join(call.args[1:3]).replace(MONTH[5:7] + "/" + MONTH[:4], ""), r"\d")
		self.push.reset_mock()
		self.assertEqual(notices.send_workday_notice(MONTH), 0)  # a replay of the finished job

	def test_the_card_of_the_1st_waits_for_the_recompute_and_goes_late_at_noon_with_a_note_to_hr(self):
		self.switch()
		first = "2027-02-01"
		mark = f"vet_hrm:recomputed:{MONTH}"
		frappe.cache.delete_value(mark)

		def run(hour: int) -> mock.MagicMock:
			with (
				mock.patch.object(notices, "nowdate", return_value=first),
				mock.patch.object(notices, "now_datetime", return_value=datetime(2027, 2, 1, hour, 0)),
				mock.patch.object(notices.frappe, "enqueue") as enqueue,
			):
				notices.remind_workday_confirm()
			return enqueue

		run(7).assert_not_called()  # not recomputed yet: the next hourly run tries again
		run(11).assert_not_called()
		self.assertTrue(run(12).call_args.kwargs["late"])
		frappe.cache.set_value(mark, first)
		self.assertFalse(run(8).call_args.kwargs["late"])
		frappe.cache.set_value(mark, "2027-01-31")  # the run of the day before is not the night's
		run(9).assert_not_called()
		frappe.cache.delete_value(mark)
		with mock.patch.object(notices, "_holders", return_value=[PAYER_USER]):
			self.assertTrue(notices.send_workday_notice(MONTH, late=True))
		note = [call for call in self.push.call_args_list if call.args[0] == PAYER_USER]
		self.assertEqual(len(note), 1)
		self.assertNotRegex(note[0].args[2].replace(MONTH[5:7] + "/" + MONTH[:4], ""), r"\d")

	def test_the_payslip_cards_go_to_those_who_have_not_confirmed_and_carry_no_amount(self):
		self.switch()
		self.as_user(OTHER, confirm.my_confirm_payslip, MONTH)
		notices.send_payslip_notice(MONTH, "published")
		notices.send_payslip_notice(MONTH, "day5")
		self.assertEqual(self.pushed_to(), {REQUESTER})
		for call in self.push.call_args_list:
			text = " ".join(call.args[1:3])
			self.assertTrue(all(str(net) not in text for net in self.paid.values()))
		self.push.reset_mock()
		notices.send_payslip_notice(MONTH, "day5")
		self.push.assert_not_called()  # once a month for each card

	def test_the_sixth_reminds_the_staff_and_tells_the_payer_how_many_are_left(self):
		self.switch()
		notices.send_payslip_notice(MONTH, "day6")
		self.assertTrue({REQUESTER, OTHER, PAYER_USER} <= self.pushed_to())
		[to_payer] = [call for call in self.push.call_args_list if call.args[0] == PAYER_USER]
		self.assertIn("2", to_payer.args[2])  # a count of people, nothing else
		self.assertEqual(to_payer.args[3], f"/workspace/hr/payroll?month={MONTH}")
		self.push.reset_mock()
		for employee_user in (REQUESTER, OTHER):
			self.as_user(employee_user, confirm.my_confirm_payslip, MONTH)
		frappe.cache.delete(frappe.cache.make_key(f"vet_hrm:payslip:{MONTH}:day6"))
		notices.send_payslip_notice(MONTH, "day6")
		self.assertNotIn(PAYER_USER, self.pushed_to())  # nobody left: no card of "0 people"

	def test_the_last_confirmation_tells_the_payer_once_and_only_when_it_is_the_last(self):
		self.switch()
		self.as_user(REQUESTER, confirm.my_confirm_payslip, MONTH)
		self.assertEqual(notices.send_all_confirmed(MONTH), 0)  # the other has not confirmed
		self.as_user(OTHER, confirm.my_confirm_payslip, MONTH)
		self.assertEqual(notices.send_all_confirmed(MONTH), len(notices._holders(A.PAYER, "HR Manager")))
		self.assertIn(PAYER_USER, self.pushed_to())
		urls = {call.args[3] for call in self.push.call_args_list if call.args[0] == PAYER_USER}
		self.assertEqual(urls, {f"/workspace/hr/payroll?month={MONTH}"})
		self.assertEqual(notices.send_all_confirmed(MONTH), 0)


class TestLeaveNotOpened(ConfirmCase):
	def test_without_an_allocation_the_screens_answer_not_opened_and_not_zero_days(self):
		self.assertFalse(self_service.annual_opened(self.requester))  # the made-up people have no allocation
		self.assertIsNone(self.as_user(REQUESTER, portal.my_leave)["balance"])
		self.assertIsNone(self.as_user(REQUESTER, portal.my_home)["cards"]["leave_left"])

	def test_an_allocation_that_covers_today_opens_it(self):
		with mock.patch.object(
			self_service.frappe.db, "get_value", return_value=("2027-01-01", "2027-12-31")
		):
			self.assertTrue(self_service.annual_opened(self.requester))
