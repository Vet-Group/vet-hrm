"""Rolling payroll to a later verified rule period (`period_rollover`) on a made-up company and made-up people, and the
guard that refuses a slip computed on another period's structure."""

import json
import random
from datetime import date
from unittest.mock import patch

import frappe
from frappe.model.document import Document
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from vet_hrm import access, lark_import, lark_pay_import, period_rollover, vn_payroll
from vet_hrm.errors import VetHrmError
from vet_hrm.patches import payroll_structure
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests.test_payroll_structure import COMPANY, END, START, ensure_company

FEB, FEB_END, MAR_END = date(2027, 2, 1), date(2027, 2, 28), date(2027, 3, 31)
SSA = "Salary Structure Assignment"
KEY = lark_pay_import.KEY
REGION = 1  # the made-up people work in region I, as in the structure tests
SECRET = "SECRET-VALUE-4711"  # what an exception message could quote: it must never leave the run


def _policies() -> tuple:
	return (
		vn_payroll.policy(START, END, (REGION,)),
		vn_payroll.policy(FEB, MAR_END, (REGION,)),
	)


class TestPeriodRollover(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		for patcher in (
			patch.dict(frappe.conf, {"vet_hrm_payroll_companies": [COMPANY]}),
			patch.object(vn_payroll, "VERIFIED_POLICIES", _policies()),
			patch.object(access, "clean_on", lambda: nowdate()),
			# An apply commits inside the lock; the test's savepoint must stay.
			patch.object(lark_import, "_commit"),
		):
			patcher.start()
			cls.addClassCleanup(patcher.stop)
		cls.january = dict(
			zip(
				vn_payroll.STRUCTURES,
				payroll_structure.make_structures(COMPANY, START, region=REGION),
				strict=True,
			)
		)

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("period_rollover_test")
		self.addCleanup(frappe.db.rollback, save_point="period_rollover_test")
		self.rng = random.Random(7)
		self.cost_center = frappe.db.get_value("Company", COMPANY, "cost_center")
		# People a site holds already count too: every test reads the counts as a change from this.
		self.baseline = self._roll()

	def _person(
		self, regime: str = "progressive", rows: tuple = (), left: date | None = None, no_row: bool = False
	) -> frappe._dict:
		"""An employee with a January salary row, and `rows`: `(from_date, lark key)` of further rows on January's
		structure. With `left` the status is Left from that day; with `no_row` there is no salary row at all."""
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "Rollover Test",
				"employee_number": f"VHPT-R-{frappe.generate_hash(length=8)}",
				"gender": "Female",
				"date_of_birth": date(1990, 1, 1),
				"date_of_joining": date(2026, 1, 5),
				"company": COMPANY,
				"status": "Left" if left else "Active",
				"relieving_date": left,
			}
		).insert(ignore_permissions=True)
		pay = fake.assignment(self.rng)
		for from_date, key in () if no_row else ((START, None), *rows):
			frappe.get_doc(
				{
					"doctype": SSA,
					"employee": employee.name,
					"salary_structure": self.january[regime],
					"company": COMPANY,
					"currency": "VND",
					"from_date": from_date,
					KEY: key,
					**pay,
					"payroll_cost_centers": [{"cost_center": self.cost_center, "percentage": 100}],
					"docstatus": 1,
				}
			).insert(ignore_permissions=True)
		return frappe._dict(employee=employee.name, pay=pay, regime=regime)

	def _roll(self, apply: int = 0, confirm: str | None = None, start: str = "2027-02-01") -> dict:
		return period_rollover.run(COMPANY, start, apply=apply, confirm=confirm, region=REGION)

	def _change(self, report: dict) -> tuple:
		"""What a report adds to the baseline: carried over, repointed, skipped for a slip since the row's start."""
		skipped = len(report["skipped"].get("slip_since_start", ())) - len(
			self.baseline["skipped"].get("slip_since_start", ())
		)
		return (
			report["carried_over"] - self.baseline["carried_over"],
			report["repointed"] - self.baseline["repointed"],
			skipped,
		)

	def _rows(self, employee: str, **filters) -> list:
		return frappe.get_all(
			SSA,
			{"employee": employee, **filters},
			["name", "from_date", "salary_structure", "docstatus", KEY, *period_rollover.COPIED],
			order_by="from_date, creation",
		)

	def test_a_february_slip_on_the_january_structure_is_refused(self):
		person = self._person()
		february = dict(
			zip(
				vn_payroll.STRUCTURES,
				payroll_structure.make_structures(COMPANY, FEB, region=REGION),
				strict=True,
			)
		)
		stale = frappe.get_doc("Salary Structure", self.january["progressive"])
		with self.assertRaisesRegex(vn_payroll.UnverifiedPayrollPolicy, "does not match the reviewed policy"):
			payroll_structure.check_structure(stale, FEB_END, REGION, COMPANY)
		with self.assertRaises(vn_payroll.UnverifiedPayrollPolicy):
			payroll_structure.check_structure(stale, MAR_END, REGION, COMPANY)
		fresh = frappe.get_doc("Salary Structure", february["progressive"])
		for day in (FEB, FEB_END, date(2027, 3, 1), MAR_END):
			payroll_structure.check_structure(fresh, day, REGION, COMPANY)
		slip = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"employee": person.employee,
				"company": COMPANY,
				"salary_structure": self.january["progressive"],
				"currency": "VND",
				"exchange_rate": 1,
				"payroll_frequency": "Monthly",
				"start_date": FEB,
				"end_date": FEB_END,
				"posting_date": FEB_END,
				"custom_vn_payroll_region": REGION,
				**fake.days(self.rng),
			}
		)
		before = frappe.db.count("Salary Slip")
		with self.assertRaisesRegex(frappe.ValidationError, "does not match the reviewed policy"):
			slip.insert()
		self.assertEqual(frappe.db.count("Salary Slip"), before)

	def test_a_dry_run_counts_and_writes_nothing_and_prints_no_amount(self):
		first, second = self._person(), self._person("flat10")
		before = frappe.db.count(SSA)
		report = self._roll()
		self.assertEqual(report["mode"], "dry-run")
		self.assertEqual(self._change(report), (2, 0, 0))
		self.assertEqual(frappe.db.count(SSA), before)
		text = json.dumps(report)
		for person in (first, second):
			self.assertNotIn(str(person.pay["base"]), text)
		self.assertIn("confirm must be the site name", report["apply_problems"])

	def test_an_apply_is_refused_without_the_confirmation_or_the_scope(self):
		self._person()
		before = frappe.db.count(SSA)
		with self.assertRaises(frappe.ValidationError):
			self._roll(apply=1)
		with self.assertRaises(frappe.ValidationError):
			self._roll(apply=1, confirm="another.site")
		with patch.dict(frappe.conf, {"vet_hrm_payroll_companies": []}):
			with self.assertRaises(frappe.ValidationError):
				self._roll(apply=1, confirm=frappe.local.site)
		with patch.object(access, "clean_on", lambda: None):
			with self.assertRaises(frappe.ValidationError):
				self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(frappe.db.count(SSA), before)

	def test_an_apply_is_refused_unless_apply_is_the_whole_number_one(self):
		self._person()
		before = frappe.db.count(SSA)
		for apply in (2, -1, 1.0, True, "1", "yes", None):
			with self.subTest(apply=apply), self.assertRaises(frappe.ValidationError):
				self._roll(apply=apply, confirm=frappe.local.site)
		for region in (2.0, True, "1"):
			with self.subTest(region=region), self.assertRaises(frappe.ValidationError):
				period_rollover.run(COMPANY, "2027-02-01", apply=1, confirm=frappe.local.site, region=region)
		self.assertEqual(frappe.db.count(SSA), before)

	def test_confirm_must_be_the_site_name_itself(self):
		site = frappe.local.site
		for confirm in (None, "", f"{site} ", site.upper(), "another.site", 1, [site], site.encode()):
			with self.subTest(confirm=confirm):
				self.assertIn("confirm must be the site name", period_rollover._problems(COMPANY, confirm))
				with self.assertRaises(frappe.ValidationError):
					self._roll(apply=1, confirm=confirm)
		self.assertNotIn("confirm must be the site name", period_rollover._problems(COMPANY, site))

	def test_the_site_flag_must_be_exactly_one(self):
		flag, message = lark_pay_import.FLAG, f"site config {lark_pay_import.FLAG} is not set to 1"
		with patch.object(frappe, "in_test", False):
			for value in (None, 0, 2, -1, 1.0, True, "1", "true", [1]):
				with self.subTest(value=value), patch.dict(frappe.conf, {flag: value}):
					self.assertIn(message, period_rollover._problems(COMPANY, frappe.local.site))
			with patch.dict(frappe.conf, {flag: 1}):
				self.assertNotIn(message, period_rollover._problems(COMPANY, frappe.local.site))

	def test_a_period_that_is_not_a_later_verified_one_is_refused(self):
		self._person()
		before = frappe.db.count(SSA)
		for start in ("2027-01-01", "2027-03-01", "2027-04-01", "2028-01-01"):
			with self.subTest(start=start), self.assertRaises(frappe.ValidationError):
				self._roll(apply=1, confirm=frappe.local.site, start=start)
		self.assertEqual(frappe.db.count(SSA), before)

	def test_an_apply_carries_the_pay_values_over_once(self):
		people = [self._person(), self._person("flat10")]
		report = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(report["mode"], "apply")
		self.assertEqual(self._change(report), (2, 0, 0))
		for person in people:
			january, february = self._rows(person.employee, docstatus=1)
			self.assertEqual(january.from_date, START)
			self.assertEqual(january.salary_structure, self.january[person.regime])
			self.assertEqual(february.from_date, FEB)
			self.assertEqual(
				february.salary_structure, vn_payroll.structure_name(person.regime, FEB, "VHPT", REGION)
			)
			self.assertTrue(
				frappe.db.exists("Salary Structure", {"name": february.salary_structure, "docstatus": 1})
			)
			for field in period_rollover.COPIED:
				self.assertEqual(february[field], january[field], field)
			self.assertEqual(february[KEY], f"{lark_pay_import.CARRY_PREFIX}{FEB}:{person.employee}")
			self.assertEqual(
				period_rollover._centers(february.name),
				[{"cost_center": self.cost_center, "percentage": 100}],
			)
		before = frappe.db.count(SSA)
		again = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual((again["carried_over"], again["repointed"], again["refreshed"]), (0, 0, 0))
		self.assertEqual(frappe.db.count(SSA), before)

	def test_a_lark_row_inside_the_period_is_made_again_on_the_period_structure(self):
		person = self._person(rows=((date(2027, 2, 15), "test:rollover:row"),))
		report = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(self._change(report), (1, 1, 0))
		live = self._rows(person.employee, docstatus=1)
		self.assertEqual([row.from_date for row in live], [START, FEB, date(2027, 2, 15)])
		february = vn_payroll.structure_name(person.regime, FEB, "VHPT", REGION)
		self.assertEqual([row.salary_structure for row in live[1:]], [february, february])
		carried = f"{lark_pay_import.CARRY_PREFIX}{FEB}:{person.employee}"
		self.assertEqual([row[KEY] for row in live], [None, carried, "test:rollover:row"])
		(cancelled,) = self._rows(person.employee, docstatus=2)
		self.assertIsNone(cancelled[KEY])
		(comment,) = frappe.get_all(
			"Comment",
			{"reference_doctype": SSA, "reference_name": cancelled.name, "comment_type": "Info"},
			pluck="content",
		)
		self.assertIn("Key test:rollover:row cleared", comment)
		again = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual((again["carried_over"], again["repointed"]), (0, 0))

	def test_a_row_with_a_slip_since_its_start_stays_and_is_listed(self):
		person = self._person(rows=((date(2027, 2, 15), "test:rollover:slip"),))
		with patch.object(
			lark_pay_import, "_slip_since", lambda employee, from_date: employee == person.employee
		):
			report = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(self._change(report)[:2], (1, 0))
		self.assertIn(person.employee, report["skipped"]["slip_since_start"])
		self.assertEqual(len(self._rows(person.employee, docstatus=2)), 0)

	def test_a_slip_made_after_the_plan_keeps_its_assignment(self):
		refreshed = self._person()
		self._roll(apply=1, confirm=frappe.local.site)
		january = self._rows(refreshed.employee, docstatus=1)[0]
		frappe.db.set_value(SSA, january.name, "base", january.base + 1000)
		repointed = self._person(rows=((date(2027, 2, 15), "test:rollover:late"),))
		held = {
			repointed.employee,
			refreshed.employee,
		}  # no slip when the plan is made, one by the time of the write
		with patch.object(period_rollover, "_slip_locked", lambda employee, from_date: employee in held):
			report = self._roll(apply=1, confirm=frappe.local.site)
		for person in (repointed, refreshed):
			self.assertIn(person.employee, report["skipped"]["slip_since_start"])
			self.assertEqual(len(self._rows(person.employee, docstatus=2)), 0)
		self.assertNotEqual(self._rows(refreshed.employee, docstatus=1)[1].base, january.base + 1000)

	def test_a_failed_write_rolls_back_the_whole_apply_and_names_no_value(self):
		self._person()
		self._person("flat10")
		before = frappe.db.count(SSA)
		made, make = [], period_rollover._make

		def failing(employee, *args, **kwargs):
			made.append(employee)
			if len(made) == 2:
				raise ValueError(f"database refused {SECRET}")
			return make(employee, *args, **kwargs)

		with patch.object(period_rollover, "_make", failing), self.assertRaises(VetHrmError) as raised:
			self._roll(apply=1, confirm=frappe.local.site)
		message = str(raised.exception)
		self.assertEqual(message, f"ValueError on {SSA} {made[1]}")
		self.assertIsNone(raised.exception.__cause__)
		self.assertTrue(
			raised.exception.__suppress_context__
		)  # `from None`: the traceback does not print the original
		self.assertEqual(frappe.local.message_log, [])
		self.assertEqual(frappe.db.count(SSA), before)  # what the first write made went with it
		self.assertEqual(self._roll()["carried_over"], self.baseline["carried_over"] + 2)

	def test_a_failed_structure_write_is_named_by_its_class_only(self):
		self._person()
		before = frappe.db.count(SSA)
		with (
			patch.object(period_rollover, "make_structures", side_effect=ValueError(SECRET)),
			self.assertRaises(VetHrmError) as raised,
		):
			self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(str(raised.exception), "ValueError on Salary Structure")
		self.assertEqual(frappe.db.count(SSA), before)

	def test_the_run_cancels_with_the_insert_permissions_and_sends_no_mail(self):
		self._person(rows=((date(2027, 2, 15), "test:rollover:mail"),))
		flags, cancel = [], Document.cancel

		def spy_cancel(doc):
			flags.append((doc.flags.ignore_permissions, frappe.flags.get("mute_emails")))
			return cancel(doc)

		before = frappe.flags.get("mute_emails")
		frappe.flags.mute_emails = False
		self.addCleanup(frappe.flags.update, {"mute_emails": before})
		with patch.object(Document, "cancel", spy_cancel):
			self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(set(flags), {(True, True)})
		self.assertFalse(frappe.flags.mute_emails)

	def test_a_carry_over_follows_its_source_row_until_a_slip_exists(self):
		person = self._person()
		self._roll(apply=1, confirm=frappe.local.site)
		january, february = self._rows(person.employee, docstatus=1)
		frappe.db.set_value(SSA, january.name, "base", january.base + 1000)
		dry = self._roll()
		self.assertEqual(dry["refreshed"], 1)
		self.assertEqual(self._rows(person.employee, docstatus=1)[1].base, february.base)
		with patch.object(
			lark_pay_import, "_slip_since", lambda employee, from_date: employee == person.employee
		):
			held = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(held["refreshed"], 0)
		self.assertIn(person.employee, held["skipped"]["slip_since_start"])
		self.assertEqual(self._rows(person.employee, docstatus=1)[1].base, february.base)
		report = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual((report["refreshed"], report["carried_over"]), (1, 0))
		live = self._rows(person.employee, docstatus=1)
		self.assertEqual(live[1].base, january.base + 1000)
		self.assertEqual(live[1][KEY], february[KEY])
		self.assertEqual(len(self._rows(person.employee, docstatus=2)), 1)
		self.assertEqual(self._roll(apply=1, confirm=frappe.local.site)["refreshed"], 0)

	def test_who_is_rolled_follows_the_payroll_run(self):
		leaving = self._person(left=date(2027, 2, 20))
		gone = self._person(left=date(2027, 1, 20))
		bare = self._person(no_row=True)
		report = self._roll(apply=1, confirm=frappe.local.site)
		self.assertEqual(
			len(self._rows(leaving.employee, docstatus=1)), 2
		)  # a leaver of the period keeps a slip
		self.assertEqual(
			len(self._rows(gone.employee, docstatus=1)), 1
		)  # one who left before it is not rolled
		self.assertIn(bare.employee, report["skipped"]["no_assignment"])
		self.assertNotIn(gone.employee, json.dumps(report["skipped"]))
