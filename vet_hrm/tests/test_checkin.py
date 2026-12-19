"""Office setup and fail-closed check-in safety on fictional employees only."""

import importlib
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime, now_datetime
from hrms.hr.doctype.employee_checkin.employee_checkin import CheckinRadiusExceededError
from hrms.hr.doctype.shift_type.shift_type import process_auto_attendance_for_all_shifts

from vet_hrm import checkin
from vet_hrm.patches import checkin_setup

COMPANY = "VET HRM Checkin Test Company"
# A made-up office position, nowhere near a real office of VET.
OFFICE = (1.0, 100.0)
NEAR = (1.0003, 100.0)  # about 33 m north
FAR = (1.01, 100.0)  # about 1.1 km north


def ensure_company() -> None:
	"""A made-up company and gender, committed once: a Company is too heavy to make per test."""
	if not frappe.db.exists("Gender", "Male"):
		frappe.get_doc({"doctype": "Gender", "gender": "Male"}).insert(ignore_permissions=True)
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": COMPANY,
				"abbr": "VHCT",
				"default_currency": "VND",
				"country": "Vietnam",
			}
		).insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a test fixture shared by the tests


def make_user(email: str, *roles: str) -> str:
	frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "Checkin Test",
			"send_welcome_email": 0,
			"roles": [{"role": role} for role in roles],
		}
	).insert(ignore_permissions=True)
	return email


