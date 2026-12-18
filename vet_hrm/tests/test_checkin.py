"""Check-in on made-up employees: the office shift and location, the Shift Assignments, the geofence of the hrms mobile
check-in and the position dropped after it. Each test is rolled back to a savepoint."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, get_datetime, now_datetime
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

	def test_go_live_refuses_until_the_office_position_is_typed(self):
		report = checkin.go_live()
		self.assertEqual(len(report["problems"]), 1)
		with self.assertRaises(frappe.ValidationError):
			checkin.go_live(apply=1)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.MOBILE), 0)

		self.set_office()
		self.assertGreaterEqual(checkin.go_live()["active_without_assignment"], len(self.people))
		checkin.assign_all(apply=1)
		report = checkin.go_live(apply=1)
		self.assertEqual(report["problems"], [])
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.MOBILE), 1)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.GEOLOCATION), 1)

	def test_go_live_without_geolocation_needs_no_position(self):
		checkin.go_live(apply=1, geolocation=0)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.MOBILE), 1)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.GEOLOCATION), 0)

	def test_a_check_in_inside_200_m_is_kept_and_one_outside_is_refused(self):
		self.live()
		with self.assertRaises(CheckinRadiusExceededError):
			self.punch(self.people[0], FAR)
		evening = self.punch(self.people[0], NEAR, time="2027-01-04 21:00:00")
		self.assertEqual(evening.shift, checkin.SHIFT)  # the shift spans the day, so the geofence applies
		with self.assertRaises(CheckinRadiusExceededError):
			self.punch(self.people[1], FAR, time="2027-01-04 23:50:00")
		kept = self.punch(self.people[0], NEAR)
		self.assertEqual(kept.shift, checkin.SHIFT)

	def live(self):
		self.set_office()
		checkin.assign_all(apply=1)
		checkin.go_live(apply=1)

	def stored(self, name: str) -> dict:
		return frappe.db.get_value(
			"Employee Checkin",
			name,
			[
				"latitude",
				"longitude",
				"geolocation",
				"custom_vet_distance_m",
				"custom_vet_location_ok",
				"custom_vet_source",
			],
			as_dict=True,
		)

	def test_hrms_needs_the_position_in_validate_so_it_cannot_be_dropped_before(self):
		# before_insert runs before validate (frappe Document.insert): a position emptied there is refused by hrms.
		self.live()
		with self.assertRaisesRegex(frappe.ValidationError, "Latitude and longitude"):
			self.punch(self.people[0], (0, 0))

	def test_the_insert_queues_the_job_that_keeps_only_the_distance(self):
		self.live()
		errors = frappe.db.count("Error Log")
		with patch("frappe.enqueue") as enqueue:
			kept = self.punch(self.people[0], NEAR)
		enqueue.assert_any_call(
			checkin.SETTLE_JOB, queue="short", checkin=kept.name, enqueue_after_commit=True
		)
		checkin.settle(kept.name)
		row = self.stored(kept.name)
		self.assertEqual((row.latitude, row.longitude, row.geolocation), (0, 0, None))
		self.assertTrue(28 <= row.custom_vet_distance_m <= 38, row.custom_vet_distance_m)
		self.assertEqual(row.custom_vet_location_ok, 1)
		self.assertEqual(row.custom_vet_source, "import")  # made by Administrator
		checkin.settle(kept.name)  # again: nothing left to drop, the distance stays
		self.assertEqual(self.stored(kept.name), row)
		versions = frappe.get_all(
			"Version", filters={"ref_doctype": "Employee Checkin", "docname": kept.name}, pluck="data"
		)
		self.assertEqual([v for v in versions if "1.0003" in v or "100.0" in v], [])
		self.assertEqual(frappe.db.count("Error Log"), errors)

	def test_the_sweep_drops_every_position_left(self):
		self.live()
		first = self.punch(self.people[0], NEAR)
		frappe.db.set_single_value(
			"HR Settings", checkin.GEOLOCATION, 0
		)  # a check-in kept without the geofence
		far = self.punch(self.people[1], FAR)
		checkin.settle()
		self.assertEqual(self.stored(first.name).custom_vet_location_ok, 1)
		row = self.stored(far.name)
		self.assertEqual((row.latitude, row.longitude, row.geolocation), (0, 0, None))
		self.assertEqual(row.custom_vet_location_ok, 0)
		self.assertGreater(row.custom_vet_distance_m, 1000)

	def test_distance_fields_are_read_only_for_staff(self):
		meta = frappe.get_meta("Employee Checkin")
		for field in ("custom_vet_distance_m", "custom_vet_location_ok", "custom_vet_source"):
			self.assertEqual((meta.get_field(field).permlevel, meta.get_field(field).read_only), (1, 1))
		self.assertEqual(checkin.place_check(self.people[0], "2027-01-04", 0, 0), (None, 0))

	def test_auto_attendance_makes_no_attendance(self):
		self.live()
		self.punch(self.people[0], NEAR)
		before = frappe.db.count("Attendance")
		with patch.object(
			frappe.db, "commit"
		):  # hrms commits between shifts; keep the test's rows uncommitted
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
		frappe.db.set_value("Employee", self.me, "user_id", self.staff)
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

	def test_staff_punch_for_themselves_at_the_server_time_whatever_the_phone_sends(self):
		frappe.set_user(self.staff)
		mine = self.punch(self.me, time="2026-01-05 07:25:00")
		frappe.set_user("Administrator")
		stored = get_datetime(frappe.db.get_value("Employee Checkin", mine.name, "time"))
		self.assertLess(abs((stored - now_datetime()).total_seconds()), 120)
		checkin.settle(mine.name)
		self.assertEqual(frappe.db.get_value("Employee Checkin", mine.name, "custom_vet_source"), "self")

	def test_staff_cannot_punch_for_a_colleague(self):
		frappe.set_user(self.staff)
		with self.assertRaises(frappe.PermissionError):
			self.punch(self.colleague)

	def test_a_user_bound_to_no_employee_cannot_punch(self):
		frappe.set_user(make_user("checkin.unbound@example.com", "Employee"))
		with self.assertRaises(frappe.PermissionError):
			self.punch(self.me)

	def test_staff_cannot_change_or_delete_a_saved_punch(self):
		frappe.set_user(self.staff)
		mine = self.punch(self.me)
		doc = frappe.get_doc("Employee Checkin", mine.name)
		doc.time = add_to_date(now_datetime(), hours=-3)
		with self.assertRaises(frappe.PermissionError):
			doc.save()
		doc = frappe.get_doc("Employee Checkin", mine.name)
		doc.log_type = "OUT"
		with self.assertRaises(frappe.PermissionError):
			doc.save()
		with self.assertRaises(frappe.PermissionError):
			frappe.delete_doc("Employee Checkin", mine.name)

	def test_hr_may_punch_for_anyone_at_a_past_time_and_fix_it(self):
		frappe.set_user(self.hr)
		theirs = self.punch(self.colleague, time="2027-01-04 07:40:00")
		self.assertEqual(str(theirs.time), "2027-01-04 07:40:00")
		theirs.log_type = "OUT"
		theirs.save()
		frappe.set_user("Administrator")
		checkin.settle(theirs.name)
		self.assertEqual(frappe.db.get_value("Employee Checkin", theirs.name, "custom_vet_source"), "hr")
