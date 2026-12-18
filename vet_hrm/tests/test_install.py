import frappe
from frappe.tests import IntegrationTestCase

from vet_hrm.setup import install


class TestInstall(IntegrationTestCase):
	def test_the_app_is_installed_with_its_module(self):
		self.assertIn("vet_hrm", frappe.get_installed_apps())
		self.assertEqual(frappe.db.get_value("Module Def", "VET HRM", "app_name"), "vet_hrm")

	def test_it_requires_erpnext_hrms_and_vet_erp(self):
		self.assertEqual(
			frappe.get_hooks("required_apps", app_name="vet_hrm"), ["erpnext", "hrms", "vet_erp"]
		)

	def test_employee_fields_and_salary_components(self):
		install()  # safe to run again
		meta = frappe.get_meta("Employee")
		self.assertEqual(meta.get_field("custom_vn_dependants").fieldtype, "Int")
		self.assertEqual(meta.get_field("custom_vn_pit_commitment").fieldtype, "Check")
		memo = frappe.db.get_value(
			"Salary Component",
			"Thu nhap tinh thue",
			["do_not_include_in_total", "do_not_include_in_accounts"],
		)
		self.assertEqual(tuple(memo), (1, 1))
		self.assertIn("TNTT <= 10000000", frappe.db.get_value("Salary Component", "Thue TNCN", "formula"))
