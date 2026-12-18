"""The walls of `vet_hrm.access` on made-up people and amounts (`fake_pay`). Pay records are written straight to the
database (no controller): what is under test is who reads them, not how hrms computes them."""

import json
import re
from pathlib import Path
from unittest.mock import patch

import frappe
import frappe.desk.reportview
from frappe.desk.form.load import getdoc
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate
from frappe.utils.global_search import rebuild_for_doctype, search
from frappe.www.printview import get_context

from vet_hrm import access
from vet_hrm import access_fields as A
from vet_hrm.tests.fake_pay import fake_amount, fake_phone, fake_words
from vet_hrm.tests.test_lark_import import COMPANY, ensure_company

HR_MANAGER = frozenset(
	{"read", "write", "create", "delete", "submit", "cancel", "amend", "print", "report", "export"}
)
HR_USER = frozenset({"read", "write", "create", "submit", "print", "report", "export"})
VIEW = frozenset({"read", "print", "report"})
RW, R = frozenset({"read", "write"}), frozenset({"read"})
# Pay DocTypes with a listed amount field, themselves or in a child table.
WITH_AMOUNTS = {
	"Salary Slip",
	"Salary Structure Assignment",
	"Additional Salary",
	"Employee Advance",
	"Leave Encashment",
	"Employee Incentive",
	"Retention Bonus",
}

LIMITED = "access-employee-limited@example.test"  # Employee, with a User Permission on their own Employee
OPEN = "access-employee-open@example.test"  # Employee, without one
SELF_SERVICE = "access-self-service@example.test"
HR = "access-hr@example.test"
VIEWER = "access-viewer@example.test"


def raw_insert(values: dict) -> str:
	doc = frappe.get_doc(values)
	doc.name = frappe.generate_hash(length=12)
	doc.set_parent_in_children()
	doc.db_insert()
	for child in doc.get_all_children():
		child.name = frappe.generate_hash(length=12)
		child.db_insert()
	return doc.name


def make_employee(number: str, user: str, user_permission: int) -> str:
	frappe.get_doc(
		{"doctype": "User", "email": user, "first_name": "Access Test", "send_welcome_email": 0}
	).insert(ignore_permissions=True)
	doc = frappe.get_doc(
		{
			"doctype": "Employee",
			"employee_number": number,
			"first_name": "Access Test",
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2020-01-01",
			"company": COMPANY,
			"status": "Active",
			"user_id": user,
			"create_user_permission": user_permission,
		}
	).insert(ignore_permissions=True)
	frappe.get_doc("User", user).add_roles("Employee")
	return doc.name


def make_user(email: str, role: str) -> None:
	frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "Access Test",
			"send_welcome_email": 0,
			"roles": [{"role": role}],
		}
	).insert(ignore_permissions=True)


def plain(html: str) -> str:
	"""`html` with the group separators of numbers taken out, so a formatted amount reads as its digits."""
	return re.sub(r"(?<=\d)[.,\u00a0 ](?=\d{3}(?!\d))", "", html)


def getdoc_response(doctype: str, name: str) -> str:
	frappe.local.response = frappe._dict(docs=[])
	getdoc(doctype, name)
	return frappe.as_json(frappe.local.response)


