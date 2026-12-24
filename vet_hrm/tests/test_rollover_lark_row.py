"""A real salary row of the Lark Base in a period `period_rollover` rolls to: the pay import and the rollover together,
on a made-up company with invented dumps and amounts. Run by CI only (it needs a site)."""

import copy
from datetime import date
from unittest.mock import patch

import frappe

from vet_hrm import lark_fields as F
from vet_hrm import lark_pay_import, period_rollover, vn_payroll
from vet_hrm.patches import payroll_structure
from vet_hrm.tests import fake_lark_dump as fake
from vet_hrm.tests import fake_lark_pay_dump as fake_pay
from vet_hrm.tests.test_lark_import import COMPANY
from vet_hrm.tests.test_lark_pay_import import A_OFFICIAL, ABBR, KEY, SSA, PayImportCase

FEB, MAR_END = date(2027, 2, 1), date(2027, 3, 31)
NEW_ID = "recHistTA3"  # a salary row HR adds after the first import
NEW_ROW = f"{F.HISTORY}:{NEW_ID}"


class TestLarkRowAndRollover(PayImportCase):
	def setUp(self):
		super().setUp()
		scope = patch.dict(frappe.conf, {"vet_hrm_payroll_companies": [COMPANY]})
		scope.start()
		self.addCleanup(scope.stop)
		self.cells = fake_pay._salary(*fake_pay.ALL_SALARY)
		self.apply()
		self.employee = self.ssas()[A_OFFICIAL].employee
		self.carried_key = f"{lark_pay_import.CARRY_PREFIX}{FEB}:{self.employee}"

	def roll(self) -> dict:
		return period_rollover.run(COMPANY, str(FEB), apply=1, confirm=frappe.local.site)

	def import_row(self, day: str, record_id: str = NEW_ID) -> dict:
		"""Dump the Base again with the salary row `record_id` dated `day` (added if it is new) and import it; returns
		the counts of the assignments step."""
		profile, pay = copy.deepcopy(fake.TABLES), copy.deepcopy(fake_pay.TABLES)
		rows = {row["record_id"]: row for row in profile[F.HISTORY]}
		if record_id not in rows:
			rows[record_id] = {**copy.deepcopy(rows["recHistTA2"]), "record_id": record_id}
			profile[F.HISTORY].append(rows[record_id])
			pay[F.HISTORY].append({"record_id": record_id, "fields": self.cells})
		rows[record_id]["fields"]["4M_Ngày áp dụng"] = day
		folder = self.report.parent
		self.dump = fake.write_dump(folder / "profile2", profile)
		summary = self.run_pay(
			pay=fake_pay.write_pay_dump(folder / "pay2", pay), apply=1, confirm=frappe.local.site
		)
		self.assertEqual(summary["errors"], 0, self.report_text())
		return summary["steps"]["assignments"]

	def history(self, **filters) -> list:
		"""Every assignment of the employee, cancelled ones included."""
		return frappe.get_all(
			SSA,
			{"employee": self.employee, **filters},
			["name", "docstatus", "from_date", "salary_structure", KEY, *period_rollover.COPIED],
			order_by="from_date, name",
		)

	def february(self) -> list:
		"""The submitted assignments from February on."""
		return self.history(docstatus=1, from_date=[">=", FEB])

	def february_structure(self) -> str:
		return vn_payroll.structure_name("progressive", FEB, ABBR, vn_payroll.PAYROLL_REGION)

	def slip(self, start: str) -> None:
		"""A bare draft slip: only its employee and start day matter to the import."""
		doc = frappe.get_doc({"doctype": "Salary Slip", "employee": self.employee, "company": COMPANY})
		doc.name, doc.start_date, doc.end_date, doc.docstatus = "VHLT-TEST-SLIP", start, start, 0
		doc.db_insert()

	def test_a_lark_row_of_the_period_start_replaces_the_carried_over_one(self):
		self.roll()
		(carried,) = self.february()
		self.assertEqual(carried[KEY], self.carried_key)
		self.assertEqual(self.import_row(str(FEB)), {"created": 1, "unchanged": 3})
		(real,) = self.february()
		self.assertEqual((real.from_date, real[KEY]), (FEB, NEW_ROW))
		self.assertEqual(real.salary_structure, self.february_structure())
		self.assertEqual(real.base, float(self.cells[F.SALARY_COLUMNS[0][0]]))
		(cancelled,) = self.history(docstatus=2)
		self.assertEqual((cancelled.name, cancelled[KEY]), (carried.name, None))

	def test_a_second_import_and_rollover_after_the_replacement_change_nothing(self):
		self.roll()
		self.import_row(str(FEB))
		before = self.history()
		self.assertEqual(self.import_row(str(FEB)), {"unchanged": 4})
		report = self.roll()
		self.assertEqual([report[action] for action in period_rollover.WRITES], [0, 0, 0])
		self.assertEqual(self.history(), before)

	def test_a_later_rollover_keeps_the_lark_row_when_the_row_before_it_changes(self):
		self.roll()
		self.import_row(str(FEB))
		before = self.february()
		source = self.ssas()[A_OFFICIAL]
		frappe.db.set_value(SSA, source.name, "base", source.base + 1000)  # would refresh a carry-over
		self.roll()
		self.assertEqual(self.february(), before)

	def test_a_lark_row_imported_before_the_first_rollover_gets_no_carry_over(self):
		payroll_structure.make_structures(COMPANY, FEB)
		self.import_row(str(FEB))
		before = self.history()
		self.roll()
		self.assertEqual(self.history(), before)

	def test_a_lark_row_imported_before_the_period_was_verified_keeps_its_values_and_key(self):
		january_only = ({**vn_payroll.VERIFIED_POLICIES[0], "through": MAR_END},)
		with patch.object(vn_payroll, "VERIFIED_POLICIES", january_only):
			self.import_row(str(FEB))
		(early,) = self.february()
		self.assertEqual(early.salary_structure, self.structures["progressive"])
		self.roll()
		(remade,) = self.february()
		self.assertEqual((remade[KEY], remade.salary_structure), (NEW_ROW, self.february_structure()))
		for field in period_rollover.COPIED:
			self.assertEqual(remade[field], early[field], field)

	def test_a_lark_row_corrected_to_the_period_start_replaces_the_carried_over_one(self):
		self.roll()
		self.import_row("2027-02-15")
		self.assertEqual(self.import_row(str(FEB)), {"amended": 1, "unchanged": 3})
		(real,) = self.february()
		self.assertEqual((real.from_date, real[KEY]), (FEB, NEW_ROW))

	def test_a_february_slip_keeps_the_carried_over_row_from_a_lark_row(self):
		self.roll()
		self.slip(str(FEB))
		before = self.history()
		self.assertEqual(self.import_row(str(FEB)), {"blocked": 1, "unchanged": 3})
		self.assertEqual(self.history(), before)

	def test_a_row_with_its_own_slip_moved_to_the_period_start_leaves_both_rows(self):
		self.roll()
		self.slip("2027-01-01")
		before = self.history()
		self.assertEqual(self.import_row(str(FEB), "recHistTA2"), {"blocked": 1, "unchanged": 2})
		self.assertEqual(self.history(), before)

	def test_a_lark_row_corrected_to_the_day_of_a_hand_made_assignment_is_listed_not_written(self):
		self.roll()
		(carried,) = self.february()
		frappe.db.set_value(SSA, carried.name, KEY, None)  # as one made by hand: no Lark key
		self.import_row("2027-02-15")
		before = self.history()
		self.assertEqual(self.import_row(str(FEB)), {"skipped": 1, "unchanged": 3})
		self.assertIn("date_taken", self.report_text())
		self.assertEqual(self.history(), before)
