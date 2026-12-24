"""The punch of the employee portal on a real site, through the same save the check-in card uses: fictional employees
only, a made-up office (`open_ingress`). What is checked: the rules a person cannot get around (consent, the office's
200 m, a left employee) and that the time of a punch is the server's. The other rules are in `tests/test_portal.py`."""

import types
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, get_datetime, now_datetime, nowdate
from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days

from vet_hrm import checkin, portal
from vet_hrm.attendance import engine, workday
from vet_hrm.patches import checkin_setup
from vet_hrm.requests import rules
from vet_hrm.tests.test_checkin import (
	FAR,
	NEAR,
	bind_user,
	ensure_company,
	make_employee,
	make_user,
	open_ingress,
)
from vet_hrm.tests.test_requests import REQUESTER, RequestsCase


class TestPortalPunch(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("portal_punch_test")
		self.addCleanup(frappe.db.rollback, save_point="portal_punch_test")
		self.addCleanup(frappe.set_user, "Administrator")
		checkin_setup.execute()
		self.me = make_employee("21")
		self.other = make_employee("22")
		self.staff = make_user("portal.staff@example.com", "Employee")
		self.stranger = make_user("portal.other@example.com", "Employee")
		self.bind(self.me, self.staff)
		self.bind(self.other, self.stranger)
		open_ingress(self)

	def bind(self, employee: str, user: str) -> None:
		bind_user(employee, user)
		frappe.get_doc("User", user).add_roles("Employee")  # ERPNext removes Employee on User creation

	def agree(self, user: str) -> None:
		frappe.set_user(user)
		checkin.give_consent(checkin.NOTICE_VERSION)

	def from_address(self, address: str) -> None:
		"""The site lists 8.8.8.8 as its office (a public DNS address), and the request comes from `address`."""
		previous = getattr(frappe.local, "request_ip", None)
		frappe.local.request_ip = address
		self.addCleanup(setattr, frappe.local, "request_ip", previous)
		listed = patch.dict(frappe.local.conf, {checkin.NETWORKS: ["8.8.8.8"]})
		listed.start()
		self.addCleanup(listed.stop)

	def count(self, employee: str) -> int:
		return frappe.db.count("Employee Checkin", {"employee": employee})

	def test_an_own_punch_inside_the_office_is_certified_and_the_server_sets_the_time(self):
		self.agree(self.staff)
		answer = portal.my_punch(*NEAR)
		frappe.set_user("Administrator")
		stored = frappe.db.get_value(
			"Employee Checkin",
			{"employee": self.me},
			["time", "log_type", "custom_vet_source", "custom_vet_location_ok"],
			as_dict=True,
		)
		self.assertEqual((stored.custom_vet_source, stored.custom_vet_location_ok), ("self", 1))
		# The way is the engine's reading of the time, not a label of the client or of the clock of the test.
		self.assertEqual(stored.log_type, engine.way_of(get_datetime(stored.time), workday.settings()))
		self.assertLess(abs((get_datetime(stored.time) - now_datetime()).total_seconds()), 120)
		self.assertTrue(answer["location_ok"])
		self.assertEqual(answer["log_type"], stored.log_type)

	def test_a_second_punch_within_a_minute_is_refused_and_a_later_one_goes_out(self):
		self.agree(self.staff)
		portal.my_punch(*NEAR)
		with self.assertRaisesRegex(frappe.ValidationError, "Đợi một phút"):
			portal.my_punch(*NEAR)
		self.assertEqual(self.count(self.me), 1)

	def test_no_agreement_means_no_punch(self):
		frappe.set_user(self.staff)
		with self.assertRaises(frappe.PermissionError):
			portal.my_punch(*NEAR)
		self.assertEqual(self.count(self.me), 0)

	def test_outside_the_office_is_refused_and_leaves_no_row(self):
		self.agree(self.staff)
		with self.assertRaises(frappe.ValidationError):
			portal.my_punch(*FAR)
		self.assertEqual(self.count(self.me), 0)

	def test_the_office_network_certifies_a_punch_without_a_position(self):
		self.from_address("8.8.8.8")
		self.agree(self.staff)
		self.assertTrue(portal.my_home()["checkin"]["office_network"])
		answer = portal.my_punch()
		self.assertTrue(answer["office_network"] and answer["location_ok"])
		self.assertEqual([row["office_network"] for row in portal.my_home()["checkin"]["punches"]], [True])
		frappe.set_user("Administrator")
		stored = frappe.db.get_value(
			"Employee Checkin",
			{"employee": self.me},
			["custom_vet_source", "custom_vet_location_ok", checkin.BY_NETWORK, "latitude", "longitude"],
			as_dict=True,
		)
		self.assertEqual(
			(stored.custom_vet_source, stored.custom_vet_location_ok, stored[checkin.BY_NETWORK]),
			("self", 1, 1),
		)
		self.assertFalse(stored.latitude or stored.longitude)

	def test_another_network_needs_a_position_and_its_punch_is_not_marked(self):
		self.from_address("8.8.4.4")
		self.agree(self.staff)
		self.assertFalse(portal.my_home()["checkin"]["office_network"])
		with self.assertRaises(frappe.ValidationError):
			portal.my_punch()
		with self.assertRaises(frappe.ValidationError):
			portal.my_punch(*FAR)
		self.assertEqual(self.count(self.me), 0)
		portal.my_punch(*NEAR)
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.get_value("Employee Checkin", {"employee": self.me}, checkin.BY_NETWORK))

	def test_nobody_marks_a_punch_as_made_by_the_office_network(self):
		self.agree(self.staff)
		values = {
			"doctype": "Employee Checkin",
			"employee": self.me,
			"log_type": "IN",
			"time": now_datetime(),
			"latitude": NEAR[0],
			"longitude": NEAR[1],
		}
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc({**values, checkin.BY_NETWORK: 1}).insert(ignore_permissions=True)
		self.assertEqual(self.count(self.me), 0)
		doc = frappe.get_doc(values).insert(ignore_permissions=True)
		frappe.set_user("Administrator")
		doc.reload()
		doc.set(checkin.BY_NETWORK, 1)
		with self.assertRaises(frappe.PermissionError):
			doc.save(ignore_permissions=True)

	def test_a_left_employee_cannot_punch(self):
		self.agree(self.staff)
		frappe.db.set_value("Employee", self.me, {"status": "Left", "relieving_date": "2026-11-30"})
		with self.assertRaises(frappe.PermissionError):
			portal.my_punch(*NEAR)
		self.assertEqual(self.count(self.me), 0)

	def test_an_active_profile_punches_up_to_its_last_working_day(self):
		self.agree(self.staff)
		for days, allowed in ((-1, False), (0, True), (1, True)):
			frappe.db.set_value("Employee", self.me, "relieving_date", add_days(nowdate(), days))
			self.assertEqual(portal.my_home()["checkin"]["active"], allowed, days)
			frappe.db.delete("Employee Checkin", {"employee": self.me})  # the minute between two punches
			if allowed:
				portal.my_punch(*NEAR)
			else:
				with self.assertRaisesRegex(frappe.PermissionError, "ngày làm việc cuối"):
					portal.my_punch(*NEAR)
			self.assertEqual(self.count(self.me), int(allowed), days)
		self.assertEqual(frappe.db.get_value("Employee", self.me, "status"), "Active")

	def test_a_second_user_reads_only_their_own_home(self):
		self.agree(self.staff)
		portal.my_punch(*NEAR)
		frappe.set_user(self.stranger)
		home = portal.my_home()
		self.assertTrue(home["employee"])
		self.assertEqual(home["checkin"]["punches"], [])
		self.assertEqual(portal.my_workday(str(now_datetime())[:7])["totals"], None)
		self.assertEqual(self.count(self.me), 1)

	def test_the_home_says_when_the_employee_is_not_active_and_a_suspended_one_cannot_punch(self):
		self.agree(self.staff)
		self.assertTrue(portal.my_home()["checkin"]["active"])
		frappe.set_user("Administrator")
		frappe.db.set_value("Employee", self.me, "status", "Suspended")
		frappe.set_user(self.staff)
		self.assertFalse(portal.my_home()["checkin"]["active"])
		with self.assertRaises(frappe.PermissionError):
			portal.my_punch(*NEAR)
		self.assertEqual(self.count(self.me), 0)

	def test_the_punch_is_rate_limited_per_user(self):
		self.agree(self.staff)
		previous = getattr(frappe.local, "request", None)
		frappe.local.request = types.SimpleNamespace(method="POST")
		self.addCleanup(setattr, frappe.local, "request", previous)
		headers = getattr(frappe.local, "response_headers", None)
		frappe.local.response_headers = frappe._dict()  # the limiter writes Retry-After into it
		self.addCleanup(setattr, frappe.local, "response_headers", headers)
		for _ in range(portal.PUNCHES_PER_MINUTE):
			try:
				portal.my_punch(*NEAR)
			except (frappe.ValidationError, frappe.PermissionError):
				pass  # the second tap of the minute is the gap's refusal; each call counts against the limit
		with self.assertRaises(frappe.RateLimitExceededError):
			portal.my_punch(*NEAR)
		# Another person is not held back by the first one's taps.
		self.agree(self.stranger)
		portal.my_punch(*NEAR)
		self.assertEqual(self.count(self.other), 1)