def make_employee(number: str, status: str = "Active", joined: str = "2026-06-01") -> str:
	return (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": f"Checkin Test {number}",
				"employee_number": f"CHK-TEST-{number}",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": joined,
				"company": COMPANY,
				"status": status,
				"relieving_date": "2026-11-30" if status == "Left" else None,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


class TestCheckin(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("checkin_test")
		self.addCleanup(frappe.db.rollback, save_point="checkin_test")
		checkin_setup.execute()
		self.people = [make_employee("1"), make_employee("2"), make_employee("3", joined="2027-01-11")]
		self.left = make_employee("4", status="Left")

	def assignments(self, employee: str) -> list:
		return frappe.get_all(
			"Shift Assignment",
			filters={"employee": employee, "docstatus": 1},
			fields=["shift_type", "shift_location", "start_date", "status"],
		)

	def set_office(self):
		frappe.db.set_value(
			"Shift Location", checkin.LOCATION, {"latitude": OFFICE[0], "longitude": OFFICE[1]}
		)

	def punch(self, employee: str, position: tuple, time: str = "2027-01-04 07:25:00"):
		return frappe.get_doc(
			{
				"doctype": "Employee Checkin",
				"employee": employee,
				"log_type": "IN",
				"time": time,
				"latitude": position[0],
				"longitude": position[1],
			}
		).insert(ignore_permissions=True)

	def test_the_patch_makes_the_shift_and_location_once_and_keeps_check_in_closed(self):
		shift = frappe.get_doc("Shift Type", checkin.SHIFT)
		self.assertEqual((str(shift.start_time), str(shift.end_time)), ("7:30:00", "16:30:00"))
		self.assertEqual(shift.enable_auto_attendance, 0)
		self.assertEqual(frappe.db.get_value("Shift Location", checkin.LOCATION, "checkin_radius"), 200)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.MOBILE), 0)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.GEOLOCATION), 0)
		self.set_office()
		checkin.install()  # a later migrate keeps what HR typed
		self.assertEqual(
			tuple(frappe.db.get_value("Shift Location", checkin.LOCATION, ["latitude", "longitude"])), OFFICE
		)

	def test_go_live_refuses_while_an_employee_with_an_account_has_not_agreed(self):
		user = make_user("checkin.waiting@example.com", "Employee")
		frappe.db.set_value("Employee", self.people[0], "user_id", user)

		def waiting() -> list:
			return [p for p in checkin.go_live()["problems"] if self.people[0] in p and "chưa đồng ý" in p]

		self.assertTrue(waiting())
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, "Administrator")
		checkin.give_consent(checkin.NOTICE_VERSION)
		frappe.set_user("Administrator")
		self.assertFalse(waiting())

	def test_assign_all_dry_run_writes_nothing(self):
		report = checkin.assign_all()
		self.assertEqual(report["apply"], 0)
		for name in self.people:
			self.assertIn(name, report["assign"])
			self.assertIn(name, report["default_shift"])
			self.assertEqual(self.assignments(name), [])
		self.assertNotIn(self.left, report["assign"])

	def test_assign_all_gives_each_active_employee_the_office_shift_once(self):
		report = checkin.assign_all(apply=1)
		for name in self.people:
			self.assertIn(name, report["assign"])
			[row] = self.assignments(name)
			self.assertEqual(
				(row.shift_type, row.shift_location, row.status), (checkin.SHIFT, checkin.LOCATION, "Active")
			)
			self.assertEqual(frappe.db.get_value("Employee", name, "default_shift"), checkin.SHIFT)
		self.assertEqual(str(self.assignments(self.people[0])[0].start_date), "2027-01-01")
		self.assertEqual(str(self.assignments(self.people[2])[0].start_date), "2027-01-11")  # joins later
		self.assertEqual(self.assignments(self.left), [])

		again = checkin.assign_all(apply=1)
		self.assertEqual((again["assign"], again["default_shift"]), ([], []))
		self.assertGreaterEqual(again["unchanged"], len(self.people))
		for name in self.people:
			self.assertEqual(len(self.assignments(name)), 1)

	def test_an_employee_on_another_shift_is_listed_and_left_alone(self):
		other = frappe.get_doc(
			{
				"doctype": "Shift Type",
				"name": "Checkin Test Night",
				"start_time": "22:00:00",
				"end_time": "06:00:00",
			}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Shift Assignment",
				"employee": self.people[1],
				"company": COMPANY,
				"shift_type": other.name,
				"start_date": "2026-12-01",
			}
		).submit()
		report = checkin.assign_all(apply=1)
		self.assertIn(self.people[1], report["other_shift"])
		self.assertEqual([r.shift_type for r in self.assignments(self.people[1])], [other.name])

	def test_go_live_and_readiness_remain_blocked_even_with_complete_configuration(self):
		self.set_office()
		self.assertTrue(any("chưa được xếp ca" in problem for problem in checkin.go_live()["problems"]))
		with self.assertRaisesRegex(frappe.ValidationError, "chưa được xếp ca"):
			checkin.go_live(apply=1)
		checkin.assign_all(apply=1)
		self.assertEqual(checkin.go_live()["active_without_assignment"], 0)
		self.assertIn(checkin.INGRESS_BLOCKED, checkin.go_live()["problems"])
		for geolocation in (0, 1):
			with self.assertRaisesRegex(frappe.ValidationError, "đường nhận chấm công"):
				checkin.go_live(apply=1, geolocation=geolocation)
		with self.assertRaisesRegex(frappe.ValidationError, "đường nhận chấm công"):
			checkin.assert_trusted_ingress()
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.MOBILE), 0)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.GEOLOCATION), 0)

	def test_stock_geofence_refuses_offsite_and_the_guard_refuses_onsite_storage(self):
		self.set_office()
		checkin.assign_all(apply=1)
		frappe.db.set_single_value("HR Settings", checkin.GEOLOCATION, 1)
		before = {dt: frappe.db.count(dt) for dt in ("Employee Checkin", "Version", "Error Log")}
		with self.assertRaises(CheckinRadiusExceededError):
			self.punch(self.people[0], FAR)
		with self.assertRaisesRegex(frappe.ValidationError, "tọa độ bị chặn"):
			self.punch(self.people[0], NEAR)
		with self.assertRaisesRegex(frappe.ValidationError, "Latitude and longitude"):
			self.punch(self.people[0], (0, 0))
		self.assertEqual(before, {dt: frappe.db.count(dt) for dt in before})

	def test_distance_fields_are_read_only_for_staff(self):
		meta = frappe.get_meta("Employee Checkin")
		for field in ("custom_vet_distance_m", "custom_vet_location_ok", "custom_vet_source"):
			self.assertEqual((meta.get_field(field).permlevel, meta.get_field(field).read_only), (1, 1))

	def test_direct_import_cannot_certify_location_or_source(self):
		for field, value in (
			("custom_vet_source", "self"),
			("custom_vet_location_ok", 1),
			("custom_vet_distance_m", 10),
		):
			with self.assertRaisesRegex(frappe.PermissionError, "không được xác nhận"):
				frappe.get_doc(
					{
						"doctype": "Employee Checkin",
						"employee": self.people[0],
						"time": "2027-01-04 07:30:00",
						field: value,
					}
				).insert(ignore_permissions=True)

	def test_auto_attendance_makes_no_attendance(self):
		checkin.assign_all(apply=1)
		self.punch(self.people[0], (0, 0))
		before = frappe.db.count("Attendance")
		with patch.object(frappe.db, "commit"):
			process_auto_attendance_for_all_shifts()
		self.assertEqual(frappe.db.count("Attendance"), before)


