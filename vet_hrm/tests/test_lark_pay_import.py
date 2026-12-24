"""The Lark pay import on a bench site: invented dumps, invented amounts. Run by CI only (it needs a site)."""

import copy
import json
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.utils import nowdate

from vet_hrm import access, lark_import, lark_pay_import, vn_payroll
from vet_hrm import access_fields as A
from vet_hrm import lark_fields as F
from vet_hrm import lark_map as M
from vet_hrm.errors import VetHrmError
from vet_hrm.tests import fake_lark_dump as fake
from vet_hrm.tests import fake_lark_pay_dump as fake_pay
from vet_hrm.tests.test_lark_import import COMPANY, LarkImportCase, level_personal_fields

SSA = "Salary Structure Assignment"
KEY = "custom_lark_legacy_key"
ABBR = "VHLT"
THROUGH = "2026-11"
A_OFFICIAL, A_PROBATION, B_ROW = (f"{F.HISTORY}:{r}" for r in ("recHistTA2", "recHistTA1", "recHistTB1"))


def make_structures() -> dict[str, str]:
	"""A bare submitted Salary Structure per regime, named as the import looks for it."""
	names = {}
	# Not the latest verified period: a February-March row would repoint every salary row away from January's structure.
	assert lark_pay_import._structure_day() == date(2027, 1, 1)
	for regime in vn_payroll.STRUCTURES:
		name = vn_payroll.structure_name(
			regime, lark_pay_import._structure_day(), ABBR, vn_payroll.PAYROLL_REGION
		)
		names[regime] = name
		if not frappe.db.exists("Salary Structure", name):
			doc = frappe.get_doc(
				{
					"doctype": "Salary Structure",
					"company": COMPANY,
					"currency": "VND",
					"payroll_frequency": "Monthly",
					"is_active": "Yes",
					"docstatus": 1,
				}
			)
			doc.name = name
			doc.db_insert()
	return names


class PayImportCase(LarkImportCase):
	def setUp(self):
		super().setUp()
		folder = self.dump.parent
		self.pay = fake_pay.write_pay_dump(folder / "pay")
		self.report = folder / "pay-report.json"
		commit = patch.object(lark_import, "_commit")
		commit.start()
		self.addCleanup(commit.stop)
		self.addCleanup(frappe.clear_cache, doctype="Employee")
		frappe.db.savepoint("lark_pay_test")
		self.addCleanup(self.undo)
		frappe.db.set_single_value("HR Settings", "emp_created_by", "Employee Number")
		level_personal_fields()
		# The profile import ran before: the Employees exist.
		lark_import.run(
			str(self.dump),
			{"company": COMPANY},
			str(folder / "profile-report.json"),
			apply=1,
			confirm=frappe.local.site,
		)
		self.structures = make_structures()
		frappe.db.set_global(access.MARKER, nowdate())

	@staticmethod
	def undo():
		"""Back to the state of setUp; a run that rolled back (a dry-run, a failed step) took the savepoint with it."""
		try:
			frappe.db.rollback(save_point="lark_pay_test")
		except Exception:
			frappe.db.rollback()

	def run_pay(self, config: dict | None = None, pay: Path | None = None, **kwargs) -> dict:
		conf = {"company": COMPANY, "payslips_through": THROUGH} if config is None else config
		return lark_pay_import.run(str(self.dump), str(pay or self.pay), conf, str(self.report), **kwargs)

	def apply(self, **kwargs) -> dict:
		return self.run_pay(apply=1, confirm=frappe.local.site, **kwargs)

	def ssas(self) -> dict[str, frappe._dict]:
		return {
			d[KEY]: d
			for d in frappe.get_all(
				SSA,
				filters={KEY: ["like", f"{F.HISTORY}:%"], "docstatus": 1},
				fields=[
					"name",
					KEY,
					"employee",
					"from_date",
					"salary_structure",
					"base",
					"custom_vn_union_exempt",
				],
			)
		}

	def report_text(self) -> str:
		return self.report.read_text(encoding="utf-8")


