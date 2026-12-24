"""The Lark profile import on the made-up dump of `fake_lark_dump`. Apply runs in the class transaction with its
per-step commit turned off, each test rolled back to a savepoint; the dry-run, which ends with a full rollback, runs in a class of its own."""

import json
import re
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_permission, update_permission_property
from frappe.tests import IntegrationTestCase
from frappe.utils import flt
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on
from hrms.utils.holiday_list import get_holiday_list_for_employee

from vet_hrm import identity, lark_import, late_early_leave, leave_opening, leave_rules
from vet_hrm import lark_map as M
from vet_hrm.attendance import calendar, workday
from vet_hrm.requests import approval, rules
from vet_hrm.requests import leave_types as masters
from vet_hrm.tests import fake_lark_dump as fake

COMPANY = "VET HRM Lark Test Company"
F = M.F
DOCTYPES = (
	"Employee",
	"Department",
	"Designation",
	"Branch",
	"Employment Type",
	"VET Employment Contract",
	"Holiday List",
	"Holiday",
	"Holiday List Assignment",
	"Leave Type",
	"Leave Allocation",
	"Leave Adjustment",
)


def ensure_company() -> None:
	"""A made-up company and the genders, committed once: a Company is too heavy to make per test."""
	for gender in ("Male", "Female"):
		if not frappe.db.exists("Gender", gender):
			frappe.get_doc({"doctype": "Gender", "gender": gender}).insert(ignore_permissions=True)
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": COMPANY,
				"abbr": "VHLT",
				"default_currency": "VND",
				"country": "Vietnam",
			}
		).insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a test fixture shared by the classes


def counts() -> dict:
	return {doctype: frappe.db.count(doctype) for doctype in DOCTYPES}


def notices() -> dict:
	"""What would tell somebody: bells, assignments and queued e-mail."""
	return {doctype: frappe.db.count(doctype) for doctype in ("Notification Log", "ToDo", "Email Queue")}


def level_personal_fields() -> None:
	"""What the access baseline does on a real site: the personal Employee fields at the HR-only level. Inside the
	test's savepoint; the caller clears the Employee meta after its rollback."""
	for field in lark_import.PERSONAL_FIELDS:
		df = frappe.get_meta("Employee").get_field(field)
		if df and df.permlevel < lark_import.PII:
			# Only the permission level changes; full DocType validation needs built Vue assets in this bench.
			make_property_setter(
				"Employee", field, "permlevel", lark_import.PII, "Int", validate_fields_for_doctype=False
			)
	frappe.clear_cache(doctype="Employee")


def make_user(email: str, *roles: str) -> str:
	frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "Lark Import Test",
			"send_welcome_email": 0,
			"roles": [{"role": role} for role in roles],
		}
	).insert(ignore_permissions=True)
	return email


REAL_READERS = lark_import._unrestricted_employee_readers


class LarkImportCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		# Users the bench already had before these tests (erp's child-apps job runs other apps' tests on the same
		# site first): the import checks count only the readers a test adds.
		cls.readers_before = REAL_READERS()

	def setUp(self):
		super().setUp()
		readers = patch.object(
			lark_import,
			"_unrestricted_employee_readers",
			side_effect=lambda: max(0, REAL_READERS() - self.readers_before),
		)
		readers.start()
		self.addCleanup(readers.stop)
		folder = Path(tempfile.mkdtemp())
		self.addCleanup(shutil.rmtree, folder, True)
		self.dump = fake.write_dump(folder / "dump")
		self.report = folder / "report.json"
		# The fake dump is from a fixed day: an hour after it, so it is fresh and before the cutover.
		fresh = patch.object(lark_import, "_now", return_value=M.moment(fake.DUMPED_AT) + timedelta(hours=1))
		fresh.start()
		self.addCleanup(fresh.stop)

	def run_import(self, config: dict | None = None, **kwargs) -> dict:
		conf = {"company": COMPANY} if config is None else config
		return lark_import.run(str(self.dump), conf, str(self.report), **kwargs)

	def assert_report_has_no_personal_value(self):
		text = self.report.read_text(encoding="utf-8")
		self.assertEqual([v for v in fake.PEOPLE if v.casefold() in text.casefold()], [])
		self.assertNotIn("@", text)
		self.assertIsNone(re.search(r"\d{9,}", text))
		self.assertNotIn("NV-T00", text)


class TestDryRun(LarkImportCase):
	def test_a_dry_run_writes_nothing(self):
		before = counts()
		summary = self.run_import()
		self.assertEqual(counts(), before)
		self.assertEqual(summary["mode"], "dry-run")
		self.assertEqual(summary["steps"]["employees"].get("created"), 2)
		self.assertEqual(summary["errors"], 0)
		self.assert_report_has_no_personal_value()
		self.assertEqual(self.report.stat().st_mode & 0o777, 0o600)

	def test_the_counts_of_a_failed_step_are_marked_rolled_back(self):
		def failing(ctx):
			lark_import._count(ctx, "failing", "created")
			raise RuntimeError

		with patch.object(lark_import, "STEPS", (lark_import.masters, failing)):
			with self.assertRaises(RuntimeError):
				self.run_import()
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertEqual(report["steps"]["failing"], {"rolled_back": {"created": 1}})
		self.assertNotIn("rolled_back", report["steps"]["departments"])
		self.assertEqual(report["failed_step"], "failing: RuntimeError")

	def test_a_dry_run_reports_an_unrestricted_employee_reader(self):
		# A role HR let read Employee (a rule of Role Permissions Manager), held by a user with no User Permission.
		# A role of its own: a bench of other apps has test users on the stock roles, which would change the count.
		role = "Lark Import Test Reader"
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True
			)
		add_permission("Employee", role, 0)
		update_permission_property("Employee", role, 0, "read", 1)
		make_user("lark-import-dry-run@example.test", role)
		self.run_import()  # reports, does not refuse
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertIn("employee_read_unrestricted: 1 user(s)", report["apply_problems"])
		self.assertIn("employees", report["steps"])

	def test_a_dry_run_reports_a_guest_read_rule_on_employee(self):
		add_permission("Employee", "Guest", 0)
		update_permission_property("Employee", "Guest", 0, "read", 1)
		self.run_import()
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertIn("employee_read_public: the Guest role reads Employee", report["apply_problems"])

	def test_a_missing_report_folder_is_refused_before_any_work(self):
		before = counts()
		with self.assertRaisesRegex(ValueError, "report_path"):
			lark_import.run(
				str(self.dump), {"company": COMPANY}, str(self.report.parent / "missing" / "r.json")
			)
		self.assertEqual(counts(), before)

	def test_a_report_that_cannot_be_written_keeps_the_error_of_the_run(self):
		def failing(ctx):
			raise RuntimeError

		unwritable = self.report.parent / "a-folder"  # a folder, not a file: the write fails with an OSError
		unwritable.mkdir()
		with patch.object(lark_import, "STEPS", (failing,)):
			with self.assertRaises(RuntimeError):
				lark_import.run(str(self.dump), {"company": COMPANY}, str(unwritable))
		# Without a failure of the run, the write error itself is raised.
		with patch.object(lark_import, "STEPS", ()):
			with self.assertRaises(OSError):
				lark_import.run(str(self.dump), {"company": COMPANY}, str(unwritable))

	def test_a_dry_run_without_a_company_reports_it(self):
		summary = self.run_import(config={})
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertIn("config.company is not set", report["apply_problems"])
		self.assertNotIn("employees", summary["steps"])