class TestStaffPunch(IntegrationTestCase):
	"""What a person with only the Employee role can do to check-ins, through the same insert and save the app uses."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("checkin_staff_test")
		self.addCleanup(frappe.db.rollback, save_point="checkin_staff_test")
		self.addCleanup(frappe.set_user, "Administrator")
		checkin_setup.execute()  # geolocation off: these tests are about who and when, not where
		self.me = make_employee("11")
		self.colleague = make_employee("12")
		self.staff = make_user("checkin.staff@example.com", "Employee")
		self.hr = make_user("checkin.hr@example.com", "HR User", "Employee")
		self.hr_manager = make_user("checkin.manager@example.com", "HR Manager", "Employee")
		self.boss = make_employee("13")
		frappe.db.set_value("Employee", self.boss, "user_id", self.hr_manager)
		frappe.db.set_value("Employee", self.me, "user_id", self.staff)
		# ERPNext removes Employee on User creation until an Employee is linked.
		frappe.get_doc("User", self.staff).add_roles("Employee")
		self.assertTrue(
			frappe.has_permission("Employee Checkin", "create", user=self.staff),
			(
				frappe.get_roles(self.staff),
				frappe.db.get_value("User", self.staff, "user_type"),
				[
					(p.role, p.permlevel, p.create, p.read)
					for p in frappe.get_meta("Employee Checkin").permissions
					if p.role in ("Employee", "Employee Self Service")
				],
			),
		)

	def punch(self, employee: str, time=None):
		values = {"doctype": "Employee Checkin", "employee": employee, "log_type": "IN"}
		if time:
			values["time"] = time
		return frappe.get_doc(values).insert()

	def hr_punch(self, employee: str, time="2027-01-04 07:40:00"):
		frappe.set_user(self.hr_manager)
		return self.punch(employee, time=time)

	def test_nobody_but_hr_manager_may_insert_a_punch(self):
		for user in (self.staff, self.hr):
			frappe.set_user(user)
			for employee in (self.me, self.colleague):
				with self.assertRaisesRegex(frappe.PermissionError, "chỉ HR Manager"):
					self.punch(employee)

	def test_a_punch_for_my_own_employee_must_use_server_time_whatever_the_role(self):
		frappe.set_user(self.hr_manager)
		with self.assertRaisesRegex(frappe.PermissionError, "giờ hiện tại"):
			self.punch(self.boss, time="2026-01-05 07:25:00")
		checkin.give_consent(checkin.NOTICE_VERSION)
		mine = self.punch(self.boss, time=now_datetime())
		stored = get_datetime(frappe.db.get_value("Employee Checkin", mine.name, "time"))
		self.assertLess(abs((stored - now_datetime()).total_seconds()), 120)
		self.assertFalse(mine.custom_vet_source)  # no ingress has certified this row

	def test_no_consent_means_no_punch_for_my_own_employee(self):
		frappe.set_user(self.hr_manager)
		before = frappe.db.count("Employee Checkin")
		with self.assertRaisesRegex(frappe.PermissionError, "Chưa đồng ý.*dong-y-cham-cong"):
			self.punch(self.boss, time=now_datetime())
		self.assertEqual(frappe.db.count("Employee Checkin"), before)
		self.assertTrue(
			self.punch(self.colleague, time="2027-01-04 07:40:00")
		)  # no location read, no consent needed

	def test_consent_is_recorded_once_and_readable_by_hr_manager_only(self):
		frappe.set_user(self.hr_manager)
		notice = checkin.consent_notice()
		self.assertFalse(notice["given"])
		self.assertIn("Google", notice["text"])
		self.assertIn("VET ERP", notice["text"])
		with self.assertRaises(frappe.ValidationError):
			checkin.give_consent("an old version")
		self.assertFalse(frappe.db.exists(checkin.CONSENT, self.boss))
		checkin.give_consent(notice["version"])
		first = frappe.db.get_value(
			checkin.CONSENT, self.boss, ["user", "notice_version", "consented_on"], as_dict=True
		)
		self.assertEqual((first.user, first.notice_version), (self.hr_manager, notice["version"]))
		checkin.give_consent(notice["version"])
		self.assertEqual(frappe.db.count(checkin.CONSENT, {"employee": self.boss}), 1)
		self.assertEqual(frappe.db.get_value(checkin.CONSENT, self.boss, "consented_on"), first.consented_on)
		self.assertTrue(checkin.consent_notice()["given"])
		self.assertTrue(frappe.has_permission(checkin.CONSENT, "read", user=self.hr_manager))
		self.assertFalse(frappe.has_permission(checkin.CONSENT, "read", user=self.staff))
		frappe.set_user(make_user("checkin.nobody@example.com", "Employee"))
		with self.assertRaises(frappe.PermissionError):
			checkin.give_consent(notice["version"])

	def consent_page(self) -> frappe._dict:
		context = frappe._dict()
		importlib.import_module("vet_hrm.www.dong_y_cham_cong").get_context(context)
		return context

	def test_the_consent_page_sends_a_guest_to_login(self):
		frappe.set_user("Guest")
		self.addCleanup(setattr, frappe.local.flags, "redirect_location", None)
		with self.assertRaises(frappe.Redirect):
			self.consent_page()
		self.assertEqual(frappe.local.flags.redirect_location, f"/login?redirect-to={checkin.CONSENT_PAGE}")

	def test_the_consent_page_records_consent_once_and_then_shows_it(self):
		frappe.set_user(self.hr_manager)
		page = self.consent_page()
		self.assertEqual((page.employee, page.given), (self.boss, False))
		self.assertIn("Google", page.notice)
		checkin.give_consent(page.version)  # what its button posts
		checkin.give_consent(page.version)
		self.assertEqual(frappe.db.count(checkin.CONSENT, {"employee": self.boss}), 1)
		page = self.consent_page()
		self.assertEqual((page.employee, page.given), (self.boss, True))

	def test_the_consent_page_writes_nothing_for_a_user_without_an_employee(self):
		frappe.set_user(make_user("checkin.unbound@example.com", "Employee"))
		page = self.consent_page()
		self.assertEqual((page.employee, page.given), (None, False))
		with self.assertRaises(frappe.PermissionError):
			checkin.give_consent(page.version)
		self.assertFalse(frappe.db.count(checkin.CONSENT))

	def test_hr_manager_may_enter_a_past_punch_for_a_colleague_without_certifying_it(self):
		theirs = self.hr_punch(self.colleague)
		self.assertEqual(str(theirs.time), "2027-01-04 07:40:00")
		self.assertFalse(theirs.custom_vet_source)

	def test_staff_cannot_change_or_delete_a_saved_punch(self):
		mine = self.hr_punch(self.me)
		frappe.set_user(self.staff)
		doc = frappe.get_doc("Employee Checkin", mine.name)
		doc.skip_auto_attendance = 1
		with self.assertRaises(frappe.PermissionError):
			doc.save()
		with self.assertRaises(frappe.PermissionError):
			frappe.delete_doc("Employee Checkin", mine.name)

	def test_nobody_retypes_who_when_or_which_way_but_other_fields_may_change(self):
		row = self.hr_punch(self.colleague, time="2027-01-04 08:00:00")
		# A certified row, as the future ingress makes it.
		frappe.db.set_value(
			"Employee Checkin", row.name, {"custom_vet_source": "self", "custom_vet_location_ok": 1}
		)
		for field, value in (("employee", self.me), ("time", "2027-01-04 08:02:00"), ("log_type", "OUT")):
			doc = frappe.get_doc("Employee Checkin", row.name)
			doc.set(field, value)
			with self.assertRaisesRegex(frappe.PermissionError, "Không được đổi nhân viên"):
				doc.save()
		doc = frappe.get_doc("Employee Checkin", row.name)
		doc.skip_auto_attendance = 1  # what hrms itself touches
		doc.save()
		self.assertEqual(frappe.db.get_value("Employee Checkin", row.name, "skip_auto_attendance"), 1)

	def test_hr_cannot_certify_an_existing_punch_by_update(self):
		row = self.hr_punch(self.colleague, time="2027-01-04 08:00:00")
		for field, value in (
			("custom_vet_source", "hr"),
			("custom_vet_location_ok", 1),
			("custom_vet_distance_m", 10),
		):
			doc = frappe.get_doc("Employee Checkin", row.name)
			doc.set(field, value)
			with self.assertRaisesRegex(frappe.PermissionError, "đổi xác nhận"):
				doc.save()
			self.assertFalse(frappe.db.get_value("Employee Checkin", row.name, field))

	def test_a_punch_is_deleted_only_by_hr_manager_with_a_reason_kept_as_a_comment(self):
		row = self.hr_punch(self.colleague, time="2027-01-04 08:03:00")
		with self.assertRaisesRegex(frappe.PermissionError, "bằng vet_hrm.checkin.void"):
			frappe.delete_doc("Employee Checkin", row.name)
		with self.assertRaisesRegex(frappe.ValidationError, "lý do"):
			checkin.void(row.name, "  ")
		frappe.set_user(self.hr)
		with self.assertRaises(frappe.PermissionError):
			checkin.void(row.name, "wrong person")
		frappe.set_user(self.hr_manager)
		checkin.void(row.name, "Punched for the wrong person")
		self.assertFalse(frappe.db.exists("Employee Checkin", row.name))
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{
					"reference_doctype": "Employee",
					"reference_name": self.colleague,
					"content": ("like", "%Punched for the wrong person%"),
				},
			)
		)