class TestDryRun(PayImportCase):
	def test_a_dry_run_writes_nothing(self):
		before = (frappe.db.count(SSA), frappe.db.count(A.PAYSLIP), frappe.db.count(A.EMPLOYEE_BANK))
		summary = self.run_pay()
		self.assertEqual(
			(frappe.db.count(SSA), frappe.db.count(A.PAYSLIP), frappe.db.count(A.EMPLOYEE_BANK)), before
		)
		self.assertEqual(summary["mode"], "dry-run")
		self.assertEqual(summary["steps"]["assignments"]["created"], 3)
		report = json.loads(self.report_text())
		self.assertEqual(report["mode"], "dry-run")
		self.assertEqual(report["read"][F.HISTORY], 4)
		self.assertEqual([secret for secret in fake_pay.SECRETS if secret in self.report_text()], [])

	def test_an_apply_is_refused_without_the_confirmation_the_marker_or_the_structures(self):
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			self.run_pay(apply=1)
		frappe.db.set_global(access.MARKER, "")
		with self.assertRaisesRegex(frappe.ValidationError, "access inventory is not clean today"):
			self.apply()
		frappe.db.set_global(access.MARKER, nowdate())
		with (
			patch.object(frappe, "in_test", False),
			self.assertRaisesRegex(frappe.ValidationError, "pay_import_allowed"),
		):
			self.apply()
		with patch.dict(frappe.local.conf, {"vet_hrm_pay_import_allowed": 1}):
			frappe.db.delete("Salary Structure", {"name": ["in", list(self.structures.values())]})
			with self.assertRaisesRegex(frappe.ValidationError, "salary structure missing"):
				self.apply()
		self.assertEqual(frappe.db.count(A.PAYSLIP), 0)

	def test_a_dump_of_the_wrong_kind_is_refused_before_anything_is_read(self):
		with self.assertRaisesRegex(ValueError, "profile dump, not a pay dump"):
			lark_pay_import.run(str(self.dump), str(self.dump), {"company": COMPANY}, str(self.report))