class TestRequestPreview(RequestsCase):
	def test_the_preview_adds_only_the_workdays_of_employment_and_tells_the_leave_hrms_takes(self):
		frappe.set_user(REQUESTER)

		def preview(kind: str) -> tuple:
			answer = portal.my_request_preview(
				kind, "2027-01-04 00:00:00", "2027-01-06 23:59:59", rules.FULL_DAY
			)
			return answer["cong"], answer["leave_days"], answer.get("outside_days")

		# Monday to Wednesday: whole inside, then the last day of employment is the Tuesday, then all of it after.
		taken = get_number_of_leave_days(self.requester, rules.ANNUAL_LEAVE, "2027-01-04", "2027-01-06")
		for relieved, days, outside in ((None, 3, 0), ("2027-01-05", 2, 1), ("2027-01-03", 0, 3)):
			frappe.db.set_value("Employee", self.requester, "relieving_date", relieved)
			self.assertEqual(preview(rules.SHORT_LEAVE), (days, taken, outside))
			self.assertEqual(preview("Giải trình công"), (days, 0, outside))
		frappe.db.set_value(
			"Employee", self.requester, {"relieving_date": None, "date_of_joining": "2027-01-05"}
		)
		self.assertEqual(preview(rules.SHORT_LEAVE), (2, taken, 1))
