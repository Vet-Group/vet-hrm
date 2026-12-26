import frappe
from frappe.tests import IntegrationTestCase

from vet_hrm.setup import DEPENDANT_PERMLEVEL, REMINDERS, install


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
		for name in ("Thue TNCN", "Thue TNCN 10%"):  # PIT is withheld on the slip, not a memo line
			flags = ["do_not_include_in_total", "do_not_include_in_accounts", "is_income_tax_component"]
			self.assertEqual(list(frappe.db.get_value("Salary Component", name, flags)), [0, 0, 1], name)

	def test_lark_import_fields_and_hr_only_permlevel(self):
		install()
		for doctype in ("Employee", "Department", "Designation", "Holiday List", "Leave Allocation"):
			field = frappe.get_meta(doctype).get_field("custom_lark_legacy_key")
			self.assertEqual((field.unique, field.read_only, field.permlevel), (1, 1, 0), doctype)
		table = frappe.get_meta("Employee").get_field("custom_vn_dependant_details")
		self.assertEqual((table.options, table.permlevel), ("VET Employee Dependant", DEPENDANT_PERMLEVEL))
		levels = {df.permlevel for df in frappe.get_meta("VET Employee Dependant").fields}
		self.assertEqual(levels, {DEPENDANT_PERMLEVEL})
		self.assertEqual(frappe.get_meta("Employee").get_field("custom_lark_company").read_only, 1)
		rules = frappe.get_all(
			"Custom DocPerm",
			filters={"parent": "Employee", "permlevel": DEPENDANT_PERMLEVEL},
			fields=["role", "read", "write"],
		)
		self.assertEqual(
			sorted((r.role, r.read, r.write) for r in rules), [("HR Manager", 1, 1), ("HR User", 1, 1)]
		)
		contract = {p.role for p in frappe.get_meta("VET Employment Contract").permissions}
		self.assertEqual(contract, {"HR Manager", "HR User"})

	def test_no_rule_at_level_1_and_an_hr_change_is_kept(self):
		# hrms 16.62.0 has rules at level 1 of its own, for its ctc field: take them out to see what this install adds.
		frappe.db.delete("Custom DocPerm", {"parent": "Employee", "permlevel": 1})
		install()
		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Employee", "permlevel": 1}))
		rule = frappe.db.get_value(
			"Custom DocPerm", {"parent": "Employee", "role": "HR User", "permlevel": DEPENDANT_PERMLEVEL}
		)
		frappe.db.set_value("Custom DocPerm", rule, "write", 0)
		install()  # a later migrate
		self.assertEqual(frappe.db.get_value("Custom DocPerm", rule, "write"), 0)

	def test_no_field_sits_at_level_1_of_the_employee_which_hrms_opens_to_the_role_employee(self):
		employee = frappe.get_meta("Employee")
		for meta in (employee, *(frappe.get_meta(table.options) for table in employee.get_table_fields())):
			self.assertEqual([df.fieldname for df in meta.fields if df.permlevel == 1], [], meta.name)

	def test_hr_reminders_are_turned_off_once(self):
		from vet_hrm.patches import turn_off_hr_reminders

		for field in REMINDERS:
			frappe.db.set_single_value("HR Settings", field, 1)
		install()  # a later migrate leaves HR's choice
		self.assertEqual({frappe.db.get_single_value("HR Settings", f) for f in REMINDERS}, {1})
		turn_off_hr_reminders.execute()
		self.assertEqual({frappe.db.get_single_value("HR Settings", f) for f in REMINDERS}, {0})
