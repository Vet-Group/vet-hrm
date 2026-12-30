"""The walls of `vet_hrm.access` on made-up people and amounts (`fake_pay`). Pay records are written straight to the
database (no controller): what is under test is who reads them, not how hrms computes them."""

import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import frappe
import frappe.desk.reportview
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.desk.form.load import getdoc
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate
from frappe.utils.global_search import rebuild_for_doctype, search
from frappe.www.printview import get_context

from vet_hrm import access
from vet_hrm import access_fields as A
from vet_hrm.errors import VetHrmError, safe_error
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

# Standard Employee fields that are neither pay nor personal: a field a newer hrms or ERPNext adds must be sorted
# into a level (`A.FIELDS`) or into this set.
PUBLIC_EMPLOYEE_FIELDS = {
	"employee",
	"naming_series",
	"salutation",
	"first_name",
	"middle_name",
	"last_name",
	"employee_name",
	"image",
	"company",
	"status",
	"employee_number",
	"gender",
	"date_of_joining",
	"user_id",
	"create_user_permission",
	"create_user_automatically",
	"scheduled_confirmation_date",
	"final_confirmation_date",
	"contract_end_date",
	"notice_number_of_days",
	"department",
	"designation",
	"reports_to",
	"branch",
	"holiday_list",
	"prefered_contact_email",
	"company_email",
	"unsubscribed",
	"external_work_history",
	"internal_work_history",
	"resignation_letter_date",
	"relieving_date",
	"leave_encashed",
	"encashment_date",
	"held_on",
	"lft",
	"rgt",
	"old_parent",
	"attendance_device_id",
	"salary_currency",
}
# Custom fields hrms adds to Employee (`hrms/setup.py`), personal data at level 0 there: listed with the standard ones.
HRMS_EMPLOYEE_FIELDS = {"health_insurance_provider", "health_insurance_no"}
# Currency fields of a DocType with an Employee link that are not an employee's pay: company costs and expenses, assets,
# recruitment ranges, and the billing fields of Activity Cost and Timesheet (prices charged to customers). The cost
# rates of those DocTypes reveal pay: they are listed at the pay level in `access_fields`, not exempt here.
NOT_PAY_MONEY = {
	"Activity Cost",
	"Asset",
	"Asset Finance Book",
	"Delivery Stop",
	"Expense Claim",
	"Expense Claim Advance",
	"Expense Claim Detail",
	"Expense Taxes and Charges",
	"Job Applicant",
	"Job Requisition",
	"Timesheet",
	"Timesheet Detail",
	"Travel Request Costing",
	"Vehicle",
	"Vehicle Log",
	"Vehicle Service",
}

