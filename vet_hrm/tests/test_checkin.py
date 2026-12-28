"""Office setup and check-in safety on fictional employees only.

Two states are tested: closed (mobile check-in not opened by `go_live`, or the registered office patched to the
placeholder) and open (`open_ingress`: the registered office is a made-up one, Shift Location DD01 equals it so vet_erp
certifies, and mobile check-in is on as `go_live` leaves it).
"""

import importlib
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, get_datetime, now_datetime, nowdate, set_request
from frappe.website.path_resolver import resolve_path, resolve_redirect
from hrms.hr.doctype.shift_type.shift_type import process_auto_attendance_for_all_shifts

from vet_hrm import checkin, lark_import, vet_contract
from vet_hrm.patches import checkin_office_position, checkin_setup

COMPANY = "VET HRM Checkin Test Company"
# A made-up office position, nowhere near a real office of VET.
OFFICE = (1.0, 100.0)
NEAR = (1.0003, 100.0)  # about 33 m north
FAR = (1.01, 100.0)  # about 1.1 km north
FENCE = {"name": checkin.LOCATION, "lat": OFFICE[0], "lng": OFFICE[1], "radius_m": checkin.RADIUS_M}
CERTIFIED = (
	"latitude",
	"longitude",
	"geolocation",
	"custom_vet_distance_m",
	"custom_vet_location_ok",
	"custom_vet_source",
)


def open_ingress(case) -> None:
	"""For the test: vet_erp certifies against a made-up office registered by this app, and HR typed the same office in
	Shift Location DD01. The registry holds the module's own dict, so the patch reaches vet_erp."""
	frappe.db.set_value("Shift Location", checkin.LOCATION, {"latitude": OFFICE[0], "longitude": OFFICE[1]})
	office = patch.dict(vet_contract.CHECKIN_LOCATION, {"geofences": (FENCE,)})
	office.start()
	case.addCleanup(office.stop)
	case.assertEqual(checkin.ingress_problems(), [])
	frappe.db.set_single_value("HR Settings", checkin.MOBILE, 1)  # what go_live sets


def stored(name: str) -> frappe._dict:
	return frappe.db.get_value(
		"Employee Checkin", name, ["employee", "time", "log_type", *CERTIFIED], as_dict=True
	)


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


