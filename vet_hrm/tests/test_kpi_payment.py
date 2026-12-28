"""The KPI payment on the made-up company of the payroll run tests: a paid January, its KPI paid on 10 February by a file of
its own, typed by one person and approved by another, with the tax of the whole calendar month."""

import io
import json
from unittest.mock import patch

import frappe
from frappe.utils import now_datetime
from openpyxl import load_workbook

from vet_hrm import confirm, identity, vn_pit
from vet_hrm.access_fields import PAYER
from vet_hrm.errors import VetHrmError
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER
from vet_hrm.payroll import account_changes, kpi, ledger_totals
from vet_hrm.payroll import kpi_rules as K
from vet_hrm.payroll import ledger_totals_rules as R
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests import test_payroll_run as base
from vet_hrm.tests.fake_requests import ensure_role, make_user

MONTH, PAY_DATE, LATER = base.MONTH, "2027-02-10", "2027-02-20"


class TestKpiPayment(base.TestPayrollRun):
	# The fixtures of the payroll run, without its own tests.
	for _name in dir(base.TestPayrollRun):
		if _name.startswith("test_"):
			locals()[_name] = None

	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(kpi.SETTINGS, kpi.SWITCH, 1)
		today = patch.object(kpi, "nowdate", lambda: PAY_DATE)
		today.start()
		self.addCleanup(today.stop)
		self.addCleanup(frappe.set_user, "Administrator")
		self.typist = self._linked(make_user("kpi-typist@example.test", ensure_role("HR Manager")))
		self.approver = self._linked(make_user("kpi-approver@example.test", ensure_role(PAYER)))

	# ------------------------------------------------------------ helpers

	def _linked(self, user: str) -> str:
		"""USER as the confirmed login of an employee who joins after the month."""
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": user.split("@")[0],
				"gender": "Female",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2027-12-01",
				"company": base.COMPANY,
				"status": "Active",
			}
		).insert(ignore_permissions=True)
		employee.db_set({"user_id": user, CONFIRMED_USER: user, CONFIRMED: now_datetime()})
		return user

	def _as(self, user: str, step, *args, **kwargs):
		frappe.set_user(user)
		try:
			return step(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def _typed(self, *people, reason: str = "") -> str:
		return json.dumps(
			[{"employee": p.employee, "kpi": fake.amount(self.rng), "reason": reason} for p in people]
		)

	def _save(self, *people, pay_date: str = PAY_DATE, name: str = "", reason: str = "") -> dict:
		lines = self._typed(*people, reason=reason)
		return self._as(self.typist, kpi.save_payment, MONTH, pay_date, lines, name)

	def _approve(self, user: str, name: str) -> dict:
		return self._as(user, kpi.approve_payment, name, kpi.payment(name)["version"])

	def _approved(self, *people, reason: str = "") -> str:
		name = self._save(*people, reason=reason)["name"]
		self._as(self.typist, kpi.send_payment, name)
		self._approve(self.approver, name)
		return name

	def _file(self, name: str | None = None):
		"""The month's own open file without a name (as the payroll run tests ask), else that of a KPI payment."""
		if name is None:
			return super()._file()
		return frappe.db.get_value(kpi.DOCTYPE, name, "file")

	def _sheet(self, name: str) -> dict[str, int]:
		frappe.local.response.clear()
		frappe.local.response_headers.clear()
		self._as(self.approver, kpi.download_file, name)
		sheet = load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active
		return {row[0]: row[4] for row in list(sheet.iter_rows(values_only=True))[1:]}

	def _lines(self, name: str) -> dict[str, dict]:
		return {line["employee"]: line for line in kpi.payment(name)["lines"]}

	def _month_tax(self, person, *kpis: int) -> int:
		"""The tax of the whole payment month of the official employee, by the rules on the slip's own lines."""
		slip = self._slip(person)
		earnings = {row.abbr: row.amount for row in slip.earnings}
		insurance = sum(row.amount for row in slip.deductions if row.abbr in ("BHXH", "BHYT", "BHTN"))
		taxable = vn_pit.taxable_gross(earnings, base.END) - insurance + sum(kpis)
		deduction = vn_pit.family_deduction(slip.custom_vn_dependants, base.END)
		return vn_pit.monthly_pit(max(0, taxable - deduction), base.END)

	def _slip_tax(self, person) -> int:
		return sum(row.amount for row in self._slip(person).deductions if row.abbr in ("TNCN", "TNCN10"))

	# ------------------------------------------------------------ the way through

	def test_a_kpi_is_typed_approved_sent_and_shown_to_its_owner(self):
		self._paid()
		draft = self._save(self.official, self.part_time)
		lines = {line["employee"]: line for line in draft["lines"]}
		official, part_time = lines[self.official.employee], lines[self.part_time.employee]
		self.assertEqual(
			official["tax"], self._month_tax(self.official, official["kpi"]) - self._slip_tax(self.official)
		)
		self.assertEqual(part_time["tax"], vn_pit.withholding_10(part_time["kpi"], False))
		self.assertEqual([official["flat"], part_time["flat"]], [False, True])
		for line in lines.values():
			self.assertEqual(line["net"], line["kpi"] - line["tax"])

		name = draft["name"]
		self._as(self.typist, kpi.send_payment, name)
		self._approve(self.approver, name)
		self.assertEqual(self._sheet(name), {employee: line["net"] for employee, line in lines.items()})
		self.assertEqual({line["state"] for line in self._lines(name).values()}, {K.IN_FILE})
		self.assertEqual(ledger_totals.kpi_totals(MONTH), {"payments": [], "open": 1})

		user = make_user("kpi-own@example.test", ensure_role("Employee"))
		confirmed = {identity.CONFIRMED_USER: user, identity.CONFIRMED: frappe.utils.now()}
		frappe.db.set_value("Employee", self.official.employee, {"user_id": user, **confirmed})
		frappe.clear_cache(user=user)
		self.assertEqual(self._as(user, confirm.my_payslips)["kpi"], [])
		done = self._as(self.approver, kpi.decide_file, name, self._file(name), 1, PAY_DATE)
		self.assertEqual(done["status"], K.PAID)
		self.assertEqual(
			self._as(user, confirm.my_payslips)["kpi"],
			[
				{
					"month": MONTH,
					"paid_on": PAY_DATE,
					**{key: official[key] for key in ("kpi", "tax", "net")},
				}
			],
		)

		(paid,) = ledger_totals.kpi_totals(MONTH)["payments"]
		sums = {
			group: sum(row["amount"] for row in paid["rows"] if row["line_group"] == group)
			for group in (R.BONUS, R.PIT, R.NET)
		}
		self.assertEqual(sums[R.BONUS], official["kpi"] + part_time["kpi"])
		self.assertEqual(sums[R.BONUS], sums[R.PIT] + sums[R.NET])
		self.assertNotIn(self.official.employee, json.dumps(paid))

	def test_a_second_kpi_of_the_calendar_month_is_taxed_on_top_of_the_first(self):
		self._paid()
		first = self._lines(self._approved(self.official))[self.official.employee]
		with self.assertRaisesRegex(VetHrmError, self.official.employee):
			self._save(self.official)
		second = self._lines(self._approved(self.official, reason="More"))[self.official.employee]
		self.assertEqual(
			first["tax"] + second["tax"] + self._slip_tax(self.official),
			self._month_tax(self.official, first["kpi"], second["kpi"]),
		)

	# ------------------------------------------------------------ who, and in which order

	def test_who_typed_a_payment_never_approves_it(self):
		self._paid()
		name = self._save(self.official)["name"]
		self._as(self.approver, kpi.save_payment, MONTH, PAY_DATE, self._typed(self.official), name)
		self._as(self.typist, kpi.send_payment, name)
		for user in (self.typist, self.approver):
			with self.assertRaises(frappe.PermissionError):
				self._approve(user, name)
		other = self._linked(make_user("kpi-other@example.test", ensure_role("HR Manager")))
		self.assertEqual(self._approve(other, name)["status"], K.APPROVED)

	def test_nobody_else_reads_or_writes_a_payment(self):
		self._paid()
		name = self._save(self.official)["name"]
		money = (kpi.download_file, kpi.decide_file, kpi.drop_lines)
		for role in ("HR User", "Employee", "System Manager", "VET HR Viewer", "VET Payroll Reader"):
			user = make_user(f"kpi-{frappe.scrub(role)}@example.test", ensure_role(role))
			for step, *args in (
				(kpi.payments,),
				(kpi.payment, name),
				(kpi.save_payment, MONTH, PAY_DATE, self._typed(self.official)),
				(kpi.send_payment, name),
				(kpi.approve_payment, name, "x"),
				(kpi.send_back, name, "x"),
				(kpi.cancel_payment, name),
				(kpi.download_file, name),
				(kpi.decide_file, name, "x", 0),
				(kpi.drop_lines, name, "[]"),
				(kpi.download_misa, name),
			):
				if role == "VET Payroll Reader" and step not in money:
					continue
				with self.subTest(role=role, step=step.__name__), self.assertRaises(frappe.PermissionError):
					self._as(user, step, *args)
			self.assertFalse(frappe.has_permission(kpi.DOCTYPE, "read", user=user), role)
		for user in (self.typist, self.approver):
			self.assertFalse(frappe.has_permission(kpi.DOCTYPE, "write", user=user))
			self.assertFalse(frappe.has_permission(kpi.DOCTYPE, "create", user=user))
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(kpi.DOCTYPE, name).save(ignore_permissions=True)

	def test_hr_manager_corrects_a_payment_but_makes_and_decides_no_bank_file(self):
		self._paid()
		name = self._approved(self.official)
		seen = self._as(self.typist, kpi.payment, name)
		self.assertEqual((seen["can_pay"], seen["can_correct"]), (False, True))
		for step, args in ((kpi.download_file, (name,)), (kpi.decide_file, (name, "0000000000", 0))):
			with self.subTest(step=step.__name__), self.assertRaises(frappe.PermissionError):
				self._as(self.typist, step, *args)
		seen = self._as(self.approver, kpi.payment, name)
		self.assertEqual((seen["can_pay"], seen["can_correct"]), (True, True))
		done = self._as(self.typist, kpi.drop_lines, name, json.dumps([self.official.employee]))
		self.assertEqual(done["lines"][0]["state"], K.DROPPED)

	def test_an_accountant_who_reads_pay_types_but_does_not_touch_the_bank_file(self):
		self._paid()
		reader = make_user("kpi-reader@example.test", ensure_role("VET Payroll Reader"))
		typed = self._typed(self.official)
		draft = self._as(reader, kpi.save_payment, MONTH, PAY_DATE, typed)
		self.assertEqual((draft["can_pay"], draft["lines"][0]["no_bank"]), (False, False))
		self._as(reader, kpi.send_payment, draft["name"])
		self.assertEqual(self._approve(self.typist, draft["name"])["status"], K.APPROVED)
		self._sheet(draft["name"])
		opened = self._as(reader, kpi.payment, draft["name"])
		self.assertEqual((opened["file"], opened["lines"][0]["state"]), (None, ""))
		self._as(self.approver, kpi.decide_file, draft["name"], self._file(draft["name"]), 1, PAY_DATE)
		opened = self._as(reader, kpi.payment, draft["name"])["lines"][0]
		self.assertEqual((opened["state"], opened["paid_on"]), ("", None))

	def test_the_switch_is_off_until_hr_turns_it_on(self):
		self.assertEqual(
			frappe.get_meta(kpi.SETTINGS).get_field(kpi.SWITCH).default, "0", "a new switch starts off"
		)
		frappe.db.set_single_value(kpi.SETTINGS, kpi.SWITCH, 0)
		self.assertFalse(kpi.payments()["enabled"])
		with self.assertRaises(VetHrmError):
			self._save(self.official)

	# ------------------------------------------------------------ refusals

	def test_a_kpi_waits_for_the_salary_it_is_taxed_with(self):
		self._submitted_month()
		with self.assertRaises(VetHrmError):
			self._save(self.official)
		self._download("Administrator")
		self._mark_paid()
		# Paid in March, it counts with the salary of February, and there is no such month yet.
		with self.assertRaisesRegex(VetHrmError, "02/2027"):
			self._save(self.official, pay_date="2027-03-10")
		self._save(self.official)

	def test_a_withheld_salary_holds_the_kpi_too(self):
		self._paid(self.official)
		with self.assertRaisesRegex(VetHrmError, self.official.employee):
			self._save(self.official, self.part_time)
		self._save(self.part_time)

	def test_a_changed_tax_is_not_approved_unseen(self):
		self._paid()
		waiting = self._save(self.official)["name"]
		self._as(self.typist, kpi.send_payment, waiting)
		frappe.db.set_value(kpi.LINE, {"parent": waiting}, "tax", 1)
		with self.assertRaisesRegex(VetHrmError, self.official.employee):
			self._approve(self.approver, waiting)
		self._as(self.approver, kpi.send_back, waiting, "Again")
		self._as(self.typist, kpi.send_payment, waiting)
		self.assertEqual(self._approve(self.approver, waiting)["status"], K.APPROVED)

	def test_only_the_payment_that_was_shown_is_approved(self):
		self._paid()
		name = self._save(self.official)["name"]
		shown = self._as(self.typist, kpi.send_payment, name)["version"]
		self._as(self.typist, kpi.send_back, name, "Another amount")
		self._save(self.official, name=name)
		self._as(self.typist, kpi.send_payment, name)
		with self.assertRaisesRegex(VetHrmError, name):
			self._as(self.approver, kpi.approve_payment, name, shown)
		self.assertEqual(self._approve(self.approver, name)["status"], K.APPROVED)

	def test_a_kpi_the_tax_of_the_month_takes_whole_is_refused(self):
		self._paid()
		# As when two salaries paid in one month each used the family deduction: too little was withheld for what was paid.
		pay = {"parent": self._slip(self.official).name, "abbr": "LTC"}
		frappe.db.set_value("Salary Detail", pay, "amount", 10**8)
		typed = json.dumps([{"employee": self.official.employee, "kpi": 1000}])
		with self.assertRaisesRegex(VetHrmError, self.official.employee):
			self._as(self.typist, kpi.save_payment, MONTH, PAY_DATE, typed)

	def test_without_a_salary_in_the_month_only_a_leaver_is_on_the_10_percent_rule(self):
		self._paid()
		with patch.object(kpi, "_paid_slips", return_value=[]):
			self.assertFalse(self._save(self.official)["lines"][0]["flat"])
			frappe.db.set_value("Employee", self.official.employee, "relieving_date", base.END)
			line = self._save(self.official, reason="Again")["lines"][0]
		self.assertTrue(line["flat"])
		self.assertEqual(line["tax"], vn_pit.withholding_10(line["kpi"], False))

	def test_nobody_approves_a_payment_with_their_own_kpi(self):
		self._paid()
		frappe.db.set_value("Employee", self.official.employee, "user_id", self.approver)
		name = self._save(self.official, self.part_time)["name"]
		self._as(self.typist, kpi.send_payment, name)
		self.assertEqual(self._as(self.approver, kpi.payment, name)["approve_block"], "own")
		with self.assertRaisesRegex(frappe.PermissionError, "Your own KPI"):
			self._approve(self.approver, name)
		self.assertEqual(frappe.db.get_value(kpi.DOCTYPE, name, "status"), K.PENDING)
		other = self._linked(make_user("kpi-approver-2@example.test", ensure_role(PAYER)))
		self.assertEqual(self._as(other, kpi.payment, name)["approve_block"], "")
		self.assertEqual(self._approve(other, name)["status"], K.APPROVED)
		# a payment without their KPI they still approve
		name = self._save(self.part_time, reason="More")["name"]
		self._as(self.typist, kpi.send_payment, name)
		self.assertEqual(self._approve(self.approver, name)["status"], K.APPROVED)

	def test_a_login_of_no_employee_does_not_approve(self):
		self._paid()
		name = self._save(self.official)["name"]
		self._as(self.typist, kpi.send_payment, name)
		shared = make_user("kpi-shared@example.test", ensure_role("HR Manager"))
		self.assertEqual(self._as(shared, kpi.payment, name)["approve_block"], "no employee")
		with self.assertRaisesRegex(frappe.PermissionError, "not linked to an employee"):
			self._approve(shared, name)
		self.assertEqual(frappe.db.get_value(kpi.DOCTYPE, name, "status"), K.PENDING)
		# nor does the record of an earlier employment stand for the person
		frappe.db.set_value("Employee", {"user_id": self.approver}, "status", "Left")
		self.assertEqual(self._as(self.approver, kpi.payment, name)["approve_block"], "no employee")

	def test_two_lines_that_became_one_person_are_refused_and_a_paid_one_is_never_dropped(self):
		self._paid()
		draft = self._save(self.official, self.part_time)["name"]
		one_person = {"parent": draft, "employee": self.part_time.employee}
		frappe.db.set_value(kpi.LINE, one_person, "employee", self.official.employee)
		with self.assertRaisesRegex(VetHrmError, self.official.employee):
			self._as(self.typist, kpi.send_payment, draft)
		self._as(self.typist, kpi.cancel_payment, draft)

		name = self._approved(self.official, self.part_time)
		frappe.db.set_value(
			kpi.LINE,
			{"parent": name, "employee": self.part_time.employee},
			{"employee": self.official.employee, "state": K.SENT, "paid_on": PAY_DATE},
		)
		left = json.dumps([self.official.employee])
		done = self._as(self.approver, kpi.drop_lines, name, left)
		self.assertEqual(done["status"], K.PAID)
		self.assertEqual({line["state"] for line in done["lines"]}, {K.SENT, K.DROPPED})

	def test_payments_are_numbered_within_their_month(self):
		self._paid()
		names = [self._save(self.official)["name"], self._save(self.part_time)["name"]]
		other_month = self._typed(self.official)
		with self.assertRaises(VetHrmError):
			self._as(self.typist, kpi.save_payment, "2027-02", "2027-03-10", other_month, names[0])
		first, second = (int(name.removeprefix(f"KPI-{MONTH}-")) for name in names)
		self.assertEqual(second, first + 1)

	# ------------------------------------------------------------ the file

	def test_a_file_that_was_not_sent_pays_nobody_and_another_one_waits_for_the_answer(self):
		self._paid()
		name = self._approved(self.official)
		self._sheet(name)
		first = self._file(name)
		with self.assertRaises(VetHrmError):
			self._sheet(name)
		self._as(self.approver, kpi.decide_file, name, first, 0)
		self._sheet(name)
		with self.assertRaises(VetHrmError):
			self._as(self.approver, kpi.decide_file, name, first, 1, PAY_DATE)
		with self.assertRaises(VetHrmError):
			self._as(self.approver, kpi.send_back, name, "x")
		for day in ("", LATER, "2027-01-31"):
			with self.assertRaises(VetHrmError):
				self._as(self.approver, kpi.decide_file, name, self._file(name), 1, day)
		self._as(self.approver, kpi.decide_file, name, self._file(name), 0)
		self.assertEqual(self._lines(name)[self.official.employee]["state"], K.OPEN)

	def test_an_account_changed_since_the_last_pay_is_named_before_the_kpi_file(self):
		self._paid()
		official = self.official.employee
		name = self._approved(self.official)
		self.assertIsNone(self._lines(name)[official]["account_changed"])
		self._change_account(self.official)
		self.assertEqual(set(self._lines(name)[official]["account_changed"]), {"on", "by"})
		reader = make_user("kpi-account-reader@example.test", "VET Payroll Reader")
		(line,) = self._as(reader, kpi.payment, name)["lines"]
		self.assertIsNone(line["account_changed"])
		with self._bank_locks() as locks:
			self._sheet(name)
		self.assertIn(True, locks)
		# Named until the payer says whether the file was sent: the money has not gone yet.
		self.assertIsNotNone(self._lines(name)[official]["account_changed"])
		# Paid to the account of the file, not to the one typed after it.
		self._change_account(self.official)
		self._as(self.approver, kpi.decide_file, name, self._file(name), 1, PAY_DATE)
		self.assertEqual(set(account_changes.since_last_pay([official])), {official})

	def test_the_sheet_for_misa_holds_who_was_paid_by_misa_code(self):
		self._paid()
		name = self._approved(self.official, self.part_time)
		# Nobody is paid before the payment is finished, and a person taken off it is not in the sheet.
		with self.assertRaisesRegex(VetHrmError, "no longer at the step"):
			self._as(self.typist, kpi.download_misa, name)
		frappe.db.delete("VET Employee Bank", {"employee": self.part_time.employee})
		self._sheet(name)
		self._as(self.approver, kpi.decide_file, name, self._file(name), 1, PAY_DATE)
		self._as(self.typist, kpi.drop_lines, name, json.dumps([self.part_time.employee]))
		frappe.db.set_value("Employee", self.official.employee, "custom_misa_code", None)
		with self.assertRaisesRegex(VetHrmError, f"{self.official.employee} have no MISA code"):
			self._as(self.typist, kpi.download_misa, name)
		frappe.db.set_value("Employee", self.official.employee, "custom_misa_code", "VET901")
		frappe.local.response.clear()
		reader = make_user("kpi-misa-reader@example.test", "VET Payroll Reader")
		self._as(reader, kpi.download_misa, name)
		sheet = load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active
		header, *rows = sheet.iter_rows(values_only=True)
		self.assertEqual(header, kpi.MISA_COLUMNS)
		line = self._lines(name)[self.official.employee]
		self.assertEqual(rows, [("VET901", line["employee_name"], line["kpi"], line["tax"], line["net"])])
		self.assertTrue(
			frappe.db.exists("Access Log", {"reference_document": name, "method": "KPI sheet for MISA"})
		)

	def test_who_has_no_account_stays_and_can_be_paid_with_a_new_payment(self):
		self._paid()
		frappe.db.delete("VET Employee Bank", {"employee": self.part_time.employee})
		name = self._approved(self.official, self.part_time)
		self.assertTrue(self._lines(name)[self.part_time.employee]["no_bank"])
		self.assertEqual(set(self._sheet(name)), {self.official.employee})
		self._as(self.approver, kpi.decide_file, name, self._file(name), 1, PAY_DATE)
		self.assertEqual(kpi.payment(name)["status"], K.APPROVED)
		with self.assertRaises(VetHrmError):
			self._as(self.approver, kpi.drop_lines, name, json.dumps([self.official.employee]))
		self._as(self.approver, kpi.drop_lines, name, json.dumps([self.part_time.employee]))
		self.assertEqual(kpi.payment(name)["status"], K.PAID)
		self._save(self.part_time)  # no reason needed: the first one no longer pays them

	def test_a_file_is_made_in_the_month_its_tax_was_worked_out_for(self):
		self._paid()
		name = self._approved(self.official)
		with patch.object(kpi, "nowdate", lambda: "2027-03-01"), self.assertRaises(VetHrmError):
			self._sheet(name)

	def test_an_error_names_no_amount(self):
		self._paid()
		typed = json.loads(self._typed(self.official))
		typed[0]["kpi"] = -typed[0]["kpi"]
		with self.assertRaises(VetHrmError) as refused:
			self._as(self.typist, kpi.save_payment, MONTH, PAY_DATE, json.dumps(typed))
		self.assertNotIn(str(abs(typed[0]["kpi"])), str(refused.exception))
