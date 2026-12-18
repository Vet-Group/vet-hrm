"""Binding Employees to ERP Users on made-up people. Assertions look at this file's own Employees only: a bench of other
apps can hold other active Employees, which `provision` sees too."""

import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.permissions import add_user_permission
from frappe.tests import IntegrationTestCase
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock

from vet_hrm import identity, lark_import
from vet_hrm.tests import fake_lark_dump as fake
from vet_hrm.tests.test_lark_import import COMPANY, ensure_company, make_user

F = fake.F
KEY_A = f"{F.EMPLOYEES}:recEmpTA"


def make_employee(number: str, email: str | None = None, **values) -> str:
	return (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"employee_number": number,
				"first_name": f"Identity Test {number}",
				"gender": "Female",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"company": COMPANY,
				"status": "Active",
				"company_email": email,
				**values,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def mine(names: list[str]) -> list[str]:
	return sorted(name for name in names if name.startswith("ID-T"))


class TestIdentity(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()

	def setUp(self):
		super().setUp()
		commit = patch.object(identity, "_commit")
		self.commit = commit.start()
		self.addCleanup(commit.stop)
		frappe.db.savepoint("identity_test")
		self.addCleanup(frappe.db.rollback, save_point="identity_test")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.db.set_single_value("HR Settings", "emp_created_by", "Employee Number")

	def apply(self, **kwargs) -> dict:
		return identity.provision(apply=1, confirm=frappe.local.site, **kwargs)

	def test_provision_binds_and_refuses_what_it_cannot(self):
		new = make_employee("ID-T01", "id-t01@example.test")  # no User yet
		make_user("id-t02@example.test")
		existing = make_employee("ID-T02", "ID-T02@Example.test")
		twins = [make_employee(n, "id-twin@example.test") for n in ("ID-T03", "ID-T04")]
		make_user("id-off@example.test")
		frappe.db.set_value("User", "id-off@example.test", "enabled", 0)
		disabled = make_employee("ID-T05", "id-off@example.test")
		make_user("id-taken@example.test")
		owner = make_employee("ID-T06", user_id="id-taken@example.test", create_user_permission=1)
		taken = make_employee("ID-T07", "id-taken@example.test")
		no_email = make_employee("ID-T08")
		make_employee("ID-T09", "id-left@example.test", status="Left", relieving_date="2026-01-31")

		users = frappe.db.count("User")
		dry = identity.provision()
		self.assertEqual(dry["mode"], "dry-run")
		self.assertEqual(frappe.db.count("User"), users)
		self.assertIsNone(frappe.db.get_value("Employee", new, "user_id"))
		refused = {reason: mine(names) for reason, names in dry["refused"].items()}
		self.assertEqual(refused["email_on_two_employees"], sorted(twins))
		self.assertEqual(refused["user_disabled"], [disabled])
		self.assertEqual(refused["user_bound_elsewhere"], [taken])
		self.assertEqual(refused["no_email"], [no_email])
		self.assertNotIn("@", json.dumps(dry))

		report = self.apply()
		self.assertEqual(report["errors"], [])
		for name, user in ((new, "id-t01@example.test"), (existing, "id-t02@example.test")):
			bound = frappe.db.get_value(
				"Employee", name, ["user_id", "create_user_permission", lark_import.CONFIRMED], as_dict=True
			)
			self.assertEqual((bound.user_id, bound.create_user_permission), (user, 1))
			self.assertTrue(bound[lark_import.CONFIRMED])
			self.assertTrue(
				frappe.db.exists("User Permission", {"allow": "Employee", "for_value": name, "user": user})
			)
			self.assertEqual(identity.employee_of(user), name)
		self.assertEqual(frappe.db.get_value("User", "id-t01@example.test", "enabled"), 1)
		for name in (*twins, disabled, taken, no_email):
			self.assertIsNone(frappe.db.get_value("Employee", name, "user_id"), name)
		self.assertEqual(frappe.db.get_value("Employee", owner, "user_id"), "id-taken@example.test")

		# A second run changes nothing of these Employees.
		users = frappe.db.count("User")
		again = self.apply()
		self.assertEqual((again["errors"], mine(again["drift"]), frappe.db.count("User")), ([], [], users))
		self.assertGreaterEqual(again["counts"].get("already_bound", 0), 3)
		self.assertEqual(frappe.db.get_value("Employee", new, "user_id"), "id-t01@example.test")

	def test_an_email_mismatch_is_refused_and_a_remapped_lark_user_is_drift_only(self):
		folder = Path(tempfile.mkdtemp())
		self.addCleanup(shutil.rmtree, folder, True)
		dump = fake.write_dump(folder / "dump")  # table 19 gives employee A the e-mail WORK_EMAIL_A
		name = make_employee("ID-T11", "id-t11@example.test", custom_lark_legacy_key=KEY_A)
		self.assertIn(name, identity.provision(dump_dir=str(dump))["refused"]["email_mismatch"])

		frappe.db.set_value("Employee", name, "company_email", fake.WORK_EMAIL_A)
		self.apply(dump_dir=str(dump))
		self.assertEqual(frappe.db.get_value("Employee", name, "user_id"), fake.WORK_EMAIL_A)

		tables = json.loads(json.dumps(fake.TABLES))
		tables[F.USERS][0]["fields"]["2M_User Lark"] = [
			{"id": "ou_fake_user_other", "enterprise_email": "test.other@example.test"}
		]
		fake.write_dump(dump, tables)
		report = self.apply(dump_dir=str(dump))
		self.assertEqual(mine(report["drift"]), [name])
		self.assertEqual(frappe.db.get_value("Employee", name, "user_id"), fake.WORK_EMAIL_A)

	def test_a_bound_employee_without_its_user_permission_gets_it(self):
		make_user("id-t21@example.test")
		name = make_employee(
			"ID-T21", "id-t21@example.test", user_id="id-t21@example.test", create_user_permission=0
		)
		self.assertFalse(frappe.db.exists("User Permission", {"allow": "Employee", "for_value": name}))
		self.assertIsNone(identity.employee_of("id-t21@example.test"))  # bound by hand, not confirmed
		self.assertEqual(self.apply()["errors"], [])
		self.assertTrue(
			frappe.db.exists(
				"User Permission", {"allow": "Employee", "for_value": name, "user": "id-t21@example.test"}
			)
		)
		self.assertEqual(identity.employee_of("id-t21@example.test"), name)

	def test_mismatched_employee_claims_still_block_duplicate_binding(self):
		first = make_employee("ID-T51", "id-t51@example.test", custom_lark_legacy_key=KEY_A)
		second = make_employee("ID-T52", "id-shared@example.test")
		report = identity._provision({KEY_A: "id-shared@example.test"}, True, None)
		self.assertIn(first, report["refused"]["email_mismatch"])
		self.assertIn(second, report["refused"]["email_on_two_employees"])
		self.assertIsNone(frappe.db.get_value("Employee", second, "user_id"))

	def test_empty_joiner_selector_never_provisions_everyone(self):
		name = make_employee("ID-T53", "id-t53@example.test")
		for selector in ("", " "):
			with self.assertRaisesRegex(frappe.ValidationError, "nonempty Employee"):
				identity.provision_employee(selector)
		self.assertIsNone(frappe.db.get_value("Employee", name, "user_id"))

	def test_rebinding_does_not_reuse_the_old_confirmation(self):
		name = make_employee("ID-T54", "id-t54@example.test")
		self.apply(employee=name)
		make_user("id-rebound@example.test")
		frappe.db.set_value("Employee", name, "user_id", "id-rebound@example.test")
		self.assertIsNone(identity.employee_of("id-rebound@example.test"))
		self.assertIsNone(identity.employee_of("id-t54@example.test"))
		self.assertIn(name, self.apply(employee=name)["drift"])
		self.assertEqual(
			frappe.db.get_value("Employee", name, lark_import.CONFIRMED_USER), "id-t54@example.test"
		)

	def test_scoped_permission_does_not_satisfy_employee_read_restriction(self):
		user = make_user("id-t55@example.test")
		name = make_employee("ID-T55", user, user_id=user, create_user_permission=0)
		add_user_permission(
			"Employee", name, user, applicable_for="Leave Application", ignore_permissions=True
		)
		self.assertFalse(identity._permitted(name, user))
		self.assertEqual(self.apply(employee=name)["errors"], [])
		self.assertTrue(identity._permitted(name, user))
		self.assertEqual(identity.employee_of(user), name)

	def test_identity_commit_keeps_the_shared_lock(self):
		name = make_employee("ID-T56", "id-t56@example.test")

		def check_lock():
			with self.assertRaises(LockTimeoutError):
				with filelock(lark_import.LOCK, timeout=0):
					pass

		self.commit.side_effect = check_lock
		self.assertEqual(self.apply(employee=name)["errors"], [])
		self.commit.assert_called_once()

	def test_failed_binding_rolls_back_its_user_and_confirmation(self):
		name = make_employee("ID-T57", "id-t57@example.test")
		with (
			patch.object(identity, "_permitted", return_value=False),
			patch.object(identity, "_fix", side_effect=frappe.ValidationError("fake permission failure")),
		):
			report = self.apply(employee=name)
		self.assertEqual(report["errors"], [{"employee": name, "error": "ValidationError"}])
		self.assertFalse(frappe.db.exists("User", "id-t57@example.test"))
		self.assertIsNone(frappe.db.get_value("Employee", name, "user_id"))
		self.assertFalse(frappe.db.get_value("Employee", name, lark_import.CONFIRMED_USER))

	def test_employee_of_needs_a_confirmed_user(self):
		self.assertIsNone(identity.employee_of(None))
		self.assertIsNone(identity.employee_of("Guest"))
		self.assertIsNone(identity.employee_of("id-nobody@example.test"))

	def test_hr_manager_provisions_one_joiner(self):
		joiner = make_employee("ID-T31", "id-t31@example.test")
		other = make_employee("ID-T32", "id-t32@example.test")
		make_user("id-plain@example.test")
		frappe.set_user("id-plain@example.test")
		with self.assertRaises(frappe.PermissionError):
			identity.provision_employee(joiner)
		frappe.set_user("Administrator")
		make_user("id-hr@example.test", "HR Manager")
		frappe.set_user("id-hr@example.test")
		report = identity.provision_employee(joiner)
		frappe.set_user("Administrator")
		self.assertEqual((report["mode"], report["errors"]), ("apply", []))
		self.assertEqual(frappe.db.get_value("Employee", joiner, "user_id"), "id-t31@example.test")
		self.assertIsNone(frappe.db.get_value("Employee", other, "user_id"))
		self.assertTrue(
			frappe.db.exists(
				"User Permission", {"allow": "Employee", "for_value": joiner, "user": "id-t31@example.test"}
			)
		)

	def test_apply_needs_its_guards_and_the_lock(self):
		name = make_employee("ID-T41", "id-t41@example.test")
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			identity.provision(apply=1, confirm="another.site")
		with filelock(lark_import.LOCK, timeout=0):
			with self.assertRaises(LockTimeoutError):
				self.apply()
		self.assertIsNone(frappe.db.get_value("Employee", name, "user_id"))