class TestAccess(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		cls.mine = make_employee("ACCESS-T1", LIMITED, 1)
		cls.other = make_employee("ACCESS-T2", OPEN, 0)
		make_user(SELF_SERVICE, "Employee Self Service")
		make_user(HR, "HR User")
		make_user(VIEWER, A.VIEWER)
		cls.amount, cls.line, cls.words = fake_amount(), fake_amount(), fake_words()
		cls.records = {"Salary Slip": [], "Salary Structure Assignment": [], "Employee Grievance": []}
		for employee in (cls.mine, cls.other):
			cls.records["Salary Slip"].append(
				raw_insert(
					{
						"doctype": "Salary Slip",
						"employee": employee,
						"company": COMPANY,
						"posting_date": nowdate(),
						"docstatus": 1,
						"net_pay": cls.amount,
						"total_in_words": cls.words,
						"earnings": [{"salary_component": "Phu cap an trua", "amount": cls.line}],
					}
				)
			)
			cls.records["Salary Structure Assignment"].append(
				raw_insert(
					{
						"doctype": "Salary Structure Assignment",
						"employee": employee,
						"company": COMPANY,
						"from_date": nowdate(),
						"docstatus": 1,
						"base": cls.amount,
					}
				)
			)
			cls.records["Employee Grievance"].append(
				raw_insert(
					{
						"doctype": "Employee Grievance",
						"raised_by": employee,
						"subject": "Access test",
						"date": nowdate(),
						"description": cls.words,
					}
				)
			)

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		# A bench built without assets (CI) has no assets.json, which the print view's stylesheet tag reads.
		assets = frappe.utils.get_assets_json
		self.enterContext(patch("frappe.utils.get_assets_json", lambda: assets() or {}))

	def listed(self, doctype: str, **kwargs) -> list:
		try:
			return frappe.get_list(doctype, filters={"name": ["in", self.records[doctype]]}, **kwargs)
		except frappe.PermissionError:
			return []

	def test_the_full_role_set_of_each_doctype(self):
		for doctype in A.PAY_DOCTYPES:
			self.assertTrue(frappe.get_meta(doctype).is_submittable, doctype)
			expected = {("HR Manager", 0, HR_MANAGER), ("HR User", 0, HR_USER), (A.VIEWER, 0, VIEW)}
			if doctype in WITH_AMOUNTS:
				expected |= {("HR Manager", 8, RW), ("HR User", 8, RW), (A.VIEWER, 8, R)}
			self.assertEqual(access.current_rules(doctype), expected, doctype)
		grievance = {
			("HR Manager", 0, HR_MANAGER),
			("HR User", 0, HR_USER),
			("HR Manager", 7, RW),
			("HR User", 7, RW),
		}
		self.assertEqual(access.current_rules(A.GRIEVANCE), grievance)
		for doctype in A.FULL_RULES:
			roles = {p.role for p in frappe.get_meta(doctype).permissions}
			self.assertFalse(roles & {"Employee", "Employee Self Service", "System Manager"}, doctype)

	def test_settings_and_read_tracking_after_migrate(self):
		for doctype, field in A.SETTINGS:
			frappe.db.set_single_value(doctype, field, 1)
		for path in frappe.get_hooks("after_migrate", app_name="vet_hrm"):
			frappe.get_attr(path)()
		self.assertEqual(access.settings_that_differ(), [])
		self.assertEqual({frappe.db.get_single_value(d, f) for d, f in A.SETTINGS}, {0})
		for doctype in A.TRACK_VIEWS:
			self.assertEqual(frappe.get_meta(doctype).track_views, 1, doctype)
		patches = Path(frappe.get_app_path("vet_hrm", "patches.txt")).read_text(encoding="utf-8")
		self.assertIn("vet_hrm.patches.access_baseline", patches.splitlines())

	def test_field_walk(self):
		for doctype in A.PAY_DOCTYPES:
			for meta in (frappe.get_meta(doctype), *map(frappe.get_meta, access._child_tables(doctype))):
				for df in meta.fields:
					if df.fieldtype == "Currency" or "in_words" in df.fieldname:
						self.assertGreaterEqual(df.permlevel, A.PAY, f"{meta.name}.{df.fieldname}")
		for doctype, levels in A.FIELDS.items():
			meta = frappe.get_meta(doctype)
			for level, fields in levels.items():
				for field in fields:
					df = meta.get_field(field)
					self.assertIsNotNone(df, f"{doctype}.{field}")
					self.assertEqual(df.permlevel, level, f"{doctype}.{field}")
					self.assertTrue(
						frappe.db.exists(
							"Property Setter",
							{"doc_type": doctype, "field_name": field, "property": "permlevel"},
						),
						f"{doctype}.{field}",
					)
					if level == A.PAY and not meta.istable:
						self.assertEqual(
							(df.in_list_view, df.in_standard_filter), (0, 0), f"{doctype}.{field}"
						)
					if level == A.PII:
						self.assertEqual(df.in_global_search, 0, f"{doctype}.{field}")
		# Where a listed field sits outside the DocTypes of full rules (Salary Structure, Employee), HR reads its level.
		for doctype, level in access.level_rules_elsewhere():
			roles = set(
				frappe.get_all("Custom DocPerm", {"parent": doctype, "permlevel": level}, pluck="role")
			)
			self.assertIn("HR Manager", roles, f"{doctype} level {level}")
			self.assertNotIn(A.VIEWER, roles, f"{doctype} level {level}")

	def test_employee_users_read_no_slip_assignment_or_grievance(self):
		for user in (LIMITED, OPEN, SELF_SERVICE):
			frappe.set_user(user)
			for doctype, names in self.records.items():
				self.assertEqual(self.listed(doctype), [], f"{user} {doctype}")
				for name in names:  # their own record too, until self-service pages
					self.assertFalse(frappe.has_permission(doctype, "read", doc=name), f"{user} {doctype}")

	def test_hr_reads_all(self):
		frappe.set_user(HR)
		for doctype, names in self.records.items():
			self.assertEqual(len(self.listed(doctype)), len(names), doctype)
		self.assertIn(str(self.amount), getdoc_response("Salary Slip", self.records["Salary Slip"][1]))
		self.assertIn(self.words, getdoc_response(A.GRIEVANCE, self.records[A.GRIEVANCE][1]))

	def test_the_viewer_reads_pay_but_no_personal_or_bank_field(self):
		frappe.set_user(VIEWER)
		slip = self.records["Salary Slip"][1]
		# form (getdoc)
		response = getdoc_response("Salary Slip", slip)
		self.assertIn(str(self.amount), response)
		self.assertIn(str(self.line), response)
		self.assertIn(self.words, response)
		# list
		self.assertEqual(self.listed("Salary Slip", fields=["net_pay"])[0].net_pay, self.amount)
		# report view
		frappe.local.form_dict = frappe._dict(
			doctype="Salary Slip",
			fields=json.dumps(["`tabSalary Slip`.`name`", "`tabSalary Slip`.`net_pay`"]),
			filters=json.dumps([["Salary Slip", "name", "=", slip]]),
		)
		self.assertIn(self.amount, frappe.desk.reportview.get()["values"][0])
		# print
		frappe.local.form_dict = frappe._dict(doctype="Salary Slip", name=slip)
		self.assertIn(str(self.amount), plain(get_context(frappe._dict())["body"]))
		for print_format in frappe.get_all(
			"Print Format", {"doc_type": "Salary Slip", "disabled": 0}, pluck="name"
		):
			frappe.local.form_dict = frappe._dict(doctype="Salary Slip", name=slip, format=print_format)
			self.assertIn(str(self.line), plain(get_context(frappe._dict())["body"]), print_format)
		# No rule of the viewer at the personal-data or bank level, and no read of Employee or a grievance.
		self.assertFalse(
			frappe.get_all("Custom DocPerm", {"role": A.VIEWER, "permlevel": ["not in", [0, 8]]})
		)
		for doctype, name in (("Employee", self.other), (A.GRIEVANCE, self.records[A.GRIEVANCE][1])):
			with self.assertRaises(frappe.PermissionError):
				getdoc(doctype, name)

	def test_a_share_key_prints_no_amount(self):
		self.assertEqual(access.print_formats_that_differ(), [])
		slip = self.records["Salary Slip"][1]
		key = frappe.get_doc("Salary Slip", slip).get_document_share_key()
		frappe.set_user(LIMITED)
		formats = [
			None,
			*frappe.get_all("Print Format", {"doc_type": "Salary Slip", "disabled": 0}, pluck="name"),
		]
		for print_format in formats:
			frappe.local.form_dict = frappe._dict(
				doctype="Salary Slip", name=slip, key=key, format=print_format
			)
			body = plain(get_context(frappe._dict())["body"])
			self.assertNotIn(str(self.amount), body, print_format)
			self.assertNotIn(str(self.line), body, print_format)
			self.assertNotIn(self.words, body, print_format)

	def test_global_search_finds_no_phone(self):
		phone = fake_phone()
		frappe.db.set_value("Employee", self.other, "cell_number", phone)
		rebuild_for_doctype("Employee")
		frappe.set_user(LIMITED)
		self.assertNotIn(phone, json.dumps(search(phone), default=str))
		frappe.set_user("Administrator")
		self.assertNotIn(phone, json.dumps(search(phone), default=str))

	def test_revert_gives_back_the_standard_rules_and_apply_restores(self):
		access.revert()
		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Salary Slip"}))
		self.assertIn("Employee", {p.role for p in frappe.get_meta("Salary Slip").permissions})
		self.assertEqual(frappe.get_meta("Salary Slip").get_field("net_pay").permlevel, 0)
		self.assertFalse(frappe.db.exists("Custom Role", {"report": "Salary Register"}))
		access.apply()
		self.assertEqual(access.current_rules("Salary Slip"), access.rule_set("Salary Slip"))
		self.assertEqual(frappe.get_meta("Salary Slip").get_field("net_pay").permlevel, A.PAY)
		self.assertTrue(frappe.db.exists("Custom Role", {"report": "Salary Register"}))

	def test_a_print_format_of_employee_prints_no_personal_field_for_an_employee(self):
		phone = fake_phone()
		frappe.db.set_value("Employee", self.mine, "cell_number", phone)
		frappe.get_doc(
			{
				"doctype": "Print Format",
				"name": "Access Test Employee",
				"doc_type": "Employee",
				"module": "VET HRM",
				"standard": "No",
				"custom_format": 1,
				"print_format_type": "Jinja",
				"html": "<p>{{ doc.cell_number }}</p>",
			}
		).insert(ignore_permissions=True)
		access.apply()
		self.assertEqual(access.print_formats_that_differ(), [])
		roles = frappe.get_all(
			"Has Role", {"parenttype": "Print Format", "parent": "Access Test Employee"}, pluck="role"
		)
		# The one role that reads every level of Employee, bank included.
		self.assertEqual(roles, ["HR Manager"])
		key = frappe.get_doc("Employee", self.mine).get_document_share_key()
		frappe.set_user(LIMITED)  # reads their own Employee at level 0 only
		frappe.local.form_dict = frappe._dict(
			doctype="Employee", name=self.mine, format="Access Test Employee"
		)
		with self.assertRaises(frappe.PermissionError):  # asked by name: refused
			get_context(frappe._dict())
		frappe.local.form_dict.key = key  # with a share key: the standard layout, without level 7
		self.assertNotIn(phone, get_context(frappe._dict())["body"])

	def test_global_search_rows_go_when_a_personal_field_leaves_it(self):
		from frappe.custom.doctype.property_setter.property_setter import make_property_setter

		def indexed() -> str:
			rows = frappe.db.sql("select content from __global_search where doctype = %s", A.GRIEVANCE)
			return " ".join(row[0] for row in rows)

		make_property_setter(A.GRIEVANCE, "description", "in_global_search", 1, "Check")
		rebuild_for_doctype(A.GRIEVANCE)
		self.assertIn(self.words, indexed())
		access.apply()
		self.assertEqual(frappe.get_meta(A.GRIEVANCE).get_field("description").in_global_search, 0)
		self.assertNotIn(self.words, indexed())

	def test_every_report_over_a_listed_doctype_has_its_roles(self):
		doctypes = {*A.FULL_RULES, *(d for d in A.FIELDS if not frappe.get_meta(d).istable)}
		reports = frappe.get_all("Report", {"ref_doctype": ["in", sorted(doctypes)]}, pluck="name")
		self.assertTrue(reports)
		self.assertEqual(sorted(set(reports) - set(A.REPORT_ROLES)), [])
		frappe.set_user(LIMITED)
		self.assertFalse(frappe.get_doc("Report", "Employee Birthday").is_permitted())
		frappe.set_user(VIEWER)
		self.assertFalse(frappe.get_doc("Report", "Employee Information").is_permitted())

	def test_pay_reports_have_their_roles(self):
		from frappe.core.doctype.custom_role.custom_role import get_custom_allowed_roles

		for report, roles in A.REPORT_ROLES.items():
			self.assertEqual(sorted(get_custom_allowed_roles("report", report)), sorted(roles), report)
		frappe.set_user(LIMITED)
		self.assertFalse(frappe.get_doc("Report", "Income Tax Computation").is_permitted())
		frappe.set_user(VIEWER)
		self.assertTrue(frappe.get_doc("Report", "Salary Register").is_permitted())
		self.assertFalse(frappe.get_doc("Report", "Bank Remittance").is_permitted())
