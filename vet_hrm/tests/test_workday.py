"""Monthly workday records on the test site: seeding, recompute, lock and who reads them. Made-up employees and punches;
the requests module's `month_requests` and the holiday lookup are stubbed."""

from datetime import date, datetime
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate, now_datetime

from vet_hrm.attendance import base_rules, engine, workday
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER
from vet_hrm.patches import base_matrix_default, day_without_credit_flag
from vet_hrm.requests.rules import MATERNITY, MOTHERS_LEAVE
from vet_hrm.tests.fake_requests import assign_holiday_list, give_holiday_lists
from vet_hrm.tests.test_lark_import import COMPANY, ensure_company, make_user

MONTH = "2027-01"
NEW_YEAR = date(2027, 1, 1)


def make_employee(first_name: str, user: str | None = None) -> str:
	name = (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": first_name,
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2026-06-01",
				"company": COMPANY,
				"status": "Active",
				"user_id": user,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)
	if user:  # the identity of a user is its confirmed binding, which only the identity module writes
		frappe.db.set_value("Employee", name, {CONFIRMED: now_datetime(), CONFIRMED_USER: user})
	return name


def punch(employee: str, moment: str, source: str | None = "self", location_valid: int = 1) -> None:
	name = (
		frappe.get_doc({"doctype": "Employee Checkin", "employee": employee, "time": moment})
		.insert(ignore_permissions=True)
		.name
	)
	# A direct write: only vet_erp certifies a source or location, in an insert these tests leave out (see setUp).
	frappe.db.set_value(
		"Employee Checkin",
		name,
		{workday.CHECKIN_SOURCE: source, workday.CHECKIN_LOCATION_VALID: location_valid},
	)


def ensure_checkin_fields() -> None:
	"""Stand-ins for the fields the check-in module adds to Employee Checkin, when this site lacks them."""
	meta = frappe.get_meta("Employee Checkin")
	fields = [
		{
			"fieldname": workday.CHECKIN_SOURCE,
			"label": "Source",
			"fieldtype": "Select",
			"options": "\nself\nhr\nimport",
		},
		{"fieldname": workday.CHECKIN_LOCATION_VALID, "label": "Location valid", "fieldtype": "Check"},
	]
	missing = [field for field in fields if not meta.has_field(field["fieldname"])]
	if missing:
		create_custom_fields({"Employee Checkin": missing})