class TestApply(PayImportCase):
	def test_an_apply_makes_the_assignments_and_a_second_run_changes_nothing(self):
		summary = self.apply()
		self.assertEqual(summary["errors"], 0, self.report_text())
		self.assertEqual(summary["steps"]["assignments"], {"created": 3})
		found = self.ssas()
		self.assertEqual(sorted(found), sorted([A_OFFICIAL, A_PROBATION, B_ROW]))
		official, probation = found[A_OFFICIAL], found[A_PROBATION]
		self.assertEqual(str(official.from_date), "2025-03-01")
		self.assertEqual(official.salary_structure, self.structures["progressive"])
		self.assertEqual(probation.salary_structure, self.structures["flat10"])
		self.assertEqual((official.custom_vn_union_exempt, probation.custom_vn_union_exempt), (1, 1))
		self.assertEqual(frappe.db.get_value("Employee", official.employee, "employee_number"), "NV-T001")
		base = fake_pay.TABLES[F.HISTORY][1]["fields"][F.SALARY_COLUMNS[0][0]]
		self.assertEqual(official.base, float(base))
		self.assertFalse(
			frappe.db.exists(SSA, {KEY: f"{F.HISTORY}:recHistTC1"})
		)  # its employee is not imported

		again = self.apply()
		self.assertEqual(again["steps"]["assignments"], {"unchanged": 3})
		self.assertEqual(again["steps"]["payslips"], {"unchanged": 3})
		self.assertEqual(json.loads(self.report_text())["changed"], {})
		self.assertEqual(self.ssas().keys(), found.keys())

	def test_a_changed_row_is_amended_and_only_its_field_names_are_reported(self):
		self.apply()
		old = self.ssas()[A_OFFICIAL].name
		changed = copy.deepcopy(fake_pay.TABLES)
		changed[F.HISTORY][1]["fields"][F.SALARY_COLUMNS[2][0]] = fake_pay._money()
		fresh = fake_pay.write_pay_dump(self.dump.parent / "pay2", changed)
		summary = self.apply_with(fresh)
		self.assertEqual(summary["steps"]["assignments"], {"amended": 1, "unchanged": 2})
		new = self.ssas()[A_OFFICIAL]
		self.assertNotEqual(new.name, old)
		self.assertEqual(frappe.db.get_value(SSA, old, "docstatus"), 2)
		self.assertIsNone(frappe.db.get_value(SSA, old, KEY))
		self.assertEqual(
			json.loads(self.report_text())["changed"]["assignments"],
			[{"record": A_OFFICIAL, "fields": ["custom_vn_lunch"]}],
		)
		self.assertEqual([secret for secret in fake_pay.SECRETS if secret in self.report_text()], [])

	def apply_with(self, pay: Path) -> dict:
		return self.run_pay(pay=pay, apply=1, confirm=frappe.local.site)

	def test_a_row_deleted_in_lark_cancels_its_assignment(self):
		self.apply()
		profile = copy.deepcopy(fake.TABLES)
		profile[F.HISTORY] = [r for r in profile[F.HISTORY] if r["record_id"] != "recHistTB1"]
		pay = copy.deepcopy(fake_pay.TABLES)
		pay[F.HISTORY] = [r for r in pay[F.HISTORY] if r["record_id"] != "recHistTB1"]
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		summary = self.apply_with(fake_pay.write_pay_dump(self.dump.parent / "pay2", pay))
		self.assertEqual(summary["steps"]["assignments_deleted"], {"cancelled": 1})
		self.assertNotIn(B_ROW, self.ssas())
		# A row only one dump lacks is not a deletion.
		self.assertEqual(summary["steps"]["assignments"].get("created", 0), 0)

	def without_row(self, record_id: str) -> Path:
		"""Dump again with a salary row gone from both dumps; the profile dump is replaced too."""
		profile = copy.deepcopy(fake.TABLES)
		profile[F.HISTORY] = [r for r in profile[F.HISTORY] if r["record_id"] != record_id]
		pay = copy.deepcopy(fake_pay.TABLES)
		pay[F.HISTORY] = [r for r in pay[F.HISTORY] if r["record_id"] != record_id]
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		return fake_pay.write_pay_dump(self.dump.parent / "pay2", pay)

	def test_a_dump_that_loses_many_rows_is_refused_unless_the_deletion_is_confirmed(self):
		self.apply()
		pay = self.without_row("recHistTB1")
		with patch.object(lark_pay_import, "MAX_GONE_MIN", 0):
			with self.assertRaisesRegex(frappe.ValidationError, "in neither dump"):
				self.apply_with(pay)
			self.assertIn(B_ROW, self.ssas())
			summary = self.run_pay(
				{"company": COMPANY, "payslips_through": THROUGH, "allow_mass_cancel": 1},
				pay=pay,
				apply=1,
				confirm=frappe.local.site,
			)
		self.assertEqual(summary["steps"]["assignments_deleted"], {"cancelled": 1})

	def test_a_row_made_again_on_the_same_day_replaces_the_old_assignment(self):
		self.apply()
		profile = copy.deepcopy(fake.TABLES)
		pay = copy.deepcopy(fake_pay.TABLES)
		for tables in (profile, pay):
			next(r for r in tables[F.HISTORY] if r["record_id"] == "recHistTB1")["record_id"] = "recHistTB9"
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		summary = self.apply_with(fake_pay.write_pay_dump(self.dump.parent / "pay2", pay))
		self.assertEqual(summary["errors"], 0, self.report_text())
		self.assertEqual(summary["steps"]["assignments_deleted"], {"cancelled": 1})
		self.assertEqual(summary["steps"]["assignments"], {"created": 1, "unchanged": 2})
		self.assertEqual(sorted(self.ssas()), sorted([A_OFFICIAL, A_PROBATION, f"{F.HISTORY}:recHistTB9"]))

	def test_a_row_given_to_another_employee_is_amended(self):
		self.apply()
		profile = copy.deepcopy(fake.TABLES)
		next(r for r in profile[F.HISTORY] if r["record_id"] == "recHistTB1")["fields"]["NV-ID"] = [
			{"id": "recEmpTA"}
		]
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		summary = self.apply_with(self.pay)
		self.assertEqual(summary["steps"]["assignments"], {"amended": 1, "unchanged": 2})
		self.assertEqual(
			frappe.db.get_value("Employee", self.ssas()[B_ROW].employee, "employee_number"), "NV-T001"
		)
		self.assertIn("employee", json.loads(self.report_text())["changed"]["assignments"][0]["fields"])

	def test_a_slip_since_the_start_blocks_the_cancelling(self):
		self.apply()
		employee = self.ssas()[B_ROW].employee
		slip = frappe.get_doc({"doctype": "Salary Slip", "employee": employee, "company": COMPANY})
		slip.name, slip.start_date, slip.end_date, slip.docstatus = (
			"VHLT-TEST-SLIP",
			"2027-01-01",
			"2027-01-31",
			0,
		)
		slip.db_insert()
		profile = copy.deepcopy(fake.TABLES)
		profile[F.HISTORY] = [r for r in profile[F.HISTORY] if r["record_id"] != "recHistTB1"]
		pay = copy.deepcopy(fake_pay.TABLES)
		pay[F.HISTORY] = [r for r in pay[F.HISTORY] if r["record_id"] != "recHistTB1"]
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		summary = self.apply_with(fake_pay.write_pay_dump(self.dump.parent / "pay2", pay))
		self.assertEqual(summary["steps"]["assignments_deleted"], {"blocked": 1})
		self.assertIn(B_ROW, self.ssas())

	def test_a_slip_since_the_start_blocks_an_amendment_too(self):
		self.apply()
		employee = self.ssas()[A_OFFICIAL].employee
		slip = frappe.get_doc({"doctype": "Salary Slip", "employee": employee, "company": COMPANY})
		slip.name, slip.start_date, slip.end_date, slip.docstatus = (
			"VHLT-TEST-SLIP",
			"2027-01-01",
			"2027-01-31",
			0,
		)
		slip.db_insert()
		changed = copy.deepcopy(fake_pay.TABLES)
		changed[F.HISTORY][1]["fields"][F.SALARY_COLUMNS[2][0]] = fake_pay._money()
		summary = self.apply_with(fake_pay.write_pay_dump(self.dump.parent / "pay2", changed))
		self.assertEqual(summary["steps"]["assignments"], {"blocked": 1, "unchanged": 2})
		self.assertIn("slip_since_start", self.report_text())

	@staticmethod
	def slip(employee: str, start: str, end: str) -> None:
		doc = frappe.get_doc({"doctype": "Salary Slip", "employee": employee, "company": COMPANY})
		doc.name, doc.start_date, doc.end_date, doc.docstatus = "VHLT-TEST-SLIP", start, end, 0
		doc.db_insert()

	def test_a_new_row_older_than_the_one_a_slip_was_made_on_is_not_listed(self):
		self.slip(frappe.db.get_value("Employee", {"employee_number": "NV-T001"}), "2025-03-01", "2025-03-31")
		self.assertEqual(self.apply()["steps"]["assignments"], {"created": 3})
		self.assertEqual(json.loads(self.report_text())["backdated"], [A_OFFICIAL])

	def test_a_new_row_that_starts_inside_a_slip_is_listed(self):
		self.slip(frappe.db.get_value("Employee", {"employee_number": "NV-T001"}), "2025-02-15", "2025-03-14")
		self.apply()
		self.assertEqual(
			sorted(json.loads(self.report_text())["backdated"]), sorted([A_OFFICIAL, A_PROBATION])
		)

	def test_a_row_before_a_raise_inside_the_month_of_a_slip_is_listed(self):
		profile = copy.deepcopy(fake.TABLES)
		row = next(r for r in profile[F.HISTORY] if f"{F.HISTORY}:{r['record_id']}" == A_OFFICIAL)
		row["fields"]["4M_Ngày áp dụng"] = "2025-03-15"
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		# The slip of March starts on the raise; the days before it are paid on the older row.
		self.slip(frappe.db.get_value("Employee", {"employee_number": "NV-T001"}), "2025-03-15", "2025-03-31")
		self.apply()
		self.assertEqual(
			sorted(json.loads(self.report_text())["backdated"]), sorted([A_OFFICIAL, A_PROBATION])
		)

	def test_a_row_moved_back_past_a_slip_is_written_and_listed(self):
		self.assertEqual(self.apply()["backdated"], 0)
		employee = self.ssas()[A_OFFICIAL].employee
		# It starts before the row's old day, so it does not block the correction.
		self.slip(employee, "2025-02-15", "2025-02-28")
		profile = copy.deepcopy(fake.TABLES)
		row = next(r for r in profile[F.HISTORY] if f"{F.HISTORY}:{r['record_id']}" == A_OFFICIAL)
		row["fields"]["4M_Ngày áp dụng"] = "2025-02-01"
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		summary = self.apply_with(self.pay)
		self.assertEqual(summary["steps"]["assignments"], {"amended": 1, "unchanged": 2})
		self.assertEqual((summary["backdated"], summary["errors"]), (1, 0))
		self.assertEqual(json.loads(self.report_text())["backdated"], [A_OFFICIAL])
		self.assertEqual(str(self.ssas()[A_OFFICIAL].from_date), "2025-02-01")
		# Listed by the run that wrote it, not by the next one.
		self.assertEqual(self.apply_with(self.pay)["backdated"], 0)

	def test_two_rows_of_one_employee_and_day_are_reported_and_not_written(self):
		profile = copy.deepcopy(fake.TABLES)
		twin = copy.deepcopy(profile[F.HISTORY][1])
		twin["record_id"] = "recHistTA3"
		profile[F.HISTORY].append(twin)
		pay = copy.deepcopy(fake_pay.TABLES)
		pay[F.HISTORY].append({"record_id": "recHistTA3", "fields": dict(pay[F.HISTORY][1]["fields"])})
		self.dump = fake.write_dump(self.dump.parent / "profile2", profile)
		summary = self.apply_with(fake_pay.write_pay_dump(self.dump.parent / "pay2", pay))
		self.assertEqual(summary["steps"]["assignments"], {"created": 2})
		report = json.loads(self.report_text())
		self.assertEqual(len(report["same_date_duplicates"]), 1)
		self.assertNotIn(A_OFFICIAL, self.ssas())

	def test_a_start_before_joining_is_counted_not_failed(self):
		employee = frappe.db.get_value("Employee", {"employee_number": "NV-T001"})
		frappe.db.set_value("Employee", employee, "date_of_joining", "2025-02-01")
		summary = self.apply()
		self.assertEqual(summary["errors"], 0)
		self.assertEqual(summary["steps"]["assignments"].get("skipped"), 1)
		self.assertNotIn(A_PROBATION, self.ssas())
		self.assertIn("before_joining", self.report_text())

	def test_bank_fields_go_to_the_hr_only_doctype_and_employee_keeps_none(self):
		summary = self.apply()
		self.assertEqual(summary["steps"]["banks"], {"created": 1})
		self.assertEqual(
			frappe.db.get_value("Bank", fake_pay.BANK_ENGLISH, "custom_vietqr_code"), fake_pay.BANK_CODE
		)
		employee = frappe.db.get_value("Employee", {"employee_number": "NV-T001"})
		bank = frappe.get_doc(A.EMPLOYEE_BANK, employee)
		self.assertEqual(
			(bank.bank, bank.bank_account_no, bank.account_holder),
			(fake_pay.BANK_ENGLISH, fake_pay.ACCOUNT_A, fake_pay.HOLDER_A),
		)
		self.assertFalse(frappe.db.get_value("Employee", employee, "bank_ac_no"))
		self.assertFalse(frappe.db.get_value("Employee", employee, "iban"))
		self.assertEqual(self.apply()["steps"]["employee_banks"], {"unchanged": 1})
		self.assertEqual(frappe.db.count(A.EMPLOYEE_BANK), 1)  # NV-T003 is not imported

	def test_an_account_whose_bank_is_unknown_leaves_the_record_as_it_was(self):
		self.apply()
		employee = frappe.db.get_value("Employee", {"employee_number": "NV-T001"})
		before = frappe.db.get_value(A.EMPLOYEE_BANK, employee, ["bank", "bank_account_no", "account_holder"])
		changed = copy.deepcopy(fake_pay.TABLES)
		changed[F.EMPLOYEES][0]["fields"][F.BANK_NAME] = "Nowhere Bank"
		changed[F.EMPLOYEES][0]["fields"][F.BANK_ACCOUNT] = "99999"
		summary = self.apply_with(fake_pay.write_pay_dump(self.dump.parent / "pay2", changed))
		self.assertEqual(summary["steps"]["employee_banks"], {"bank_not_found": 1})
		self.assertEqual(
			frappe.db.get_value(A.EMPLOYEE_BANK, employee, ["bank", "bank_account_no", "account_holder"]),
			before,
		)

	def test_closed_months_become_frozen_payslips(self):
		summary = self.apply()
		self.assertEqual(summary["steps"]["payslips"], {"created": 3})
		employee = frappe.db.get_value("Employee", {"employee_number": "NV-T001"})
		slip = frappe.get_doc(A.PAYSLIP, {"employee": employee, "month": "2026-10-01"})
		self.assertEqual(slip.ls_key, A_OFFICIAL)
		gross = fake_pay.TABLES[F.PAY_MONTH][0]["fields"]["4F_LTT2-Lương gross (B40)"]
		self.assertIn(float(gross), [line.value for line in slip.lines])
		self.assertFalse(frappe.db.exists(A.PAYSLIP, {"employee": employee, "month": "2026-12-01"}))
		self.assertFalse(frappe.db.exists(A.PAYSLIP, {"employee": employee, "month": "2025-06-01"}))
		with self.assertRaises(VetHrmError):
			slip.save()
		# A closed month that differs later is never rewritten, only counted.
		drifted = copy.deepcopy(fake_pay.TABLES)
		drifted[F.PAY_MONTH][0]["fields"]["4F_LTT2-Lương gross (B40)"] = fake_pay._money()
		again = self.apply_with(fake_pay.write_pay_dump(self.dump.parent / "pay2", drifted))
		self.assertEqual(again["steps"]["payslips"], {"drift": 1, "unchanged": 2})
		self.assertEqual(json.loads(self.report_text())["drift"], {"payslips": ["payslip:recEmpTA/2026-10"]})
		self.assertIn(float(gross), [line.value for line in frappe.get_doc(A.PAYSLIP, slip.name).lines])

	def test_the_december_load_after_the_cutover_writes_the_payslips_of_december_and_nothing_else(self):
		self.apply()
		employee = frappe.db.get_value("Employee", {"employee_number": "NV-T001"})
		frappe.db.set_value(A.EMPLOYEE_BANK, employee, "bank_account_no", "000111")  # changed by HR on ERP
		salaries, slips = self.ssas(), frappe.get_all(A.PAYSLIP, pluck="name")
		self.without_row("recHistTA1")  # gone from both dumps: a full import would cancel its assignment
		tables = copy.deepcopy(fake_pay.TABLES)
		tables[F.HISTORY] = [r for r in tables[F.HISTORY] if r["record_id"] != "recHistTA1"]
		tables[F.PAY_MONTH].append(
			{
				"record_id": "recMonthNew1226",
				"fields": {**tables[F.PAY_MONTH][0]["fields"], "NV-ID": fake_pay._link("recEmpNew")}
				| {"4M_Year-Month": "2026-12"},
			}
		)
		pay = fake_pay.write_pay_dump(self.dump.parent / "december", tables)
		december = {"company": COMPANY, "payslips_through": M.DECEMBER, "december_only": True}
		site = frappe.local.site
		now = M.moment(fake.DUMPED_AT).replace(year=2027, month=1, day=8)
		with (
			patch.object(lark_import, "_now", return_value=now),
			patch.object(M, "MAX_DUMP_AGE", timedelta(days=60)),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "cutover"):
				self.run_pay(december, pay, apply=1, confirm=site)
			with patch.dict(frappe.local.conf, {M.DECEMBER_FLAG: 1}):
				with self.assertRaisesRegex(frappe.ValidationError, "cutover"):
					self.run_pay({**december, "december_only": False}, pay, apply=1, confirm=site)
				with self.assertRaisesRegex(frappe.ValidationError, "cutover"):
					lark_import.run(
						str(self.dump), {"company": COMPANY}, str(self.report), apply=1, confirm=site
					)
				summary = self.run_pay(december, pay, apply=1, confirm=site)
		self.assertEqual(list(summary["steps"]), ["payslips"])
		self.assertEqual(summary["skipped"].get("payslips"), 1)  # made on ERP, without the Lark key
		self.assertGreater(summary["steps"]["payslips"]["created"], 0)
		made = frappe.get_all(A.PAYSLIP, filters={"name": ["not in", slips]}, pluck="month")
		self.assertEqual({str(month) for month in made}, {"2026-12-01"})
		self.assertEqual(self.ssas(), salaries)
		self.assertEqual(frappe.db.get_value(A.EMPLOYEE_BANK, employee, "bank_account_no"), "000111")

	def test_the_december_load_takes_no_other_month(self):
		for through in (None, "2026-11", "2027-01"):
			with self.assertRaisesRegex(ValueError, "december_only"):
				self.run_pay({"company": COMPANY, "payslips_through": through, "december_only": True})

	def test_without_a_closed_month_no_payslip_is_made(self):
		summary = self.run_pay({"company": COMPANY}, apply=1, confirm=frappe.local.site)
		self.assertEqual(summary["steps"].get("payslips", {}), {})
		self.assertEqual(frappe.db.count(A.PAYSLIP), 0)

	def test_no_file_is_made(self):
		before = frappe.db.count("File")
		self.apply()
		self.assertEqual(frappe.db.count("File"), before)


