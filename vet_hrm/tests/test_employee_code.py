"""One form of employee code, and the records named after an employee when the code changes. Made-up employees only."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from vet_hrm import checkin, employee_rename
from vet_hrm.errors import VetHrmError
from vet_hrm.tests import fake_requests as fake

BANK, CONSENT, WORKDAY = employee_rename.NAMED
MONTH = "2027-01"


class TestEmployeeCode(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("employee_code_test")
		self.addCleanup(frappe.db.rollback, save_point="employee_code_test")
		frappe.db.set_single_value("HR Settings", "emp_created_by", "Employee Number")

	def employee(self, code: str) -> str:
		return fake.make_employee(f"Code {code}", employee_number=code)

	def old_code(self, code: str, kept: str) -> str:
		"""An employee with a code from before the one form, with a record of each DocType named after it."""
		employee = self.employee(kept)
		frappe.db.set_value("Employee", employee, "employee_number", code)
		with patch.object(frappe, "enqueue"):
			frappe.rename_doc("Employee", employee, code, rebuild_search=False, show_alert=False)
		self.records(code)
		return code

	def records(self, employee: str) -> None:
		for doctype, values in (
			(BANK, {"name": employee, "bank_account_no": f"000-{employee}"}),
			(CONSENT, {"name": employee, "notice_version": checkin.NOTICE_VERSION}),
			(WORKDAY, {"name": f"{employee}-{MONTH}", "month": MONTH, "month_total": 14, "locked": 1}),
		):
			frappe.get_doc({"doctype": doctype, "employee": employee, **values}).db_insert()
		frappe.get_doc(
			{
				"doctype": "VET Workday Day",
				"parent": f"{employee}-{MONTH}",
				"parenttype": WORKDAY,
				"parentfield": "days",
				"idx": 1,
			}
		).db_insert()

	def rename(self, old: str, new: str, merge: bool = False) -> None:
		"""A real rename; what it queued for these records runs as a worker would after the commit."""
		queued = []
		with patch.object(frappe, "enqueue", lambda method, **kwargs: queued.append((str(method), kwargs))):
			frappe.rename_doc("Employee", old, new, merge=merge, rebuild_search=False, show_alert=False)
		jobs = [kwargs for method, kwargs in queued if method == "vet_hrm.employee_rename.rename_records"]
		self.assertEqual(jobs, [{"queue": "resolve", "enqueue_after_commit": True, "employee": new}])
		employee_rename.rename_records(new)

	def test_a_new_code_has_one_form_and_a_number_of_its_own(self):
		self.assertEqual(self.employee("VET901"), "VET901")
		self.assertEqual(self.employee("CODE-T1"), "CODE-T1")  # another scheme
		self.old_code("VET2", "VET902")
		for typed in ("VET903 ", "VET0903", "vet903", "903", "VET901", "VET002", "VET2"):
			with self.subTest(typed), self.assertRaisesRegex(VetHrmError, "VET902"):
				self.employee(typed)
		self.assertEqual(self.employee("VET902"), "VET902")

	def test_the_records_named_after_the_employee_follow_a_new_code(self):
		self.old_code("VET91", "VET991")
		self.rename("VET91", "VET091")
		self.assertEqual(
			frappe.db.get_value("Employee", "VET091", ["employee", "employee_number"]), ("VET091",) * 2
		)
		self.assertEqual(
			frappe.db.get_value(BANK, "VET091", ["employee", "bank_account_no"]), ("VET091", "000-VET91")
		)
		self.assertEqual(frappe.db.get_value(CONSENT, "VET091", "notice_version"), checkin.NOTICE_VERSION)
		month = frappe.db.get_value(WORKDAY, f"VET091-{MONTH}", ["employee", "month_total", "locked"])
		self.assertEqual(month, ("VET091", 14, 1))
		self.assertEqual(frappe.db.count("VET Workday Day", {"parent": f"VET091-{MONTH}"}), 1)
		for doctype in (BANK, CONSENT, WORKDAY):
			self.assertFalse(frappe.db.exists(doctype, {"name": ["like", "VET91%"]}), doctype)
		employee_rename.rename_records("VET091")  # a second run changes nothing
		self.assertEqual(frappe.db.count(WORKDAY, {"employee": "VET091"}), 1)

	def test_a_merge_keeps_the_record_of_the_employee_who_stays(self):
		self.old_code("VET92", "VET992")
		stays = self.employee("VET093")
		self.records(stays)
		self.rename("VET92", stays, merge=True)
		self.assertEqual(frappe.db.get_value(BANK, stays, "bank_account_no"), "000-VET093")
		self.assertEqual(
			frappe.db.get_value(BANK, "VET92", ["employee", "bank_account_no"]), (stays, "000-VET92")
		)
		self.assertEqual(frappe.db.get_value("Employee", stays, "employee_number"), stays)

	def test_an_employee_renamed_again_is_left_to_the_next_job(self):
		employee_rename.rename_records("VET-GONE")
