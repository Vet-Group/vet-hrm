"""The monthly accrual and the missing allocations (`leave_month`) on made-up employees: no real person or record. Each
test is rolled back to a savepoint."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt

from vet_hrm import leave_month, leave_opening
from vet_hrm.requests import leave_types as masters
from vet_hrm.requests.guards import refuse_annual_leave
from vet_hrm.requests.rules import ANNUAL_LEAVE
from vet_hrm.tests import fake_requests as fake


class TestLeaveMonth(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()
		masters.install()

		def employee(first_name: str, official: str | None, joined: str = "2025-03-01", **values) -> str:
			return fake.make_employee(
				first_name, date_of_joining=joined, final_confirmation_date=official, **values
			)

		cls.long_official = employee("Month Long", "2025-03-01")  # official since before the year
		cls.new_official = employee("Month New", "2027-03-10")  # made official in March 2027
		cls.probation = employee("Month Probation", None)
		cls.by_opening = employee("Month Opening", "2025-03-01")  # the opening made its allocation
		cls.by_hr = employee("Month HR", "2025-03-01")
		cls.leaver = employee("Month Leaver", "2025-03-01")
		frappe.db.set_value("Employee", cls.leaver, {"status": "Left", "relieving_date": "2027-02-20"})
		cls.mine = {cls.long_official, cls.new_official, cls.probation, cls.by_opening, cls.by_hr, cls.leaver}

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("leave_month_test")
		self.addCleanup(frappe.db.rollback, save_point="leave_month_test")
		for employee, month, total in (
			(self.long_official, "2027-03", 14),
			(self.new_official, "2027-03", 14),
			(self.by_opening, "2027-03", 14),
			(self.by_hr, "2027-03", 14),
			(self.leaver, "2027-02", 14),
		):
			frappe.get_doc(
				{
					"doctype": "VET Monthly Workday",
					"name": f"{employee}-{month}",
					"employee": employee,
					"month": month,
					"month_total": total,
				}
			).db_insert()

	def allocation(self, employee: str):
		name = frappe.db.get_value(
			"Leave Allocation",
			{
				"employee": employee,
				"leave_type": ANNUAL_LEAVE,
				"docstatus": 1,
				"from_date": [">=", "2027-01-01"],
			},
		)
		return frappe.get_doc("Leave Allocation", name) if name else None

	def made(self, employee: str, days: float, description: str | None) -> None:
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2027-01-01",
				"to_date": "2027-12-31",
				"new_leaves_allocated": days,
				"description": description,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)

	def run_month(self, as_of: str = "2027-03-20", apply: int = 1) -> dict:
		report = leave_month.run(as_of=as_of, apply=apply)
		self.assertEqual([e for e in report.get("errors", []) if e["employee"] in self.mine], [])
		return report

	def test_a_dry_run_writes_nothing_and_lists_who_would_be_made(self):
		before = frappe.db.count("Leave Allocation")
		report = self.run_month(apply=0)
		self.assertEqual(frappe.db.count("Leave Allocation"), before)
		self.assertEqual(report["mode"], "dry-run")
		self.assertIn(self.long_official, report["create"])
		self.assertIn(self.probation, report["not_official"])

	def test_the_missing_allocation_is_made_with_the_months_earned_and_a_second_run_changes_nothing(self):
		report = self.run_month()
		self.assertIn(self.long_official, report["create"])
		# Official since 2025: January and February, and March once it has 14 workdays.
		long_one = self.allocation(self.long_official)
		self.assertEqual((flt(long_one.new_leaves_allocated), str(long_one.from_date)), (3.0, "2027-01-01"))
		# Made official on the 10th of March: 22 days are left in it, so March earns its day (14 workdays), from that day.
		new_one = self.allocation(self.new_official)
		self.assertEqual((flt(new_one.new_leaves_allocated), str(new_one.from_date)), (1.0, "2027-03-10"))
		self.assertIsNone(self.allocation(self.probation))
		again = self.run_month()
		self.assertNotIn(self.long_official, again.get("create", []))
		self.assertEqual(flt(self.allocation(self.long_official).new_leaves_allocated), 3.0)

	def test_a_month_under_14_workdays_does_not_earn_its_day_yet(self):
		frappe.db.set_value("VET Monthly Workday", f"{self.long_official}-2027-03", "month_total", 13)
		self.run_month()
		self.assertEqual(flt(self.allocation(self.long_official).new_leaves_allocated), 2.0)
		frappe.db.set_value("VET Monthly Workday", f"{self.long_official}-2027-03", "month_total", 14)
		report = self.run_month()
		self.assertIn(self.long_official, report["update"])  # the 14th workday came: the day is added
		self.assertEqual(flt(self.allocation(self.long_official).new_leaves_allocated), 3.0)

	def test_the_allocation_of_the_opening_gets_the_months_on_top_of_its_seniority_and_keeps_its_carry(self):
		self.made(self.by_opening, 1, leave_opening.note(2027))
		self.run_month()
		self.assertEqual(flt(self.allocation(self.by_opening).new_leaves_allocated), 3.0)

	def test_an_allocation_of_hr_is_left_alone_and_listed(self):
		self.made(self.by_hr, 9, "HR's own")
		report = self.run_month()
		self.assertIn(self.by_hr, report["allocation_of_hr"])
		self.assertEqual(flt(self.allocation(self.by_hr).new_leaves_allocated), 9.0)

	def test_an_employee_without_annual_leave_gets_none_until_the_box_is_cleared(self):
		frappe.db.set_value("Employee", self.long_official, "custom_no_annual_leave", 1)
		report = self.run_month()
		self.assertIn(self.long_official, report["no_annual_leave"])
		self.assertNotIn(self.long_official, report["create"])
		self.assertIsNone(self.allocation(self.long_official))
		self.assertIsNotNone(self.allocation(self.new_official))  # the others still get theirs
		frappe.db.set_value("Employee", self.long_official, "custom_no_annual_leave", 0)
		self.assertIn(self.long_official, self.run_month()["create"])

	def test_annual_leave_by_hand_is_refused_until_the_box_is_cleared(self):
		frappe.db.set_value("Employee", self.by_hr, "custom_no_annual_leave", 1)
		with self.assertRaises(frappe.ValidationError):
			self.made(self.by_hr, 9, "HR's own")
		self.assertIsNone(self.allocation(self.by_hr))
		frappe.db.set_value("Employee", self.by_hr, "custom_no_annual_leave", 0)
		self.made(self.by_hr, 9, "HR's own")
		self.assertEqual(flt(self.allocation(self.by_hr).new_leaves_allocated), 9.0)

	def test_every_day_from_2027_needs_an_allocation_when_the_box_is_ticked(self):
		frappe.db.set_value("Employee", self.by_hr, "custom_no_annual_leave", 1)
		refuse_annual_leave(self.by_hr, "2026-12-28", "2026-12-31")  # 2026 follows Lark
		with self.assertRaises(frappe.ValidationError):
			refuse_annual_leave(self.by_hr, "2026-12-30", "2027-01-05")
		frappe.db.set_value("Employee", self.by_hr, "custom_no_annual_leave", 0)
		self.made(self.by_hr, 9, "HR's own")  # 2027-01-01 to 2027-12-31, before the mark
		frappe.db.set_value("Employee", self.by_hr, "custom_no_annual_leave", 1)
		refuse_annual_leave(self.by_hr, "2026-12-30", "2027-01-05")
		with self.assertRaises(frappe.ValidationError):
			refuse_annual_leave(self.by_hr, "2027-12-30", "2028-01-04")

	def test_ticking_the_box_later_leaves_the_days_already_given(self):
		self.run_month(as_of="2027-02-10")
		before = flt(self.allocation(self.long_official).new_leaves_allocated)
		frappe.db.set_value("Employee", self.long_official, "custom_no_annual_leave", 1)
		self.run_month()
		self.assertEqual(flt(self.allocation(self.long_official).new_leaves_allocated), before)

	def test_a_leaver_earns_to_the_month_of_the_relieving_day_and_not_after(self):
		# Relieved on 2027-02-20 with 14 workdays in February: January and February.
		self.run_month(as_of="2027-06-01")
		self.assertEqual(flt(self.allocation(self.leaver).new_leaves_allocated), 2.0)
		self.run_month(as_of="2027-09-01")
		self.assertEqual(flt(self.allocation(self.leaver).new_leaves_allocated), 2.0)

	def test_nothing_is_made_before_the_cutover(self):
		report = leave_month.run(as_of="2026-12-30")
		self.assertEqual(report["mode"], "before the cutover")
