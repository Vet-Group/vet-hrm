"""Binding Employees to ERP Users on made-up people. Assertions look at this file's own Employees only: a bench of other
apps can hold other active Employees, which `provision` sees too."""

import json
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.model.meta import Meta
from frappe.permissions import add_user_permission
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock
from vet_erp.contract.payroll import ROLE as LEDGER_ROLE

from vet_hrm import identity, lark_import, lark_map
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
		# The fake dump is from a fixed day: an hour after it, so it is fresh and before the cutover.
		fresh = patch.object(
			lark_import, "_now", return_value=lark_map.moment(fake.DUMPED_AT) + timedelta(hours=1)
		)
		fresh.start()
		self.addCleanup(fresh.stop)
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
		self.assertEqual(mine(dry["planned"]["bind"]), sorted([new, existing]))
		self.assertEqual(mine(dry["planned"]["create_user"]), [new])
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
		report = self.apply()
		self.assertEqual((report["errors"], mine(report["needs_confirm"])), ([], [name]))
		self.assertTrue(
			frappe.db.exists(
				"User Permission", {"allow": "Employee", "for_value": name, "user": "id-t21@example.test"}
			)
		)
		# A user_id set by hand is never confirmed unless the operator names its Employee.
		self.assertIsNone(identity.employee_of("id-t21@example.test"))
		self.assertEqual(mine(identity.provision()["planned"]["confirm"]), [])
		self.assertEqual(self.apply(confirm_manual=[name])["errors"], [])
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
		self.assertEqual(self.apply(employee=name, confirm_manual=[name])["errors"], [])
		self.assertTrue(identity._permitted(name, user))
		self.assertEqual(identity.employee_of(user), name)

	def employee_permissions(self, user: str) -> list:
		return frappe.get_all(
			"User Permission",
			{"allow": "Employee", "user": user},
			["name", "for_value", "applicable_for", "apply_to_all_doctypes", "hide_descendants"],
			order_by="creation, name",
		)

	def test_binding_makes_one_permission_without_reports_and_a_rerun_keeps_it(self):
		user = "id-t81@example.test"
		name = make_employee("ID-T81", user)
		self.assertEqual(self.apply(employee=name)["errors"], [])
		rows = self.employee_permissions(user)
		self.assertEqual(
			[(r.for_value, r.applicable_for, r.apply_to_all_doctypes, r.hide_descendants) for r in rows],
			[(name, None, 1, 1)],
		)
		self.assertTrue(identity._permitted(name, user))

		again = self.apply(employee=name)
		self.assertEqual((again["errors"], again["counts"].get("permission_added", 0)), ([], 0))
		self.assertEqual(identity.provision(employee=name)["planned"]["permit"], [])
		self.assertEqual([r.name for r in self.employee_permissions(user)], [r.name for r in rows])

	def test_a_permission_that_reaches_reports_is_corrected_in_place(self):
		user = make_user("id-t82@example.test")
		name = make_employee("ID-T82", user, user_id=user, create_user_permission=0)
		add_user_permission("Employee", name, user, ignore_permissions=True)  # no hide_descendants
		add_user_permission(
			"Employee", name, user, applicable_for="Leave Application", ignore_permissions=True
		)
		self.assertFalse(identity._permitted(name, user))
		self.assertEqual(identity.provision(employee=name)["planned"]["permit"], [name])
		self.assertEqual(len(self.employee_permissions(user)), 2)  # a dry-run writes nothing

		self.assertEqual(self.apply(employee=name, confirm_manual=[name])["errors"], [])
		[row] = self.employee_permissions(user)
		self.assertEqual(
			(row.for_value, row.applicable_for, row.apply_to_all_doctypes, row.hide_descendants),
			(name, None, 1, 1),
		)
		self.assertTrue(identity._permitted(name, user))
		again = self.apply(employee=name, confirm_manual=[name])
		self.assertEqual((again["errors"], again["counts"].get("permission_added", 0)), ([], 0))
		self.assertEqual([r.name for r in self.employee_permissions(user)], [row.name])

	def test_a_permission_on_another_employee_is_refused_and_left_alone(self):
		other = make_employee("ID-T84")
		fresh = make_user("id-t83@example.test")
		new = make_employee("ID-T83", fresh)
		add_user_permission("Employee", other, fresh, ignore_permissions=True)
		by_hand = make_user("id-t85@example.test")
		bound = make_employee("ID-T85", by_hand, user_id=by_hand, create_user_permission=0)
		add_user_permission("Employee", bound, by_hand, ignore_permissions=True)
		add_user_permission("Employee", other, by_hand, ignore_permissions=True)

		report = self.apply(confirm_manual=[bound])
		self.assertEqual(report["errors"], [])
		self.assertEqual(mine(report["refused"]["employee_permission_elsewhere"]), sorted([new, bound]))
		self.assertIsNone(frappe.db.get_value("Employee", new, "user_id"))
		self.assertEqual([r.for_value for r in self.employee_permissions(fresh)], [other])
		self.assertEqual(
			sorted(r.for_value for r in self.employee_permissions(by_hand)), sorted([bound, other])
		)
		self.assertFalse(identity._permitted(bound, by_hand))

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
		dry = identity.provision_employee(joiner)
		self.assertEqual((dry["mode"], dry["planned"]["create_user"]), ("dry-run", [joiner]))
		self.assertFalse(frappe.db.exists("User", "id-t31@example.test"))
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			identity.provision_employee(joiner, apply=1)
		with patch.object(frappe, "in_test", False), patch.dict(frappe.local.conf, {}, clear=False):
			frappe.local.conf.pop(lark_import.FLAG, None)
			with self.assertRaisesRegex(frappe.ValidationError, lark_import.FLAG):
				identity.provision_employee(joiner, apply=1, confirm=frappe.local.site)
		self.assertFalse(frappe.db.exists("User", "id-t31@example.test"))
		report = identity.provision_employee(joiner, apply=1, confirm=frappe.local.site)
		frappe.set_user("Administrator")
		self.assertEqual((report["mode"], report["errors"]), ("apply", []))
		self.assertEqual(frappe.db.get_value("Employee", joiner, "user_id"), "id-t31@example.test")
		self.assertIsNone(frappe.db.get_value("Employee", other, "user_id"))
		self.assertTrue(
			frappe.db.exists(
				"User Permission", {"allow": "Employee", "for_value": joiner, "user": "id-t31@example.test"}
			)
		)

	def test_a_joiner_who_may_already_have_an_account_is_flagged(self):
		def account(email: str, full_name: str, enabled: int = 1) -> str:
			user = make_user(email)
			frappe.db.set_value("User", user, {"full_name": full_name, "enabled": enabled})
			return user

		by_name = make_employee("ID-T81", "id-t81@example.test", first_name="Đặng Thị", last_name="Idtest")
		by_mailbox = make_employee("ID-T82", "idjoiner@example.test")
		new = make_employee("ID-T83", "id-t83@example.test", first_name="Lê Idnew")
		off = make_employee("ID-T84", "id-t84@example.test", first_name="Trần Idoff")
		taken = make_employee("ID-T85", "id-t85@example.test", first_name="Mai Idtaken")
		account("somebody@mail.test", "Idtest Dang Thi")
		account("vetglobal.idjoiner@mail.test", "")
		account("id-off@mail.test", "Tran Idoff", enabled=0)
		namesake = account("id-taken@mail.test", "Mai Idtaken")
		make_employee(
			"ID-T86", namesake, first_name="Mai Idtaken", user_id=namesake, create_user_permission=0
		)
		self.assertEqual(frappe.db.get_value("User", namesake, "full_name"), "Mai Idtaken")
		# Another active Employee's own account, not bound yet.
		account("id-t88@example.test", "Vo Idpair")
		pair = make_employee("ID-T87", "id-t87@example.test", first_name="Võ Idpair")
		make_employee("ID-T88", "id-t88@example.test", first_name="Võ Idpair")
		report = identity.provision()
		self.assertEqual(mine(report["possible_duplicate"]), [by_name, by_mailbox])
		# A warning, not a refusal.
		self.assertLessEqual(
			{by_name, by_mailbox, new, off, taken, pair}, set(report["planned"]["create_user"])
		)

	def test_a_privileged_account_is_never_bound(self):
		wanted = {}
		for number, role in (("ID-T71", "System Manager"), ("ID-T72", "HR Manager"), ("ID-T73", "HR User")):
			user = make_user(f"id-priv{number[-2:]}@example.test", role)
			wanted[make_employee(number, user)] = user
		boss = make_user("id-boss@example.test", "System Manager")  # an owner-style account bound by hand
		by_hand = make_employee("ID-T74", boss, user_id=boss, create_user_permission=0)
		report = self.apply(confirm_manual=[by_hand])
		self.assertEqual(mine(report["refused"]["user_privileged"]), sorted([*wanted, by_hand]))
		for name, user in {**wanted, by_hand: boss}.items():
			self.assertFalse(frappe.db.exists("User Permission", {"allow": "Employee", "user": user}), name)
			self.assertIsNone(identity.employee_of(user))
		for name in wanted:
			self.assertIsNone(frappe.db.get_value("Employee", name, "user_id"))
		self.assertTrue(identity._privileged("Administrator"))

	def test_a_user_linked_to_two_employees_is_never_confirmed(self):
		user = make_user("id-t75@example.test")
		names = [make_employee(n, user, create_user_permission=0) for n in ("ID-T75", "ID-T76")]
		for name in names:  # the Employee form refuses a second link: set it as a bad import would
			frappe.db.set_value("Employee", name, "user_id", user)
		report = self.apply(confirm_manual=names)
		self.assertEqual(mine(report["refused"]["user_bound_elsewhere"]), sorted(names))
		self.assertIsNone(identity.employee_of(user))

	def test_the_binding_patch_moves_the_confirmation_fields_to_their_level(self):
		from vet_hrm.patches import lark_binding_level

		# The patch below commits: undo set-up's HR Settings naming first, or later classes inherit it.
		frappe.db.rollback(save_point="identity_test")
		for field in (lark_import.CONFIRMED, lark_import.CONFIRMED_USER):  # a site that ran the earlier patch
			frappe.db.set_value("Custom Field", {"dt": "Employee", "fieldname": field}, "permlevel", 8)
		with patch.dict(
			frappe.flags, {"in_patch": True}
		):  # as in a migrate: no field validation that needs assets
			lark_binding_level.execute()
		# Saving a Custom Field alters the table, which commits: the class savepoint is gone, so take a new one.
		frappe.db.savepoint("identity_test")
		frappe.clear_cache(doctype="Employee")
		for field in (lark_import.CONFIRMED, lark_import.CONFIRMED_USER):
			stored = frappe.db.get_value("Custom Field", {"dt": "Employee", "fieldname": field}, "permlevel")
			self.assertEqual(stored, lark_import.BINDING_PERMLEVEL, field)
			self.assertEqual(
				frappe.get_meta("Employee").get_field(field).permlevel, lark_import.BINDING_PERMLEVEL
			)

	def test_the_confirmation_is_out_of_reach_of_hr_roles(self):
		meta = frappe.get_meta("Employee")
		for field in (lark_import.CONFIRMED, lark_import.CONFIRMED_USER):
			df = meta.get_field(field)
			self.assertEqual((df.read_only, df.permlevel), (1, lark_import.BINDING_PERMLEVEL), field)
			rules = [
				frappe.get_all(table, {"parent": "Employee", "permlevel": df.permlevel}, pluck="role")
				for table in ("DocPerm", "Custom DocPerm")
			]
			self.assertEqual(rules, [[], []], field)
		self.assertEqual(meta.get_field("custom_vn_work_status").permlevel, lark_import.PII)
		hr = make_user("id-hr-user@example.test", "HR User")
		name = make_employee("ID-T77", "id-t77@example.test")
		frappe.set_user(hr)
		doc = frappe.get_doc("Employee", name)
		doc.set(lark_import.CONFIRMED_USER, hr)
		doc.set(lark_import.CONFIRMED, now_datetime())
		doc.save()
		frappe.set_user("Administrator")
		self.assertIsNone(frappe.db.get_value("Employee", name, lark_import.CONFIRMED_USER))
		self.assertIsNone(frappe.db.get_value("Employee", name, lark_import.CONFIRMED))

	def test_a_leaver_is_not_resolved(self):
		name = make_employee("ID-T78", "id-t78@example.test")
		self.apply(employee=name)
		self.assertEqual(identity.employee_of("id-t78@example.test"), name)
		frappe.db.set_value("Employee", name, {"status": "Left", "relieving_date": "2026-12-01"})
		self.assertIsNone(identity.employee_of("id-t78@example.test"))

	def test_apply_needs_its_guards_and_the_lock(self):
		name = make_employee("ID-T41", "id-t41@example.test")
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			identity.provision(apply=1, confirm="another.site")
		with filelock(lark_import.LOCK, timeout=0):
			with self.assertRaises(LockTimeoutError):
				self.apply()
		self.assertIsNone(frappe.db.get_value("Employee", name, "user_id"))