class TestWorkday(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		ensure_checkin_fields()
		workday.install()
		cls.own_user = make_user("workday-own@example.test", "Employee")
		cls.own = make_employee("Workday Own", cls.own_user)
		cls.other = make_employee("Workday Other")
		cls.holidays = give_holiday_lists(2027)

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("workday_test")
		self.addCleanup(frappe.db.rollback, save_point="workday_test")
		self.requests = {}
		stubs = (
			patch.object(workday, "assert_trusted_ingress"),
			patch.object(workday, "_month_requests", lambda employee, month: self.requests.get(employee, [])),
			patch.object(workday, "_holidays", lambda employee, start, end: [NEW_YEAR]),
			patch.object(workday, "get_system_timezone", lambda: workday.TIMEZONE),
		)
		for stub in stubs:
			stub.start()
			self.addCleanup(stub.stop)
		# These tests count stored punches; how a punch is admitted (vet_erp's location ingress, which replaces the time
		# and needs a position, and this app's guards) is tested in test_checkin.py. Only for the length of each test,
		# the fixture's inserts run the Employee Checkin hooks of frappe, erpnext and hrms alone.
		core = ("frappe.", "erpnext.", "hrms.")
		hooks = dict(frappe.get_doc_hooks())
		hooks["Employee Checkin"] = {
			event: [h for h in handlers if h.startswith(core)]
			for event, handlers in hooks.get("Employee Checkin", {}).items()
		}
		only_core = patch.object(frappe.local, "doc_events_hooks", hooks, create=True)
		only_core.start()
		self.addCleanup(only_core.stop)

	def record(self, employee: str):
		return frappe.get_doc(workday.DOCTYPE, {"employee": employee, "month": MONTH})

	def test_the_base_rules_are_seeded_once_with_the_base_matrix_as_the_default(self):
		workday.install()
		rules = workday.settings()
		self.assertEqual(rules.schedule, base_rules.SCHEDULE)
		self.assertEqual(rules.scores, base_rules.SCORES)
		self.assertEqual(rules.missed_time_rule, engine.BASE_MATRIX)
		self.assertEqual((rules.forgot_out_tolerance, rules.saturday_day_cap), (2, 0.5))

	def seed_as_before_the_base_matrix_default(self, edit_later_version: bool = False):
		"""The settings of a site seeded by the old code: the lawful rule, a morning check-out window from 10:00 and a
		second schedule version from 2026-11-25."""
		doc = frappe.get_single(workday.SETTINGS)
		doc.missed_time_rule = engine.PROPORTIONAL
		current = [r for r in doc.schedule_rules if getdate(r.effective_from) == base_rules.V2]
		for row in current:
			doc.append(
				"schedule_rules",
				{"effective_from": base_matrix_default.OLD_SEED_VERSION}
				| {field: row.get(field) for field in base_matrix_default.FIELDS},
			)
		for row in current:
			if (row.session, row.check_type) == (engine.MORNING, engine.OUT):
				row.grace_hour = base_matrix_default.OLD_SEED_GRACE
		if edit_later_version:
			later = [
				r
				for r in doc.schedule_rules
				if getdate(r.effective_from) == base_matrix_default.OLD_SEED_VERSION
			]
			later[0].session_cong = 0.4
		doc.save(ignore_permissions=True)

	def test_the_patch_moves_a_site_seeded_with_the_old_defaults_to_the_base(self):
		self.seed_as_before_the_base_matrix_default()
		base_matrix_default.execute()
		rules = workday.settings()
		self.assertEqual(rules.missed_time_rule, engine.BASE_MATRIX)
		self.assertEqual(set(rules.schedule), set(base_rules.SCHEDULE))
		self.assertEqual(len(rules.schedule), len(base_rules.SCHEDULE))
		modified = frappe.get_single(workday.SETTINGS).modified
		base_matrix_default.execute()  # a second run changes nothing
		self.assertEqual(frappe.get_single(workday.SETTINGS).modified, modified)

	def test_the_patch_keeps_a_schedule_version_hr_edited(self):
		self.seed_as_before_the_base_matrix_default(edit_later_version=True)
		base_matrix_default.execute()
		versions = {rule.effective_from for rule in workday.settings().schedule}
		self.assertIn(base_matrix_default.OLD_SEED_VERSION, versions)
		self.assertEqual(workday.settings().missed_time_rule, engine.BASE_MATRIX)
		morning_out = next(
			r
			for r in workday.settings().schedule
			if (r.effective_from, r.session, r.check) == (base_rules.V2, engine.MORNING, engine.OUT)
		)
		self.assertEqual(morning_out.grace, base_rules.MORNING_CHECKOUT_FROM)

	def test_recompute_builds_the_month_and_a_second_run_changes_nothing(self):
		for moment in (
			"2027-01-04 07:20:00",
			"2027-01-04 11:35:00",
			"2027-01-04 13:00:00",
			"2027-01-04 16:35:00",
		):
			punch(self.own, moment)
		punch(self.own, "2027-01-05 07:20:00")  # forgot the check-out
		self.requests[self.own] = [
			frappe._dict(
				date="2027-01-06",
				session="Cả ngày",
				type="Phép năm",
				counts_as_workday=1,
				voids_punch=1,
				uses_annual_leave=1,
				cong=1,
			)
		]
		workday.recompute(MONTH)
		self.assertEqual(workday.covered_before([MONTH]), {MONTH: now_datetime().date()})
		doc = self.record(self.own)
		self.assertEqual(
			[(str(d.date), d.day_final) for d in doc.days],
			[("2027-01-01", 0), ("2027-01-04", 1.0), ("2027-01-05", 0.4), ("2027-01-06", 1.0)],
		)
		self.assertEqual((doc.day_total, doc.holiday_credit, doc.month_total), (2.4, 1.0, 3.4))
		modified = doc.modified

		counts = workday.recompute(MONTH)
		self.assertEqual((counts["created"], counts["updated"]), (0, 0))
		self.assertEqual(self.record(self.own).modified, modified)

	def maternity(self, start: str, end: str, kind: str = MOTHERS_LEAVE) -> None:
		doc = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.own,
				"leave_type": MATERNITY,
				"custom_request_type": kind,
				"from_date": start,
				"to_date": end,
				"status": "Approved",
				"docstatus": 1,
			}
		)
		doc.name = frappe.generate_hash(length=10)
		doc.db_insert()  # the approval chain is not what these tests are about

	def credit(self) -> float:
		workday.recompute(MONTH)
		return self.record(self.own).holiday_credit

	def test_a_holiday_inside_a_mothers_maternity_leave_is_not_paid(self):
		self.assertEqual(self.credit(), 1.0)
		self.maternity("2026-12-15", "2027-01-10")
		self.assertEqual(self.credit(), 0)
		self.assertEqual(self.record(self.other).holiday_credit, 1.0)

	def test_a_holiday_outside_the_maternity_leave_is_paid_whatever_the_profile_says(self):
		self.maternity("2027-01-04", "2027-07-03")
		frappe.db.set_value("Employee", self.own, workday.WORK_STATUS, workday.ON_MATERNITY)
		self.assertEqual(self.credit(), 1.0)

	def test_a_holiday_after_the_leave_ended_in_the_month_is_paid_though_the_profile_was_not_changed(self):
		self.maternity("2026-10-01", "2027-01-10")
		frappe.db.set_value("Employee", self.own, workday.WORK_STATUS, workday.ON_MATERNITY)
		self.assertEqual(workday.unpaid_holidays(self.own, [date(2027, 1, 20)]), frozenset())
		self.assertNotIn(self.own, workday.maternity_without_leave(MONTH, COMPANY))
		# The month after, the leave no longer decides: no credit, and HR is told.
		self.assertEqual(workday.unpaid_holidays(self.own, [date(2027, 2, 8)]), {date(2027, 2, 8)})
		self.assertIn(self.own, workday.maternity_without_leave("2027-02", COMPANY))

	def test_a_fathers_leave_changes_no_holiday(self):
		self.maternity("2026-12-30", "2027-01-05", kind="Nghỉ Thai sản (Lao động nam)")
		self.assertEqual(self.credit(), 1.0)

	def test_a_profile_on_maternity_without_a_leave_earns_no_holiday_and_is_listed_for_hr(self):
		self.assertNotIn(self.own, workday.maternity_without_leave(MONTH, COMPANY))
		frappe.db.set_value("Employee", self.own, workday.WORK_STATUS, workday.ON_MATERNITY)
		self.assertEqual(self.credit(), 0)
		self.assertIn(self.own, workday.maternity_without_leave(MONTH, COMPANY))
		self.maternity("2026-12-15", "2027-01-10")
		self.assertNotIn(self.own, workday.maternity_without_leave(MONTH, COMPANY))

	def test_the_holidays_of_2026_stay_as_they_were_paid(self):
		self.maternity("2026-08-01", "2027-01-31")
		self.assertEqual(workday.unpaid_holidays(self.own, [date(2026, 9, 2), NEW_YEAR]), {NEW_YEAR})
		self.assertEqual(workday.maternity_without_leave("2026-11", COMPANY), [])

	def test_hr_extra_and_override_survive_a_recompute(self):
		workday.recompute(MONTH)
		doc = self.record(self.own)
		doc.manual_extra, doc.adjustment_reason = 0.5, "Worked a public event"
		doc.save()
		self.assertEqual(doc.month_total, 1.5)
		punch(self.own, "2027-01-04 07:20:00")
		punch(self.own, "2027-01-04 11:35:00")
		workday.recompute(MONTH)
		doc = self.record(self.own)
		self.assertEqual((doc.manual_extra, doc.month_total), (0.5, 2.0))
		doc.override, doc.override_total = 1, 20
		doc.save()
		self.assertEqual(doc.month_total, 20)

	def test_hr_adjustments_need_a_reason_and_stay_within_the_standard_days(self):
		workday.recompute(MONTH)
		for values in (
			{"manual_extra": 0.5},  # no reason
			{"manual_extra": -1, "adjustment_reason": "x"},
			{"manual_extra": 24, "adjustment_reason": "x"},  # 23.5 standard days in the month
			{"override": 1, "override_total": 30, "adjustment_reason": "x"},
			{"override": 1, "override_total": -1, "adjustment_reason": "x"},
		):
			doc = self.record(self.own)
			doc.update(values)
			with self.assertRaises(frappe.ValidationError):
				doc.save()

	def test_only_hr_manager_writes_the_adjustment_fields(self):
		meta = frappe.get_meta(workday.DOCTYPE)
		for field in ("manual_extra", "override", "override_total"):
			self.assertEqual(meta.get_field(field).permlevel, 1)
		# The reason has a level of its own, so the viewer reads the totals but not HR's free text.
		self.assertEqual(meta.get_field("adjustment_reason").permlevel, 2)
		for level in (1, 2):
			writers = {p.role for p in meta.permissions if p.permlevel == level and p.write}
			self.assertEqual(writers, {"HR Manager"})
		self.assertNotIn("VET HR Viewer", {p.role for p in meta.permissions if p.permlevel == 2})

	def test_a_changed_total_clears_the_employee_confirmation(self):
		workday.recompute(MONTH)
		frappe.db.set_value(
			workday.DOCTYPE, self.record(self.own).name, "employee_confirmed_on", "2027-01-15 10:00:00"
		)
		punch(self.own, "2027-01-04 07:20:00")
		workday.recompute(MONTH)
		self.assertIsNone(self.record(self.own).employee_confirmed_on)

	def test_a_locked_month_refuses_recompute_and_edits(self):
		workday.recompute(MONTH)
		self.assertGreaterEqual(workday.lock(MONTH), 2)
		self.assertTrue(workday.is_locked(MONTH))
		with self.assertRaises(frappe.ValidationError):
			workday.recompute(MONTH)
		with self.assertRaises(frappe.ValidationError):
			workday.recompute_month(MONTH)
		doc = self.record(self.own)
		doc.manual_extra = 1
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_the_patch_unmarks_only_the_stored_days_with_their_full_credit(self):
		workday.recompute(MONTH)
		record = self.record(self.own)
		record.set("days", [])
		both = {"morning": 0.25, "afternoon": 0.5, "day_final": 0.75}
		for date_, day in (
			("2027-01-04", {"day_final": 1}),
			("2027-01-05", {"day_final": 0.5}),
			("2027-01-06", both),
		):
			record.append("days", {"date": date_, "day_cap": 1, "no_credit": 1, **day})
		for row in record.days:
			row.db_insert()
		for _again in range(2):
			day_without_credit_flag.execute()
			stored = {str(d.date): (d.no_credit, d.day_final) for d in self.record(self.own).days}
			self.assertEqual(
				[stored[f"2027-01-0{n}"] for n in (4, 5, 6)],
				[(0, 1), (1, 0.5), (0, 0.75)],
			)

	def test_an_employee_reads_only_their_own_record(self):
		workday.recompute(MONTH)
		own, other = self.record(self.own), self.record(self.other)
		self.assertTrue(frappe.has_permission(workday.DOCTYPE, "read", own, user=self.own_user))
		self.assertFalse(frappe.has_permission(workday.DOCTYPE, "read", other, user=self.own_user))
		self.assertFalse(frappe.has_permission(workday.DOCTYPE, "write", own, user=self.own_user))
		frappe.set_user(self.own_user)
		self.addCleanup(frappe.set_user, "Administrator")
		self.assertEqual(frappe.get_list(workday.DOCTYPE, pluck="name"), [own.name])
		with self.assertRaises(frappe.PermissionError):
			workday.recompute_month(MONTH)
		with self.assertRaises(frappe.PermissionError):
			workday.lock(MONTH)

	def test_a_user_set_without_the_identity_confirmation_reads_nothing(self):
		workday.recompute(MONTH)
		own = self.record(self.own)
		frappe.db.set_value(
			"Employee", self.own, CONFIRMED_USER, None
		)  # a user_id changed by hand, unconfirmed
		self.assertFalse(frappe.has_permission(workday.DOCTYPE, "read", own, user=self.own_user))
		frappe.set_user(self.own_user)
		self.addCleanup(frappe.set_user, "Administrator")
		self.assertEqual(frappe.get_list(workday.DOCTYPE, pluck="name"), [])

	def test_lock_recomputes_from_todays_punches_and_journals_the_lock(self):
		workday.recompute(MONTH)
		punch(self.own, "2027-01-04 07:20:00")
		punch(self.own, "2027-01-04 11:35:00")
		workday.lock(MONTH)
		self.assertEqual(self.record(self.own).day_total, 0.5)
		self.assertTrue(
			frappe.db.exists(
				"Comment", {"reference_name": self.record(self.own).name, "content": ("like", "Locked by%")}
			)
		)

	def test_a_month_without_a_holiday_list_is_not_locked_until_the_list_covers_it(self):
		workday.recompute(MONTH)
		frappe.db.set_value("Holiday List", self.holidays, "to_date", "2027-01-30")
		with self.assertRaisesRegex(frappe.ValidationError, COMPANY):
			workday.lock(MONTH)
		self.assertFalse(workday.is_locked(MONTH))
		frappe.db.set_value("Holiday List", self.holidays, "to_date", "2027-01-31")
		self.assertGreaterEqual(workday.lock(MONTH), 2)
		# A locked month stays as it is, whatever becomes of the list.
		frappe.db.set_value("Holiday List", self.holidays, "to_date", "2027-01-30")
		self.assertEqual((workday.holiday_problems(MONTH), workday.lock(MONTH)), ({}, 0))

	def own_list(self, employee: str, first: str, last: str) -> None:
		"""A holiday list of the employee's own from `first` to `last`, in force from its first day."""
		name = f"VET HRM Workday Own {first} {last}"
		if not frappe.db.exists("Holiday List", name):
			frappe.get_doc(
				{"doctype": "Holiday List", "holiday_list_name": name, "from_date": first, "to_date": last}
			).insert(ignore_permissions=True)
		assign_holiday_list(employee, name, first)

	def problems(self) -> dict:
		"""The problems of the two people of this class; everyone else on the site is out of the month."""
		others = {"name": ["not in", [self.own, self.other]]}
		frappe.db.set_value("Employee", others, {"status": "Inactive", "relieving_date": None})
		return workday.holiday_problems(MONTH)

	def test_the_company_list_is_judged_for_the_people_who_depend_on_it(self):
		self.assertEqual(self.problems(), {})
		# The company's list starts after the first day of the month: hrms uses it for the days before, too.
		frappe.db.set_value("Holiday List", self.holidays, "from_date", "2027-01-15")
		self.assertEqual(self.problems(), {"holiday_list_missing": [COMPANY]})  # once, not a line per person
		self.own_list(self.own, "2027-01-01", "2027-12-31")
		self.assertEqual(self.problems(), {"holiday_list_missing": [COMPANY]})
		self.own_list(self.other, "2027-01-01", "2027-12-31")
		self.assertEqual(self.problems(), {})

	def test_a_list_is_judged_for_the_days_the_person_is_employed(self):
		self.own_list(self.own, "2027-01-01", "2027-01-15")
		self.own_list(self.other, "2027-01-10", "2027-12-31")
		frappe.db.set_value(
			"Holiday List", self.holidays, "to_date", "2027-01-05"
		)  # the company's does not help
		missing = "employee_holiday_list_missing"
		self.assertEqual(self.problems(), {missing: sorted([self.own, self.other])})
		frappe.db.set_value("Employee", self.own, "relieving_date", "2027-01-15")
		self.assertEqual(self.problems(), {missing: [self.other]})
		frappe.db.set_value("Employee", self.own, "relieving_date", "2027-01-16")
		self.assertEqual(self.problems(), {missing: sorted([self.own, self.other])})
		frappe.db.set_value("Employee", self.own, "relieving_date", "2027-01-15")
		frappe.db.set_value("Employee", self.other, "date_of_joining", "2027-01-10")
		self.assertEqual(self.problems(), {})

	def test_the_bases_total_of_a_month_needs_no_holiday_list(self):
		workday.recompute(MONTH)
		frappe.db.set_value("Holiday List", self.holidays, "to_date", "2026-12-31")
		self.assertEqual(self.problems(), {"holiday_list_missing": [COMPANY]})
		frappe.db.set_value(workday.DOCTYPE, {"month": MONTH}, "lark", workday.LARK_COPY)
		self.assertEqual(workday.holiday_problems(MONTH), {})

	def test_hr_manager_unlocks_a_month_with_a_recorded_reason(self):
		workday.recompute(MONTH)
		workday.lock(MONTH)
		with self.assertRaises(frappe.ValidationError):
			workday.unlock(MONTH, "  ")
		self.assertGreaterEqual(workday.unlock(MONTH, "Payroll found a late request"), 2)
		self.assertFalse(workday.is_locked(MONTH))
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{
					"reference_name": self.record(self.own).name,
					"content": ("like", "%Payroll found a late request%"),
				},
			)
		)

	def test_a_wrong_system_time_zone_blocks_recompute_and_lock(self):
		with patch.object(workday, "get_system_timezone", lambda: "UTC"):
			with self.assertRaisesRegex(frappe.ValidationError, "time zone"):
				workday.recompute(MONTH)
			with self.assertRaisesRegex(frappe.ValidationError, "time zone"):
				workday.lock(MONTH)

	def test_a_bad_month_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			workday.recompute_month("2027-13")

	def test_nightly_queues_the_open_months(self):
		queued = []
		with (
			patch.object(workday, "enqueue_recompute", queued.append),
			patch.object(workday, "nowdate", lambda: "2027-02-01"),
		):
			workday.nightly()
			self.assertEqual(queued, ["2027-02"])  # January has no record yet
			workday.recompute(MONTH)
			queued.clear()
			workday.nightly()
			self.assertEqual(queued, ["2027-01", "2027-02"])
			workday.lock(MONTH)
			queued.clear()
			workday.nightly()
			self.assertEqual(queued, ["2027-02"])

	def test_tonight_is_the_run_of_the_next_day(self):
		workday.recompute(MONTH)
		for today, tonight in (("2027-01-31", True), ("2027-02-27", True), ("2027-02-28", False)):
			with patch.object(workday, "nowdate", lambda today=today: today):
				self.assertEqual(workday.is_recomputed_tonight(MONTH), tonight, today)
		workday.lock(MONTH)
		with patch.object(workday, "nowdate", lambda: "2027-01-31"):
			self.assertFalse(workday.is_recomputed_tonight(MONTH))

	def test_only_a_record_a_run_can_change_waits_for_tonight(self):
		def waits(inactive: bool = False) -> bool:
			with (
				patch.object(workday, "is_scheduler_inactive", lambda verbose: inactive),
				patch.object(workday, "nowdate", lambda: "2027-01-05"),
			):
				return workday.awaits_tonight(self.own, "2027-01-04", "2027-01-04", now_datetime())

		self.assertTrue(waits())  # no record yet: the run creates it
		workday.recompute(MONTH)
		self.assertTrue(waits())  # that run read no approval
		self.assertFalse(waits(inactive=True))  # paused or disabled: no run comes
		name = self.record(self.own).name
		frappe.db.set_value(workday.DOCTYPE, name, "blocked", 1)
		self.assertFalse(waits())
		frappe.db.set_value(workday.DOCTYPE, name, {"blocked": 0, "lark": workday.LARK_COPY})
		self.assertFalse(waits())

	def test_a_failing_recompute_leaves_no_mark(self):
		with patch.object(workday, "compute_for", side_effect=frappe.ValidationError("made-up failure")):
			with self.assertRaises(frappe.ValidationError):
				workday.recompute(MONTH)
		self.assertFalse(
			frappe.db.exists(
				"DefaultValue", {"parent": workday.MARKS, "defkey": workday.SEEN_APPROVAL.format(MONTH)}
			)
		)

	def test_punch_times_reach_the_engine_by_time_and_creation(self):
		punch(self.own, "2027-01-04 11:35:00")
		punch(self.own, "2027-01-04 07:20:00")
		employee = frappe._dict(name=self.own, date_of_joining="2026-06-01", relieving_date=None)
		result = workday.compute_for(employee, MONTH, workday.settings())
		self.assertEqual(
			[p.punch.time for p in result.punches],
			[datetime(2027, 1, 4, 7, 20), datetime(2027, 1, 4, 11, 35)],
		)
		self.assertEqual(result.days[1].morning, 0.5)

	def test_only_guarded_check_ins_count_and_off_site_ones_score_nothing(self):
		punch(self.own, "2027-01-04 07:30:00", location_valid=0)
		punch(self.own, "2027-01-04 11:35:00", source="hr")
		employee = frappe._dict(name=self.own, date_of_joining="2026-06-01", relieving_date=None)
		result = workday.compute_for(employee, MONTH, workday.settings())
		self.assertEqual([(p.punch.time.minute, p.klass) for p in result.punches], [(30, 0), (35, 1)])
		self.assertEqual(
			[p.no_credit for p in result.punches], [False, True]
		)  # an HR-typed punch earns nothing
		self.assertTrue(result.days[1].wrong_location)

	def test_unverified_checkin_blocks_only_that_employees_month(self):
		punch(self.own, "2027-01-04 07:20:00", source=None)
		punch(self.own, "2027-01-04 11:35:00", location_valid=0, source="")
		punch(self.other, "2027-01-04 07:20:00")
		punch(self.other, "2027-01-04 11:35:00")
		counts = workday.recompute(MONTH)
		self.assertEqual(counts["blocked"], 1)
		blocked = self.record(self.own)
		self.assertEqual((blocked.blocked, blocked.unverified_checkins, blocked.month_total), (1, 2, 0))
		self.assertEqual(self.record(self.other).day_total, 0.5)
		self.assertEqual(
			workday.recompute(MONTH)["unchanged"], counts["created"]
		)  # a second run changes nothing
		with self.assertRaisesRegex(frappe.ValidationError, "blocked"):
			workday.lock(MONTH)
		self.assertFalse(workday.is_locked(MONTH))

	def test_untrusted_ingress_blocks_recompute_and_lock(self):
		with patch.object(
			workday, "assert_trusted_ingress", side_effect=frappe.ValidationError("Untrusted ingress")
		):
			with self.assertRaises(frappe.ValidationError):
				workday.recompute(MONTH)
			with self.assertRaises(frappe.ValidationError):
				workday.lock(MONTH)

	def test_locked_workdays_cannot_be_deleted(self):
		workday.recompute(MONTH)
		workday.lock(MONTH)
		with self.assertRaises(frappe.ValidationError):
			frappe.delete_doc(workday.DOCTYPE, self.record(self.own).name)

	def test_calculated_totals_cannot_be_forged_by_saving(self):
		workday.recompute(MONTH)
		doc = self.record(self.own)
		doc.day_total = 12
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_empty_month_cannot_appear_successfully_locked(self):
		with self.assertRaises(frappe.ValidationError):
			workday.lock("2099-01")
		self.assertFalse(workday.is_locked("2099-01"))

	def test_invalid_settings_are_rejected_on_save(self):
		doc = frappe.get_single(workday.SETTINGS)
		for cap in (-0.5, 0):
			doc.saturday_day_cap = cap
			with self.subTest(cap), self.assertRaises(frappe.ValidationError):
				doc.save()

	def test_a_score_version_with_one_corrected_row_is_refused(self):
		doc = frappe.get_single(workday.SETTINGS)
		row = doc.score_rules[0].as_dict()
		doc.append(
			"score_rules",
			{key: row[key] for key in ("in_factor", "out_factor", "cong")} | {"effective_from": "2027-02-01"},
		)
		with self.assertRaises(frappe.ValidationError):
			doc.save()
