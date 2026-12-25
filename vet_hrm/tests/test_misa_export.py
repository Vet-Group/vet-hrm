"""The MISA payroll sheet and the MISA fields of Employee on made-up people and amounts. Pay records are written straight
to the database (no controller): what is under test is who may download, what the file holds and which slips stop it."""

import io
import random
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from openpyxl import load_workbook

from vet_hrm import access_fields as A
from vet_hrm.errors import VetHrmError
from vet_hrm.payroll import misa, misa_export
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests.test_access import make_user, raw_insert
from vet_hrm.tests.test_lark_import import COMPANY, ensure_company

VIEWER = "misa-viewer@example.test"
HR = "misa-hr@example.test"
PLAIN = "misa-employee@example.test"
CODE = "VET901"
MONTH = "2027-01"
STRUCTURE = "VET MISA Test Structure"


def make_employee(number: str, **values) -> str:
	return (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"employee_number": number,
				"first_name": "Misa Test",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"company": COMPANY,
				"status": "Active",
				**values,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def month_record(month: str) -> str:
	"""The payroll month of the test company, written straight to the database (its name is the month)."""
	if not frappe.db.exists(misa_export.DOCTYPE, month):
		doc = frappe.get_doc({"doctype": misa_export.DOCTYPE, "month": month, "company": COMPANY})
		doc.name = month
		doc.db_insert()
	return month


def make_slip(month: str, employee: str, rng: random.Random) -> dict:
	"""A submitted slip of `month` and the salary row it is read with; the amounts drawn, returned for the asserts."""
	earnings, deductions = fake.amount(rng), fake.amount(rng)
	raw_insert(
		{
			"doctype": "Salary Slip",
			"employee": employee,
			"company": COMPANY,
			"custom_vn_payroll_month": month,
			"salary_structure": STRUCTURE,
			"posting_date": "2027-01-31",
			"start_date": "2027-01-01",
			"end_date": "2027-01-31",
			"docstatus": 1,
			"currency": "VND",
			"exchange_rate": 1,
			"gross_pay": earnings,
			"total_deduction": deductions,
			"net_pay": earnings - deductions,
			"earnings": [{"salary_component": "Luong theo cong", "abbr": "LTC", "amount": earnings}],
			"deductions": [{"salary_component": "BHXH NLD", "abbr": "BHXH", "amount": deductions}],
		}
	)
	si_base = fake.amount(rng)
	raw_insert(
		{
			"doctype": "Salary Structure Assignment",
			"employee": employee,
			"company": COMPANY,
			"salary_structure": STRUCTURE,
			"from_date": "2027-01-01",
			"docstatus": 1,
			"base": earnings,
			"custom_vn_si_base": si_base,
		}
	)
	return {"earnings": earnings, "deductions": deductions, "si_base": si_base}


class TestMisaExport(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		make_user(VIEWER, A.VIEWER)
		make_user(HR, "HR User")
		make_user(PLAIN, "Employee")
		rng = random.Random(11)
		month_record(MONTH)
		cls.coded = make_employee(
			"MISA-T1", custom_misa_code=CODE, custom_vn_scale_title="Title of the scale"
		)
		cls.uncoded = make_employee("MISA-T2")
		cls.amounts = make_slip(MONTH, cls.coded, rng)
		make_slip(MONTH, cls.uncoded, rng)

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		# The tests of a class share one transaction: each starts from the same state.
		frappe.db.savepoint("misa_test")
		self.addCleanup(frappe.db.rollback, save_point="misa_test")
		frappe.local.response.clear()
		frappe.local.response_headers.clear()

	def download(self, user: str, **kwargs):
		frappe.set_user(user)
		misa_export.download(MONTH, **kwargs)
		return load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active

	def test_the_download_reads_only(self):
		verbs = list(frappe.allowed_http_methods_for_whitelisted_func[misa_export.download])
		self.assertIn("GET", verbs)
		self.assertNotIn("POST", verbs)

	def test_a_slip_without_a_code_stops_the_file_and_is_named_by_id_only(self):
		for user in ("Administrator", HR, VIEWER):
			frappe.set_user(user)
			with self.assertRaises(VetHrmError) as caught:
				misa_export.download(MONTH)
			message = str(caught.exception)
			self.assertIn(self.uncoded, message)
			self.assertNotIn(self.coded, message)
			self.assertNotIn(str(self.amounts["earnings"]), message)
			self.assertNotIn("filecontent", frappe.local.response)

	def test_with_the_override_the_file_holds_every_slip_and_the_uncoded_one_has_an_empty_code(self):
		for user in ("Administrator", HR, VIEWER):
			sheet = self.download(user, allow_missing_code=1)
			self.assertEqual([c.value for c in sheet[1]], list(misa.COLUMNS))
			self.assertEqual(sheet.max_row, 3)
			rows = {r[0].value or "": r for r in sheet.iter_rows(min_row=2)}
			self.assertEqual(set(rows), {CODE, ""})
			mine = rows[CODE]
			named = dict(zip(misa.COLUMNS, (c.value for c in mine), strict=True))
			self.assertEqual(named["Chức danh"], "Title of the scale")
			self.assertEqual(named["Lương cơ bản"], self.amounts["earnings"])
			self.assertEqual(named["Lương đóng BH"], self.amounts["si_base"])
			self.assertEqual(named["BHXH nhân viên đóng"], self.amounts["deductions"])
			self.assertEqual(frappe.local.response["display_content_as"], "attachment")
			self.assertEqual(frappe.local.response_headers["Cache-Control"], "private, no-store")

	def test_a_failure_of_the_file_is_told_and_logged_without_its_message(self):
		pay = str(self.amounts["earnings"])
		frappe.set_user(HR)
		with (
			patch.object(misa, "workbook_bytes", side_effect=ValueError(pay)),
			patch.object(frappe, "log_error") as log,
			self.assertRaises(VetHrmError) as caught,
		):
			misa_export.download(MONTH, allow_missing_code=1)
		self.assertEqual(str(caught.exception), f"ValueError on {misa_export.DOCTYPE} {MONTH}")
		log.assert_called_once_with(
			title=f"ValueError in the MISA file of {MONTH}", message="ValueError", defer_insert=True
		)
		self.assertNotIn("filecontent", frappe.local.response)

	def test_a_draft_slip_stops_the_file_with_what_to_do_and_no_error_is_logged(self):
		slip = {"employee": self.uncoded, "custom_vn_payroll_month": MONTH}
		frappe.db.set_value("Salary Slip", slip, "docstatus", 0)
		frappe.set_user(HR)
		with patch.object(frappe, "log_error") as log, self.assertRaises(VetHrmError) as caught:
			misa_export.download(MONTH, allow_missing_code=1)
		self.assertIn(f"1 slips of {MONTH} are not submitted yet", str(caught.exception))
		log.assert_not_called()

	def test_a_user_who_does_not_read_pay_is_refused(self):
		frappe.set_user(PLAIN)
		with self.assertRaises(frappe.PermissionError):
			misa_export.download(MONTH, allow_missing_code=1)
		self.assertNotIn("filecontent", frappe.local.response)

	def test_a_slip_without_a_salary_row_stops_the_file_even_with_the_override(self):
		frappe.db.delete("Salary Structure Assignment", {"employee": self.coded})
		frappe.set_user("Administrator")
		with self.assertRaises(VetHrmError) as caught:
			misa_export.download(MONTH, allow_missing_code=1)
		self.assertIn(self.coded, str(caught.exception))

	def test_a_month_without_slips_is_refused(self):
		empty = month_record("2027-02")
		frappe.set_user("Administrator")
		with self.assertRaises(VetHrmError):
			misa_export.download(empty)

	def test_a_month_of_2026_has_no_export(self):
		past = month_record("2026-12")
		frappe.set_user("Administrator")
		with self.assertRaises(VetHrmError):
			misa_export.download(past)

	def test_the_pay_level_gate_alone_refuses_a_user_without_it(self):
		frappe.set_user(PLAIN)
		with self.assertRaises(frappe.PermissionError):
			misa_export.require_pay_reader()
		frappe.set_user(VIEWER)
		misa_export.require_pay_reader()

	def test_a_month_with_more_than_the_default_page_of_slips_is_exported_whole(self):
		many = month_record("2027-03")
		for _ in range(25):
			make_slip(many, self.coded, random.Random(3))
		frappe.set_user("Administrator")
		misa_export.download(many)
		sheet = load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active
		self.assertEqual(sheet.max_row, 26)

	def test_a_slip_the_user_cannot_see_stops_the_file(self):
		frappe.set_user(VIEWER)
		with patch("frappe.db.count", return_value=99), self.assertRaises(frappe.PermissionError):
			misa_export.download(MONTH, allow_missing_code=1)

	def test_lines_that_do_not_add_up_to_the_gross_pay_stop_the_file_even_with_the_override(self):
		frappe.db.set_value("Salary Slip", {"employee": self.coded}, "gross_pay", 1)
		frappe.set_user("Administrator")
		with self.assertRaises(VetHrmError) as caught:
			misa_export.download(MONTH, allow_missing_code=1)
		self.assertIn(self.coded, str(caught.exception))

	def test_a_repeated_component_is_added_up_not_overwritten(self):
		slip = frappe.db.get_value("Salary Slip", {"employee": self.coded}, "name")
		row = frappe.get_all("Salary Detail", {"parent": slip, "abbr": "LTC"}, ["name", "amount"])[0]
		frappe.db.set_value("Salary Detail", row.name, "amount", row.amount - 1)
		frappe.get_doc(
			{
				"doctype": "Salary Detail",
				"parent": slip,
				"parenttype": "Salary Slip",
				"parentfield": "earnings",
				"salary_component": "Luong theo cong",
				"abbr": "LTC",
				"amount": 1,
				"name": frappe.generate_hash(length=12),
			}
		).db_insert()
		sheet = self.download("Administrator", allow_missing_code=1)
		named = {
			dict(zip(misa.COLUMNS, (c.value for c in r), strict=True))["Mã nhân viên (*)"]: r
			for r in sheet.iter_rows(min_row=2)
		}
		self.assertEqual(named[CODE][3].value, self.amounts["earnings"])

	def test_a_misa_code_is_unique_among_employees_and_an_empty_one_is_not(self):
		with self.assertRaises((frappe.UniqueValidationError, frappe.DuplicateEntryError)):
			make_employee("MISA-T3", custom_misa_code=CODE)
		make_employee("MISA-T4", custom_misa_code="")
		make_employee("MISA-T5", custom_misa_code="")

	def test_the_fields_exist_with_the_labels_and_units_decided(self):
		meta = frappe.get_meta("Employee")
		self.assertEqual(meta.get_field("custom_misa_code").label, "Mã nhân viên MISA")
		self.assertEqual(meta.get_field("custom_misa_unit").options.split("\n"), ["", *misa.UNITS])
		self.assertEqual(meta.get_field("custom_vn_scale_title").label, "Chức danh theo thang bảng lương")
		self.assertTrue(meta.get_field("designation"))  # the work title stays as it is