def ensure_role(role: str) -> str:
	if not frappe.db.exists("Role", role):
		frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
			ignore_permissions=True
		)
	return role


def account(email: str, *roles: str, **values) -> str:
	"""A System User: without a desk role Frappe makes a website one, which HR cannot link."""
	make_user(email, *roles)
	frappe.db.set_value(
		"User", email, {"user_type": "System User", "full_name": "Lark Import Test", **values}
	)
	return email


class TestLinkAccount(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()

	def setUp(self):
		super().setUp()
		commit = patch.object(identity, "_commit")
		self.commit = commit.start()
		self.addCleanup(commit.stop)
		frappe.db.savepoint("link_test")
		self.addCleanup(frappe.db.rollback, save_point="link_test")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.db.set_single_value("HR Settings", "emp_created_by", "Employee Number")
		self.manager = account("id-l-manager@example.test", "HR Manager")
		self.joiner = make_employee("ID-TL1", "id-l-joiner@example.test")
		self.free = account("id-l-joiner@example.test")

	def shown(self, employee: str, user: str) -> dict:
		full_name = frappe.db.get_value("User", user, "full_name") or ""
		return {**identity.link_options(employee)["employee"], "user": user, "full_name": full_name}

	def refused_accounts(self) -> dict[str, tuple[str, str]]:
		"""One account per reason HR may not link it, and what the refusal says."""
		left = account("id-l-left@example.test")
		make_employee("ID-TL2", user_id=left, status="Left", relieving_date="2026-01-31")
		frappe.db.set_value("User", left, "enabled", 1)  # ERPNext disables the account of who left
		elsewhere = account("id-l-elsewhere@example.test")
		add_user_permission("Employee", make_employee("ID-TL3"), elsewhere)
		closed = "đã khoá hoặc không phải tài khoản nội bộ"
		elevated = "quyền quản trị, nhân sự, lương hoặc kế toán"
		absent = "Chưa có tài khoản nào dùng email trên hồ sơ"
		return {
			"linked": (left, "đã gắn với một hồ sơ"),
			"permission": (elsewhere, "quyền xem hồ sơ của nhân viên khác"),
			"disabled": (account("id-l-off@example.test", enabled=0), closed),
			"website": (account("id-l-web@example.test", user_type="Website User"), closed),
			"system_manager": (account("id-l-sm@example.test", "System Manager"), elevated),
			"hr_user": (account("id-l-hr@example.test", "HR User"), elevated),
			"payroll": (account("id-l-pay@example.test", "VET HR Viewer"), elevated),
			"ledger": (account("id-l-ledger@example.test", ensure_role(LEDGER_ROLE)), elevated),
			"accounting": (account("id-l-acc@example.test", ensure_role("VET Accountant")), elevated),
			"own": (self.manager, "của chính mình"),
			"administrator": ("Administrator", absent),
			"guest": ("Guest", absent),
			"agent": (
				account("id-l-agent@example.test", vet_agent_kind="catalog"),
				"đối tác hoặc máy tự động",
			),
			"another_email": (account("id-l-unrelated@example.test"), "đúng email trên hồ sơ"),
			"other_case": (self.free.upper(), absent),
		}

	def assert_not_offered(self, employee: str, user: str, message: str):
		"""The preview says `message` instead of an account, and the write refuses `user` with it."""
		options = identity.link_options(employee)
		self.assertIsNone(options["account"])
		self.assertRegex(options["problem"], message)
		with self.assertRaisesRegex(frappe.ValidationError, message):
			identity.link_account(employee, user, {})

	def test_the_preview_gives_the_account_of_the_company_email(self):
		account("id-l-other@example.test")
		frappe.set_user(self.manager)
		options = identity.link_options(self.joiner)
		self.assertEqual(
			set(options["employee"]),
			{
				"employee",
				"employee_number",
				"employee_name",
				"department",
				"date_of_joining",
				"company_email",
			},
		)
		self.assertEqual(
			options["account"], {"user": self.free, "full_name": "Lark Import Test", "matched": "company"}
		)
		self.assertIsNone(options["problem"])

	def test_the_company_email_may_differ_in_case_only(self):
		employee = make_employee("ID-TL6", "ID-L-Case@Example.test")
		user = account("id-l-case@example.test")
		frappe.set_user(self.manager)
		identity.link_account(employee, user, self.shown(employee, user))
		self.assertEqual(identity.employee_of(user), employee)

	def test_nothing_is_offered_without_an_email_or_an_account_of_it(self):
		bare = make_employee("ID-TL7")
		nobody = make_employee("ID-TL8", "id-l-nobody@example.test")
		frappe.set_user(self.manager)
		self.assert_not_offered(bare, self.free, "Hồ sơ chưa có email")
		self.assert_not_offered(nobody, "id-l-nobody@example.test", "Chưa có tài khoản nào dùng email")

	def test_the_personal_email_links_and_is_not_in_the_employee_facts(self):
		employee = make_employee("ID-TL10", personal_email="id-l-home@example.test")
		user = account("id-l-home@example.test")
		frappe.set_user(self.manager)
		options = identity.link_options(employee)
		self.assertEqual((options["account"]["user"], options["account"]["matched"]), (user, "personal"))
		self.assertNotIn(user, options["employee"].values())
		identity.link_account(employee, user, self.shown(employee, user))
		self.assertEqual(identity.employee_of(user), employee)

	def test_the_company_account_comes_first_and_a_refused_one_is_not_replaced(self):
		home = account("id-l-home@example.test")
		frappe.db.set_value("Employee", self.joiner, "personal_email", home)
		frappe.set_user(self.manager)
		self.assertEqual(identity.link_options(self.joiner)["account"]["user"], self.free)
		with self.assertRaisesRegex(frappe.ValidationError, "Chỉ gắn được tài khoản đó"):
			identity.link_account(self.joiner, home, {})
		with patch("vet_erp.contract.access.is_partner", side_effect=lambda user: user == self.free):
			self.assert_not_offered(self.joiner, self.free, "đối tác hoặc máy tự động")
			with self.assertRaisesRegex(frappe.ValidationError, "Chỉ gắn được tài khoản đó"):
				identity.link_account(self.joiner, home, {})

	def test_an_email_of_the_profile_on_another_employee_links_neither(self):
		# The other Employee may have it in either field, and may have left.
		twin = make_employee("ID-TL9", personal_email="id-l-joiner@example.test")
		frappe.set_user(self.manager)
		self.assert_not_offered(self.joiner, self.free, "hồ sơ của nhân viên khác")
		frappe.db.set_value("Employee", twin, {"status": "Left", "company_email": self.free})
		frappe.db.set_value("Employee", twin, "personal_email", None)
		self.assert_not_offered(self.joiner, self.free, "hồ sơ của nhân viên khác")

	def test_the_preview_says_why_the_account_of_the_email_is_refused(self):
		frappe.db.set_value("User", self.free, "enabled", 0)
		frappe.set_user(self.manager)
		self.assert_not_offered(self.joiner, self.free, "đã khoá hoặc không phải tài khoản nội bộ")

	def test_a_partner_is_refused(self):
		frappe.set_user(self.manager)
		with patch("vet_erp.contract.access.is_partner", side_effect=lambda user: user == self.free):
			self.assert_not_offered(self.joiner, self.free, "đối tác hoặc máy tự động")

	def test_nothing_is_linked_when_agents_cannot_be_told_apart(self):
		frappe.set_user(self.manager)
		original = Meta.has_field
		with patch.object(
			Meta, "has_field", lambda meta, field: field != "vet_agent_kind" and original(meta, field)
		):
			self.assert_not_offered(self.joiner, self.free, "Không kiểm tra được")

	def test_only_hr_manager_reads_or_links(self):
		shown = {"user": self.free}
		for number, role in enumerate(("HR User", "VET HR Viewer", "Employee")):
			user = account(f"id-l-role{number}@example.test", role)
			frappe.set_user(user)
			with self.assertRaises(frappe.PermissionError):
				identity.link_options(self.joiner)
			with self.assertRaises(frappe.PermissionError):
				identity.link_account(self.joiner, self.free, shown)
			frappe.set_user("Administrator")
		verbs = frappe.allowed_http_methods_for_whitelisted_func
		self.assertNotIn("POST", verbs[identity.link_options])
		self.assertEqual(list(verbs[identity.link_account]), ["POST"])

	def test_linking_binds_confirms_permits_and_leaves_a_trace(self):
		frappe.set_user(self.manager)
		identity.link_account(self.joiner, self.free, self.shown(self.joiner, self.free))
		log = frappe.get_all(
			"VET Sensitive Action Log",
			{"target": f"Employee/{self.joiner}"},
			["action", "reason", "owner"],
		)
		self.assertEqual(
			[(row.action, row.reason, row.owner) for row in log],
			[
				(
					"Link employee account",
					f"account {self.free}, former full name Lark Import Test",
					self.manager,
				)
			],
		)
		self.assertEqual(identity.employee_of(self.free), self.joiner)
		self.assertTrue(identity._permitted(self.joiner, self.free))
		comment = frappe.get_all(
			"Comment",
			{"reference_doctype": "Employee", "reference_name": self.joiner, "comment_type": "Info"},
			["owner", "content"],
		)
		self.assertIn((self.manager, True), [(row.owner, self.free in row.content) for row in comment])
		self.commit.assert_called_once()

	def test_a_link_is_never_replaced_and_an_account_never_shared(self):
		frappe.set_user(self.manager)
		second = account("id-l-second@example.test")
		shown = self.shown(self.joiner, self.free)
		identity.link_account(self.joiner, self.free, shown)
		twin = make_employee("ID-TL4", "id-l-joiner@example.test")
		with self.assertRaisesRegex(frappe.ValidationError, "đã có tài khoản"):
			identity.link_options(self.joiner)
		with self.assertRaisesRegex(frappe.ValidationError, "đã có tài khoản"):
			identity.link_account(self.joiner, second, {**shown, "user": second})
		with self.assertRaisesRegex(frappe.ValidationError, "đã gắn với một hồ sơ"):
			identity.link_account(twin, self.free, {})
		self.assertFalse(frappe.db.get_value("Employee", twin, "user_id"))

	def test_an_employee_who_is_not_active_is_refused(self):
		left = make_employee("ID-TL5", status="Left", relieving_date="2026-01-31")
		frappe.set_user(self.manager)
		with self.assertRaisesRegex(frappe.ValidationError, "đang làm việc"):
			identity.link_options(left)
		with self.assertRaisesRegex(frappe.ValidationError, "đang làm việc"):
			identity.link_account(left, self.free, {})

	def test_the_write_checks_the_account_again_and_the_preview_must_still_hold(self):
		refused = self.refused_accounts()
		frappe.set_user(self.manager)
		shown = self.shown(self.joiner, self.free)
		for reason, (user, message) in refused.items():
			with self.subTest(reason), self.assertRaisesRegex(frappe.ValidationError, message):
				identity.link_account(self.joiner, user, {**shown, "user": user})
		frappe.db.set_value("Employee", self.joiner, "date_of_joining", "2020-02-02")
		with self.assertRaisesRegex(frappe.ValidationError, "đã đổi"):
			identity.link_account(self.joiner, self.free, shown)
		self.assertFalse(frappe.db.get_value("Employee", self.joiner, "user_id"))
		self.commit.assert_not_called()

	def test_linking_waits_for_provisioning(self):
		frappe.set_user(self.manager)
		shown = self.shown(self.joiner, self.free)
		with filelock(identity.LOCK):
			with self.assertRaisesRegex(frappe.ValidationError, "đang cập nhật tài khoản"):
				identity.link_account(self.joiner, self.free, shown)
		self.assertFalse(frappe.db.get_value("Employee", self.joiner, "user_id"))
