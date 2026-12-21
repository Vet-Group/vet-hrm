"""The derived ledger rows of annual leave (`leave_ledger`) on made-up employees: no real person or record. Each test is
rolled back to a savepoint."""

from datetime import date

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

from vet_hrm import leave_ledger
from vet_hrm.requests import approval, rules
from vet_hrm.requests import leave_types as masters
from vet_hrm.requests.rules import ANNUAL_LEAVE
from vet_hrm.tests import fake_requests as fake

YEAR_END = "2027-12-31"


class TestLeaveLedger(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()
		masters.install()
		cls.employee = fake.make_employee("Ledger One", date_of_joining="2020-01-01")

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("leave_ledger_test")
		self.addCleanup(frappe.db.rollback, save_point="leave_ledger_test")

	def allocate(self, days: float, employee: str | None = None) -> str:
		return (
			frappe.get_doc(
				{
					"doctype": "Leave Allocation",
					"employee": employee or self.employee,
					"leave_type": ANNUAL_LEAVE,
					"from_date": "2027-01-01",
					"to_date": YEAR_END,
					"new_leaves_allocated": days,
					"docstatus": 1,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def balance(self) -> float:
		return flt(get_leave_balance_on(self.employee, ANNUAL_LEAVE, YEAR_END))

	def request(self, day: str, status: str = rules.APPROVED, kind: str = "Đi trễ", annual: int = 1) -> str:
		"""A request of the employee, decided as the approval actions would (the controller hook then syncs)."""
		doc = frappe.get_doc(
			{
				"doctype": "VET HR Request",
				"employee": self.employee,
				"request_type": kind,
				"session": rules.MORNING,
				"start_at": f"{day} 07:30:00",
				"end_at": f"{day} 11:30:00",
				"uses_annual_leave": annual,
			}
		).insert(ignore_permissions=True)
		return self.decide(doc.name, status)

	def decide(self, name: str, status: str) -> str:
		doc = frappe.get_doc("VET HR Request", name)
		doc.status = status
		doc.flags[approval.DECISION_FLAG] = approval._DECISION_TOKEN
		doc.save(ignore_permissions=True)
		return name

	def late_rows(self) -> list:
		return frappe.get_all(
			"Leave Ledger Entry",
			{
				"employee": self.employee,
				"transaction_type": "Leave Adjustment",
				"transaction_name": ["like", f"{leave_ledger.MARK}:{leave_ledger.LATE}:%"],
				"docstatus": 1,
			},
			["transaction_name", "leaves", "from_date", "to_date"],
		)

	def test_an_approved_late_or_early_request_takes_a_quarter_day_and_gives_it_back(self):
		self.allocate(10)
		first = self.request("2027-02-01")
		second = self.request("2027-02-02", kind="Về sớm")
		self.request("2027-02-03", annual=0)  # not on annual leave
		self.request("2027-02-04", status=rules.PENDING)  # not decided
		self.request("2027-02-05", status=rules.REJECTED)
		self.assertAlmostEqual(self.balance(), 9.5, places=3)
		self.assertEqual(
			sorted(row.transaction_name for row in self.late_rows()),
			sorted(f"{leave_ledger.MARK}:{leave_ledger.LATE}:{name}" for name in (first, second)),
		)
		# A second run changes nothing: the same rows, the same balance.
		before = {
			row.transaction_name for row in frappe.get_all("Leave Ledger Entry", {"employee": self.employee})
		}
		self.assertEqual(leave_ledger.sync(self.employee), [])
		self.assertEqual(
			{
				row.transaction_name
				for row in frappe.get_all("Leave Ledger Entry", {"employee": self.employee})
			},
			before,
		)
		self.decide(first, rules.CANCELLED)  # withdrawn: the quarter day comes back
		self.assertAlmostEqual(self.balance(), 9.75, places=3)
		self.decide(second, rules.REJECTED)
		self.assertAlmostEqual(self.balance(), 10.0, places=3)
		self.assertEqual(self.late_rows(), [])

	def test_a_request_of_2026_is_left_to_the_lark_import(self):
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"new_leaves_allocated": 10,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		self.allocate(10)
		self.request("2026-12-30")
		self.assertEqual(self.late_rows(), [])

	def test_the_quarter_days_never_take_the_balance_below_zero_and_the_short_ones_are_listed(self):
		self.allocate(0.5)
		requests = [self.request(day) for day in ("2027-02-01", "2027-02-02", "2027-02-03")]
		self.assertAlmostEqual(self.balance(), 0.0, places=3)
		self.assertEqual(len(self.late_rows()), 2)
		self.assertEqual(leave_ledger.sync(self.employee), [requests[2]])  # the latest one is short
		# A day more of balance: the next run takes the third one too.
		allocation = frappe.get_doc("Leave Allocation", {"employee": self.employee, "docstatus": 1})
		allocation.new_leaves_allocated = 1
		allocation.save(ignore_permissions=True, ignore_version=True)
		self.assertEqual(leave_ledger.sync(self.employee), [])
		self.assertEqual(len(self.late_rows()), 3)
		self.assertAlmostEqual(self.balance(), 0.25, places=3)

	def test_a_negative_balance_carried_in_stays_and_lets_no_quarter_day_through(self):
		self.allocate(1)
		leave_ledger.set_negative(self.employee, 2027, 3)
		leave_ledger.set_negative(self.employee, 2027, 3)  # the same again writes nothing new
		self.assertEqual(leave_ledger.negative_year(self.employee, 2027), 3.0)
		self.assertAlmostEqual(self.balance(), -2.0, places=3)
		request = self.request("2027-02-01")
		self.assertEqual(self.late_rows(), [])
		self.assertEqual(leave_ledger.sync(self.employee), [request])
		leave_ledger.set_negative(self.employee, 2027, 0)  # no longer below zero: the row goes
		self.assertEqual(leave_ledger.negative_year(self.employee, 2027), 0.0)
		self.assertAlmostEqual(self.balance(), 1.0, places=3)

	def test_every_saturday_of_a_range_but_the_half_day_gives_half_a_day_back(self):
		self.allocate(20)
		# 2027-02-01 (Monday) to 2027-02-14 (Sunday): Saturdays 6 and 13; filing names the 6th as the half day.
		leave = frappe._dict(
			employee=self.employee,
			from_date=date(2027, 2, 1),
			to_date=date(2027, 2, 14),
			half_day=1,
			half_day_date=date(2027, 2, 6),
		)
		self.assertEqual(leave_ledger.leave_credit(leave), 0.5)
		leave.half_day_date = date(2027, 2, 2)  # a half day on a weekday: both Saturdays are whole in hrms
		self.assertEqual(leave_ledger.leave_credit(leave), 1.0)

	def test_a_posted_leave_gets_its_credit_and_loses_it_when_cancelled(self):
		allocation = self.allocate(20)
		days = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2027-02-01",
				"to_date": "2027-02-14",
				"half_day": 1,
				"half_day_date": "2027-02-06",
				"custom_request_type": rules.OVER_3_DAYS,
				"custom_session": rules.MORNING,
				"company": fake.COMPANY,
				"status": "Approved",
			}
		).insert(ignore_permissions=True)
		# Posted straight to the database: the approval chain and the ledger of hrms are not what is tested here.
		frappe.db.set_value("Leave Application", days.name, {"docstatus": 1, "status": "Approved"})
		leave_ledger.sync(self.employee)
		key = f"{leave_ledger.MARK}:{leave_ledger.SATURDAY}:{days.name}:{allocation}"
		row = frappe.db.get_value(
			"Leave Ledger Entry",
			{"transaction_name": key, "docstatus": 1},
			["leaves", "from_date"],
			as_dict=True,
		)
		self.assertEqual(flt(row.leaves), 0.5)  # the 13th
		leave_ledger.sync(self.employee)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 1)
		frappe.db.set_value("Leave Application", days.name, "docstatus", 2)
		leave_ledger.sync(self.employee)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 0)

	def test_a_row_carries_the_company_of_the_employee_and_a_duplicate_of_a_key_is_removed(self):
		self.allocate(10)
		request = self.request("2027-02-01")
		key = f"{leave_ledger.MARK}:{leave_ledger.LATE}:{request}"
		row = frappe.get_doc("Leave Ledger Entry", {"transaction_name": key})
		self.assertEqual(row.company, fake.COMPANY)
		twin = frappe.copy_doc(row)  # what two runs at once would leave
		twin.flags.ignore_links = True
		twin.docstatus = 1
		twin.insert(ignore_permissions=True)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 2)
		leave_ledger.sync(self.employee)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 1)
		self.assertAlmostEqual(self.balance(), 9.75, places=3)
