"""The 2027 leave opening (`leave_opening`) on made-up employees and a made-up Base dump: no real person or record. Each
test is rolled back to a savepoint."""

import tempfile
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, getdate
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

from vet_hrm import lark_fields as F
from vet_hrm import lark_map, leave_ledger, leave_opening
from vet_hrm import leave_rules as L
from vet_hrm.lark_import import KEY
from vet_hrm.requests import leave_types as masters
from vet_hrm.requests.rules import ANNUAL_LEAVE
from vet_hrm.tests import fake_lark_dump
from vet_hrm.tests import fake_requests as fake

YEAR = 2027


def _row(record: str, lark_employee: str, **fields) -> dict:
	return {
		"record_id": record,
		"fields": {"NV-ID": [lark_employee], "1F_Thời gian tạo": "2026-01-02 08:00:00", **fields},
	}


class TestLeaveOpening(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()
		masters.install()

		def employee(first_name: str, joined: str, lark_id: str | None) -> str:
			key = lark_map.legacy_key(F.EMPLOYEES, lark_id) if lark_id else None
			return fake.make_employee(first_name, date_of_joining=joined, **{KEY: key})

		cls.senior = employee("Opening Senior", "2020-06-01", "recOpenSenior")  # 4.5 carried + 1 seniority
		cls.joiner = employee("Opening Joiner", "2026-07-01", "recOpenJoiner")  # archive 3 wins over live 5
		cls.negative = employee("Opening Negative", "2025-03-01", "recOpenNegative")  # -2: nothing to open
		cls.veteran = employee("Opening Veteran", "2015-03-01", None)  # no Base row, 2 seniority days
		cls.by_hr = employee("Opening By HR", "2020-06-01", "recOpenByHr")
		cls.leaver = employee("Opening Leaver", "2020-06-01", "recOpenLeaver")
		frappe.db.set_value("Employee", cls.leaver, {"status": "Left", "relieving_date": "2026-11-30"})
		cls.mine = {cls.senior, cls.joiner, cls.negative, cls.veteran, cls.by_hr, cls.leaver}

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("leave_opening_test")
		self.addCleanup(frappe.db.rollback, save_point="leave_opening_test")
		self.folder = Path(tempfile.mkdtemp())
		self.today = mock.patch.object(leave_opening, "_today", return_value=date(2027, 1, 5))
		self.today.start()
		self.addCleanup(self.today.stop)

	def dump(self, senior_balance: float = 4.5, **extra_rows) -> str:
		rows = [
			_row("recOpenLvSenior", "recOpenSenior", **{L.BALANCE: senior_balance}),
			_row("recOpenLvJoiner", "recOpenJoiner", **{L.ARCHIVED: 3, L.BALANCE: 5}),
			_row("recOpenLvNegative", "recOpenNegative", **{L.BALANCE: -2}),
			_row("recOpenLvByHr", "recOpenByHr", **{L.BALANCE: 6}),
			_row("recOpenLvLeaver", "recOpenLeaver", **{L.BALANCE: 7}),
			*extra_rows.values(),
		]
		now = datetime.now(lark_map.TZ).isoformat()
		tables = {**fake_lark_dump.TABLES, F.LEAVE: rows}
		return str(fake_lark_dump.write_dump(self.folder, tables, dumped_at=now))

	def run_opening(self, dump_dir: str, apply: bool = False) -> dict:
		report = leave_opening.run(
			year=YEAR, dump_dir=dump_dir, apply=int(apply), confirm=frappe.local.site if apply else None
		)
		# Active employees of other tests may share the site: only these made-up ones are checked.
		self.assertEqual([e for e in report["errors"] if e["employee"] in self.mine], [])
		return report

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

	def carry_rows(self, allocation: str) -> list:
		return frappe.get_all(
			"Leave Ledger Entry",
			filters={"transaction_name": allocation, "is_carry_forward": 1, "docstatus": 1},
			fields=["leaves", "to_date"],
		)

	def hr_allocation(self) -> str:
		return (
			frappe.get_doc(
				{
					"doctype": "Leave Allocation",
					"employee": self.by_hr,
					"leave_type": ANNUAL_LEAVE,
					"from_date": "2027-01-01",
					"to_date": "2027-12-31",
					"new_leaves_allocated": 3,
					"docstatus": 1,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def test_a_dry_run_writes_nothing_and_plans_each_employee(self):
		counted = ("Leave Allocation", "Leave Ledger Entry", "Leave Period")
		before = {doctype: frappe.db.count(doctype) for doctype in counted}
		leave_type = frappe.db.get_value("Leave Type", ANNUAL_LEAVE, "modified")

		report = self.run_opening(self.dump())

		self.assertEqual({doctype: frappe.db.count(doctype) for doctype in counted}, before)
		self.assertEqual(frappe.db.get_value("Leave Type", ANNUAL_LEAVE, "modified"), leave_type)
		self.assertEqual(report["mode"], "dry-run")
		self.assertIn("confirm must be the site name", report["apply_problems"])
		for employee in (self.senior, self.joiner, self.veteran, self.by_hr):
			self.assertIn(employee, report["create"])
		self.assertNotIn(self.leaver, report["create"])
		self.assertIn(self.negative, report["skipped"]["nothing_to_open"])
		self.assertIn(self.negative, report["negative_carried"]["employees"])
		self.assertIn(self.veteran, report["no_previous_row"])
		self.assertIn("recOpenLvLeaver", report["lark_rows_not_opened"])
		self.assertEqual(report["leave_type_changes"].get("expire_carry_forwarded_leaves_after_days", 90), 90)
		text = frappe.as_json(report)
		for employee in self.mine:  # ids only, never a name
			name = frappe.db.get_value("Employee", employee, "employee_name")
			if name not in employee:
				self.assertNotIn(name, text)

	def test_an_employee_without_annual_leave_is_not_opened(self):
		frappe.db.set_value(
			"Employee", {"name": ["in", [self.senior, self.negative]]}, "custom_no_annual_leave", 1
		)
		report = self.run_opening(self.dump(), apply=True)
		for employee in (self.senior, self.negative):
			self.assertIn(employee, report["skipped"]["no_annual_leave"])
			self.assertIsNone(self.allocation(employee))
			self.assertNotIn(employee, leave_ledger.negative_employees(YEAR))
		self.assertNotIn("recOpenLvSenior", report["lark_rows_not_opened"])
		self.assertIsNotNone(self.allocation(self.veteran))

	def test_someone_relieved_before_the_year_gets_nothing_while_the_status_is_still_active(self):
		dump_dir = self.dump()
		before = self.run_opening(dump_dir)
		# The veteran keeps no relieving date.
		for employee, day in (
			(self.senior, "2026-12-31"),
			(self.negative, "2026-12-30"),
			(self.joiner, "2027-01-01"),
			(self.by_hr, "2027-06-30"),
		):
			frappe.db.set_value("Employee", employee, "relieving_date", day)

		preview = self.run_opening(dump_dir)
		self.assertEqual(preview["seniority_days"], before["seniority_days"] - 1)
		self.assertAlmostEqual(preview["carry_days"]["total"], before["carry_days"]["total"] - 4.5)
		self.assertAlmostEqual(preview["negative_carried"]["days"], before["negative_carried"]["days"] - 2)

		report = self.run_opening(dump_dir, apply=True)
		for employee in (self.senior, self.negative):
			self.assertIn(employee, report["skipped"]["relieved_before_year"])
			self.assertNotIn(employee, report["create"])
			self.assertNotIn(employee, report["negative_carried"]["employees"])
			self.assertNotIn(employee, leave_ledger.negative_employees(YEAR))
			self.assertIsNone(self.allocation(employee))
		for employee in (self.joiner, self.by_hr, self.veteran):
			self.assertNotIn(employee, report["skipped"]["relieved_before_year"])
			self.assertIsNotNone(self.allocation(employee))
		self.assertNotIn("recOpenLvSenior", report["lark_rows_not_opened"])

	def test_an_allocation_a_leaver_already_holds_is_not_touched(self):
		self.run_opening(self.dump(), apply=True)
		frappe.db.set_value("Employee", self.senior, "relieving_date", "2026-12-31")

		report = self.run_opening(self.dump(senior_balance=6), apply=True)

		self.assertIn(self.senior, report["skipped"]["relieved_before_year"])
		self.assertNotIn(self.senior, report["update_carry"])
		self.assertEqual(flt(self.allocation(self.senior).unused_leaves), 4.5)

	def test_an_apply_needs_the_site_name(self):
		with self.assertRaises(frappe.ValidationError):
			leave_opening.run(year=YEAR, dump_dir=self.dump(), apply=1, confirm="another-site")
		self.assertIsNone(self.allocation(self.senior))

	def last_year_allocation(self, employee: str, days: float) -> None:
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"new_leaves_allocated": days,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)

	def test_the_erp_source_carries_the_erp_closing_balance_and_needs_no_dump(self):
		self.last_year_allocation(self.senior, 8)  # the Base's 4.5 is not what carries here
		with self.assertRaises(ValueError):
			leave_opening.run(year=YEAR, source="somewhere")
		with self.assertRaises(ValueError):
			leave_opening.run(year=YEAR)  # the Base source needs its dump

		dry = leave_opening.run(year=YEAR, source="erp")
		self.assertEqual((dry["source"], dry["dumped_at"], dry["lark_rows_not_opened"]), ("erp", None, []))
		self.assertIn(self.senior, dry["create"])
		self.assertIn(self.veteran, dry["no_previous_row"])  # no 2026 allocation: nothing to carry
		self.assertIsNone(self.allocation(self.senior))

		report = leave_opening.run(year=YEAR, source="erp", apply=1, confirm=frappe.local.site)
		self.assertEqual([e for e in report["errors"] if e["employee"] in self.mine], [])
		senior = self.allocation(self.senior)
		self.assertEqual(
			(flt(senior.unused_leaves), flt(senior.new_leaves_allocated), flt(senior.total_leaves_allocated)),
			(8.0, 1.0, 9.0),
		)
		self.assertEqual(
			[(flt(r.leaves), getdate(r.to_date)) for r in self.carry_rows(senior.name)],
			[(8.0, getdate("2027-03-31"))],
		)
		again = leave_opening.run(year=YEAR, source="erp", apply=1, confirm=frappe.local.site)
		self.assertIn(self.senior, again["unchanged"])

	def test_compare_lists_the_employees_whose_closing_balances_differ(self):
		self.last_year_allocation(self.senior, 8)  # the Base says 4.5
		self.last_year_allocation(self.by_hr, 6)  # the Base says 6
		before = {doctype: frappe.db.count(doctype) for doctype in ("Leave Allocation", "Leave Ledger Entry")}

		report = leave_opening.compare(year=YEAR, dump_dir=self.dump())

		self.assertEqual(
			before,
			{doctype: frappe.db.count(doctype) for doctype in ("Leave Allocation", "Leave Ledger Entry")},
		)
		self.assertIn(self.senior, report["differ_by_size"]["over 3"])
		self.assertNotIn(self.by_hr, [e for ids in report["differ_by_size"].values() for e in ids])
		self.assertIn(self.joiner, report["no_erp_allocation"])  # the Base has its row, ERP no allocation
		self.assertIn(self.veteran, report["no_lark_balance"])
		self.assertGreaterEqual(report["counts"]["erp_higher"], 1)
		self.assertGreaterEqual(report["counts"]["equal"], 1)
		with self.assertRaises(ValueError):
			leave_opening.compare(year=YEAR)

	def test_an_apply_opens_the_year_with_the_base_balance_carried_until_31_march(self):
		hr = self.hr_allocation()
		# ERP's own 2026 allocation says 8 days left: the Base's 4.5 is what carries.
		last_year = (
			frappe.get_doc(
				{
					"doctype": "Leave Allocation",
					"employee": self.senior,
					"leave_type": ANNUAL_LEAVE,
					"from_date": "2026-01-01",
					"to_date": "2026-12-31",
					"new_leaves_allocated": 8,
					"docstatus": 1,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
		report = self.run_opening(self.dump(), apply=True)

		senior = self.allocation(self.senior)
		self.assertEqual(
			(flt(senior.unused_leaves), flt(senior.new_leaves_allocated), flt(senior.total_leaves_allocated)),
			(4.5, 1.0, 5.5),
		)
		self.assertTrue(senior.carry_forward)
		self.assertTrue(senior.leave_period)
		self.assertEqual(
			[(flt(r.leaves), getdate(r.to_date)) for r in self.carry_rows(senior.name)],
			[(4.5, getdate("2027-03-31"))],
		)
		self.assertEqual(
			frappe.db.get_value("Leave Allocation", last_year, ["expired", "carry_forwarded_leaves_count"]),
			(1, 4.5),
		)
		joiner = self.allocation(self.joiner)
		self.assertEqual((flt(joiner.unused_leaves), flt(joiner.new_leaves_allocated)), (3.0, 0.0))
		veteran = self.allocation(self.veteran)
		self.assertEqual((flt(veteran.unused_leaves), flt(veteran.new_leaves_allocated)), (0.0, 2.0))
		self.assertEqual(self.carry_rows(veteran.name), [])
		self.assertIsNone(self.allocation(self.negative))
		# Its two negative days are a ledger row of the year, which hrms counts: the balance starts at -2, and a second
		# apply writes nothing new.
		self.assertEqual(leave_ledger.negative_year(self.negative, YEAR), 2.0)
		self.assertEqual(flt(get_leave_balance_on(self.negative, ANNUAL_LEAVE, "2027-02-01")), -2.0)
		self.run_opening(self.dump(), apply=True)
		self.assertEqual(leave_ledger.negative_year(self.negative, YEAR), 2.0)
		self.assertIsNone(self.allocation(self.leaver))
		# HR's own allocation of the year is left as it is.
		self.assertIn(self.by_hr, report["skipped"]["allocation_of_hr"])
		self.assertEqual(self.allocation(self.by_hr).name, hr)
		self.assertEqual(
			frappe.db.get_value("Leave Type", ANNUAL_LEAVE, "expire_carry_forwarded_leaves_after_days"), 90
		)

	def test_a_second_apply_creates_nothing(self):
		dump = self.dump()
		self.run_opening(dump, apply=True)
		allocations = frappe.db.count("Leave Allocation")
		ledger = frappe.db.count("Leave Ledger Entry")

		report = self.run_opening(dump, apply=True)

		self.assertFalse(self.mine & set(report["create"]))
		self.assertFalse(self.mine & set(report["update_carry"]))
		self.assertTrue({self.senior, self.joiner, self.veteran} <= set(report["unchanged"]))
		self.assertEqual(frappe.db.count("Leave Allocation"), allocations)
		self.assertEqual(frappe.db.count("Leave Ledger Entry"), ledger)

	def test_a_changed_base_balance_sets_the_carried_days_again(self):
		self.run_opening(self.dump(), apply=True)
		allocations = frappe.db.count("Leave Allocation")

		report = self.run_opening(self.dump(senior_balance=6), apply=True)

		self.assertEqual(self.mine & set(report["update_carry"]), {self.senior})
		self.assertEqual(frappe.db.count("Leave Allocation"), allocations)
		senior = self.allocation(self.senior)
		self.assertEqual((flt(senior.unused_leaves), flt(senior.total_leaves_allocated)), (6.0, 7.0))
		self.assertEqual([flt(r.leaves) for r in self.carry_rows(senior.name)], [6.0])
		self.assertTrue(
			frappe.db.exists(
				"Comment", {"reference_doctype": "Leave Allocation", "reference_name": senior.name}
			)
		)

	def test_carried_days_reach_an_allocation_that_opened_without_any(self):
		frappe.db.set_value(
			"Employee",
			self.veteran,
			KEY,
			lark_map.legacy_key(F.EMPLOYEES, "recOpenVeteran"),
			update_modified=False,
		)
		self.run_opening(self.dump(), apply=True)  # no Base row yet: seniority only

		later = self.dump(veteran=_row("recOpenLvVeteran", "recOpenVeteran", **{L.BALANCE: 1.5}))
		report = self.run_opening(later, apply=True)

		self.assertIn(self.veteran, report["update_carry"])
		veteran = self.allocation(self.veteran)
		self.assertEqual((flt(veteran.unused_leaves), flt(veteran.total_leaves_allocated)), (1.5, 3.5))
		self.assertTrue(veteran.carry_forward)
		self.assertEqual(
			[(flt(r.leaves), getdate(r.to_date)) for r in self.carry_rows(veteran.name)],
			[(1.5, getdate("2027-03-31"))],
		)

	def test_carried_days_are_left_alone_after_31_march(self):
		self.run_opening(self.dump(), apply=True)
		self.today.stop()
		with mock.patch.object(leave_opening, "_today", return_value=date(2027, 4, 1)):
			report = self.run_opening(self.dump(senior_balance=6), apply=True)
		self.today.start()

		self.assertIn(self.senior, report["skipped"]["carry_expired"])
		self.assertEqual(flt(self.allocation(self.senior).unused_leaves), 4.5)
