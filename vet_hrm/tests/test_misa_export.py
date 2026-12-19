"""The MISA payroll sheet and the MISA fields of Employee on made-up people and amounts. Pay records are written straight
to the database (no controller): what is under test is who may download, what the file holds and which slips stop it."""

import io
import random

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


def make_slip(entry: str, employee: str, rng: random.Random) -> dict:
	"""A submitted slip of `entry` and the salary row it is read with; the amounts drawn, returned for the asserts."""
	earnings, deductions = fake.amount(rng), fake.amount(rng)
	raw_insert(
		{
			"doctype": "Salary Slip",
			"employee": employee,
			"company": COMPANY,
			"payroll_entry": entry,
			"salary_structure": STRUCTURE,
			"posting_date": "2027-01-31",
			"start_date": "2027-01-01",
			"end_date": "2027-01-31",
			"docstatus": 1,
			"currency": "VND",
			"exchange_rate": 1,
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
		cls.entry = raw_insert(
			{
				"doctype": "Payroll Entry",
				"company": COMPANY,
				"posting_date": "2027-01-31",
				"start_date": "2027-01-01",
				"end_date": "2027-01-31",
				"docstatus": 1,
			}
		)
		cls.coded = make_employee(
			"MISA-T1", custom_misa_code=CODE, custom_vn_scale_title="Title of the scale"
		)
		cls.uncoded = make_employee("MISA-T2")
		cls.amounts = make_slip(cls.entry, cls.coded, rng)
		make_slip(cls.entry, cls.uncoded, rng)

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
		misa_export.download(self.entry, **kwargs)
		return load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active

	def test_the_download_is_a_get_method(self):
		self.assertEqual(
			list(frappe.allowed_http_methods_for_whitelisted_func[misa_export.download]), ["GET"]
		)

	def test_a_slip_without_a_code_stops_the_file_and_is_named_by_id_only(self):
		for user in ("Administrator", HR, VIEWER):
			frappe.set_user(user)
			with self.assertRaises(VetHrmError) as caught:
				misa_export.download(self.entry)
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

	def test_a_user_who_does_not_read_pay_is_refused(self):
		frappe.set_user(PLAIN)
		with self.assertRaises(frappe.PermissionError):
			misa_export.download(self.entry, allow_missing_code=1)
		self.assertNotIn("filecontent", frappe.local.response)

	def test_a_slip_without_a_salary_row_stops_the_file_even_with_the_override(self):
		frappe.db.delete("Salary Structure Assignment", {"employee": self.coded})
		frappe.set_user("Administrator")
		with self.assertRaises(VetHrmError) as caught:
			misa_export.download(self.entry, allow_missing_code=1)
		self.assertIn(self.coded, str(caught.exception))

	def test_a_payroll_entry_without_slips_is_refused(self):
		empty = raw_insert({"doctype": "Payroll Entry", "company": COMPANY, "docstatus": 1})
		frappe.set_user("Administrator")
		with self.assertRaises(VetHrmError):
			misa_export.download(empty)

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
