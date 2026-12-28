"""The monthly accrual and the missing allocations (`leave_month`) on made-up employees: no real person or record. Each
test is rolled back to a savepoint."""

from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, getdate
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on
from hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry import process_expired_allocation

from vet_hrm import leave_ledger, leave_month, leave_opening
from vet_hrm.requests import leave_types as masters
from vet_hrm.requests.guards import NoAnnualLeave, annual_leave_held, refuse_annual_leave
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
		# a rollback keeps what was cached
		self.addCleanup(leave_month.clear_defaults_cache, leave_month.MARKS)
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
		# Only the opening marks a year as opened: the accrual may run before it.
		self.assertFalse(frappe.db.exists("Leave Ledger Entry", {"transaction_name": "VETHRM:OPEN:2027"}))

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
		self.night("2027-03-20")
		self.assertEqual(self.to_check(), {})  # more than was earned: nothing for HR to do
		self.assertEqual(flt(self.allocation(self.by_hr).new_leaves_allocated), 9.0)

	def test_hr_is_told_while_an_allocation_of_theirs_holds_less_than_was_earned(self):
		self.made(self.by_hr, 1, "HR's own")
		self.night("2027-03-20")
		self.assertEqual(self.to_check(), {"short_by_hr": {self.by_hr}})
		self.assertEqual(flt(self.allocation(self.by_hr).new_leaves_allocated), 1.0)
		frappe.db.set_value("Leave Allocation", self.allocation(self.by_hr).name, "new_leaves_allocated", 3)
		self.night("2027-03-21")
		self.assertEqual(self.to_check(), {})

	def test_days_hr_added_by_an_adjustment_count_for_an_allocation_of_theirs(self):
		self.made(self.by_hr, 1, "HR's own")
		self.adjust_2027("Allocate", 1, on="2027-03-18", employee=self.by_hr)
		self.night("2027-03-20")
		self.assertEqual(self.to_check(), {"short_by_hr": {self.by_hr}})
		self.adjust_2027("Allocate", 1, on="2027-03-20", employee=self.by_hr)
		self.night("2027-03-21")
		self.assertEqual(self.to_check(), {})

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

	def test_a_marked_employee_can_use_up_the_days_given_and_no_more(self):
		self.made(self.by_hr, 2.5, "HR's own")
		frappe.db.set_value("Employee", self.by_hr, "custom_no_annual_leave", 1)
		refuse_annual_leave(self.by_hr, "2027-02-02", "2027-02-03")
		with self.assertRaises(NoAnnualLeave):
			refuse_annual_leave(self.by_hr, "2027-02-02", "2027-02-04")
		refuse_annual_leave(self.by_hr, "2027-02-02", "2027-02-02", take=0.25)
		leave = frappe._dict(
			employee=self.by_hr, leave_type=ANNUAL_LEAVE, from_date="2027-02-02", to_date="2027-02-04"
		)
		with self.assertRaises(NoAnnualLeave):
			annual_leave_held(leave)
		annual_leave_held(frappe._dict(leave, half_day=1))
		annual_leave_held(frappe._dict(leave, status="Rejected"))  # an approver can still turn it down

	def test_no_days_are_added_to_the_allocation_of_a_marked_employee(self):
		self.made(self.by_hr, 5, "HR's own")
		frappe.db.set_value("Employee", self.by_hr, "custom_no_annual_leave", 1)

		def refused(write) -> None:
			frappe.db.savepoint("add_days")
			with self.assertRaises(NoAnnualLeave):
				write()
			frappe.db.rollback(save_point="add_days")

		def more() -> None:
			allocation = self.allocation(self.by_hr)
			allocation.new_leaves_allocated = 7
			allocation.save(ignore_permissions=True)

		def adjust(kind: str) -> None:
			allocation = self.allocation(self.by_hr)
			frappe.get_doc(
				{
					"doctype": "Leave Adjustment",
					"employee": self.by_hr,
					"leave_type": ANNUAL_LEAVE,
					"leave_allocation": allocation.name,
					"from_date": allocation.from_date,
					"to_date": allocation.to_date,
					"allocated_leaves": allocation.total_leaves_allocated,
					"posting_date": allocation.from_date,
					"adjustment_type": kind,
					"leaves_to_adjust": 2,
					"docstatus": 1,
				}
			).insert(ignore_permissions=True)

		refused(more)
		refused(lambda: adjust("Allocate"))
		adjust("Reduce")  # taking days away stays possible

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

	def test_someone_relieved_before_the_year_gets_no_allocation_while_the_status_is_still_active(self):
		# Seven full years on 1 January 2027 is one seniority day, which is what the run would allocate.
		frappe.db.set_value(
			"Employee", self.long_official, {"date_of_joining": "2019-06-01", "relieving_date": "2026-12-30"}
		)
		report = self.run_month()
		self.assertNotIn(self.long_official, report.get("create", []))
		self.assertIsNone(self.allocation(self.long_official))
		# Relieved on the first day of the year: still employed in it, so the seniority day is given.
		frappe.db.set_value("Employee", self.long_official, "relieving_date", "2027-01-01")
		self.run_month()
		self.assertEqual(flt(self.allocation(self.long_official).new_leaves_allocated), 1.0)

	def test_a_relieving_day_entered_late_takes_back_the_months_already_given(self):
		frappe.db.set_value("Employee", self.long_official, "date_of_joining", "2019-06-01")
		self.run_month()
		self.assertEqual(flt(self.allocation(self.long_official).new_leaves_allocated), 4.0)
		frappe.db.set_value("Employee", self.long_official, "relieving_date", "2026-12-30")
		self.assertIn(self.long_official, self.run_month()["update"])
		self.assertEqual(flt(self.allocation(self.long_official).new_leaves_allocated), 1.0)

	def workdays(self, employee: str, month: str, total: float) -> None:
		name = f"{employee}-{month}"
		if frappe.db.exists("VET Monthly Workday", name):
			return frappe.db.set_value("VET Monthly Workday", name, "month_total", total)
		values = {"doctype": "VET Monthly Workday", "name": name, "employee": employee, "month": month}
		frappe.get_doc(values | {"month_total": total}).db_insert()

	def night(self, day: str) -> None:
		"""What the scheduler queues on `day`, run at once."""
		with (
			self.freeze_time(f"{day} 01:00:00"),
			mock.patch.object(frappe, "enqueue", lambda method, **_: frappe.get_attr(method)()),
		):
			leave_month.nightly()

	def open_2028(self, failed: tuple = ()) -> dict:
		"""An apply of the opening; `failed`: who of this test it lists under `errors`."""
		with (
			self.freeze_time("2028-01-02 08:00:00"),
			mock.patch.object(leave_opening, "_today", return_value=getdate("2028-01-02")),
		):
			report = leave_opening.run(year=2028, source="erp", apply=1, confirm=frappe.local.site)
		self.assertEqual({e["employee"] for e in report["errors"]} & self.mine, set(failed))
		return report

	def to_check(self) -> dict:
		"""reason -> the people of this test the last night left to HR."""
		return {
			reason: mine for reason, ids in leave_month.to_check().items() if (mine := set(ids) & self.mine)
		}

	def given(self, employee: str, year: int = 2027, field: str = "new_leaves_allocated") -> list[float]:
		"""That field of the submitted annual allocations of the year: one number, or none."""
		filters = {"employee": employee, "leave_type": ANNUAL_LEAVE, "docstatus": 1}
		return frappe.get_all(
			"Leave Allocation", filters | {"to_date": f"{year}-12-31"}, pluck=field, order_by="name"
		)

	def closing_balance(self, employee: str) -> float:
		return flt(get_leave_balance_on(employee, ANNUAL_LEAVE, getdate("2027-12-31")))

	def test_the_14th_workday_on_31_december_gives_the_december_day_once(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		self.assertEqual(self.given(self.long_official), [11.0])
		self.workdays(self.long_official, "2027-12", 14)  # the workdays of the 31st, counted the night after
		for day in ("2028-01-01", "2028-01-02", "2028-01-20"):
			self.night(day)
			self.assertEqual(self.given(self.long_official), [12.0])
		self.assertEqual(self.closing_balance(self.long_official), 12.0)
		self.open_2028()
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [12.0])

	def test_a_late_run_gives_the_december_day_and_a_december_under_14_workdays_earns_none(self):
		self.workdays(self.long_official, "2027-12", 14)
		self.workdays(self.by_opening, "2027-12", 13.5)
		self.night("2028-02-10")
		self.assertEqual(self.given(self.long_official), [12.0])
		self.assertEqual(self.given(self.by_opening), [11.0])

	def test_the_december_day_after_hrms_closed_the_year_is_one_day_and_not_the_whole_year_again(self):
		"""hrms closes an allocation with a single ledger row by a row of minus its days, and counts that row as days not
		given when the allocation is changed later."""
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		with self.freeze_time("2028-01-01 00:30:00"):
			process_expired_allocation()
		allocation = self.allocation(self.long_official)
		self.assertEqual(allocation.expired, 1)
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-01-01")
		self.assertEqual(self.given(self.long_official), [12.0])
		self.assertEqual(self.closing_balance(self.long_official), 12.0)
		with self.freeze_time("2028-01-02 00:30:00"):
			process_expired_allocation()
		self.open_2028()
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [12.0])

	def test_someone_made_official_in_december_gets_the_only_day_of_the_year_in_january(self):
		frappe.db.set_value("Employee", self.new_official, "final_confirmation_date", "2027-12-10")
		self.workdays(self.new_official, "2027-12", 13)
		self.night("2027-12-31")
		self.assertEqual(self.given(self.new_official), [])
		self.workdays(self.new_official, "2027-12", 14)
		self.night("2028-01-01")
		self.night("2028-01-02")
		self.assertEqual(self.given(self.new_official), [1.0])
		self.open_2028()
		self.assertEqual(self.given(self.new_official, 2028, "unused_leaves"), [1.0])

	def test_a_leaver_gets_no_december_day_unless_december_was_worked(self):
		self.workdays(self.leaver, "2027-12", 14)  # relieved in February
		self.workdays(self.by_opening, "2027-12", 13)
		self.night("2027-12-31")
		frappe.db.set_value("Employee", self.by_opening, {"status": "Left", "relieving_date": "2027-12-31"})
		self.workdays(self.by_opening, "2027-12", 14)
		self.night("2028-01-01")
		self.assertEqual(self.given(self.leaver), [2.0])
		self.assertEqual(self.given(self.by_opening), [12.0])
		self.assertEqual(self.given(self.leaver, 2028) + self.given(self.by_opening, 2028), [])

	def test_a_closed_year_gets_no_day_and_the_employee_is_listed(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		self.open_2028()
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-01-03")
		self.assertEqual(self.given(self.long_official), [11.0])
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [11.0])
		report = leave_month.close_year(2027, apply=0)
		self.assertIn(self.long_official, report["year_closed"])
		self.assertNotIn(self.long_official, report.get("errors", []))

	def test_the_opening_gives_the_december_day_before_it_reads_the_balance(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		self.workdays(self.long_official, "2027-12", 14)
		report = self.open_2028()
		self.assertIn(self.long_official, report["year_before"]["update"])
		self.open_2028()
		self.assertEqual(self.given(self.long_official), [12.0])
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [12.0])

	def test_who_the_run_of_the_year_before_failed_for_is_opened_by_the_next_apply(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		self.workdays(self.long_official, "2027-12", 14)
		write = leave_month._set

		def refuse(allocation, days):
			if allocation.employee == self.long_official:
				raise frappe.ValidationError
			write(allocation, days)

		with mock.patch.object(leave_month, "_set", refuse):
			report = self.open_2028(failed=(self.long_official,))
			self.assertEqual(report["counts"]["errors"], len(report["errors"]))
			self.assertNotIn(self.long_official, report["create"])
			self.assertEqual(self.given(self.long_official, 2028), [])
			self.night("2028-01-03")
			self.assertEqual(self.to_check()["errors"], {self.long_official})
		self.night("2028-01-04")
		self.assertEqual(self.given(self.long_official), [12.0])
		self.assertEqual(self.to_check(), {"open_again": {self.long_official}})
		self.open_2028()
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [12.0])
		self.night("2028-01-05")
		self.assertEqual(self.to_check(), {})

	def test_a_first_allocation_made_after_the_opening_is_listed_until_the_opening_runs_again(self):
		frappe.db.set_value("Employee", self.new_official, "final_confirmation_date", "2027-12-10")
		self.workdays(self.new_official, "2027-12", 13)
		self.night("2027-12-31")
		self.open_2028()
		self.assertEqual(self.given(self.new_official) + self.given(self.new_official, 2028), [])
		self.workdays(self.new_official, "2027-12", 14)
		for day in ("2028-01-03", "2028-01-04"):  # each night, not only the one that made the allocation
			self.night(day)
			self.assertEqual(self.given(self.new_official), [1.0])
			self.assertEqual(self.to_check(), {"open_again": {self.new_official}})
		self.open_2028()
		self.assertEqual(self.given(self.new_official, 2028, "unused_leaves"), [1.0])
		self.night("2028-01-05")
		self.assertEqual(self.to_check(), {})

	def test_nobody_is_to_be_opened_again_before_the_opening_or_without_a_day_left(self):
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-01-01")
		self.assertEqual(self.to_check(), {})
		frappe.db.set_value("Employee", self.by_opening, "relieving_date", "2027-12-31")
		self.open_2028()  # nothing for who left with the year
		self.night("2028-01-03")
		self.assertEqual(self.to_check(), {})

	def test_the_night_leaves_a_closed_year_and_a_day_too_many_to_hr(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.workdays(self.by_opening, "2027-12", 14)
		self.night("2027-12-31")
		self.open_2028()
		self.workdays(self.long_official, "2027-12", 14)
		self.workdays(self.by_opening, "2027-12", 13)
		self.night("2028-01-03")
		self.assertEqual(
			self.to_check(), {"year_closed": {self.long_official}, "more_than_earned": {self.by_opening}}
		)
		self.night("2028-04-01")
		self.assertEqual(self.to_check(), {})

	def test_a_failed_close_of_the_old_year_does_not_stop_the_month_of_the_new_one(self):
		def failing(year):
			frappe.db.set_value("Employee", self.by_hr, "first_name", "Half done")
			raise frappe.ValidationError("the old year")

		with (
			mock.patch.object(leave_month, "close_year", failing),
			mock.patch.object(leave_month, "run", return_value={"errors": []}) as month,
			mock.patch.object(frappe, "log_error") as logged,
		):
			self.night("2028-01-03")
		month.assert_called_once_with()
		logged.assert_called_once()
		self.assertEqual(frappe.db.get_value("Employee", self.by_hr, "first_name"), "Month HR")

	def adjust_2027(
		self, kind: str, days: float, on: str = "2028-01-02", employee: str | None = None
	) -> None:
		"""A Leave Adjustment HR submits on the day `on` on the 2027 allocation of `employee` (`long_official`)."""
		employee = employee or self.long_official
		allocation = self.allocation(employee)
		with self.freeze_time(f"{on} 08:00:00"):
			frappe.get_doc(
				{
					"doctype": "Leave Adjustment",
					"employee": employee,
					"leave_type": ANNUAL_LEAVE,
					"leave_allocation": allocation.name,
					"posting_date": "2027-12-31",
					"from_date": allocation.from_date,
					"to_date": allocation.to_date,
					"allocated_leaves": allocation.total_leaves_allocated,
					"adjustment_type": kind,
					"leaves_to_adjust": days,
				}
			).submit()

	def test_a_leave_adjustment_lowers_the_old_year_and_the_night_keeps_it(self):
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-01-01")
		self.adjust_2027("Reduce", 2)
		self.night("2028-01-03")
		self.assertEqual(self.closing_balance(self.long_official), 10.0)
		self.open_2028()
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [10.0])

	def test_a_december_day_hr_added_by_hand_is_not_given_again(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		self.adjust_2027("Allocate", 1)
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-01-03")
		self.assertEqual(self.given(self.long_official), [11.0])
		self.assertEqual(self.closing_balance(self.long_official), 12.0)
		self.assertEqual(self.to_check(), {"added_by_hand": {self.long_official}})
		self.open_2028()  # carries the day of HR, and adds none
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [12.0])
		self.night("2028-01-04")
		self.assertEqual(self.given(self.long_official), [11.0])
		self.assertEqual(self.to_check(), {"added_by_hand": {self.long_official}})

	def test_days_added_earlier_in_the_year_do_not_hold_the_december_day_back(self):
		self.night("2027-06-09")
		self.adjust_2027("Allocate", 2, on="2027-06-10")
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-01-03")
		self.assertEqual(self.given(self.long_official), [12.0])
		self.assertEqual(self.closing_balance(self.long_official), 14.0)
		self.assertEqual(self.to_check(), {})

	def test_the_last_night_that_reads_the_old_year_lists_nobody_whose_days_were_carried(self):
		"""On 31 March the carried days of both years have expired by the day the balance is read."""
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2027-12-31")
		self.open_2028()
		self.night("2028-03-31")
		self.assertEqual(self.to_check(), {})

	def test_a_late_december_day_of_a_marked_person_who_ended_at_zero_is_left_to_hr(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		self.adjust_2027("Reduce", 11)
		self.open_2028()  # nothing to carry: the mark alone closes the year
		self.assertTrue(leave_ledger.opened(self.long_official, 2028))
		self.assertEqual(self.given(self.long_official, 2028), [])
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-01-03")
		self.assertEqual(self.given(self.long_official), [11.0])
		self.assertEqual(self.to_check(), {"year_closed": {self.long_official}})

	def test_a_new_year_made_again_without_the_carried_days_is_listed_until_the_opening_runs_again(self):
		self.workdays(self.long_official, "2027-12", 14)
		self.workdays(self.long_official, "2028-01", 14)
		self.night("2027-12-31")
		self.open_2028()
		self.night("2028-01-03")
		self.assertEqual(self.to_check(), {})
		frappe.get_doc("Leave Allocation", self.given(self.long_official, 2028, "name")[0]).cancel()
		for day in ("2028-01-20", "2028-01-21"):  # before the night makes it again, and after
			self.night(day)
			self.assertEqual(self.to_check(), {"open_again": {self.long_official}})
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [0.0])
		self.open_2028()
		self.assertEqual(self.given(self.long_official, 2028, "unused_leaves"), [12.0])
		self.night("2028-01-22")
		self.assertEqual(self.to_check(), {})

	def test_cancelling_every_carried_allocation_does_not_empty_the_list(self):
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2027-12-31")
		self.open_2028()
		carried = frappe.get_all(
			"Leave Allocation",
			{"description": leave_opening.note(2028), "carry_forward": 1, "docstatus": 1},
			["name", "employee", "unused_leaves"],
		)
		for row in carried:
			frappe.get_doc("Leave Allocation", row.name).cancel()
		self.night("2028-01-03")
		lost = {row.employee for row in carried if row.unused_leaves} & self.mine
		self.assertIn(self.long_official, lost)
		self.assertEqual(self.to_check(), {"open_again": lost})

	def test_after_the_new_year_no_day_of_the_old_one_is_taken_back(self):
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2027-12-31")
		self.workdays(self.long_official, "2027-12", 10)
		self.night("2028-01-05")
		self.assertEqual(self.given(self.long_official), [12.0])
		self.assertIn(self.long_official, leave_month.close_year(2027, apply=0)["more_than_earned"])

	def test_after_31_march_the_old_year_is_left_to_hr(self):
		self.workdays(self.long_official, "2027-12", 13)
		self.night("2027-12-31")
		self.workdays(self.long_official, "2027-12", 14)
		self.night("2028-04-01")
		self.assertEqual(self.given(self.long_official), [11.0])
		self.night("2028-03-31")
		self.assertEqual(self.given(self.long_official), [12.0])

	def test_nothing_is_made_before_the_cutover(self):
		report = leave_month.run(as_of="2026-12-30")
		self.assertEqual(report["mode"], "before the cutover")

	def test_a_year_given_month_by_month_closes_like_one_given_at_once(self):
		"""hrms v16 writes no closing row for an allocation with several ledger rows, which is what the monthly days
		make (its #5479 is on develop only). The days carried into the next year and its balance must not depend on it."""
		self.made(self.by_opening, 3, None)
		self.made(self.long_official, 1, None)
		leave_month._set(self.allocation(self.long_official), 2)
		leave_month._set(self.allocation(self.long_official), 3)
		people = (self.by_opening, self.long_official)
		with (
			self.freeze_time("2028-01-02 08:00:00"),
			mock.patch.object(leave_opening, "_today", return_value=getdate("2028-01-02")),
		):
			process_expired_allocation()
			report = leave_opening.run(year=2028, source="erp", apply=1, confirm=frappe.local.site)
		self.assertEqual([e for e in report["errors"] if e["employee"] in self.mine], [])
		opened = [
			frappe.get_doc(
				"Leave Allocation",
				{"employee": e, "leave_type": ANNUAL_LEAVE, "docstatus": 1, "from_date": "2028-01-01"},
			)
			for e in people
		]
		self.assertEqual([flt(one.unused_leaves) for one in opened], [3.0, 3.0])
		for day in ("2028-01-10", "2028-04-01"):  # with the carried days, and after they expired
			once, monthly = (
				get_leave_balance_on(e, ANNUAL_LEAVE, getdate(day), to_date=getdate("2028-12-31"))
				for e in people
			)
			self.assertEqual(once, monthly)