class TestNothingLeaks(PayImportCase):
	def test_the_report_the_error_log_and_an_error_hold_no_amount_name_or_account(self):
		self.apply()
		text = self.report_text()
		self.assertEqual([secret for secret in fake_pay.SECRETS if secret in text], [])
		logs = frappe.get_all("Error Log", fields=["error", "method"])
		self.assertEqual(
			[
				secret
				for secret in fake_pay.SECRETS
				if any(secret in f"{log.error}{log.method}" for log in logs)
			],
			[],
		)

	def test_a_failing_step_raises_its_class_only(self):
		def boom(ctx):
			frappe.throw(f"database refused {fake_pay.ACCOUNT_A} {fake_pay.HOLDER_A}")

		boom.__name__ = "assignments"
		with patch.object(lark_pay_import, "STEPS", (boom,)), self.assertRaises(VetHrmError) as raised:
			self.apply()
		message = str(raised.exception)
		self.assertEqual([secret for secret in fake_pay.SECRETS if secret in message], [])
		self.assertIn("ValidationError", message)
		self.assertIsNone(raised.exception.__cause__)
		self.assertEqual([secret for secret in fake_pay.SECRETS if secret in self.report_text()], [])
		self.assertEqual(json.loads(self.report_text())["failed_step"], "assignments: ValidationError")

	def test_a_record_that_fails_is_reported_by_key_and_error_type(self):
		with patch.object(
			frappe.model.document.Document, "insert", side_effect=ValueError(fake_pay.ACCOUNT_A)
		):
			summary = self.apply()
		self.assertGreater(summary["errors"], 0)
		text = self.report_text()
		self.assertEqual([secret for secret in fake_pay.SECRETS if secret in text], [])
		self.assertIn("ValueError", text)