class TestDryRunReportsIgnoredFields(LarkImportCase):
	def test_a_dry_run_reports_the_ignored_fields(self):
		fake.write_dump(self.dump, ignored_fields={F.HISTORY: ["4M_LS Chi nhánh"]})
		self.run_import()
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertEqual(report["ignored_fields"], {F.HISTORY: ["4M_LS Chi nhánh"]})
		self.assertIn("the dump lacks allow-listed fields (ignored_fields)", report["apply_problems"])


class TestApply(LarkImportCase):
	def setUp(self):
		super().setUp()
		commit = patch.object(lark_import, "_commit")
		commit.start()
		self.addCleanup(commit.stop)
		# The tests of a class share one transaction: each starts from the same state.
		self.addCleanup(frappe.clear_cache, doctype="Employee")  # runs after the rollback below
		frappe.db.savepoint("lark_import_test")
		self.addCleanup(frappe.db.rollback, save_point="lark_import_test")
		frappe.db.set_single_value("HR Settings", "emp_created_by", "Employee Number")
		level_personal_fields()

	def apply(self, **kwargs) -> dict:
		return self.run_import(apply=1, confirm=frappe.local.site, **kwargs)

	def test_apply_creates_the_records_and_a_second_run_changes_nothing(self):
		summary = self.apply()
		self.assertEqual(summary["errors"], 0, self.report.read_text(encoding="utf-8"))
		self.assertEqual(summary["steps"]["employees"], {"created": 2})

		a = frappe.get_doc("Employee", "NV-T001")
		self.assertEqual(a.custom_lark_legacy_key, f"{F.EMPLOYEES}:recEmpTA")
		self.assertEqual((a.company, a.custom_lark_company), (COMPANY, fake.LARK_COMPANY))
		self.assertEqual(
			(a.gender, a.status, a.designation, a.branch), ("Female", "Active", fake.DESIGNATION, fake.BRANCH)
		)
		self.assertEqual(frappe.db.get_value("Department", a.department, "department_name"), fake.DEPARTMENT)
		self.assertEqual(a.custom_vn_dependants, 1)
		self.assertEqual(
			[d.lark_legacy_key for d in a.custom_vn_dependant_details], [f"{F.DEPENDANTS}:recDepTA1"]
		)
		b = frappe.get_doc("Employee", "NV-T002")
		self.assertEqual((b.status, str(b.relieving_date)), ("Left", "2026-06-30"))
		self.assertFalse(frappe.db.exists("Employee", "NV-T003"))  # no birth date
		# Allow-list v2: personal data, education, work history, the Lark user, the handover colleague.
		self.assertEqual(
			(a.custom_vn_citizen_id, a.custom_vn_social_insurance_no, a.custom_vn_si_registered),
			("CCCDFAKE0001", "BHXHFAKE0001", 1),
		)
		self.assertEqual((a.custom_vn_work_status, a.custom_vn_position), ("Đang làm việc", "Nhân viên"))
		self.assertEqual((a.custom_lark_user_id, a.user_id), (fake.LARK_USER_A, None))
		self.assertEqual(str(a.final_confirmation_date), "2025-03-01")
		self.assertEqual([e.qualification for e in a.education], ["Đại học", "Bằng cấp - chứng chỉ khác"])
		self.assertEqual(
			[
				(str(h.from_date), str(h.to_date or ""), h.department, h.branch)
				for h in a.internal_work_history
			],
			[("2025-01-01", "2025-02-28", a.department, None), ("2025-03-01", "", a.department, fake.BRANCH)],
		)
		self.assertEqual(b.custom_handover_to, "NV-T001")
		self.assertEqual(frappe.db.get_value("Employment Type", "Thử việc", "custom_vn_tax_method"), "10%")
		if frappe.get_meta("Employment Type").has_field("custom_vn_stage_code"):
			self.assertEqual(frappe.db.get_value("Employment Type", "Thử việc", "custom_vn_stage_code"), "TV")
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertEqual(report["missing_from_dump"], {"employees": [], "contracts": [], "departments": []})
		self.assertEqual(report["changed"], {})

		contracts = frappe.get_all(
			"VET Employment Contract",
			filters={"employee": "NV-T001"},
			fields=["contract_number", "status", "document_kind"],
		)
		self.assertEqual(
			sorted((c.contract_number, c.status, c.document_kind) for c in contracts),
			[("VB11", M.CONTRACT_EXPIRED, "Hợp đồng lao động"), ("VB12", M.CONTRACT_ACTIVE, "")],
		)

		holidays = frappe.get_doc("Holiday List", "VET 2026").holidays
		self.assertEqual(len(holidays), 3 + 52)  # and every Sunday as the weekly day off
		self.assertEqual([h.is_half_day for h in holidays if str(h.holiday_date) == "2026-12-26"], [1])
		self.assertEqual(sum(h.weekly_off for h in holidays), 52)
		self.assertEqual(summary["steps"]["holiday_assignment"], {"created": 2})
		# hrms resolves the employee's holidays through the company assignment, next year's list from 1 January.
		self.assertEqual(get_holiday_list_for_employee("NV-T001", as_on="2026-07-01"), "VET 2026")
		self.assertEqual(get_holiday_list_for_employee("NV-T001", as_on="2027-01-02"), "VET 2027")
		# The imported lists run from 1 January to 31 December: no month of the two years is taken for one without a list.
		company = frappe.db.get_value("Employee", "NV-T001", "company")
		for month in [f"{year}-{number:02d}" for year in (2026, 2027) for number in range(1, 13)]:
			for people in ({company: None}, {"NV-T001": company}):
				self.assertEqual(workday.holiday_gaps(people, *calendar.month_bounds(month)), [], month)
		# hrms still answers the list of 2027 for 2028.
		self.assertEqual(get_holiday_list_for_employee("NV-T001", as_on="2028-01-02"), "VET 2027")
		self.assertEqual(workday.holiday_gaps({company: None}, *calendar.month_bounds("2028-01")), [company])

		allocation = frappe.get_doc("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		self.assertEqual((allocation.docstatus, allocation.new_leaves_allocated), (1, 15))
		adjustment = frappe.get_all(
			"Leave Adjustment",
			filters={"leave_allocation": allocation.name, "docstatus": 1},
			fields=["adjustment_type", "leaves_to_adjust"],
		)
		self.assertEqual([(r.adjustment_type, r.leaves_to_adjust) for r in adjustment], [("Reduce", 1)])
		self.assert_report_has_no_personal_value()

		# Accounting set the dependants count in ERP: a later run never resets it to the Base's value.
		frappe.db.set_value("Employee", "NV-T001", "custom_vn_dependants", 3, update_modified=False)
		before = counts()
		again = self.apply()
		self.assertEqual(counts(), before)
		self.assertEqual(frappe.db.get_value("Employee", "NV-T001", "custom_vn_dependants"), 3)
		self.assertEqual(again["errors"], 0)
		for step, result in again["steps"].items():
			self.assertEqual(set(result) - {"unchanged"}, set(), step)

	def test_a_site_without_genders_gets_them(self):
		# A site set up without Frappe's setup wizard (staging, production) has no Gender records.
		frappe.db.delete("Gender", {"name": ("in", ("Male", "Female"))})
		summary = self.apply()
		self.assertEqual(summary["errors"], 0, self.report.read_text(encoding="utf-8"))
		self.assertEqual(summary["steps"]["genders"], {"created": 2})
		self.assertEqual(summary["steps"]["employees"], {"created": 2})

	def test_a_holiday_assignment_of_hr_for_the_year_is_left_alone(self):
		other = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": "VET HRM Lark Test Other 2026",
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
			}
		).insert()
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Company",
				"assigned_to": COMPANY,
				"holiday_list": other.name,
				"from_date": "2026-01-01",
			}
		).submit()
		before = frappe.db.count("Holiday List Assignment")
		summary = self.apply()
		self.assertEqual(
			summary["steps"]["holiday_assignment"], {"holiday_assignment_conflict": 1, "created": 1}
		)
		self.assertEqual(frappe.db.count("Holiday List Assignment"), before + 1)  # next year's only
		self.assertEqual(get_holiday_list_for_employee("NV-T001", as_on="2026-07-01"), other.name)

	def test_an_empty_base_company_email_keeps_the_erp_one(self):
		self.apply()
		frappe.db.set_value(
			"Employee", "NV-T001", "company_email", "test.a.directory@example.test", update_modified=False
		)
		tables = json.loads(json.dumps(fake.TABLES))
		del tables[F.EMPLOYEES][0]["fields"]["4M_CN-Email công ty"]
		fake.write_dump(self.dump, tables)
		again = self.apply()
		self.assertEqual(again["errors"], 0)
		self.assertEqual(again["steps"]["employees"], {"unchanged": 2})
		self.assertEqual(
			frappe.db.get_value("Employee", "NV-T001", "company_email"), "test.a.directory@example.test"
		)

	def test_a_changed_lark_value_updates_the_record(self):
		self.apply()
		tables = json.loads(json.dumps(fake.TABLES))
		tables[F.EMPLOYEES][0]["fields"]["4M_Số điện thoại 2 (manual)"] = "0000000009"
		tables[F.LEAVE][0]["fields"]["2M_Ngày phép đã dùng thêm 2 (manual)"] = 2
		fake.write_dump(self.dump, tables)
		# Outside tests Frappe writes a Version row on save unless told not to; the runner turns that off.
		with patch.object(frappe, "in_test", False), patch.dict(frappe.local.conf, {lark_import.FLAG: 1}):
			summary = self.apply()
		self.assertEqual(summary["steps"]["employees"], {"updated": 1, "unchanged": 1})
		self.assertEqual(frappe.db.get_value("Employee", "NV-T001", "cell_number"), "0000000009")
		# The report names the field that changed, never its value.
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertEqual(
			report["changed"],
			{"employees": [{"record": f"{F.EMPLOYEES}:recEmpTA", "fields": ["cell_number"]}]},
		)
		self.assert_report_has_no_personal_value()
		# The Employee update is traced; the other imported records show no imported values on their timeline.
		versions = frappe.get_all("Version", {"ref_doctype": "Employee", "docname": "NV-T001"}, pluck="name")
		self.assertEqual(len(versions), 1)
		contracts = frappe.get_all(
			"VET Employment Contract", filters={"lark_legacy_key": ["is", "set"]}, pluck="name"
		)
		self.assertTrue(contracts)
		self.assertEqual(frappe.db.count("Version", {"docname": ["in", contracts]}), 0)
		allocation = frappe.db.get_value("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		self.assertEqual(
			frappe.db.get_value(
				"Leave Adjustment", {"leave_allocation": allocation, "docstatus": 1}, "leaves_to_adjust"
			),
			2,
		)

	def test_the_misa_fields_of_hr_survive_an_update_from_lark(self):
		self.apply()
		mine = {
			"custom_misa_code": "VET901",
			"custom_misa_unit": "KD",
			"custom_vn_scale_title": "Title of the scale",
		}
		for field, value in mine.items():
			frappe.db.set_value("Employee", "NV-T001", field, value, update_modified=False)
		tables = json.loads(json.dumps(fake.TABLES))
		tables[F.EMPLOYEES][0]["fields"]["4M_Số điện thoại 2 (manual)"] = "0000000009"
		fake.write_dump(self.dump, tables)
		with patch.object(frappe, "in_test", False), patch.dict(frappe.local.conf, {lark_import.FLAG: 1}):
			summary = self.apply()
		self.assertEqual(summary["steps"]["employees"], {"updated": 1, "unchanged": 1})
		self.assertEqual(frappe.db.get_value("Employee", "NV-T001", list(mine), as_dict=True), mine)

	def test_a_record_frappe_rejects_is_reported_by_error_type_only(self):
		tables = json.loads(json.dumps(fake.TABLES))
		bad_phone = "phone of test.a@example.test"  # not a phone number: Frappe throws, naming the value
		tables[F.EMPLOYEES][0]["fields"]["4M_Số điện thoại 2 (manual)"] = bad_phone
		fake.write_dump(self.dump, tables)
		frappe.local.message_log = []
		summary = self.apply()
		self.assertEqual(summary["steps"]["employees"].get("error"), 1)
		report = json.loads(self.report.read_text(encoding="utf-8"))
		error = next(e for e in report["errors"] if e["step"] == "employees")
		self.assertEqual(set(error), {"step", "record", "error"})
		self.assertTrue(error["error"].isidentifier())  # a type name, no message
		self.assertNotIn(bad_phone, self.report.read_text(encoding="utf-8"))
		self.assertEqual(frappe.local.message_log, [])
		self.assert_report_has_no_personal_value()

	def test_a_cancelled_allocation_is_imported_again(self):
		self.apply()
		old = frappe.get_doc("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		for adjustment in frappe.get_all(
			"Leave Adjustment", {"leave_allocation": old.name, "docstatus": 1}, pluck="name"
		):
			frappe.get_doc("Leave Adjustment", adjustment).cancel()
		old.reload()
		old.cancel()
		summary = self.apply()
		self.assertEqual(summary["steps"]["leave"], {"created": 1, "unchanged": 1})
		new = frappe.get_doc("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		self.assertNotEqual(new.name, old.name)
		self.assertEqual((new.docstatus, new.new_leaves_allocated), (1, 15))
		self.assertIsNone(frappe.db.get_value("Leave Allocation", old.name, lark_import.KEY))

	def test_a_changed_allocation_issues_its_adjustment_again(self):
		self.apply()
		key = f"{F.LEAVE}:recLeaveTA"
		first = frappe.get_doc("Leave Allocation", {lark_import.KEY: key})
		tables = json.loads(json.dumps(fake.TABLES))
		leave_a = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTA")
		leave_a["fields"]["2M_Nghỉ phép (Cộng thêm)"] = 4  # two days more: 17
		fake.write_dump(self.dump, tables)
		self.assertEqual(self.apply()["steps"]["leave"], {"updated": 1, "unchanged": 1})
		same = frappe.get_doc("Leave Allocation", {lark_import.KEY: key})
		self.assertEqual((same.name, same.new_leaves_allocated), (first.name, 17))
		adjustments = frappe.get_all(
			"Leave Adjustment",
			{"leave_allocation": same.name, "docstatus": 1},
			["allocated_leaves", "leaves_to_adjust"],
		)
		self.assertEqual([(a.allocated_leaves, a.leaves_to_adjust) for a in adjustments], [(17, 1)])

		# A later joining date moves the period: a new allocation replaces the old one.
		employee_a = next(r for r in tables[F.EMPLOYEES] if r["record_id"] == "recEmpTA")
		employee_a["fields"]["4M_Ngày gia nhập VET (manual)"] = "2026-03-02"
		fake.write_dump(self.dump, tables)
		self.assertEqual(self.apply()["steps"]["leave"], {"updated": 1, "unchanged": 1})
		moved = frappe.get_doc("Leave Allocation", {lark_import.KEY: key})
		self.assertNotEqual(moved.name, first.name)
		self.assertEqual((moved.docstatus, str(moved.from_date)), (1, "2026-03-02"))
		self.assertEqual(
			frappe.db.get_value("Leave Allocation", first.name, ["docstatus", lark_import.KEY]), (2, None)
		)
		self.assertEqual(
			frappe.db.count("Leave Adjustment", {"leave_allocation": moved.name, "docstatus": 1}), 1
		)

	def test_fractional_days_are_stable_across_runs(self):
		tables = json.loads(json.dumps(fake.TABLES))
		leave_a = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTA")
		leave_a["fields"].update(
			{"2M_Nghỉ phép (Cộng thêm)": 0.3333, "2M_Ngày phép đã dùng thêm 2 (manual)": 0.3333}
		)
		fake.write_dump(self.dump, tables)
		self.assertEqual(self.apply()["steps"]["leave"], {"created": 2})
		self.assertEqual(self.apply()["steps"]["leave"], {"unchanged": 2})

	def test_an_adjustment_of_hr_is_never_touched(self):
		self.apply()
		allocation = frappe.get_doc("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		mine = frappe.get_all(
			"Leave Adjustment", {"leave_allocation": allocation.name, "docstatus": 1}, pluck="name"
		)
		frappe.get_doc("Leave Adjustment", mine[0]).cancel()
		hr = frappe.get_doc(
			{
				"doctype": "Leave Adjustment",
				"employee": allocation.employee,
				"leave_type": allocation.leave_type,
				"leave_allocation": allocation.name,
				"posting_date": allocation.from_date,
				"adjustment_type": "Allocate",
				"leaves_to_adjust": 2,
				"reason_for_adjustment": "HR",
			}
		).submit()
		tables = json.loads(json.dumps(fake.TABLES))
		leave_a = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTA")
		leave_a["fields"]["2M_Ngày phép đã dùng thêm 2 (manual)"] = 3
		fake.write_dump(self.dump, tables)
		summary = self.apply()
		self.assertEqual(summary["steps"]["leave"], {"skipped": 1, "unchanged": 1})
		self.assertEqual(frappe.db.get_value("Leave Adjustment", hr.name, "docstatus"), 1)
		self.assertEqual(
			frappe.db.count("Leave Adjustment", {"leave_allocation": allocation.name, "docstatus": 1}), 1
		)
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertIn(
			{"record": f"{F.LEAVE}:recLeaveTA", "reasons": ["leave_adjustment_of_hr"]},
			report["skipped"]["leave"],
		)

	def test_leave_applications_as_the_used_days_cancel_the_imports_own_adjustment_and_a_rerun_changes_nothing(
		self,
	):
		self.apply()
		allocation = frappe.db.get_value("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		days = frappe.db.get_value("Leave Allocation", allocation, "total_leaves_allocated")
		adjustments = {"leave_allocation": allocation, "docstatus": 1}
		self.assertEqual(frappe.db.count("Leave Adjustment", adjustments), 1)

		config = {"company": COMPANY, "leave_used": "leave_applications"}
		summary = self.apply(config=config)
		self.assertEqual(summary["errors"], 0, self.report.read_text(encoding="utf-8"))
		self.assertEqual(frappe.db.count("Leave Adjustment", adjustments), 0)
		self.assertEqual(frappe.db.count("Leave Adjustment", {**adjustments, "docstatus": 2}), 1)
		self.assertEqual(frappe.db.get_value("Leave Allocation", allocation, "total_leaves_allocated"), days)
		self.assertEqual(self.apply(config=config)["steps"]["leave"], {"unchanged": 2})

	def test_hr_manual_used_days_land_as_a_ledger_line_of_their_own_in_the_leave_applications_mode(self):
		manual = {
			"transaction_name": ["like", "VETHRM:MAN:%"],
			"transaction_type": "Leave Encashment",
			"docstatus": 1,
		}
		self.apply()
		self.assertEqual(
			frappe.db.count("Leave Ledger Entry", manual), 0
		)  # Lark's days are in the adjustment
		config = {"company": COMPANY, "leave_used": "leave_applications"}
		self.apply(config=config)
		self.apply(config=config)  # a second run writes no second line
		lines = frappe.get_all("Leave Ledger Entry", manual, ["transaction_name", "leaves"])
		self.assertEqual(
			{line.transaction_name: flt(line.leaves) for line in lines},
			{f"VETHRM:MAN:{F.LEAVE}:recLeaveTA": -1.0},  # the other record has no manual days
		)
		# The adjustment still holds the quarter days only, and the lines are in the balance hrms reports.
		allocation = frappe.db.get_value("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		self.assertEqual(
			flt(get_leave_balance_on("NV-T001", "Phép năm", "2026-12-31")),
			flt(frappe.db.get_value("Leave Allocation", allocation, "total_leaves_allocated")) - 1,
		)
		self.assertEqual(
			frappe.db.count("Leave Adjustment", {"leave_allocation": allocation, "docstatus": 1}), 0
		)
		self.apply(config={"company": COMPANY, "leave_used": "lark_adjustment"})
		self.assertEqual(frappe.db.count("Leave Ledger Entry", manual), 0)  # back to Lark's final cell

	def test_the_site_switch_names_leave_used_for_a_run_that_names_none_and_nobody_is_told(self):
		before = notices()
		self.apply()
		used = {"docstatus": 1, "reason_for_adjustment": lark_import.USED_REASON}
		self.assertEqual(frappe.db.count("Leave Adjustment", used), 1)  # the default: Lark's days reduce
		with patch.dict(frappe.local.conf, {lark_import.LEAVE_USED_SETTING: "leave_applications"}):
			self.apply()
			self.assertEqual(frappe.db.count("Leave Adjustment", used), 0)
			again = self.apply()
			self.assertEqual(frappe.db.count("Leave Adjustment", used), 0)  # a second run makes none
			self.assertEqual(again["steps"]["leave"], {"unchanged": 2})
			# A config that names it wins over the site.
			self.apply(config={"company": COMPANY, "leave_used": "lark_adjustment"})
			self.assertEqual(frappe.db.count("Leave Adjustment", used), 1)
		self.assertEqual(notices(), before)

	def late_early(
		self, kind: str = "Đi trễ", day: str = "2026-03-02", status: str = rules.APPROVED, annual: int = 1
	):
		"""A made-up request of NV-T001 (the import makes it), decided as the approval actions would."""
		doc = frappe.get_doc(
			{
				"doctype": "VET HR Request",
				"employee": "NV-T001",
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

	def late_early_adjustments(self) -> list:
		return frappe.get_all(
			"Leave Adjustment",
			{
				"employee": "NV-T001",
				"docstatus": 1,
				"reason_for_adjustment": late_early_leave.REASON,
			},
			["name", "leaves_to_adjust", "leave_allocation"],
		)

	def balance(self) -> float:
		return flt(get_leave_balance_on("NV-T001", "Phép năm", "2026-12-31"))

	def test_late_and_early_requests_on_annual_leave_deduct_a_quarter_day_each_and_follow_the_requests(self):
		config = {"company": COMPANY, "leave_used": "leave_applications"}
		self.apply(config=config)
		masters.install()
		start = self.balance()
		counted = [
			self.late_early("Đi trễ", "2026-03-02"),
			self.late_early("Đi trễ", "2026-03-03"),
			self.late_early("Về sớm", "2026-03-04"),
		]
		self.late_early("Đi trễ", "2026-03-05", annual=0)  # not on annual leave
		self.late_early("Về sớm", "2026-03-06", status=rules.PENDING)  # not decided
		self.late_early("Đi trễ", "2026-03-09", status=rules.REJECTED)
		self.late_early("Đi trễ", "2027-01-04")  # another year
		before = notices()

		summary = self.apply(config=config)
		self.assertEqual(summary["errors"], 0, self.report.read_text(encoding="utf-8"))
		self.assertEqual(summary["steps"]["leave"], {"updated": 1, "unchanged": 1})
		(adjustment,) = self.late_early_adjustments()
		self.assertEqual(adjustment.leaves_to_adjust, 0.75)
		self.assertAlmostEqual(self.balance(), start - 0.75, places=3)

		again = self.apply(config=config)  # a second run changes nothing
		self.assertEqual(again["steps"]["leave"], {"unchanged": 2})
		self.assertEqual([a.name for a in self.late_early_adjustments()], [adjustment.name])

		self.decide(counted[0], rules.CANCELLED)  # withdrawn later: the quarter day comes back
		self.apply(config=config)
		(adjustment,) = self.late_early_adjustments()
		self.assertEqual(adjustment.leaves_to_adjust, 0.5)
		self.assertAlmostEqual(self.balance(), start - 0.5, places=3)

		self.decide(counted[1], rules.REJECTED)
		self.decide(counted[2], rules.CANCELLED)
		self.apply(config=config)
		self.assertEqual(self.late_early_adjustments(), [])
		self.assertAlmostEqual(self.balance(), start, places=3)
		self.assertEqual(notices(), before)  # nobody is told, no ToDo

	def test_a_late_arrival_deducts_nothing_while_lark_adjustment_carries_the_used_days(self):
		self.apply()
		masters.install()
		self.late_early()
		self.apply()
		self.assertEqual(self.late_early_adjustments(), [])
		self.apply(config={"company": COMPANY, "leave_used": "leave_applications"})
		self.assertEqual(len(self.late_early_adjustments()), 1)  # the mode's slot replaced the used days one
		self.assertEqual(frappe.db.count("Leave Adjustment", {"docstatus": 1, "employee": "NV-T001"}), 1)
		self.apply()  # back to Lark's used days
		self.assertEqual(self.late_early_adjustments(), [])
		self.assertEqual(frappe.db.count("Leave Adjustment", {"docstatus": 1, "employee": "NV-T001"}), 1)

	def test_an_adjustment_of_hr_keeps_its_allocation_out_of_the_deduction(self):
		config = {"company": COMPANY, "leave_used": "leave_applications"}
		self.apply(config=config)
		masters.install()
		allocation = frappe.get_doc("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTA"})
		hr = frappe.get_doc(
			{
				"doctype": "Leave Adjustment",
				"employee": allocation.employee,
				"leave_type": allocation.leave_type,
				"leave_allocation": allocation.name,
				"posting_date": allocation.from_date,
				"adjustment_type": "Allocate",
				"leaves_to_adjust": 2,
				"reason_for_adjustment": "HR",
			}
		).submit()
		self.late_early()
		summary = self.apply(config=config)
		self.assertEqual(summary["steps"]["leave"], {"skipped": 1, "unchanged": 1})
		self.assertEqual(self.late_early_adjustments(), [])
		self.assertEqual(frappe.db.get_value("Leave Adjustment", hr.name, "docstatus"), 1)
		report = late_early_leave.report(2026)
		self.assertIn(allocation.employee, report["other_adjustment"])
		self.assertNotIn(allocation.employee, report["to_change"])

	def test_days_beyond_the_balance_are_not_deducted_and_the_record_is_listed(self):
		config = {"company": COMPANY, "leave_used": "leave_applications"}
		self.apply(config=config)
		masters.install()
		for day in ("2026-03-02", "2026-03-03", "2026-03-04"):
			self.late_early(day=day)
		real = late_early_leave.get_leave_balance_on
		taken = self.balance() - 0.5  # leave already taken, as if only half a day were left

		def balance_left(*args, **kwargs):
			return real(*args, **kwargs) - taken

		with patch.object(late_early_leave, "get_leave_balance_on", balance_left):
			self.apply(config=config)
			(adjustment,) = self.late_early_adjustments()
			self.assertEqual(adjustment.leaves_to_adjust, 0.5)
			short = [{"record": f"{F.LEAVE}:recLeaveTA", "days": 0.25}]
			self.assertEqual(
				json.loads(self.report.read_text(encoding="utf-8"))["late_early_leave_short"], short
			)
			self.assertIn("NV-T001", late_early_leave.report(2026)["short_of_balance"])
			again = self.apply(config=config)  # a second run changes nothing, and lists it again
			self.assertEqual(again["steps"]["leave"], {"unchanged": 2})
			self.assertEqual([a.name for a in self.late_early_adjustments()], [adjustment.name])
			self.assertEqual(
				json.loads(self.report.read_text(encoding="utf-8"))["late_early_leave_short"], short
			)

	def test_the_comparison_with_the_base_shows_the_balance_after_the_deduction(self):
		config = {"company": COMPANY, "leave_used": "leave_applications"}
		self.apply(config=config)
		masters.install()
		for day in ("2026-03-02", "2026-03-03", "2026-03-04"):
			self.late_early(day=day)
		# The Base closes 2026 with the balance it holds after its own 0.25 day for each of the three requests.
		tables = json.loads(json.dumps(fake.TABLES))
		leave_a = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTA")
		leave_a["fields"][leave_rules.BALANCE] = self.balance() - 0.75
		fake.write_dump(self.dump, tables)

		gap = leave_opening.compare(year=2027, dump_dir=str(self.dump))
		self.assertIn("NV-T001", gap["differ_by_size"]["up to 1"])  # ERP is higher by 0.75
		self.apply(config=config)
		report = leave_opening.compare(year=2027, dump_dir=str(self.dump))
		self.assertNotIn("NV-T001", [e for ids in report["differ_by_size"].values() for e in ids])
		self.assertEqual(report["counts"]["equal"], gap["counts"]["equal"] + 1)
		self.assertEqual(report["counts"]["erp_higher"], gap["counts"]["erp_higher"] - 1)

	def test_what_lark_does_not_give_is_never_cleared(self):
		self.apply()
		a = frappe.get_doc("Employee", "NV-T001")
		department = a.department
		a.custom_vn_dependant_details[0].db_set("registered_to", "2026-10-01")  # HR's entry, not in Lark
		tables = json.loads(json.dumps(fake.TABLES))
		for row in tables[F.HISTORY]:
			if M.link_ids(row["fields"].get("NV-ID")) == ["recEmpTA"]:
				row["fields"]["4M_LS-Phòng ban"] = "Phòng không có trong bảng 53"
		fake.write_dump(self.dump, tables)
		summary = self.apply()
		self.assertEqual(summary["steps"]["employees"].get("department_not_found"), 1)
		a = frappe.get_doc("Employee", "NV-T001")
		self.assertEqual(a.department, department)
		self.assertEqual(str(a.custom_vn_dependant_details[0].registered_to), "2026-10-01")

	def test_an_empty_lark_education_never_clears_the_rows_of_erp(self):
		self.apply()
		tables = json.loads(json.dumps(fake.TABLES))
		for column in (
			"4M_CN-Trình độ",
			"4M_CN-Trường Đại học",
			"4M_CN-Chuyên ngành",
			"4M_CN-Bằng cấp - chứng chỉ khác (nếu có)",
		):
			del tables[F.EMPLOYEES][0]["fields"][column]
		fake.write_dump(self.dump, tables)
		self.assertEqual(self.apply()["errors"], 0)
		self.assertEqual(len(frappe.get_doc("Employee", "NV-T001").education), 2)

	def test_an_email_erp_refuses_keeps_the_known_one(self):
		self.apply()
		before = frappe.db.get_value("Employee", "NV-T001", "personal_email")
		self.assertTrue(before)
		tables = json.loads(json.dumps(fake.TABLES))
		a = next(r for r in tables[F.EMPLOYEES] if r["record_id"] == "recEmpTA")
		a["fields"]["4M_CN-Email cá nhân"] = "[a@example](mailto://a@example)"  # no top-level domain
		fake.write_dump(self.dump, tables)
		summary = self.apply()
		self.assertEqual(summary["errors"], 0, self.report.read_text(encoding="utf-8"))
		self.assertEqual(frappe.db.get_value("Employee", "NV-T001", "personal_email"), before)
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertEqual(
			report["employee_values_not_imported"], {"personal_email_invalid": [f"{F.EMPLOYEES}:recEmpTA"]}
		)

	def test_used_days_beyond_the_allocation_keep_the_allocation(self):
		tables = json.loads(json.dumps(fake.TABLES))
		leave_b = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTB")
		leave_b["fields"]["2M_Ngày phép đã dùng thêm 2 (manual)"] = 9  # 6 days allocated
		fake.write_dump(self.dump, tables)
		summary = self.apply()
		self.assertEqual(summary["errors"], 0, self.report.read_text(encoding="utf-8"))
		allocation = frappe.get_doc("Leave Allocation", {lark_import.KEY: f"{F.LEAVE}:recLeaveTB"})
		self.assertEqual((allocation.docstatus, allocation.new_leaves_allocated), (1, 6))
		self.assertEqual(
			frappe.db.get_value(
				"Leave Adjustment", {"leave_allocation": allocation.name, "docstatus": 1}, "leaves_to_adjust"
			),
			6,
		)
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertEqual(
			report["leave_used_exceeds_allocation"],
			[{"record": f"{F.LEAVE}:recLeaveTB", "reasons": ["used_exceeds_allocation"], "shortfall": 3}],
		)

	def test_apply_is_refused_while_a_user_reads_every_employee(self):
		self.apply()
		# ERPNext keeps the role Employee only on a user linked to an Employee; without a User Permission
		# (create_user_permission off) that user reads every profile.
		user = make_user("lark-import-unrestricted@example.test")
		employee = frappe.get_doc("Employee", "NV-T001")  # active: the user of a Left employee is disabled
		employee.update({"user_id": user, "create_user_permission": 0})
		employee.save()
		frappe.get_doc("User", user).add_roles("Employee")
		with self.assertRaisesRegex(frappe.ValidationError, r"employee_read_unrestricted: 1 user\(s\)"):
			self.apply()
		# Limited to their own Employee record (and not its reports), the user no longer blocks the import.
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": user,
				"allow": "Employee",
				"for_value": "NV-T001",
				"hide_descendants": 1,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(self.apply()["errors"], 0)

	def test_an_employee_permission_that_reaches_descendants_does_not_limit_a_reader(self):
		self.apply()
		user = make_user("lark-import-descendants@example.test")
		employee = frappe.get_doc("Employee", "NV-T001")
		employee.update({"user_id": user, "create_user_permission": 0})
		employee.save()
		frappe.get_doc("User", user).add_roles("Employee")
		permission = frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Employee", "for_value": "NV-T001"}
		).insert(ignore_permissions=True)
		# Employee is a tree: without hide_descendants the permission still reaches every report below.
		self.assertEqual(permission.hide_descendants, 0)
		with self.assertRaisesRegex(frappe.ValidationError, r"employee_read_unrestricted: 1 user\(s\)"):
			self.apply()
		permission.db_set("hide_descendants", 1)
		self.assertEqual(self.apply()["errors"], 0)

	def test_apply_is_refused_when_the_config_company_is_missing(self):
		# Every Lark company mapped to an existing Company, but `company` itself is not on the site.
		config = {"company": "VET HRM No Such Company", "companies": {fake.LARK_COMPANY: COMPANY}}
		with self.assertRaisesRegex(
			frappe.ValidationError, "Companies not on this site: VET HRM No Such Company"
		):
			self.apply(config=config)

	def test_apply_is_refused_on_a_dump_with_ignored_fields(self):
		fake.write_dump(self.dump, ignored_fields={F.HISTORY: ["4M_LS Chi nhánh"]})
		before = counts()
		with self.assertRaisesRegex(frappe.ValidationError, "ignored_fields"):
			self.apply()
		self.assertEqual(counts(), before)

	def test_apply_is_refused_on_a_stale_dump_and_after_the_cutover(self):
		before = counts()
		dumped = M.moment(fake.DUMPED_AT)
		with patch.object(lark_import, "_now", return_value=dumped + timedelta(hours=49)):
			with self.assertRaisesRegex(frappe.ValidationError, "older than 48 hours"):
				self.apply()
		with patch.object(lark_import, "_now", return_value=M.moment("2027-01-01T08:00:00+07:00")):
			with self.assertRaisesRegex(frappe.ValidationError, "cutover"):
				self.apply()
			with patch.dict(frappe.local.conf, {M.CUTOVER_FLAG: 1}):
				with self.assertRaises(frappe.ValidationError) as refused:
					self.apply()
			self.assertNotIn("cutover", str(refused.exception))
		self.assertEqual(counts(), before)

	def test_a_dump_without_an_employee_lists_it_and_changes_nothing(self):
		self.apply()
		tables = json.loads(json.dumps(fake.TABLES))
		tables[F.EMPLOYEES] = [r for r in tables[F.EMPLOYEES] if r["record_id"] != "recEmpTA"]
		fake.write_dump(self.dump, tables)
		before = counts()
		summary = self.apply()
		self.assertEqual(counts(), before)
		self.assertEqual(summary["errors"], 0)
		for step, result in summary["steps"].items():
			self.assertEqual(set(result) - {"unchanged"}, set(), step)
		report = json.loads(self.report.read_text(encoding="utf-8"))
		self.assertEqual(report["missing_from_dump"]["employees"], [f"{F.EMPLOYEES}:recEmpTA"])
		self.assertTrue(frappe.db.exists("Employee", "NV-T001"))

	def test_a_second_apply_fails_on_the_lock_before_any_write(self):
		before = counts()
		with filelock(lark_import.LOCK, timeout=0):
			with self.assertRaises(LockTimeoutError):
				self.apply()
		self.assertEqual(counts(), before)
		self.assertFalse(self.report.exists())

	def test_a_remapping_dump_never_changes_a_bound_user(self):
		self.apply()
		with patch.object(identity, "_commit"):
			identity.provision(dump_dir=str(self.dump), apply=1, confirm=frappe.local.site)
		self.assertEqual(frappe.db.get_value("Employee", "NV-T001", "user_id"), fake.WORK_EMAIL_A)
		tables = json.loads(json.dumps(fake.TABLES))
		tables[F.USERS][0]["fields"]["2M_User Lark"] = [
			{"id": "ou_fake_user_other", "enterprise_email": "test.other@example.test"}
		]
		fake.write_dump(self.dump, tables)
		self.assertEqual(self.apply()["errors"], 0)
		self.assertEqual(
			frappe.db.get_value("Employee", "NV-T001", ["user_id", "custom_lark_user_id"]),
			(fake.WORK_EMAIL_A, "ou_fake_user_other"),
		)
		self.assertIn("NV-T001", identity.provision(dump_dir=str(self.dump))["drift"])
		self.assertEqual(frappe.db.get_value("Employee", "NV-T001", "user_id"), fake.WORK_EMAIL_A)

	def test_stage_import_skips_the_payroll_field_when_absent(self):
		meta = frappe._dict(has_field=lambda field: False)
		values = {"employee_type_name": "Lark Test Stage", "custom_vn_stage_code": "TV"}
		with (
			patch.object(frappe, "get_meta", return_value=meta),
			patch.object(frappe.db, "exists", return_value=False),
			patch.object(frappe, "get_doc") as get_doc,
		):
			self.assertEqual(lark_import._stage(values), "created")
		self.assertNotIn("custom_vn_stage_code", get_doc.call_args.args[0])
		self.assertEqual(values["custom_vn_stage_code"], "TV")

	def test_stage_import_writes_the_payroll_field_when_present(self):
		meta = frappe._dict(has_field=lambda field: True)
		values = {"employee_type_name": "Lark Test Stage", "custom_vn_stage_code": "TV"}
		with (
			patch.object(frappe, "get_meta", return_value=meta),
			patch.object(frappe.db, "exists", return_value=False),
			patch.object(frappe, "get_doc") as get_doc,
		):
			self.assertEqual(lark_import._stage(values), "created")
		self.assertEqual(get_doc.call_args.args[0]["custom_vn_stage_code"], "TV")

	def test_apply_is_refused_while_a_personal_field_is_below_the_hr_level(self):
		make_property_setter("Employee", "bio", "permlevel", 0, "Int", validate_fields_for_doctype=False)
		frappe.clear_cache(doctype="Employee")
		before = counts()
		with self.assertRaisesRegex(
			frappe.ValidationError, r"personal_fields_open \(permlevel < 7\): Employee\.bio"
		):
			self.apply()
		self.assertEqual(counts(), before)

	def test_apply_is_refused_while_a_field_of_the_patch_is_missing(self):
		with patch.object(lark_import, "_missing_fields", return_value=["Employee.custom_vn_citizen_id"]):
			with self.assertRaisesRegex(frappe.ValidationError, "fields missing, run bench migrate"):
				self.apply()

	def test_apply_is_refused_without_its_guards(self):
		before = counts()
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			self.run_import(apply=1, confirm="another.site")
		with self.assertRaisesRegex(frappe.ValidationError, "config.company is not set"):
			self.apply(config={})
		# Outside the test runner every site needs the flag, production or not.
		for env in ("production", "staging", "test", None):  # "test": a restore drill holds production data
			with patch.object(frappe, "in_test", False), patch.dict(frappe.local.conf, {"vet_env": env}):
				with self.assertRaisesRegex(frappe.ValidationError, "vet_hrm_import_allowed"):
					self.apply()
		frappe.db.set_single_value("HR Settings", "emp_created_by", "Naming Series")
		with self.assertRaisesRegex(frappe.ValidationError, "Employee Number"):
			self.apply()
		self.assertEqual(counts(), before)


class TestAccess(LarkImportCase):
	"""Dependants and contracts hold personal data: only HR Manager and HR User read them, not an employee who reads
	their own Employee record."""

	EMPLOYEE_USER = "lark-import-employee@example.test"
	HR_USER = "lark-import-hr@example.test"

	def setUp(self):
		super().setUp()
		commit = patch.object(lark_import, "_commit")
		commit.start()
		self.addCleanup(commit.stop)
		self.addCleanup(frappe.clear_cache, doctype="Employee")  # runs after the rollback below
		frappe.db.savepoint("lark_access_test")
		self.addCleanup(frappe.db.rollback, save_point="lark_access_test")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.db.set_single_value("HR Settings", "emp_created_by", "Employee Number")
		level_personal_fields()
		self.run_import(apply=1, confirm=frappe.local.site)
		for user, role in ((self.EMPLOYEE_USER, "Employee"), (self.HR_USER, "HR User")):
			if not frappe.db.exists("User", user):
				frappe.get_doc(
					{
						"doctype": "User",
						"email": user,
						"first_name": "Lark Import Test",
						"send_welcome_email": 0,
						"roles": [{"role": role}],
					}
				).insert(ignore_permissions=True)
		employee = frappe.get_doc("Employee", "NV-T001")
		employee.user_id = self.EMPLOYEE_USER
		employee.create_user_permission = 1
		employee.save(ignore_permissions=True)

	def dependants_via_list(self) -> str:
		try:
			rows = frappe.get_list(
				"VET Employee Dependant",
				parent_doctype="Employee",
				filters={"parent": "NV-T001"},
				fields=["full_name", "tax_id", "birth_date", "relation", "registered_from", "registered_to"],
			)
		except frappe.PermissionError:
			return ""
		return json.dumps(rows, default=str)

	def employee_as_read(self) -> dict:
		doc = frappe.get_doc("Employee", "NV-T001")
		doc.check_permission("read")
		doc.apply_fieldlevel_read_permissions()
		return doc.as_dict()

	def test_an_employee_reads_their_record_but_no_dependant_or_contract(self):
		frappe.set_user(self.EMPLOYEE_USER)
		self.assertTrue(frappe.has_permission("Employee", "read", doc="NV-T001"))
		listed = self.dependants_via_list()
		self.assertNotIn("Test Dependant A1", listed)
		self.assertNotIn("TAXFAKE0001", listed)
		record = self.employee_as_read()
		self.assertEqual(record.get("first_name"), "Test Employee A")
		text = json.dumps(record.get("custom_vn_dependant_details") or [], default=str)
		self.assertNotIn("Test Dependant A1", text)
		self.assertNotIn("TAXFAKE0001", text)
		# Personal data of allow-list v2 sits at the HR-only level.
		text = json.dumps(record, default=str)
		self.assertNotIn("CCCDFAKE0001", text)
		self.assertNotIn("BHXHFAKE0001", text)
		try:
			contracts = frappe.get_list("VET Employment Contract", fields=["name", "contract_number"])
		except frappe.PermissionError:
			contracts = []
		self.assertEqual(contracts, [])
		name = frappe.db.get_value("VET Employment Contract", {"employee": "NV-T001"})
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc("VET Employment Contract", name).check_permission("read")

	def test_hr_user_reads_dependants_and_contracts(self):
		frappe.set_user(self.HR_USER)
		self.assertIn("TAXFAKE0001", self.dependants_via_list())
		rows = self.employee_as_read()["custom_vn_dependant_details"]
		self.assertEqual(
			[(r["full_name"], r["tax_id"]) for r in rows], [("Test Dependant A1", "TAXFAKE0001")]
		)
		self.assertEqual(self.employee_as_read()["custom_vn_citizen_id"], "CCCDFAKE0001")
		self.assertEqual(len(frappe.get_list("VET Employment Contract", filters={"employee": "NV-T001"})), 2)
