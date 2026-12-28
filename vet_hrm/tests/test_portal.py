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
from vet_hrm.requests import rules, self_service
from vet_hrm.tests.test_checkin import (
	FAR,
	NEAR,
	bind_user,
	ensure_company,
	make_employee,
	make_user,
	open_ingress,
)
from vet_hrm.tests.test_requests import OTHER, REQUESTER, RequestsCase
from vet_hrm.tests.test_workday import ensure_checkin_fields, punch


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

	def test_a_second_press_within_a_minute_answers_the_stored_punch_and_the_other_way_is_refused(self):
		self.agree(self.staff)
		first = portal.my_punch(*NEAR)
		with patch.object(portal, "_way_of_punch", return_value=first["log_type"]):
			self.assertEqual(portal.my_punch(*NEAR), first)
		other = "OUT" if first["log_type"] == "IN" else "IN"
		with patch.object(portal, "_way_of_punch", return_value=other):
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


class TestMyDay(RequestsCase):
	"""One day explained to its owner, on stored punches, requests and rules. The clock is Tuesday 12 January 2027; the
	holiday list of the company has 1 January."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_checkin_fields()
		workday.install()

	def setUp(self):
		super().setUp()
		# How a punch is admitted is tested in test_checkin.py: the inserts here run the hooks of the core apps alone.
		hooks = dict(frappe.get_doc_hooks())
		hooks["Employee Checkin"] = {
			event: [h for h in handlers if h.startswith(("frappe.", "erpnext.", "hrms."))]
			for event, handlers in hooks.get("Employee Checkin", {}).items()
		}
		for stub in (
			patch.object(frappe.local, "doc_events_hooks", hooks, create=True),
			patch.object(portal, "nowdate", lambda: "2027-01-12"),
		):
			stub.start()
			self.addCleanup(stub.stop)

	def day(self, day: str, user: str = REQUESTER) -> dict:
		frappe.set_user(user)
		try:
			return portal.my_day(day)
		finally:
			frappe.set_user("Administrator")

	def record(self, locked: int = 0, days: tuple = ()) -> None:
		doc = frappe.get_doc(
			{
				"doctype": workday.DOCTYPE,
				"employee": self.requester,
				"month": "2027-01",
				"day_total": sum(row["day_final"] for row in days),
				"holiday_credit": 0,
				"days": list(days),
			}
		)
		doc.flags.workday_calculation = True
		doc.insert(ignore_permissions=True)
		doc.db_set("locked", locked, update_modified=False)

	def test_a_late_morning_is_explained_with_the_request_that_repairs_it(self):
		for clock in ("07:45:00", "11:35:00", "12:55:00", "16:35:00"):
			punch(self.requester, f"2027-01-04 {clock}")
		answer = self.day("2027-01-04")
		self.assertEqual((answer["explained"], answer["closed"], answer["final"]), (True, False, 0.75))
		self.assertEqual([p["verdict"] for p in answer["punches"]], ["late", "on_time", "on_time", "on_time"])
		[session] = answer["sessions"]
		self.assertEqual(session["reasons"], [{"code": "late", "at": "07:45", "limit": "07:31"}])
		[offer] = session["offers"]
		self.assertEqual(
			offer,
			{"type": "Đi trễ", "session": "Sáng", "annual": True, "day_final": 1.0, "leave_days": 0.25},
		)

	def test_an_offer_filed_and_approved_counts_what_it_said(self):
		"""The hypothetical request and the stored one go through the same rules."""
		[session] = self.day("2027-01-04")["sessions"]
		offer = next(o for o in session["offers"] if o["type"] == rules.EXPLANATION)
		doc = self.request(
			session=offer["session"], start_at="2027-01-04 00:00:00", end_at="2027-01-04 00:00:00"
		)
		self.decide(doc, status=rules.PENDING, waiting_on=rules.QLTT)
		self.decide(doc, status=rules.APPROVED, waiting_on=None)
		answer = self.day("2027-01-04")
		self.assertEqual((answer["final"], answer["sessions"]), (offer["day_final"], []))
		self.assertEqual([r["state"] for r in answer["requests"]], ["approved"])

	def file(self, offer: dict, start: str, end: str | None = None) -> str:
		"""The request the form files when it is opened from `offer`."""
		frappe.set_user(REQUESTER)
		try:
			return self_service.file_request(
				offer["type"],
				f"{start} 00:00:00",
				f"{end or start} 23:59:59",
				offer["session"],
				int(offer["annual"]),
				"made-up reason",
			)["name"]
		finally:
			frappe.set_user("Administrator")

	def offered(self, day: str) -> dict:
		"""The offers of `day` by session, as (type, days of annual leave), each filed for real and taken back."""
		sessions = self.day(day)["sessions"]
		self.assertEqual(frappe.get_message_log(), [])  # a refusal is not a message for the person
		for offer in (offer for session in sessions for offer in session["offers"]):
			frappe.db.savepoint("offer")
			self.assertTrue(self.file(offer, day), offer)
			frappe.db.rollback(save_point="offer")
		frappe.clear_messages()
		return {s["session"]: [(o["type"], o["leave_days"]) for o in s["offers"]] for s in sessions}

	def test_nothing_is_offered_to_a_person_who_is_suspended(self):
		frappe.db.set_value("Employee", self.requester, "status", "Suspended")
		[session] = self.day("2027-01-04")["sessions"]
		self.assertEqual((session["session"], session["offers"]), ("Cả ngày", []))

	def test_every_offer_that_is_shown_can_be_filed(self):
		for clock in ("07:45:00", "11:10:00", "12:55:00"):  # late and early, then no check-out
			punch(self.requester, f"2027-01-05 {clock}")
		explain, whole, half = (rules.EXPLANATION, 0), (rules.SHORT_LEAVE, 1), (rules.HALF_DAY_LEAVE, 0.5)
		self.assertEqual(self.offered("2027-01-04"), {"Cả ngày": [explain, whole]})
		self.assertEqual(
			self.offered("2027-01-05"), {"Sáng": [("Đi trễ", 0.25), ("Về sớm", 0.25)], "Chiều": [explain]}
		)
		self.assertEqual(self.offered("2027-01-09"), {"Sáng": [explain, half]})

	def test_a_leave_next_to_other_leave_is_offered_as_the_type_that_covers_both(self):
		"""Filing adds up leave that runs on: a second half day is more than the half-day type covers, a fourth day more
		than the type of up to three."""
		self.file({"type": rules.HALF_DAY_LEAVE, "session": "Sáng", "annual": True}, "2027-01-04")
		self.assertEqual(
			self.offered("2027-01-04"),
			{"Sáng": [], "Chiều": [(rules.EXPLANATION, 0), (rules.SHORT_LEAVE, 0.5)]},
		)
		self.file(
			{"type": rules.SHORT_LEAVE, "session": "Cả ngày", "annual": True}, "2027-01-06", "2027-01-08"
		)
		self.assertEqual(
			self.offered("2027-01-09"), {"Sáng": [(rules.EXPLANATION, 0), (rules.OVER_3_DAYS, 0.5)]}
		)

	def test_a_waiting_leave_to_a_saturday_covers_its_other_days_whole(self):
		"""Filing names the Saturday of a range as its half day: that is not the session of the days before."""
		self.file(
			{"type": rules.SHORT_LEAVE, "session": "Cả ngày", "annual": True}, "2027-01-07", "2027-01-09"
		)
		for day, session in (("2027-01-07", "Cả ngày"), ("2027-01-08", "Cả ngày"), ("2027-01-09", "Sáng")):
			answer = self.day(day)
			self.assertEqual([r["session"] for r in answer["requests"]], [session], day)
			self.assertEqual([(s["session"], s["offers"]) for s in answer["sessions"]], [(session, [])], day)

	def test_annual_leave_before_an_allocation_with_carried_days_is_not_offered(self):
		"""hrms refuses it: the days were carried into the allocation already."""
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"from_date": "2027-02-01",
				"to_date": "2027-12-31",
				"new_leaves_allocated": 12,
				"carry_forward": 1,
			}
		).insert().submit()
		self.assertEqual(self.offered("2027-01-04"), {"Cả ngày": [(rules.EXPLANATION, 0)]})
		with self.assertRaises(frappe.ValidationError):
			self.file({"type": rules.SHORT_LEAVE, "session": "Cả ngày", "annual": True}, "2027-01-04")

	def test_a_day_is_the_session_users_own_and_nobody_elses(self):
		punch(self.other, "2027-01-04 07:20:00")
		self.assertEqual(self.day("2027-01-04")["punches"], [])
		self.assertEqual(len(self.day("2027-01-04", OTHER)["punches"]), 1)
		with self.assertRaises(TypeError):
			portal.my_day("2027-01-04", employee=self.other)
		with self.assertRaises(frappe.ValidationError):
			self.day("2027-01-04' or 1=1")
		self.assertEqual(self.day("2027-01-04", "Administrator"), {"employee": False, "date": "2027-01-04"})

	def test_the_calendar_has_the_holidays_and_the_session_users_own_requests_alone(self):
		filed = {"type": rules.HALF_DAY_LEAVE, "session": "Sáng", "annual": True}
		self.assertTrue(self.file(filed, "2027-01-04"))
		mine = [
			{
				"from": "2027-01-04",
				"to": "2027-01-04",
				"type": rules.HALF_DAY_LEAVE,
				"session": "Sáng",
				"state": "waiting",
			}
		]
		for user, rows in ((REQUESTER, mine), (OTHER, [])):
			frappe.set_user(user)
			answer = portal.my_calendar("2027-01-01", "2027-01-31")
			self.assertEqual([day["date"] for day in answer["holidays"]], ["2027-01-01"], user)
			self.assertEqual(answer["mine"], rows, user)
			self.assertIn("2027-01-09", answer["half_saturdays"])

	def test_the_form_gets_the_types_the_person_filed_last(self):
		self.file({"type": rules.HALF_DAY_LEAVE, "session": "Sáng", "annual": True}, "2027-01-04")
		self.file({"type": rules.SHORT_LEAVE, "session": "Cả ngày", "annual": True}, "2027-01-06")
		for user, recent in ((REQUESTER, [rules.SHORT_LEAVE, rules.HALF_DAY_LEAVE]), (OTHER, [])):
			frappe.set_user(user)
			self.assertEqual(self_service.request_types()["recent"], recent, user)

	def test_a_waiting_request_filed_by_the_person_replaces_the_offers(self):
		frappe.set_user(REQUESTER)
		filed = self_service.file_request(
			rules.HALF_DAY_LEAVE, "2027-01-04 00:00:00", "2027-01-04 23:59:59", "Sáng", 1, "made-up reason"
		)
		answer = self.day("2027-01-04")
		self.assertEqual(
			answer["requests"],
			[{"name": filed["name"], "type": rules.HALF_DAY_LEAVE, "session": "Sáng", "state": "waiting"}],
		)
		morning, afternoon = answer["sessions"]
		self.assertEqual((morning["waiting"], morning["offers"]), ([rules.HALF_DAY_LEAVE], []))
		self.assertTrue(afternoon["offers"])

	def test_annual_leave_is_not_offered_to_someone_who_has_none(self):
		frappe.db.set_value("Employee", self.requester, "custom_no_annual_leave", 1)
		[session] = self.day("2027-01-04")["sessions"]
		self.assertEqual([o["type"] for o in session["offers"]], [rules.EXPLANATION])
		self.assertEqual(frappe.get_message_log(), [])

	def test_a_day_the_engine_cannot_read_says_why(self):
		answer = self.day("2026-08-14")  # Lark kept no punch of that month
		self.assertEqual((answer["explained"], answer["review"], answer["note"]), (False, False, None))
		punch(self.requester, "2027-01-05 07:25:00", source=None)
		answer = self.day("2027-01-04")
		self.assertEqual((answer["explained"], answer["review"]), (False, True))

	def test_a_day_before_the_cutover_is_explained_without_an_offer(self):
		for clock in ("07:45:00", "11:35:00", "12:55:00", "16:35:00"):
			punch(self.requester, f"2026-12-15 {clock}", source="lark")
		answer = self.day("2026-12-15")
		self.assertEqual((answer["explained"], answer["lark"], answer["final"]), (True, True, 0.75))
		[session] = answer["sessions"]
		self.assertEqual([r["code"] for r in session["reasons"]], ["late"])
		self.assertEqual(session["offers"], [])

	def test_the_note_hr_wrote_is_on_its_day_alone(self):
		settings = frappe.get_doc(workday.SETTINGS)
		settings.append("day_notes", {"date": "2027-01-04", "note": "The office was closed in the morning."})
		settings.save()
		self.assertEqual(self.day("2027-01-04")["note"], "The office was closed in the morning.")
		self.assertIsNone(self.day("2027-01-05")["note"])
		settings.append("day_notes", {"date": "2027-01-04", "note": "Twice."})
		self.assertRaises(frappe.ValidationError, settings.save)

	def test_a_locked_month_offers_nothing(self):
		self.record(locked=1)
		answer = self.day("2027-01-04")
		self.assertTrue(answer["closed"])
		[session] = answer["sessions"]
		self.assertEqual((session["reasons"], session["offers"]), ([{"code": "no_punch"}], []))

	def test_a_saturday_a_sunday_a_holiday_and_a_day_before_joining(self):
		[session] = self.day("2027-01-09")["sessions"]
		self.assertEqual((session["session"], session["full"]), ("Sáng", 0.5))
		self.assertEqual({o["day_final"] for o in session["offers"]}, {0.5})
		frappe.db.set_value("Employee", self.requester, "date_of_joining", "2027-01-05")
		for day, off in (
			("2027-01-10", "sunday"),
			("2027-01-01", "not_employed"),
			("2027-01-04", "not_employed"),
		):
			answer = self.day(day)
			self.assertEqual((answer["off"], answer["sessions"]), (off, []), day)
		self.assertEqual(self.day("2027-01-01", OTHER)["off"], "holiday")
		self.assertEqual(self.day("2027-01-12")["sessions"], [])  # today is not over

	def test_the_month_lists_every_past_working_day_once(self):
		self.record(days=({"date": "2027-01-04", "day_final": 1, "morning": 0.5, "afternoon": 0.5},))
		frappe.db.set_value("Employee", self.requester, "date_of_joining", "2027-01-02")
		punch(self.requester, "2027-01-11 07:20:00")  # after the last run of the night
		frappe.set_user(REQUESTER)
		days = {row["date"][-2:]: row for row in portal.my_workday("2027-01")["days"]}
		self.assertEqual(list(days), ["02", "04", "05", "06", "07", "08", "09", "11"])
		self.assertEqual(
			[day for day, row in days.items() if row["short"]], ["02", "05", "06", "07", "08", "09"]
		)
		self.assertTrue(days["05"]["no_punch"])
		self.assertTrue(days["11"]["uncounted"])