def bind_user(employee: str, user: str) -> None:
	"""The binding the portal and the check-in trust: the user and the confirmation of it, as `identity.employee_of` reads."""
	frappe.db.set_value(
		"Employee",
		employee,
		{"user_id": user, lark_import.CONFIRMED_USER: user, lark_import.CONFIRMED: now_datetime()},
	)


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

	def test_install_fills_an_office_without_coordinates_and_keeps_typed_ones(self):
		frappe.db.set_value("Shift Location", checkin.LOCATION, {"latitude": 0, "longitude": 0})
		with patch.dict(vet_contract.CHECKIN_LOCATION, {"geofences": (FENCE,)}):
			checkin_office_position.execute()
			self.assertEqual(
				tuple(frappe.db.get_value("Shift Location", checkin.LOCATION, ["latitude", "longitude"])),
				OFFICE,
			)
			frappe.db.set_value("Shift Location", checkin.LOCATION, {"latitude": 2.0, "longitude": 101.0})
			checkin_office_position.execute()
			self.assertEqual(
				tuple(frappe.db.get_value("Shift Location", checkin.LOCATION, ["latitude", "longitude"])),
				(2.0, 101.0),
			)
			frappe.db.set_value("Shift Location", checkin.LOCATION, {"latitude": 3.0, "longitude": 0})
			checkin_office_position.execute()  # one value typed: kept as HR left it
			self.assertEqual(
				tuple(frappe.db.get_value("Shift Location", checkin.LOCATION, ["latitude", "longitude"])),
				(3.0, 0.0),
			)
		frappe.db.set_value("Shift Location", checkin.LOCATION, {"latitude": 0, "longitude": 0})
		with patch.dict(vet_contract.CHECKIN_LOCATION, {"geofences": ({**FENCE, "lat": checkin.UNSET_LAT},)}):
			checkin_office_position.execute()  # the not-registered marker is never written
		self.assertEqual(frappe.db.get_value("Shift Location", checkin.LOCATION, "latitude"), 0)

	def test_go_live_lists_who_has_not_agreed_and_does_not_wait_for_them(self):
		user = make_user("checkin.waiting@example.com", "Employee")
		bind_user(self.people[0], user)

		def waiting() -> bool:
			report = checkin.go_live()
			self.assertFalse([p for p in report["problems"] if self.people[0] in p])
			return self.people[0] in report["waiting_for_consent"]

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

	def test_go_live_and_readiness_stay_blocked_while_the_registered_office_is_the_placeholder(self):
		placeholder = patch.dict(
			vet_contract.CHECKIN_LOCATION, {"geofences": ({**FENCE, "lat": checkin.UNSET_LAT},)}
		)
		placeholder.start()
		self.addCleanup(placeholder.stop)
		self.set_office()
		self.assertTrue(any("chưa được xếp ca" in problem for problem in checkin.go_live()["problems"]))
		with self.assertRaisesRegex(frappe.ValidationError, "chưa được xếp ca"):
			checkin.go_live(apply=1)
		checkin.assign_all(apply=1)
		self.assertEqual(checkin.go_live()["active_without_assignment"], 0)
		self.assertTrue(any("not registered" in p for p in checkin.ingress_problems()))
		for geolocation in (0, 1):
			with self.assertRaisesRegex(frappe.ValidationError, "đường nhận chấm công"):
				checkin.go_live(apply=1, geolocation=geolocation)
		with self.assertRaisesRegex(frappe.ValidationError, "đường nhận chấm công"):
			checkin.assert_trusted_ingress()
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.MOBILE), 0)
		self.assertEqual(frappe.db.get_single_value("HR Settings", checkin.GEOLOCATION), 0)

	def test_go_live_and_readiness_refuse_when_vet_erp_reports_the_ingress_missing(self):
		checkin.assign_all(apply=1)
		open_ingress(self)
		checkin.assert_trusted_ingress()
		# A registered field that Employee Checkin does not have: vet_erp's own check reports the ingress missing.
		with patch.dict(vet_contract.CHECKIN_LOCATION["fields"], {"ok": "custom_vet_nowhere"}):
			self.assertTrue(any("custom_vet_nowhere" in p for p in checkin.ingress_problems()))
			with self.assertRaisesRegex(frappe.ValidationError, "đường nhận chấm công"):
				checkin.assert_trusted_ingress()
			with self.assertRaisesRegex(frappe.ValidationError, "đường nhận chấm công"):
				checkin.go_live(apply=1)
		self.assertEqual(
			frappe.db.get_single_value("HR Settings", checkin.GEOLOCATION), 0
		)  # go_live set nothing

	def test_go_live_and_readiness_refuse_when_shift_location_differs_from_the_registered_office(self):
		open_ingress(self)
		frappe.db.set_value("Shift Location", checkin.LOCATION, "latitude", NEAR[0])
		self.assertTrue(any("differs" in p for p in checkin.ingress_problems()))
		with self.assertRaisesRegex(frappe.ValidationError, "đường nhận chấm công"):
			checkin.assert_trusted_ingress()

	def test_a_save_that_moves_the_office_is_refused_as_it_would_close_check_in(self):
		open_ingress(self)
		place = frappe.get_doc("Shift Location", checkin.LOCATION)
		place.save()  # the registered values pass
		for field, value in (("checkin_radius", 300), ("latitude", NEAR[0]), ("longitude", 0)):
			with self.subTest(field), self.assertRaisesRegex(frappe.ValidationError, "đóng chấm công"):
				frappe.get_doc("Shift Location", checkin.LOCATION).update({field: value}).save()
		self.assertEqual(checkin.ingress_problems(), [])

	def test_go_live_needs_geolocation_tracking_once_the_ingress_is_open(self):
		checkin.assign_all(apply=1)
		open_ingress(self)
		self.assertFalse(any("đường nhận chấm công" in p for p in checkin.go_live()["problems"]))
		problems = checkin.go_live(geolocation=0)["problems"]
		self.assertTrue(any("allow_geolocation_tracking" in p for p in problems))

	def test_while_closed_no_punch_is_stored_with_or_without_a_position(self):
		self.set_office()
		checkin.assign_all(apply=1)
		before = {dt: frappe.db.count(dt) for dt in ("Employee Checkin", "Version", "Error Log")}
		with self.assertRaisesRegex(frappe.ValidationError, "tọa độ bị chặn"):
			self.punch(self.people[0], NEAR)
		with self.assertRaises(frappe.ValidationError):  # vet_erp: no position, no check-in
			self.punch(self.people[0], (None, None))
		self.assertEqual(before, {dt: frappe.db.count(dt) for dt in before})

	def test_once_open_an_offsite_or_missing_position_is_refused_and_leaves_no_row(self):
		checkin.assign_all(apply=1)
		open_ingress(self)
		before = frappe.db.count("Employee Checkin")
		with self.assertRaises(frappe.ValidationError):
			self.punch(self.people[0], FAR)
		with self.assertRaises(frappe.ValidationError):
			self.punch(self.people[0], (None, None))
		self.assertEqual(frappe.db.count("Employee Checkin"), before)

	def test_distance_fields_are_read_only_for_staff(self):
		meta = frappe.get_meta("Employee Checkin")
		for field in ("custom_vet_distance_m", "custom_vet_location_ok", "custom_vet_source"):
			self.assertEqual((meta.get_field(field).permlevel, meta.get_field(field).read_only), (1, 1))

	def test_a_client_cannot_certify_location_or_source(self):
		before = frappe.db.count("Employee Checkin")
		for field, value in (
			("custom_vet_source", "self"),
			("custom_vet_location_ok", 1),
			("custom_vet_distance_m", 10),
		):
			with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
				frappe.get_doc(
					{
						"doctype": "Employee Checkin",
						"employee": self.people[0],
						"time": "2027-01-04 07:30:00",
						field: value,
					}
				).insert(ignore_permissions=True)
		self.assertEqual(frappe.db.count("Employee Checkin"), before)
		open_ingress(self)
		# Once open, what a client sends in the three fields is replaced by vet_erp's measure (HR punched: source hr).
		row = frappe.get_doc(
			{
				"doctype": "Employee Checkin",
				"employee": self.people[1],
				"log_type": "IN",
				"latitude": NEAR[0],
				"longitude": NEAR[1],
				"custom_vet_source": "self",
				"custom_vet_distance_m": 1,
			}
		).insert(ignore_permissions=True)
		values = stored(row.name)
		self.assertEqual((values.custom_vet_source, values.custom_vet_location_ok), ("hr", 1))
		self.assertAlmostEqual(values.custom_vet_distance_m, 33, delta=2)

	def test_auto_attendance_makes_no_attendance(self):
		checkin.assign_all(apply=1)
		open_ingress(self)
		self.punch(self.people[0], NEAR)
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
		bind_user(self.boss, self.hr_manager)
		bind_user(self.me, self.staff)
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

	def punch(self, employee: str, time=None, position=NEAR):
		values = {"doctype": "Employee Checkin", "employee": employee, "log_type": "IN"}
		if time:
			values["time"] = time
		if position:
			values.update(latitude=position[0], longitude=position[1])
		return frappe.get_doc(values).insert()

	def agree(self, user: str) -> None:
		frappe.set_user(user)
		checkin.give_consent(checkin.NOTICE_VERSION)

	def my_punch(self):
		"""A punch the staff member made themselves, certified by vet_erp."""
		open_ingress(self)
		self.agree(self.staff)
		return self.punch(self.me)

	def test_while_closed_nobody_but_hr_manager_may_insert_a_punch(self):
		self.agree(self.staff)
		for user in (self.staff, self.hr):
			frappe.set_user(user)
			for employee in (self.me, self.colleague):
				with self.assertRaisesRegex(frappe.PermissionError, "chỉ HR Manager"):
					self.punch(employee, position=None)

	def test_once_open_a_consented_own_punch_inside_the_office_is_certified_and_no_position_stored(self):
		row = self.my_punch()
		frappe.set_user("Administrator")
		values = stored(row.name)
		self.assertEqual((values.custom_vet_source, values.custom_vet_location_ok), ("self", 1))
		self.assertAlmostEqual(values.custom_vet_distance_m, 33, delta=2)
		# A Float column stores an emptied value as 0.
		self.assertEqual((values.latitude, values.longitude, values.geolocation or None), (0, 0, None))

	def test_the_server_time_replaces_the_time_a_client_sends(self):
		open_ingress(self)
		self.agree(self.hr_manager)
		mine = self.punch(self.boss, time="2026-01-05 07:25:00")
		stored_time = get_datetime(frappe.db.get_value("Employee Checkin", mine.name, "time"))
		self.assertLess(abs((stored_time - now_datetime()).total_seconds()), 120)

	def test_my_own_punch_ends_with_my_last_working_day_and_hr_still_enters_a_missed_one(self):
		open_ingress(self)
		self.agree(self.staff)
		frappe.db.set_value("Employee", self.me, "relieving_date", add_days(nowdate(), -1))
		with self.assertRaisesRegex(frappe.PermissionError, "ngày làm việc cuối"):
			self.punch(self.me)
		frappe.set_user(self.hr)
		self.punch(self.me)
		frappe.db.delete("Employee Checkin", {"employee": self.me})  # two punches of one moment are refused
		frappe.set_user(self.staff)
		frappe.db.set_value("Employee", self.me, "relieving_date", nowdate())
		self.punch(self.me)

	def test_a_user_id_nobody_confirmed_neither_agrees_nor_punches(self):
		"""The consent and the own-punch rule read the confirmed binding: a hand-set `user_id` is not an identity."""
		stranger = make_user("checkin.unconfirmed@example.com", "Employee")
		person = make_employee("14")
		frappe.db.set_value("Employee", person, "user_id", stranger)  # set by hand, never confirmed
		open_ingress(self)
		frappe.get_doc("User", stranger).add_roles("Employee")
		frappe.set_user(stranger)
		self.assertFalse(checkin.consent_notice()["given"])
		with self.assertRaises(frappe.PermissionError):
			checkin.give_consent(checkin.NOTICE_VERSION)
		with self.assertRaisesRegex(frappe.PermissionError, "chính mình"):
			self.punch(person)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Employee Checkin", {"employee": person}), 0)

	def test_an_hr_account_nobody_confirmed_does_not_punch_for_its_own_employee(self):
		person = make_employee("15")
		frappe.db.set_value("Employee", person, "user_id", self.hr)  # set by hand, never confirmed
		open_ingress(self)
		frappe.set_user(self.hr)
		with self.assertRaisesRegex(frappe.PermissionError, "HR đã xác nhận"):
			self.punch(person)
		self.assertTrue(self.punch(self.colleague))  # still HR for everyone else
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Employee Checkin", {"employee": person}), 0)
		report = checkin.go_live()
		self.assertIn(person, report["account_not_confirmed"])
		self.assertNotIn(person, report["waiting_for_consent"])

	def test_the_desk_form_offers_the_position_to_hr_only(self):
		checkin._desk_position_for_hr_only()
		frappe.clear_cache(doctype="Employee Checkin")
		for field in ("fetch_geolocation", "geolocation"):
			shown = frappe.get_meta("Employee Checkin").get_field(field).depends_on
			self.assertEqual(
				shown, "eval:frappe.user.has_role('HR Manager') || frappe.user.has_role('HR User')"
			)

	def test_no_consent_means_no_punch_for_my_own_employee(self):
		for opened in (False, True):
			if opened:
				open_ingress(self)
			for user, employee in ((self.staff, self.me), (self.hr_manager, self.boss)):
				frappe.set_user(user)
				before = frappe.db.count("Employee Checkin")
				with self.assertRaisesRegex(frappe.PermissionError, "Bạn cần đồng ý.*dong-y-cham-cong"):
					self.punch(employee)
				self.assertEqual(frappe.db.count("Employee Checkin"), before)
		self.assertTrue(
			self.punch(self.colleague)
		)  # HR punching for a colleague: no location of theirs is read

	def test_staff_cannot_punch_for_a_colleague_but_hr_can(self):
		open_ingress(self)
		self.agree(self.staff)
		before = frappe.db.count("Employee Checkin")
		with self.assertRaisesRegex(frappe.PermissionError, "chính mình"):
			self.punch(self.colleague)
		self.assertEqual(frappe.db.count("Employee Checkin"), before)
		frappe.set_user(self.hr)
		theirs = self.punch(self.colleague)
		frappe.set_user("Administrator")
		self.assertEqual(stored(theirs.name).custom_vet_source, "hr")

	def test_the_hrms_app_sends_everyone_to_the_portal(self):
		"""It would read the position, and show it on a Google map, before the person agreed."""
		for path in ("hrms", "hrms/home", "hrms/employee-checkins"):
			frappe.flags.redirect_location = None
			with self.assertRaises(frappe.Redirect):
				resolve_redirect(path)
			self.assertEqual(frappe.flags.redirect_location, checkin.PUNCH_PAGE)
		set_request(path=checkin.PUNCH_PAGE)
		self.addCleanup(delattr, frappe.local, "request")
		self.assertEqual(resolve_path(checkin.PUNCH_PAGE.strip("/")), "workspace")  # not the hrms Roster app
		resolve_redirect("hrms-guide")  # another page of that prefix is left alone

	def test_consent_is_recorded_once_and_readable_by_hr_manager_only(self):
		frappe.set_user(self.hr_manager)
		notice = checkin.consent_notice()
		self.assertFalse(notice["given"])
		self.assertIn("không lưu tọa độ", notice["text"])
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

	def test_a_new_notice_version_asks_again_and_keeps_the_earlier_agreement(self):
		frappe.set_user(self.hr_manager)
		checkin.give_consent(checkin.NOTICE_VERSION)
		frappe.db.set_value(checkin.CONSENT, self.boss, "notice_version", "an earlier version")
		self.assertFalse(checkin.consent_notice()["given"])
		with self.assertRaisesRegex(frappe.PermissionError, "Bạn cần đồng ý"):
			self.punch(self.boss)
		checkin.give_consent(checkin.NOTICE_VERSION)
		self.assertTrue(checkin.consent_notice()["given"])
		self.assertEqual(frappe.db.count(checkin.CONSENT, {"employee": self.boss}), 1)
		history = frappe.get_all(
			"Version", {"ref_doctype": checkin.CONSENT, "docname": self.boss}, pluck="data"
		)
		self.assertTrue(any("an earlier version" in data for data in history))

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
		self.assertIn("không lưu tọa độ", page.notice)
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

	def test_staff_cannot_change_or_delete_a_saved_punch(self):
		row = self.my_punch()
		frappe.set_user("Administrator")
		kept = stored(row.name)
		frappe.set_user(self.staff)
		for field, value in (
			("skip_auto_attendance", 1),
			("time", "2027-01-04 07:00:00"),
			("employee", self.colleague),
			("log_type", "OUT"),
		):
			doc = frappe.get_doc("Employee Checkin", row.name)
			doc.set(field, value)
			with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
				doc.save()
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			frappe.delete_doc("Employee Checkin", row.name)
		frappe.set_user("Administrator")
		self.assertEqual(stored(row.name), kept)

	def test_nobody_retypes_who_when_or_which_way_but_other_fields_may_change(self):
		row = self.my_punch()
		frappe.set_user(self.hr_manager)
		for field, value in (
			("employee", self.colleague),
			("time", "2027-01-04 08:02:00"),
			("log_type", "OUT"),
		):
			doc = frappe.get_doc("Employee Checkin", row.name)
			doc.set(field, value)
			with self.assertRaisesRegex(frappe.PermissionError, "Không được đổi nhân viên"):
				doc.save()
		doc = frappe.get_doc("Employee Checkin", row.name)
		doc.skip_auto_attendance = 1  # what hrms itself touches
		doc.save()
		self.assertEqual(frappe.db.get_value("Employee Checkin", row.name, "skip_auto_attendance"), 1)
		self.assertEqual(stored(row.name).custom_vet_location_ok, 1)

	def test_hr_cannot_certify_or_place_an_existing_punch_by_update(self):
		row = self.my_punch()
		frappe.set_user(self.hr_manager)
		kept = stored(row.name)
		for field, value in (
			("custom_vet_source", "hr"),
			("custom_vet_location_ok", 0),
			("custom_vet_distance_m", 10),
			("latitude", OFFICE[0]),
			("longitude", OFFICE[1]),
		):
			doc = frappe.get_doc("Employee Checkin", row.name)
			doc.set(field, value)
			with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
				doc.save()
		self.assertEqual(stored(row.name), kept)

	def test_a_punch_is_deleted_only_by_hr_manager_with_a_reason_kept_as_a_comment(self):
		open_ingress(self)
		frappe.set_user(self.hr_manager)
		row = self.punch(self.colleague)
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