LIMITED = "access-employee-limited@example.test"  # Employee, with a User Permission on their own Employee
OPEN = "access-employee-open@example.test"  # Employee, without one
SELF_SERVICE = "access-self-service@example.test"
HR = "access-hr@example.test"
VIEWER = "access-viewer@example.test"
PAYER = "access-payer@example.test"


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
		make_user(PAYER, A.PAYER)
		cls.amount, cls.line, cls.words = fake_amount(), fake_amount(), fake_words()
		cls.bank_name, cls.account = fake_words(), str(fake_amount())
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
						"start_date": nowdate(),
						"end_date": nowdate(),
						"currency": "VND",
						"exchange_rate": 1,
						"net_pay": cls.amount,
						"total_in_words": cls.words,
						"bank_name": cls.bank_name,
						"bank_account_no": cls.account,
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
			if doctype == "Salary Withholding":  # whose pay is held back
				self.assertEqual(access.current_rules(doctype), {("HR Manager", 0, HR_MANAGER)})
				continue
			expected = {("HR Manager", 0, HR_MANAGER), ("HR User", 0, HR_USER), (A.VIEWER, 0, VIEW)}
			if doctype in WITH_AMOUNTS:
				expected |= {("HR Manager", 8, RW), ("HR User", 8, RW), (A.VIEWER, 8, R)}
			if doctype in ("Salary Slip", "Payroll Entry"):  # bank fields, whether pay is held back
				expected.add(("HR Manager", 9, RW))
			self.assertEqual(access.current_rules(doctype), expected, doctype)
		grievance = {
			("HR Manager", 0, HR_MANAGER),
			("HR User", 0, HR_USER),
			("HR Manager", 7, RW),
			("HR User", 7, RW),
		}
		self.assertEqual(access.current_rules(A.GRIEVANCE), grievance)
		# The statement of a leaver has a row for each withheld slip.
		self.assertEqual(
			access.current_rules("Full and Final Statement"),
			{("HR Manager", 0, HR_MANAGER), ("HR Manager", 8, RW)},
		)
		for doctype in A.FULL_RULES:
			roles = {p.role for p in frappe.get_meta(doctype).permissions}
			self.assertFalse(roles & {"Employee", "Employee Self Service", "System Manager"}, doctype)

	def test_the_imported_pay_doctypes_have_their_own_readers(self):
		no_submit = HR_MANAGER - {"submit", "cancel", "amend"}
		read_only = frozenset({"read", "print", "report", "export"})
		self.assertEqual(
			access.current_rules(A.EMPLOYEE_BANK),
			{("HR Manager", 0, no_submit), ("HR Manager", 9, RW), (A.PAYER, 0, R), (A.PAYER, 9, R)},
		)
		# A closed month: nobody creates, edits or deletes one by hand.
		self.assertEqual(
			access.current_rules(A.PAYSLIP),
			{
				("HR Manager", 0, read_only),
				("HR User", 0, read_only),
				(A.VIEWER, 0, VIEW),
				("HR Manager", 8, R),
				("HR User", 8, R),
				(A.VIEWER, 8, R),
			},
		)
		meta = frappe.get_meta(A.PAYSLIP)
		self.assertEqual((meta.track_views, meta.is_submittable), (1, 0))
		self.assertEqual(frappe.get_meta(A.EMPLOYEE_BANK).track_changes, 1)

	def test_hr_manager_picks_a_bank_and_changes_none(self):
		rights = {
			right
			for role, level, rights in access.current_rules("Bank")
			if (role, level) == ("HR Manager", 0)
			for right in rights
		}
		self.assertIn("read", rights)
		self.assertFalse(rights & {"write", "create", "delete", "export"})
		# The rules of accounting, whose list it is, are kept.
		standard = access.current_rules("Bank", "DocPerm")
		self.assertIn("Accounts User", {role for role, _level, _rights in standard})
		self.assertLessEqual(standard, access.current_rules("Bank"))

	def test_hr_manager_reads_the_company_and_changes_none_of_its_accounts(self):
		rules = access.current_rules("Company")
		hr = {right for role, _level, rights in rules if role == "HR Manager" for right in rights}
		self.assertIn("read", hr)
		self.assertNotIn("write", hr)

		def others(found):
			return {rule for rule in found if rule[0] != "HR Manager"}

		# hrms adds a rule of its own for staff
		self.assertLessEqual(others(access.current_rules("Company", "DocPerm")), others(rules))

	def test_a_bank_account_is_read_by_hr_manager_and_the_payer_only(self):
		bank = raw_insert(
			{
				"doctype": A.EMPLOYEE_BANK,
				"employee": self.mine,
				"bank_account_no": self.account,
				"account_holder": self.words,
			}
		)
		slip = raw_insert(
			{
				"doctype": A.PAYSLIP,
				"employee": self.mine,
				"month": nowdate(),
				"lark_legacy_key": f"payslip:{self.mine}/{nowdate()}",
				"lines": [{"source": "40", "line": "Fake line", "value": self.amount}],
			}
		)
		frappe.set_user(PAYER)
		self.assertIn(self.account, getdoc_response(A.EMPLOYEE_BANK, bank))
		with self.assertRaises(frappe.PermissionError):
			getdoc(A.PAYSLIP, slip)
		frappe.set_user(HR)  # HR User: no bank, the amounts of a closed month yes
		with self.assertRaises(frappe.PermissionError):
			getdoc(A.EMPLOYEE_BANK, bank)
		self.assertIn(str(self.amount), getdoc_response(A.PAYSLIP, slip))
		frappe.set_user(VIEWER)
		with self.assertRaises(frappe.PermissionError):
			getdoc(A.EMPLOYEE_BANK, bank)
		self.assertIn(str(self.amount), getdoc_response(A.PAYSLIP, slip))
		for user in (LIMITED, OPEN, SELF_SERVICE):
			frappe.set_user(user)
			for doctype, name in ((A.EMPLOYEE_BANK, bank), (A.PAYSLIP, slip)):
				self.assertFalse(frappe.has_permission(doctype, "read", doc=name), f"{user} {doctype}")
		# Nobody writes a closed month: not the HR Manager, not HR User.
		for user in ("Administrator", HR):
			frappe.set_user(user)
			if user != "Administrator":
				self.assertFalse(frappe.has_permission(A.PAYSLIP, "write", doc=slip), user)
				self.assertFalse(frappe.has_permission(A.PAYSLIP, "create"), user)

	def test_only_hr_manager_reads_whose_pay_is_held_back(self):
		slip = self.records["Salary Slip"][1]
		held = frappe.generate_hash(length=12)
		told = {"status": "Withheld", "salary_withholding": held, "salary_withholding_cycle": held}
		frappe.db.set_value("Salary Slip", slip, told)
		entry = raw_insert(
			{
				"doctype": "Payroll Entry",
				"company": COMPANY,
				"employees": [{"employee": self.other, "is_salary_withheld": 1}],
			}
		)
		for user in (HR, VIEWER):
			frappe.set_user(user)
			self.assertFalse(frappe.has_permission("Salary Withholding", "read"), user)
			self.assertFalse(frappe.has_permission("Full and Final Statement", "read"), user)
			response = getdoc_response("Salary Slip", slip)
			self.assertIn(str(self.amount), response, user)
			rows = json.dumps(self.listed("Salary Slip", fields=["net_pay", *told]), default=str)
			self.assertIn(str(self.amount), rows, user)
			for value in ("Withheld", held):
				self.assertNotIn(value, response, user)
				self.assertNotIn(value, rows, user)
			with self.assertRaises(frappe.PermissionError, msg=user):
				frappe.get_list("Salary Slip", filters={"status": "Withheld"})
			getdoc("Payroll Entry", entry)
			(row,) = frappe.local.response.docs[-1].employees
			self.assertEqual((row.employee, row.get("is_salary_withheld")), (self.other, None), user)
		frappe.set_user("Administrator")
		self.assertIn(held, getdoc_response("Salary Slip", slip))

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
		self.assertEqual(access.properties_that_differ(), [])
		for doctype in A.PAY_DOCTYPES:
			for meta in (frappe.get_meta(doctype), *map(frappe.get_meta, access._child_tables(doctype))):
				for df in meta.fields:
					if df.fieldtype == "Currency" or "in_words" in df.fieldname:
						self.assertGreaterEqual(df.permlevel, A.PAY, f"{meta.name}.{df.fieldname}")
		for doctype, levels in A.FIELDS.items():
			meta = frappe.get_meta(doctype)
			for level, fields in levels.items():
				for field in fields:
					if access.not_in_this_hrms(doctype, field):
						continue
					df = meta.get_field(field)
					self.assertIsNotNone(df, f"{doctype}.{field}")
					self.assertEqual(df.permlevel, level, f"{doctype}.{field}")
					# A Property Setter, unless the field's own definition (a Custom Field of this app, or the app's own
					# DocType) already carries the level: the baseline writes only what differs.
					self.assertTrue(
						frappe.db.exists(
							"Property Setter",
							{"doc_type": doctype, "field_name": field, "property": "permlevel"},
						)
						or frappe.db.exists(
							"Custom Field", {"dt": doctype, "fieldname": field, "permlevel": level}
						)
						or frappe.db.exists(
							"DocField", {"parent": doctype, "fieldname": field, "permlevel": level}
						),
						f"{doctype}.{field}",
					)
					if level == A.PAY and not meta.istable:
						self.assertEqual(
							(df.in_list_view, df.in_standard_filter), (0, 0), f"{doctype}.{field}"
						)
					if level == A.PII:
						self.assertEqual(df.in_global_search, 0, f"{doctype}.{field}")
		# Where a listed field sits outside the DocTypes of full rules (Salary Structure, Employee), HR reads its level,
		# if it reads the DocType at all (Travel Request: System Manager and the self-service type only).
		for doctype, level in access.level_rules_elsewhere():
			level_0 = access.current_rules(doctype, access._table(doctype))
			if not any(
				role == "HR Manager" and not lvl and "read" in rights for role, lvl, rights in level_0
			):
				continue
			roles = set(
				frappe.get_all("Custom DocPerm", {"parent": doctype, "permlevel": level}, pluck="role")
			)
			self.assertIn("HR Manager", roles, f"{doctype} level {level}")
			if A.VIEWER not in A.LEVEL_ROLES[level]:  # the viewer reads pay (level 8) and nothing else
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

	def assert_no_bank(self, text: str, where: str):
		self.assertNotIn(self.bank_name, text, where)
		self.assertNotIn(self.account, text, where)

	def test_the_viewer_reads_pay_but_no_personal_or_bank_field(self):
		frappe.set_user(VIEWER)
		slip = self.records["Salary Slip"][1]
		# form (getdoc)
		response = getdoc_response("Salary Slip", slip)
		self.assertIn(str(self.amount), response)
		self.assertIn(str(self.line), response)
		self.assertIn(self.words, response)
		self.assert_no_bank(response, "getdoc")
		# list
		rows = self.listed("Salary Slip", fields=["net_pay", "bank_name", "bank_account_no"])
		self.assertEqual(rows[0].net_pay, self.amount)
		self.assert_no_bank(json.dumps(rows, default=str), "list")
		# report view
		frappe.local.form_dict = frappe._dict(
			doctype="Salary Slip",
			fields=json.dumps(
				[f"`tabSalary Slip`.`{f}`" for f in ("name", "net_pay", "bank_name", "bank_account_no")]
			),
			filters=json.dumps([["Salary Slip", "name", "=", slip]]),
		)
		result = frappe.desk.reportview.get()
		self.assertIn(self.amount, result["values"][0])
		self.assert_no_bank(json.dumps(result, default=str), "report view")
		# print: the standard layout; the slip's own formats print bank fields, so they are not the viewer's
		frappe.local.form_dict = frappe._dict(doctype="Salary Slip", name=slip)
		body = plain(get_context(frappe._dict())["body"])
		self.assertIn(str(self.amount), body)
		self.assertIn(str(self.line), body)
		self.assert_no_bank(body, "print")
		for print_format in frappe.get_all("Print Format", {"doc_type": "Salary Slip"}, pluck="name"):
			frappe.local.form_dict = frappe._dict(doctype="Salary Slip", name=slip, format=print_format)
			with self.assertRaises(frappe.PermissionError, msg=print_format):
				get_context(frappe._dict())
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
			self.assert_no_bank(body, str(print_format))

	def test_a_level_0_reader_gets_no_amount_from_getdoc(self):
		employee = frappe.get_doc("Employee", self.mine)
		for field in A.EMPLOYEE_NO_VALUE:  # Employee keeps no pay or bank value, so no Version row holds one
			employee.reload()
			employee.set(field, str(fake_amount()))
			with self.assertRaises(VetHrmError):
				employee.save()
		employee.reload()
		employee.cell_number = fake_phone()
		employee.save()  # a Version row
		frappe.set_user(LIMITED)
		response = getdoc_response("Employee", self.mine)
		self.assertIn('"versions"', response)
		self.assertNotIn(str(self.amount), response)
		for doctype in frappe.get_all("DocType", {"module": "VET HRM", "istable": 0}, pluck="name"):
			meta = frappe.get_meta(doctype)
			money = [df for df in meta.fields if df.fieldtype == "Currency" or "in_words" in df.fieldname]
			low = [df.fieldname for df in money if df.permlevel < A.PAY]
			self.assertFalse(low and frappe.has_permission(doctype, "read"), doctype)

	def test_new_holders_keep_pay_bank_and_personal_values_behind_levels(self):
		checks = {
			"Employee Promotion": "current_ctc",
			"Employee Benefit Application": "total_amount",
			"Employee Benefit Claim": "claimed_amount",
			"Employee Benefit Ledger": "amount",
			"Employee Other Income": "amount",
			A.BANK_REQUEST: "bank_ac_no",
		}
		for doctype, field in checks.items():
			self.assertGreaterEqual(frappe.get_meta(doctype).get_field(field).permlevel, A.PAY, doctype)
			self.assertFalse(frappe.has_permission(doctype, "read", user=LIMITED), doctype)
		for field in ("prefered_email", "bio", "reason_for_leaving", "education"):
			self.assertEqual(frappe.get_meta("Employee").get_field(field).permlevel, A.PII, field)
		self.assertEqual(frappe.get_meta("Employee Education").get_field("school_univ").permlevel, A.PII)

	def test_the_role_employee_reads_no_appraisal_cycle_and_so_no_appraisee(self):
		cycle = raw_insert(
			{
				"doctype": "Appraisal Cycle",
				"cycle_name": f"Access {frappe.generate_hash(length=6)}",
				"start_date": nowdate(),
				"end_date": nowdate(),
				"company": COMPANY,
				"appraisees": [{"doctype": "Appraisee", "employee": self.other}],
			}
		)
		self.assertEqual(
			access.current_rules(A.APPRAISAL_CYCLE),
			{
				("HR Manager", 0, HR_MANAGER - {"submit", "cancel", "amend"}),
				("HR User", 0, HR_USER - {"submit"}),
			},
		)
		frappe.set_user(LIMITED)
		self.assertFalse(frappe.has_permission(A.APPRAISAL_CYCLE, "read"))
		self.assertFalse(frappe.has_permission(A.APPRAISAL_CYCLE, "read", doc=cycle))
		self.assertFalse(frappe.has_permission("Appraisee", "read", parent_doctype=A.APPRAISAL_CYCLE))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_list(A.APPRAISAL_CYCLE, filters={"name": cycle})
		frappe.set_user(HR)
		self.assertTrue(frappe.has_permission(A.APPRAISAL_CYCLE, "read", doc=cycle))
		self.assertEqual(frappe.get_list(A.APPRAISAL_CYCLE, filters={"name": cycle}, pluck="name"), [cycle])

	def test_project_profitability_runs_only_for_hr(self):
		from frappe.desk.query_report import get_report_doc

		frappe.set_user(VIEWER)
		with self.assertRaises(frappe.PermissionError):
			get_report_doc("Project Profitability")
		frappe.set_user(HR)
		self.assertEqual(get_report_doc("Project Profitability").name, "Project Profitability")

	def test_inventory_reports_a_rule_on_the_identity_binding_level(self):
		from vet_hrm.lark_import import BINDING_PERMLEVEL

		def take_away():  # the class shares one transaction: the rollback tests must not see this rule
			frappe.db.delete("Custom DocPerm", {"parent": "Employee", "permlevel": BINDING_PERMLEVEL})
			frappe.clear_cache(doctype="Employee")

		self.addCleanup(take_away)
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Employee",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": "Projects User",
				"permlevel": BINDING_PERMLEVEL,
				"read": 1,
			}
		).insert(ignore_permissions=True)
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertIn(
			{"doctype": "Employee", "role": "Projects User", "level": BINDING_PERMLEVEL},
			report["unexpected_level_grants"],
		)
		self.assertIn("unexpected_level_grants", report["problems"])

	def test_inventory_reports_unexpected_level_grants_without_deleting_them(self):
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Employee",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": "Projects User",
				"permlevel": A.BANK,
				"read": 1,
			}
		).insert(ignore_permissions=True)
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertIn(
			{"doctype": "Employee", "role": "Projects User", "level": A.BANK},
			report["unexpected_level_grants"],
		)
		self.assertIn("unexpected_level_grants", report["problems"])
		# An HR role at a level it is not listed for (HR User and the bank level).
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Employee",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": "HR User",
				"permlevel": A.BANK,
				"read": 1,
			}
		).insert(ignore_permissions=True)
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertIn(
			{"doctype": "Employee", "role": "HR User", "level": A.BANK}, report["unexpected_level_grants"]
		)
		self.assertTrue(
			frappe.db.exists(
				"Custom DocPerm", {"parent": "Employee", "role": "Projects User", "permlevel": A.BANK}
			)
		)
		# The class shares one transaction: take the two grants away again for the rollback tests.
		frappe.db.delete(
			"Custom DocPerm",
			{"parent": "Employee", "role": ["in", ["Projects User", "HR User"]], "permlevel": A.BANK},
		)
		frappe.clear_cache(doctype="Employee")

	def test_employee_birth_date_is_not_left_on_the_user(self):
		# ERPNext copies it to User.birth_date (level 0); vet_erp clears that copy on save since v0.7.11.
		employee = frappe.get_doc("Employee", self.mine)
		employee.date_of_birth = "1991-02-03"
		employee.save(ignore_permissions=True, ignore_version=False)
		self.assertFalse(frappe.db.get_value("User", LIMITED, "birth_date"))

	def test_global_search_finds_no_phone(self):
		phone = fake_phone()
		frappe.db.set_value("Employee", self.other, "cell_number", phone)
		rebuild_for_doctype("Employee")
		frappe.set_user(LIMITED)
		self.assertNotIn(phone, json.dumps(search(phone), default=str))
		frappe.set_user("Administrator")
		self.assertNotIn(phone, json.dumps(search(phone), default=str))

	def test_data_import_is_refused_for_pay_and_bank(self):
		for doctype in A.IMPORT_REFUSED:
			with self.assertRaisesRegex(VetHrmError, doctype):
				frappe.get_doc(
					{
						"doctype": "Data Import",
						"reference_doctype": doctype,
						"import_type": "Insert New Records",
					}
				).insert()
		frappe.get_doc(
			{"doctype": "Data Import", "reference_doctype": "Department", "import_type": "Insert New Records"}
		).insert()

	def employee_import(self, columns: dict[str, str]):
		"""A Data Import of Employee with a CSV file of these columns (label -> made-up value)."""
		content = ",".join(columns) + "\n" + ",".join(columns.values()) + "\n"
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"access-{frappe.generate_hash(length=6)}.csv",
				"content": content,
			}
		).insert(ignore_permissions=True)
		return frappe.get_doc(
			{
				"doctype": "Data Import",
				"reference_doctype": "Employee",
				"import_type": "Insert New Records",
				"import_file": file.file_url,
			}
		).insert(ignore_permissions=True)

	def test_an_employee_import_with_personal_or_pay_columns_is_hr_manager_only(self):
		meta = frappe.get_meta("Employee")
		first_name = meta.get_label("first_name")
		personal = {first_name: "Access Test", meta.get_label("cell_number"): fake_phone()}
		bank = {first_name: "Access Test", meta.get_label("bank_ac_no"): str(fake_amount())}
		frappe.set_user(HR)  # HR User
		for columns, field in ((personal, "Employee.cell_number"), (bank, "Employee.bank_ac_no")):
			with self.assertRaisesRegex(VetHrmError, field):
				self.employee_import(columns)
		self.employee_import({first_name: "Access Test"})  # no restricted column
		frappe.set_user("Administrator")
		frappe.get_doc("User", HR).add_roles("HR Manager")
		frappe.set_user(HR)
		self.employee_import(personal)
		frappe.set_user("Administrator")
		frappe.get_doc("User", HR).remove_roles("HR Manager")

	def test_an_employee_import_with_a_pay_or_bank_column_is_refused_for_hr_manager_too(self):
		meta = frappe.get_meta("Employee")
		first_name = meta.get_label("first_name")
		frappe.get_doc("User", HR).add_roles("HR Manager")
		frappe.set_user(HR)
		for field in ("ctc", "bank_ac_no"):
			with self.assertRaisesRegex(VetHrmError, f"Employee.{field}"):
				self.employee_import({first_name: "Access Test", meta.get_label(field): str(fake_amount())})
		frappe.set_user("Administrator")
		frappe.get_doc("User", HR).remove_roles("HR Manager")

	def test_an_employee_import_from_a_sheet_url_is_hr_manager_only(self):
		frappe.set_user(HR)  # HR User
		with self.assertRaisesRegex(VetHrmError, "Google Sheets"):
			frappe.get_doc(
				{
					"doctype": "Data Import",
					"reference_doctype": "Employee",
					"import_type": "Insert New Records",
					"google_sheets_url": "https://docs.google.com/spreadsheets/d/access-test/edit",
				}
			).insert(ignore_permissions=True)

	def test_a_file_swapped_after_the_check_is_refused_when_the_import_runs(self):
		label = frappe.get_meta("Employee").get_label
		phone = fake_phone()
		frappe.set_user(HR)  # HR User
		data_import = self.employee_import({label("first_name"): "Access Test"})  # passes the check
		swapped = {
			label("first_name"): "Access Swap",
			label("gender"): "Male",
			label("date_of_birth"): "1990-01-01",
			label("date_of_joining"): "2020-01-01",
			label("company"): COMPANY,
			label("cell_number"): phone,
		}
		content = ",".join(swapped) + "\n" + ",".join(swapped.values()) + "\n"
		file = frappe.get_doc({"doctype": "File", "file_name": "access-swap.csv", "content": content}).insert(
			ignore_permissions=True
		)
		frappe.db.set_value(
			"Data Import", data_import.name, "import_file", file.file_url
		)  # no save, no check
		# The importer commits each row and rolls back a failed one; keep both inside this test's transaction.
		rollback = frappe.db.rollback
		frappe.db.savepoint("access_swap")
		with (
			patch.object(frappe.db, "commit"),
			patch.object(frappe.db, "rollback", lambda **_: rollback(save_point="access_swap")),
		):
			frappe.get_doc("Data Import", data_import.name).start_import()  # runs now in tests
		self.assertFalse(frappe.db.exists("Employee", {"cell_number": phone}))
		logs = frappe.get_all(
			"Data Import Log", {"data_import": data_import.name}, ["success", "messages", "exception"]
		)
		self.assertTrue(logs)
		self.assertFalse(any(log.success for log in logs))
		self.assertIn("HR Manager only", json.dumps(logs, default=str))

	# Frappe's form history returns raw Version data with no field levels: vet_erp (contract 1.20) takes the entries of
	# `RESTRICTED_HISTORY` and of every field above level 0 out of the Version in the save that makes it.
	def test_a_level_0_reader_gets_no_old_personal_value_from_the_form_history(self):
		old_phone, old_address = fake_phone(), fake_words()
		employee = frappe.get_doc("Employee", self.mine)
		employee.update({"cell_number": old_phone, "current_address": old_address})
		employee.save(ignore_version=False)
		employee.update({"cell_number": fake_phone(), "current_address": fake_words()})
		employee.save(ignore_version=False)
		frappe.set_user(LIMITED)  # reads their own Employee at level 0 only
		response = getdoc_response("Employee", self.mine)
		self.assertIn('"versions"', response)
		self.assertNotIn(old_phone, response)
		self.assertNotIn(old_address, response)

	# The old value of an edit never stays in the Version of the holder: one test per kind of holder `RESTRICTED_HISTORY`
	# registers. The Version is the diff Frappe's own `save_version` writes (`Version.update_version_info`); the record
	# is then saved with the new value, so that what `getdoc` returns holds the new value only.
	def edited(self, doctype: str, name: str, edit) -> None:
		old, new = frappe.get_doc(doctype, name), frappe.get_doc(doctype, name)
		edit(new)
		version = frappe.new_doc("Version")
		self.assertTrue(version.update_version_info(old, new))
		version.insert(ignore_permissions=True)
		new.db_update()
		new.update_children()

	def assert_history_has_no(self, doctype: str, name: str, reader: str, *old) -> None:
		# A Version holds a currency as formatted text (`get_diff`), so both sides are compared as digits (`plain`).
		rows = frappe.get_all("Version", {"ref_doctype": doctype, "docname": name}, ["name", "data"])
		self.assertTrue(rows)
		# What vet_erp took out of the Version is in its log: the absence below is not an edit that changed nothing.
		self.assertTrue(
			frappe.db.exists("VET Restricted History", {"source_doctype": doctype, "source_name": name}),
			doctype,
		)
		versions = plain(" ".join(row.data for row in rows))
		frappe.set_user(reader)
		response = getdoc_response(doctype, name)
		self.assertTrue(any(row.name in response for row in rows), doctype)  # the history is in the answer
		response = plain(response)
		for value in old:
			self.assertNotIn(str(value), versions, doctype)
			self.assertNotIn(str(value), response, doctype)

	def own_record(self, values: dict) -> str:
		name = raw_insert(values)
		self.addCleanup(frappe.db.delete, "Version", {"ref_doctype": values["doctype"], "docname": name})
		self.addCleanup(frappe.db.delete, values["doctype"], {"name": name})
		for table in frappe.get_meta(values["doctype"]).get_table_fields():
			self.addCleanup(frappe.db.delete, table.options, {"parent": name})
		return name

	def test_the_form_history_of_an_employee_holds_no_old_table_row_or_hrms_field_value(self):
		school, insurance = fake_words(), fake_words()
		employee = frappe.get_doc("Employee", self.mine)
		employee.append("education", {"school_univ": school, "qualification": "Bachelor"})
		employee.health_insurance_no = insurance
		employee.save(ignore_version=False)
		employee.education[0].school_univ = fake_words()
		employee.health_insurance_no = fake_words()
		employee.save(ignore_version=False)
		self.assert_history_has_no("Employee", self.mine, LIMITED, school, insurance)

	def test_the_form_history_of_a_salary_structure_assignment_holds_no_old_pay_value(self):
		base, variable = fake_amount(), fake_amount()
		name = self.own_record(
			{
				"doctype": "Salary Structure Assignment",
				"employee": self.mine,
				"company": COMPANY,
				"from_date": nowdate(),
				"docstatus": 1,
				"base": base,
				"variable": variable,
				"custom_vn_lunch": base + 7,
			}
		)
		self.edited(
			"Salary Structure Assignment",
			name,
			lambda doc: doc.update({"base": base + 1, "variable": variable + 1, "custom_vn_lunch": base + 8}),
		)
		self.assert_history_has_no("Salary Structure Assignment", name, HR, base, variable, base + 7)

	def test_the_form_history_of_a_salary_structure_holds_no_old_amount_of_its_rows(self):
		amount = fake_amount()
		name = self.own_record(
			{
				"doctype": "Salary Structure",
				"company": COMPANY,
				"currency": "VND",
				"docstatus": 1,
				"earnings": [
					{"salary_component": "Phu cap an trua", "amount": amount, "default_amount": amount}
				],
			}
		)

		def edit(doc):
			doc.earnings[0].amount = doc.earnings[0].default_amount = amount + 1

		self.edited("Salary Structure", name, edit)
		self.assert_history_has_no("Salary Structure", name, HR, amount)

	def test_the_form_history_of_a_bank_account_holds_no_old_number(self):
		account, holder = str(fake_amount()), fake_words()
		name = self.own_record(
			{
				"doctype": A.EMPLOYEE_BANK,
				"employee": self.other,  # VET Employee Bank.employee is unique and another test gave self.mine one
				"bank_account_no": account,
				"account_holder": holder,
			}
		)
		self.edited(
			A.EMPLOYEE_BANK,
			name,
			lambda doc: doc.update({"bank_account_no": str(fake_amount()), "account_holder": fake_words()}),
		)
		self.assert_history_has_no(A.EMPLOYEE_BANK, name, PAYER, account, holder)

	# Fields that are level 0 and not listed in `access_fields`: whoever reads the DocType at level 0 reads the level of
	# the values around them too (the template amounts of a Salary Structure; the party and the type of a grievance).
	def test_nobody_reads_a_holder_of_unlisted_fields_without_the_level_of_its_listed_ones(self):
		def readers(doctype: str, level: int) -> set[str]:
			return {
				p.role for p in frappe.get_meta(doctype).permissions if (p.permlevel or 0) == level and p.read
			}

		for doctype, level in (("Salary Structure", A.PAY), (A.GRIEVANCE, A.PII)):
			self.assertTrue(readers(doctype, 0), doctype)
			self.assertLessEqual(readers(doctype, 0), readers(doctype, level), doctype)

	def test_a_promotion_or_transfer_refuses_a_personal_pay_or_bank_property(self):
		from vet_hrm import guards

		for doctype, table in (
			("Employee Promotion", "promotion_details"),
			("Employee Transfer", "transfer_details"),
		):
			doc = frappe.new_doc(doctype)
			doc.append(
				table, {"property": "Department", "fieldname": "department", "current": "A", "new": "B"}
			)
			guards.refuse_restricted_property(doc)  # a field of the job, not of the person
			for field in ("cell_number", "ctc", "bank_ac_no", "custom_vn_citizen_id", "health_insurance_no"):
				doc = frappe.new_doc(doctype)
				doc.append(table, {"property": field, "fieldname": field, "current": "A", "new": "B"})
				with self.assertRaisesRegex(VetHrmError, field, msg=f"{doctype} {field}"):
					guards.refuse_restricted_property(doc)

	def test_a_promotion_changes_the_job_and_never_the_pay(self):
		"""hrms writes the revised CTC to Employee.ctc on submit, which stays empty here: a raise is a new salary row."""

		def promotion(**values):
			row = {"property": "Designation", "fieldname": "designation", "current": "", "new": designation}
			doc = {"doctype": "Employee Promotion", "employee": self.mine, "promotion_date": nowdate()}
			return frappe.get_doc(doc | {"promotion_details": [row]} | values).insert()

		frappe.db.savepoint("promotion")
		self.addCleanup(frappe.db.rollback, save_point="promotion")
		designation = f"Access {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Designation", "designation_name": designation}).insert()
		# A change of the job is made here from 2027 on, and hrms submits no promotion before its day.
		with self.freeze_time("2027-02-01 08:00:00"):
			with self.assertRaisesRegex(VetHrmError, "ctc must stay empty"):
				promotion(revised_ctc=self.amount).submit()
			promotion().submit()
		self.assertEqual(frappe.db.get_value("Employee", self.mine, "designation"), designation)
		self.assertFalse(frappe.db.get_value("Employee", self.mine, "ctc"))

	def test_the_inventory_counts_the_property_rows_saved_before_the_guard(self):
		self.assertEqual(access.restricted_property_rows(), 0)
		row = raw_insert(
			{
				"doctype": "Employee Property History",
				"parent": "ACCESS-TRANSFER",
				"parenttype": "Employee Transfer",
				"parentfield": "transfer_details",
				"property": "Cell Number",
				"fieldname": "cell_number",
				"current": fake_phone(),
				"new": fake_phone(),
			}
		)
		self.addCleanup(frappe.db.delete, "Employee Property History", {"name": row})
		self.assertEqual(access.restricted_property_rows(), 1)
		with redirect_stdout(io.StringIO()):
			self.assertIn("restricted_property_rows", access.inventory()["problems"])

	def test_our_level_of_ctc_wins_over_the_one_hrms_sets(self):
		# hrms 16.62.0 (`restrict_employee_ctc`) puts Employee.ctc at level 1 in a patch, which runs before `after_migrate`.
		make_property_setter("Employee", "ctc", "permlevel", 1, "Int", validate_fields_for_doctype=False)
		self.assertEqual(frappe.get_meta("Employee").get_field("ctc").permlevel, 1)
		access.apply()
		self.assertEqual(frappe.get_meta("Employee").get_field("ctc").permlevel, A.PAY)

	def test_a_promotion_letter_prints_for_hr_only(self):
		# Its print formats (hrms 16.62.0) print the pay, so they carry these roles; no rule gives the right to e-mail.
		self.assertEqual(access.print_roles("Employee Promotion"), ("HR Manager", "HR User"))
		self.assertFalse(
			any("email" in rights for _, _, rights in access.current_rules("Employee Promotion"))
		)

	def test_the_identity_papers_and_the_health_insurance_of_hrms_are_read_at_the_personal_level(self):
		for doctype, fields in (
			("Employee", ("health_insurance_provider", "health_insurance_no")),
			("Employee Document", ("document_number", "attachment", "remarks")),
		):
			for field in fields:
				self.assertEqual(
					frappe.get_meta(doctype).get_field(field).permlevel, A.PII, f"{doctype}.{field}"
				)
		number, insurance = fake_words(), fake_words()
		frappe.db.set_value("Employee", self.mine, "health_insurance_no", insurance, update_modified=False)
		row = raw_insert(
			{
				"doctype": "Employee Document",
				"parent": self.mine,
				"parenttype": "Employee",
				"parentfield": "documents",
				"document_type": "Citizen ID",
				"status": "Pending",
				"document_number": number,
			}
		)
		self.addCleanup(frappe.db.delete, "Employee Document", {"name": row})
		self.addCleanup(frappe.db.set_value, "Employee", self.mine, "health_insurance_no", None)
		frappe.set_user(LIMITED)
		response = getdoc_response("Employee", self.mine)
		self.assertIn("Citizen ID", response)  # the row is in the answer: the number is not
		self.assertNotIn(number, response)
		self.assertNotIn(insurance, response)

	def test_inventory_prints_counts_only_and_keeps_the_marker(self):
		out = io.StringIO()
		# Employee is registered for restricted history, so its form history is closed; a holder that is not stays open.
		self.assertEqual(access.version_history_open(), {})
		self.assertFalse(frappe.get_meta("Employee").istable)
		with patch.dict("vet_hrm.access.RESTRICTED_HISTORY", clear=True):
			self.assertEqual(access.version_history_open().get("Employee"), True)
		with patch("vet_hrm.access.pending", return_value=1):  # a Version still holds a restricted value
			self.assertEqual(access.version_history_open().get("Employee"), True)
		with (
			patch("vet_hrm.lark_import._unrestricted_employee_readers", return_value=0),
			patch.dict(frappe.local.conf, {"developer_mode": 0}),  # a bench for tests may run with it on
			redirect_stdout(out),
		):
			report = access.inventory()
		self.assertEqual(report["problems"], [])
		self.assertEqual(access.clean_on(), nowdate())
		self.assertNotIn("@", out.getvalue())
		self.assertEqual(
			set(report["users_per_role"]), {"System Manager", "HR Manager", "HR User", A.VIEWER, A.PAYER}
		)
		# The role Employee reading slips again: not clean, and the marker goes.
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Salary Slip",
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": "Employee",
				"read": 1,
			}
		).insert(ignore_permissions=True)
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertEqual(report["foreign_readers"], {"Salary Slip": ["Employee"]})
		self.assertIn("rules_differ", report["problems"])
		self.assertIsNone(access.clean_on())
		access.apply()
		self.assertEqual(access.current_rules("Salary Slip"), access.rule_set("Salary Slip"))
		# An amount back in the list view and a pay report open to the role Employee.
		from frappe.custom.doctype.property_setter.property_setter import make_property_setter

		make_property_setter("Salary Slip", "net_pay", "in_list_view", 1, "Check")
		custom_role = frappe.get_doc("Custom Role", {"report": "Salary Register"})
		custom_role.append("roles", {"role": "Employee"})
		custom_role.save(ignore_permissions=True)
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertEqual(
			sorted(report["properties_differ"]),
			["Salary Slip.net_pay.in_list_view"],
		)
		self.assertEqual(report["report_roles_differ"], ["Salary Register"])
		self.assertIsNone(access.clean_on())
		access.apply()
		self.assertEqual((access.properties_that_differ(), access.report_roles_that_differ()), ([], []))

	def test_inventory_reports_the_org_chart_left_on_for_every_employee(self):
		frappe.db.set_single_value("HR Settings", "show_org_chart_to_all_employees", 1)
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertEqual(report["settings_differ"], ["HR Settings.show_org_chart_to_all_employees"])
		self.assertIn("settings_differ", report["problems"])
		self.assertIsNone(access.clean_on())
		access.apply()
		self.assertEqual(access.settings_that_differ(), [])
		self.assertEqual(frappe.db.get_single_value("HR Settings", "show_org_chart_to_all_employees"), 0)

	def test_inventory_blocks_while_a_cost_rate_is_filled_and_prints_the_count_only(self):
		out = io.StringIO()
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertEqual(report["projects_costing_in_use"], 0)
		self.assertNotIn("projects_costing_in_use", report["problems"])
		rate = fake_amount()
		for doctype, extra in (("Activity Cost", {"employee": self.mine}), ("Timesheet Detail", {})):
			name = raw_insert({"doctype": doctype, "costing_rate": rate, **extra})
			self.addCleanup(frappe.db.delete, doctype, {"name": name})
			with redirect_stdout(out):
				report = access.inventory()
			self.assertEqual(report["projects_costing_in_use"], 1, doctype)
			self.assertIn("projects_costing_in_use", report["problems"], doctype)
			self.assertIsNone(access.clean_on())
			self.assertNotIn(str(rate), out.getvalue())
			frappe.db.delete(doctype, {"name": name})

	def test_inventory_reports_developer_mode_and_a_journal_whose_signature_fails(self):
		restore = access.access_restore
		for mode in (1, 0):
			with patch.dict(frappe.local.conf, {"developer_mode": mode}), redirect_stdout(io.StringIO()):
				report = access.inventory()
			self.assertEqual(report["developer_mode_on"], bool(mode))
			self.assertEqual("developer_mode_on" in report["problems"], bool(mode))
		signed = frappe.db.get_values_from_single(["journal", "mac"], None, restore.JOURNAL, as_dict=True)[0]
		self.assertFalse(report["journal_signature_invalid"])
		frappe.db.set_single_value(restore.JOURNAL, "mac", "0" * 64)
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertTrue(report["journal_signature_invalid"])
		self.assertIn("journal_signature_invalid", report["problems"])
		self.assertIsNone(access.clean_on())
		frappe.db.set_single_value(restore.JOURNAL, signed)

	def setter_value(self, doctype: str, field: str | None, prop: str):
		where = {"doc_type": doctype, "property": prop}
		where |= {"field_name": field} if field else {"doctype_or_field": "DocType"}
		return frappe.db.get_value("Property Setter", where, "value")

	def forget_setters(self, *setters) -> None:
		"""Leave the site as the other tests expect (the class shares one transaction): the setters made before apply
		go, then apply writes the baseline and its journal again."""
		for doctype, field, prop in setters:
			where = {"doc_type": doctype, "property": prop}
			where |= {"field_name": field} if field else {"doctype_or_field": "DocType"}
			frappe.db.delete("Property Setter", where)
		frappe.clear_cache()
		access.apply()

	def journaled_setters(self) -> list[dict]:
		entries = json.loads(frappe.db.get_single_value(access.access_restore.JOURNAL, "journal") or "[]")
		return [entry for entry in entries if entry["doctype"] == "Property Setter"]

	def test_a_setter_already_at_the_baseline_value_stays_out_of_the_journal_and_survives_revert(self):
		from frappe.custom.doctype.property_setter.property_setter import make_property_setter

		access.revert()
		make_property_setter(
			"Salary Slip",
			None,
			"track_views",
			1,
			"Check",
			for_doctype=True,
			validate_fields_for_doctype=False,
		)
		access.apply()
		self.assertFalse(
			[
				e
				for e in self.journaled_setters()
				if e["filters"].get("property") == "track_views" and e["filters"]["doc_type"] == "Salary Slip"
			]
		)
		access.revert()
		self.assertEqual(self.setter_value("Salary Slip", None, "track_views"), "1")
		self.forget_setters(("Salary Slip", None, "track_views"))

	def test_the_journal_holds_only_setters_the_baseline_wrote_with_their_previous_value(self):
		from frappe.custom.doctype.property_setter.property_setter import make_property_setter

		access.revert()
		make_property_setter(
			"Employee", "cell_number", "permlevel", 3, "Int", validate_fields_for_doctype=False
		)
		make_property_setter(
			"Employee", "cell_number", "label", "Access test label", "Data", validate_fields_for_doctype=False
		)
		self.assertIsNone(self.setter_value("Employee", "date_of_birth", "permlevel"))
		access.apply()
		journal = {
			(e["filters"]["doc_type"], e["filters"].get("field_name"), e["filters"]["property"]): e["rows"]
			for e in self.journaled_setters()
		}
		wanted = {(d, f, p) for d, f, p, _ in access.wanted_properties()}
		self.assertLessEqual(
			{(d, f, p) for d, f, p in journal}, wanted
		)  # no label, nothing outside the baseline
		self.assertEqual([row["value"] for row in journal[("Employee", "cell_number", "permlevel")]], ["3"])
		self.assertEqual(journal[("Employee", "date_of_birth", "permlevel")], [])  # created by the baseline
		access.revert()
		self.assertEqual(self.setter_value("Employee", "cell_number", "permlevel"), "3")
		self.assertIsNone(self.setter_value("Employee", "date_of_birth", "permlevel"))
		self.assertEqual(self.setter_value("Employee", "cell_number", "label"), "Access test label")
		self.forget_setters(("Employee", "cell_number", "permlevel"), ("Employee", "cell_number", "label"))

	def test_revert_skips_a_scope_changed_since_apply_and_restores_the_rest(self):
		custom_role = frappe.get_doc("Custom Role", {"report": "Salary Register"})
		custom_role.append("roles", {"role": "Accounts Manager"})  # an administrator's change after apply
		custom_role.save(ignore_permissions=True)
		drifted = access.revert()
		self.assertEqual(drifted, ['Custom Role {"report": "Salary Register"}'])
		self.assertIn(
			"Accounts Manager",
			frappe.get_all(
				"Has Role", {"parenttype": "Custom Role", "parent": custom_role.name}, pluck="role"
			),
		)
		self.assertEqual(
			frappe.get_meta("Employee").get_field("cell_number").permlevel, 0
		)  # the rest came back
		kept = json.loads(frappe.db.get_single_value(access.access_restore.JOURNAL, "journal"))
		self.assertEqual(
			[(e["doctype"], e["filters"]) for e in kept], [("Custom Role", {"report": "Salary Register"})]
		)
		frappe.delete_doc("Custom Role", custom_role.name, ignore_permissions=True)
		access.access_restore._store([])
		access.apply()
		self.assertEqual(access.report_roles_that_differ(), [])

	def assert_refused_and_nothing_written(self, why: str):
		permlevel = frappe.get_meta("Employee").get_field("cell_number").permlevel
		rules = access.current_rules("Salary Slip")
		with self.assertRaisesRegex(frappe.ValidationError, why):
			access.revert()
		self.assertFalse(frappe.db.exists("User", "access-tampered@example.test"))
		self.assertEqual(frappe.get_meta("Employee").get_field("cell_number").permlevel, permlevel)
		self.assertEqual(access.current_rules("Salary Slip"), rules)

	def test_a_journal_changed_outside_the_baseline_fails_its_signature(self):
		restore = access.access_restore
		signed = frappe.db.get_values_from_single(["journal", "mac"], None, restore.JOURNAL, as_dict=True)[0]
		entries = restore._load()
		self.assertTrue(entries)
		# A scope the baseline manages, its rows changed: the role Employee reading slips.
		rules = next(
			e
			for e in entries
			if e["doctype"] == "Custom DocPerm" and e["filters"] == {"parent": "Salary Slip"}
		)
		rules["rows"] = [
			{"doctype": "Custom DocPerm", "parent": "Salary Slip", "role": "Employee", "read": 1}
		]
		frappe.db.set_single_value(
			restore.JOURNAL, "journal", frappe.as_json(entries)
		)  # without the signature
		self.assert_refused_and_nothing_written("signature")
		frappe.db.set_single_value(restore.JOURNAL, "mac", "")  # and with none at all
		self.assert_refused_and_nothing_written("signature")
		frappe.db.set_single_value(restore.JOURNAL, signed)
		self.assertTrue(restore._load())

	def test_a_signed_journal_for_a_scope_the_baseline_does_not_manage_is_refused(self):
		restore = access.access_restore
		entries = restore._load()
		outside = [
			{"doctype": "Custom DocPerm", "filters": {"parent": "User"}, "rows": [], "after": ""},
			{"doctype": "Custom Role", "filters": {"report": "General Ledger"}, "rows": [], "after": ""},
			{
				"doctype": "Property Setter",
				"filters": {"doc_type": "User", "field_name": "birth_date", "property": "permlevel"},
				"rows": [],
				"after": "",
			},
		]
		for entry in outside:
			restore._store([*entries, entry])
			self.assert_refused_and_nothing_written("does not manage")
		restore._store(entries)

	def test_apply_then_revert_round_trips_a_signed_journal(self):
		restore = access.access_restore
		self.assertTrue(frappe.db.get_single_value(restore.JOURNAL, "mac"))
		before = access.current_rules("Salary Slip")
		self.assertEqual(access.revert(), [])
		self.assertFalse(restore._load())
		self.assertIn("Employee", {p.role for p in frappe.get_meta("Salary Slip").permissions})
		access.apply()
		self.assertEqual(access.current_rules("Salary Slip"), before)
		self.assertEqual(access.properties_that_differ(), [])

	def test_a_tampered_journal_is_refused_before_anything_is_written(self):
		restore = access.access_restore
		entries = restore._load()
		user_row = {
			"doctype": "User",
			"name": "access-tampered@example.test",
			"email": "access-tampered@example.test",
		}
		tampered = [
			[*entries, {"doctype": "User", "filters": {"name": user_row["name"]}, "rows": [user_row]}],
			[*entries, {"doctype": "Custom DocPerm", "filters": {"parent": "Employee"}, "rows": [user_row]}],
			[
				*entries,
				{
					"doctype": "Custom DocPerm",
					"filters": {"parent": "Employee"},
					"rows": [
						{"doctype": "Custom DocPerm", "parent": "Salary Slip", "role": "Employee", "read": 1}
					],
				},
			],
			[
				*entries,
				{
					"doctype": "Custom Role",
					"filters": {"report": "Salary Register"},
					"rows": [
						{
							"doctype": "Custom Role",
							"name": "x",
							"report": "Salary Register",
							"roles": [{"doctype": "Employee", "parenttype": "Custom Role", "parent": "x"}],
						}
					],
				},
			],
		]
		for case in tampered:  # signed, so these reach the scope and row checks
			restore._store(case)
			self.assert_refused_and_nothing_written("Access rollback refused")
		restore._store(entries)

	def test_revert_brings_back_what_was_there_before_apply(self):
		from frappe.custom.doctype.property_setter.property_setter import make_property_setter

		self.assertTrue(frappe.db.get_single_value(access.access_restore.JOURNAL, "journal"))
		access.revert()
		self.assertFalse(frappe.db.get_single_value(access.access_restore.JOURNAL, "journal"))
		self.assertEqual(frappe.get_meta("Employee").get_field("cell_number").permlevel, 0)
		self.assertIn("Employee", {p.role for p in frappe.get_meta("Salary Slip").permissions})
		# Restrictions an administrator set before the baseline: a print role, a report role, a field level.
		slip_format = frappe.get_all("Print Format", {"doc_type": "Salary Slip"}, pluck="name")[0]
		print_format = frappe.get_doc("Print Format", slip_format)
		print_format.set("roles", [{"role": "Accounts Manager"}])
		print_format.flags.ignore_validate = True
		print_format.save(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Custom Role",
				"report": "Salary Register",
				"ref_doctype": "Salary Slip",
				"roles": [{"role": "Accounts Manager"}],
			}
		).insert(ignore_permissions=True)
		make_property_setter(
			"Employee", "cell_number", "permlevel", 3, "Int", validate_fields_for_doctype=False
		)
		make_property_setter(
			"Employee", "cell_number", "label", "Access test label", "Data", validate_fields_for_doctype=False
		)
		before_rules = access.current_rules("Salary Slip", access._table("Salary Slip"))
		access.apply()
		self.assertEqual(access.properties_that_differ(), [])
		access.revert()
		frappe.clear_cache()
		self.assertEqual(
			frappe.get_all("Has Role", {"parenttype": "Print Format", "parent": slip_format}, pluck="role"),
			["Accounts Manager"],
		)
		self.assertEqual(
			frappe.get_all(
				"Has Role",
				{
					"parenttype": "Custom Role",
					"parent": frappe.db.get_value("Custom Role", {"report": "Salary Register"}),
				},
				pluck="role",
			),
			["Accounts Manager"],
		)
		self.assertEqual(frappe.get_meta("Employee").get_field("cell_number").permlevel, 3)
		self.assertEqual(frappe.get_meta("Employee").get_field("cell_number").label, "Access test label")
		self.assertEqual(access.current_rules("Salary Slip", access._table("Salary Slip")), before_rules)
		self.assertEqual(frappe.get_meta("Salary Slip").track_views, 0)
		# The class shares one transaction: the administrator's restrictions go before apply runs again.
		print_format.reload()
		print_format.set("roles", [])
		print_format.flags.ignore_validate = True
		print_format.save(ignore_permissions=True)
		frappe.delete_doc(
			"Custom Role",
			frappe.db.get_value("Custom Role", {"report": "Salary Register"}),
			ignore_permissions=True,
		)
		self.forget_setters(("Employee", "cell_number", "permlevel"), ("Employee", "cell_number", "label"))
		self.assertEqual(access.properties_that_differ(), [])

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
		doctypes = {
			*A.FULL_RULES,
			*(d for d, _role in A.NO_RULES),
			*(d for d in A.FIELDS if not frappe.get_meta(d).istable),
		}
		reports = frappe.get_all("Report", {"ref_doctype": ["in", sorted(doctypes)]}, pluck="name")
		self.assertTrue(reports)
		self.assertEqual(sorted(set(reports) - set(A.REPORT_ROLES) - set(A.REPORTS_OF_VET_ERP)), [])
		frappe.set_user(LIMITED)
		self.assertFalse(frappe.get_doc("Report", "Employee Analytics").is_permitted())
		frappe.set_user(VIEWER)
		self.assertFalse(frappe.get_doc("Report", "Employee Information").is_permitted())

	def custom_roles_of(self, report: str) -> list[list[str]]:
		return [
			sorted(frappe.get_all("Has Role", {"parenttype": "Custom Role", "parent": name}, pluck="role"))
			for name in frappe.get_all("Custom Role", {"report": report}, pluck="name")
		]

	def custom_role(self, report: str, roles) -> str:
		doc = frappe.get_doc(
			{
				"doctype": "Custom Role",
				"report": report,
				"ref_doctype": frappe.db.get_value("Report", report, "ref_doctype"),
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)
		return doc.name

	def baseline_wrote(self, report: str) -> str:
		"""What the baseline did before vet_erp set the report's roles: keep the scope in the journal, write HR's roles."""
		restore = access.access_restore
		restore.remember("Custom Role", {"report": report})
		name = frappe.db.get_value("Custom Role", {"report": report}) or self.custom_role(report, A.HR)
		doc = frappe.get_doc("Custom Role", name)
		doc.set("roles", [{"role": role} for role in A.HR])
		doc.save(ignore_permissions=True)
		restore.seal()
		return name

	def test_the_reports_of_vet_erp_get_no_custom_role_and_the_one_written_before_goes(self):
		from vet_hrm.patches import birthday_report_to_vet_erp as handover

		restore = access.access_restore
		[report] = A.REPORTS_OF_VET_ERP
		journal = lambda: [(e["doctype"], e["filters"]) for e in restore._load()]  # noqa: E731
		access.apply()
		self.assertEqual(self.custom_roles_of(report), [])
		self.assertEqual(access.report_roles_that_differ(), [])
		# Written over an administrator's Custom Role that opened the report to Employee: the kept rows are not put back.
		self.custom_role(report, ["Employee"])
		self.baseline_wrote(report)
		self.assertIn(("Custom Role", {"report": report}), journal())
		handover.execute()
		self.assertEqual(self.custom_roles_of(report), [])
		self.assertNotIn(("Custom Role", {"report": report}), journal())
		handover.execute()  # again: nothing to do
		self.assertEqual(self.custom_roles_of(report), [])
		# Changed by an administrator since: left as it is, out of the journal, and reported.
		name = self.baseline_wrote(report)
		doc = frappe.get_doc("Custom Role", name)
		doc.append("roles", {"role": "Accounts Manager"})
		doc.save(ignore_permissions=True)
		handover.execute()
		self.assertEqual(self.custom_roles_of(report), [sorted([*A.HR, "Accounts Manager"])])
		self.assertNotIn(("Custom Role", {"report": report}), journal())
		self.assertIn(report, access.report_roles_that_differ())
		frappe.delete_doc("Custom Role", name, ignore_permissions=True)
		# No journal entry: deleted only when it holds exactly the roles the baseline wrote; another is reported.
		self.custom_role(report, A.HR)
		handover.execute()
		self.assertEqual(self.custom_roles_of(report), [])
		name = self.custom_role(report, ["HR Manager"])
		handover.execute()
		self.assertEqual(self.custom_roles_of(report), [["HR Manager"]])
		self.assertIn(report, access.report_roles_that_differ())
		frappe.delete_doc("Custom Role", name, ignore_permissions=True)
		access.revert()  # the journal names no scope the baseline gave up
		access.apply()
		self.assertEqual(access.report_roles_that_differ(), [])

	def test_pay_reports_have_their_roles_and_run_for_the_viewer(self):
		from frappe.desk.query_report import get_report_doc, run

		self.assertEqual(access.report_roles_that_differ(), [])
		frappe.set_user(LIMITED)
		with self.assertRaises(frappe.PermissionError):
			get_report_doc("Income Tax Computation")
		frappe.set_user(VIEWER)
		for report, roles in A.REPORT_ROLES.items():
			if A.VIEWER in roles:
				get_report_doc(report)  # both gates: the report's roles and report on its DocType
			else:
				with self.assertRaises(frappe.PermissionError, msg=report):
					get_report_doc(report)
		# the slip's own date: today may have changed since setUpClass made it
		day = frappe.db.get_value("Salary Slip", self.records["Salary Slip"][0], "start_date")
		filters = {"company": COMPANY, "from_date": day, "to_date": day, "docstatus": "Submitted"}
		result = run("Salary Register", filters=filters)
		self.assertIn(str(self.amount), plain(json.dumps(result["result"], default=str)))

	def test_every_standard_employee_field_is_listed_or_declared_public(self):
		listed = {field for fields in A.FIELDS["Employee"].values() for field in fields}
		layout = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Heading", "Fold"}
		standard = {
			df.fieldname for df in frappe.get_doc("DocType", "Employee").fields if df.fieldtype not in layout
		}
		self.assertEqual(sorted(standard - listed - PUBLIC_EMPLOYEE_FIELDS), [])
		self.assertEqual(sorted(listed - standard - HRMS_EMPLOYEE_FIELDS), [])
		for field in HRMS_EMPLOYEE_FIELDS:
			self.assertIn(field, listed)
			self.assertTrue(frappe.get_meta("Employee").has_field(field), field)

	def test_a_field_copied_from_a_listed_employee_field_has_its_level(self):
		levels = {field: level for level, fields in A.FIELDS["Employee"].items() for field in fields}
		copies = [
			(row.parent, row.fieldname, row.fetch_from)
			for row in frappe.get_all(
				"DocField", {"fetch_from": ["like", "employee.%"]}, ["parent", "fieldname", "fetch_from"]
			)
		] + [
			(row.dt, row.fieldname, row.fetch_from)
			for row in frappe.get_all(
				"Custom Field", {"fetch_from": ["like", "employee.%"]}, ["dt", "fieldname", "fetch_from"]
			)
		]
		checked = [
			(doctype, fieldname, levels[fetch_from.split(".", 1)[1]])
			for doctype, fieldname, fetch_from in copies
			if fetch_from.split(".", 1)[1] in levels
		]
		self.assertGreater(len(checked), 4)  # Travel Request, Appointment Letter, Employee Promotion
		for doctype, fieldname, level in checked:
			df = frappe.get_meta(doctype).get_field(fieldname)
			self.assertGreaterEqual(df.permlevel, level, f"{doctype}.{fieldname}")

	def test_every_money_field_of_a_doctype_with_an_employee_link_is_listed_or_not_pay(self):
		holders = set(
			frappe.get_all("DocField", {"fieldtype": "Link", "options": "Employee"}, pluck="parent")
		)
		holders |= set(
			frappe.get_all("Custom Field", {"fieldtype": "Link", "options": "Employee"}, pluck="dt")
		)
		money = set()
		for holder in holders:
			if not frappe.db.exists("DocType", holder):
				continue
			for doctype in (holder, *access._child_tables(holder)):
				money |= {
					(doctype, df.fieldname)
					for df in frappe.get_meta(doctype).fields
					if df.fieldtype == "Currency" or "in_words" in df.fieldname
				}
		listed = {
			(doctype, field) for doctype, levels in A.FIELDS.items() for fs in levels.values() for field in fs
		}
		unlisted = {(doctype, field) for doctype, field in money - listed if doctype not in NOT_PAY_MONEY}
		self.assertEqual(sorted(unlisted), [])

	def test_the_side_doors_of_pay_and_personal_values_are_closed(self):
		for doctype in ("Job Offer", "Full and Final Statement", "Gratuity"):
			self.assertIn(doctype, A.FULL_RULES)
		for doctype in ("Employee Tax Exemption Declaration", "Employee Tax Exemption Proof Submission"):
			self.assertIn(doctype, A.FULL_RULES)
			self.assertFalse(frappe.has_permission(doctype, "read", user=LIMITED), doctype)
		checks = {
			"Job Offer": "ctc",
			"Gratuity": "amount",
			"Full and Final Statement": "total_payable_amount",
			"Employee External Work History": "salary",
		}
		for doctype, field in checks.items():
			self.assertGreaterEqual(frappe.get_meta(doctype).get_field(field).permlevel, A.PAY, doctype)
		for field in ("marital_status", "passport_number", "date_of_issue", "family_background", "feedback"):
			self.assertEqual(frappe.get_meta("Employee").get_field(field).permlevel, A.PII, field)

	def test_get_contact_details_relies_on_the_employee_user_permission(self):
		from erpnext.setup.doctype.employee.employee import get_contact_details

		frappe.set_user(LIMITED)
		self.assertTrue(get_contact_details(self.mine))
		with self.assertRaises(frappe.PermissionError):
			get_contact_details(self.other)

	def test_tag_links_are_read_by_system_manager_and_hr_only(self):
		from frappe.desk.doctype.tag.tag import get_documents_for_tag

		no_submit = HR_MANAGER - {"submit", "cancel", "amend"}
		self.assertEqual(
			access.current_rules("Tag Link"),
			{
				("System Manager", 0, no_submit),
				("HR Manager", 0, no_submit),
				("HR User", 0, HR_USER - {"submit"}),
			},
		)
		tag = "access-tag-" + frappe.generate_hash(length=8)
		frappe.get_doc({"doctype": "Tag", "name": tag}).insert(ignore_permissions=True)
		row = raw_insert(
			{
				"doctype": "Tag Link",
				"document_type": "Employee",
				"document_name": self.other,
				"title": "Someone else",
				"tag": tag,
			}
		)
		for user in (LIMITED, OPEN, SELF_SERVICE):
			frappe.set_user(user)
			self.assertFalse(frappe.has_permission("Tag Link", "read"), user)
			with self.assertRaises(frappe.PermissionError):
				frappe.get_list("Tag Link", filters={"tag": tag})
			with self.assertRaises(frappe.PermissionError):
				get_documents_for_tag("#" + tag)
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("Tag Link", row).check_permission("read")
		for user in (HR, "Administrator"):
			frappe.set_user(user)
			self.assertEqual(
				[found["name"] for found in get_documents_for_tag("#" + tag)], [self.other], user
			)

	def test_inventory_reports_tag_links_open_to_every_role_again(self):
		frappe.db.delete("Custom DocPerm", {"parent": "Tag Link"})  # Frappe's own rules: the role All reads
		frappe.clear_cache(doctype="Tag Link")
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertEqual(report["foreign_readers"].get("Tag Link"), ["All"])
		self.assertIn("rules_differ", report["problems"])
		access.apply()
		self.assertEqual(access.current_rules("Tag Link"), access.rule_set("Tag Link"))

	def attendance_rows(self, employee: str) -> dict[str, str]:
		"""One submitted sick day, one punch and one leave ledger row of `employee`."""
		return {
			"Attendance": raw_insert(
				{
					"doctype": "Attendance",
					"employee": employee,
					"company": COMPANY,
					"attendance_date": nowdate(),
					"status": "On Leave",
					"docstatus": 1,
				}
			),
			"Employee Checkin": raw_insert(
				{
					"doctype": "Employee Checkin",
					"employee": employee,
					"time": f"{nowdate()} 09:00:00",
					"log_type": "IN",
				}
			),
			"Leave Ledger Entry": raw_insert(
				{
					"doctype": "Leave Ledger Entry",
					"employee": employee,
					"company": COMPANY,
					"from_date": nowdate(),
					"to_date": nowdate(),
					"leaves": -1,
					"docstatus": 1,
				}
			),
		}

	def test_attendance_punches_and_leave_days_are_closed_to_system_manager_alone(self):
		from frappe.desk.query_report import get_report_doc
		from frappe.desk.search import search_link

		reports = (
			"Employees working on a holiday",
			"Leave Ledger",
			"Monthly Attendance Sheet",
			"Shift Attendance",
		)

		def ways_in(doctype: str, name: str) -> set[str]:
			"""The ways the session user reaches the row: in a list, as a link and as a form."""
			found = set()
			for way, look in {
				"list": lambda: frappe.get_list(doctype, filters={"name": name}, pluck="name"),
				"link": lambda: [row["value"] for row in search_link(doctype, name)],
				"form": lambda: [json.loads(getdoc_response(doctype, name))["docs"][0]["name"]],
			}.items():
				try:
					if look() == [name]:
						found.add(way)
				except frappe.PermissionError:
					pass
			return found

		admin = "access-system-manager@example.test"
		make_user(admin, "System Manager")
		mine, other = self.attendance_rows(self.mine), self.attendance_rows(self.other)
		every_way = {"list", "link", "form"}
		frappe.set_user(admin)
		for doctype, name in other.items():
			self.assertEqual(ways_in(doctype, name), set(), doctype)
			for right in ("write", "create", "delete"):
				self.assertFalse(frappe.has_permission(doctype, right), (doctype, right))
		for report in reports:
			with self.assertRaises(frappe.PermissionError, msg=report):
				get_report_doc(report)
		frappe.set_user(HR)
		for doctype, name in other.items():
			self.assertEqual(ways_in(doctype, name), every_way, doctype)
		for report in reports:
			get_report_doc(report)
		# An employee: their own attendance and punches and nobody else's, and the right to punch.
		frappe.set_user(LIMITED)
		for doctype in ("Attendance", "Employee Checkin"):
			self.assertEqual(ways_in(doctype, mine[doctype]), every_way, doctype)
			self.assertEqual(ways_in(doctype, other[doctype]), set(), doctype)
		self.assertTrue(frappe.has_permission("Employee Checkin", "create"))

	def test_the_other_rules_of_attendance_punches_and_leave_days_stay_as_hrms_ships_them(self):
		for doctype, role in A.NO_RULES:
			standard = access.current_rules(doctype, "DocPerm")
			self.assertIn(role, {rule[0] for rule in standard}, doctype)
			rules = access.current_rules(doctype)
			# hrms adds a rule of its own for Employee Self Service
			kept = {rule for rule in rules if rule[0] != "Employee Self Service"}
			self.assertEqual(kept, {rule for rule in standard if rule[0] != role}, doctype)

	def test_inventory_reports_a_rule_that_system_manager_got_back(self):
		from frappe.permissions import add_permission

		add_permission("Attendance", "System Manager")
		with redirect_stdout(io.StringIO()):
			report = access.inventory()
		self.assertEqual(report["foreign_readers"], {"Attendance": ["System Manager"]})
		self.assertIn("foreign_readers", report["problems"])
		access.apply()
		self.assertEqual(access.rules_left(), [])
		access.revert()  # hrms' own rules again
		self.assertEqual(access.rules_left(), list(A.NO_RULES))
		access.apply()
		self.assertEqual(access.rules_left(), [])

	def test_a_journal_that_fails_its_signature_blocks_revert_but_not_apply(self):
		restore = access.access_restore
		signed = frappe.db.get_values_from_single(["journal", "mac"], None, restore.JOURNAL, as_dict=True)[0]
		frappe.db.set_single_value(restore.JOURNAL, "mac", "0" * 64)
		self.assertFalse(restore.signature_ok())
		frappe.db.delete("Custom DocPerm", {"parent": "Salary Slip"})  # a wall for apply to write again
		access.apply()
		self.assertEqual(access.current_rules("Salary Slip"), access.rule_set("Salary Slip"))
		self.assertEqual(
			frappe.db.get_single_value(restore.JOURNAL, "journal"), signed["journal"]
		)  # left as it was
		with self.assertRaisesRegex(frappe.ValidationError, "signature"):
			access.revert()
		frappe.db.set_single_value(restore.JOURNAL, signed)
		self.assertTrue(restore.signature_ok())

	def test_the_journal_mac_has_its_own_domain_and_a_mac_without_it_still_passes_once(self):
		restore = access.access_restore
		entries = restore._load()
		payload = frappe.db.get_single_value(restore.JOURNAL, "journal")
		self.assertNotEqual(restore._mac(payload), restore._mac(payload, b""))
		frappe.db.set_single_value(restore.JOURNAL, "mac", restore._mac(payload, b""))
		self.assertEqual(restore._load(), entries)
		restore._store(entries)  # signed again, under the prefix
		self.assertEqual(frappe.db.get_single_value(restore.JOURNAL, "mac"), restore._mac(payload))


class TestSafeError(IntegrationTestCase):
	def test_the_message_names_the_record_and_class_only(self):
		error = safe_error(ValueError(f"Duplicate entry {fake_amount()}"), "Salary Slip", "SAL-T-1")
		self.assertIsInstance(error, frappe.ValidationError)
		self.assertEqual(str(error), "ValueError on Salary Slip SAL-T-1")
		self.assertEqual(str(safe_error(KeyError("x"))), "KeyError")

	def test_an_error_that_is_safe_stays_without_the_frames_it_came_through(self):
		try:
			raise VetHrmError("Go back to the inputs")
		except VetHrmError as error:
			safe = safe_error(error, "Salary Slip", "SAL-T-1")
		self.assertEqual(str(safe), "Go back to the inputs")
		self.assertIsNone(safe.__traceback__)
