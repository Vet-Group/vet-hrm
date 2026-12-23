"""The 2026 attendance copy of the Lark Base on the test site: made-up employees, punches and month rows in a made-up
dump. The engine's stubs are those of `test_workday`."""

import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from vet_hrm import lark_import
from vet_hrm import lark_map as M
from vet_hrm.attendance import lark_2026, workday
from vet_hrm.tests import fake_lark_dump as fake
from vet_hrm.tests.test_lark_import import ensure_company, make_user
from vet_hrm.tests.test_workday import ensure_checkin_fields, make_employee

F = M.F
CHECKIN = lark_2026.CHECKIN
KEY = lark_2026.KEY
REC_A, REC_B, REC_GONE = "recAttEmpA", "recAttEmpB", "recAttNobody"
LOG = "4F_Check - IN - OUT"
NOTICES = ("Notification Log", "ToDo", "Email Queue", "DocShare")


def punch_row(
	record: str,
	moment: str,
	employee: str | None = REC_A,
	user: str | None = None,
	code: str | None = None,
	**cells,
) -> dict:
	fields = {
		"Check-ID": cells.pop("seq", 1),
		"4M_Date - Ngày giờ tạo": moment,
		LOG: "IN",
		"1F_Đúng vị trí = 1": 1,
		"1F_VT-Khoảng cách (m)": 12,
		**cells,
	}
	if employee:
		fields["1F_NV-ID"] = [{"record_ids": [employee]}]
	if code:
		fields["1F_NV-ID"] = code  # the Base's formula: the employee code as text
	if user:
		fields["1F_User Lark 1 (auto)"] = [{"id": user, "name": "Made Up"}]
	return {"record_id": record, "fields": fields}


def month_row(record: str, month: str, employee: str, total: float, holiday: float = 0) -> dict:
	return {
		"record_id": record,
		"fields": {
			"NV-ID": [{"record_ids": [employee]}],
			"4M_Year-Month": month,
			"4F_Toàn bộ công được tính": total,
			"4L_Lễ tết 1 (auto)": holiday,
		},
	}


PUNCHES = [
	punch_row("recP1", "2026-12-03 07:25:40", seq=11),
	punch_row("recP2", "2026-12-03 11:40:00", **{LOG: "OUT"}, seq=12),
	punch_row("recP3", "2026-12-03 07:20:00", employee=None, code="tst53", user="ou_att_b", seq=13),
	punch_row("recP4", "2026-12-04 07:30:00", **{"4M_Không tính công": True}, seq=14),
	punch_row(
		"recP5", "2026-12-04 11:35:00", **{"1F_Đúng vị trí = 1": 0, "1F_VT-Khoảng cách (m)": 950}, seq=15
	),
	punch_row("recP6", "2026-11-05 07:25:00", seq=16),
	punch_row("recPX", "2026-12-05 07:25:00", employee=REC_GONE, seq=17),
	punch_row("recPY", "2026-12-05 07:26:00", employee=None, user="ou_unknown", seq=18),
	punch_row("recPZ", "", seq=19),
]


class TestLark2026(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		ensure_checkin_fields()
		workday.install()
		cls.own_user = make_user("lark2026-own@example.test", "Employee")
		cls.a = make_employee("Lark Att A", cls.own_user)
		cls.b = make_employee("Lark Att B")
		frappe.db.set_value("Employee", cls.a, KEY, M.legacy_key(F.EMPLOYEES, REC_A))
		frappe.db.set_value(
			"Employee", cls.b, {"custom_lark_user_id": "ou_att_b", "employee_number": "TST053"}
		)

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("lark_2026_test")
		self.addCleanup(frappe.db.rollback, save_point="lark_2026_test")
		stubs = (
			patch.object(workday, "assert_trusted_ingress"),
			patch.object(workday, "_month_requests", lambda employee, month: []),
			patch.object(workday, "_holidays", lambda employee, start, end: []),
			patch.object(workday, "get_system_timezone", lambda: workday.TIMEZONE),
			patch.object(lark_import, "_now", return_value=M.moment(fake.DUMPED_AT) + timedelta(hours=1)),
		)
		for stub in stubs:
			stub.start()
			self.addCleanup(stub.stop)

	def dump(self, punches=(), months=()) -> str:
		folder = Path(tempfile.mkdtemp(prefix="lark2026-"))
		fake.write_dump(folder, {**fake.TABLES, F.ATTENDANCE: list(punches), F.WORKDAYS: list(months)})
		return str(folder)

	def run_import(self, punches=(), months=(), wanted=("2026-12",), apply=1):
		return lark_2026.run(
			self.dump(punches, months),
			list(wanted),
			apply=apply,
			confirm=frappe.local.site if apply else None,
		)

	def stored(self, **filters):
		return frappe.get_all(CHECKIN, filters={KEY: ["like", f"{F.ATTENDANCE}:%"], **filters}, fields=["*"])

	def test_after_the_cutover_only_december_is_copied_and_only_with_its_own_site_config(self):
		now = M.moment(fake.DUMPED_AT).replace(year=2027, month=1, day=8)
		own = frappe.get_doc(
			{"doctype": CHECKIN, "employee": self.a, "time": "2026-12-07 07:30:00", "log_type": "IN"}
		)
		own.db_insert()
		with (
			patch.object(lark_import, "_now", return_value=now),
			patch.object(M, "MAX_DUMP_AGE", timedelta(days=60)),
		):
			for off in ({}, {M.DECEMBER_FLAG: "0"}):
				with patch.dict(frappe.local.conf, off):
					with self.assertRaisesRegex(frappe.ValidationError, "cutover"):
						self.run_import(PUNCHES)
			with patch.dict(frappe.local.conf, {M.DECEMBER_FLAG: 1}):
				for months in (("2026-11",), ("2026-11", "2026-12")):
					with self.assertRaisesRegex(frappe.ValidationError, "cutover"):
						self.run_import(PUNCHES, wanted=months)
				self.assertEqual(self.stored(), [])
				self.assertEqual(self.run_import(PUNCHES)["punches"]["created"], 5)
				self.assertEqual(self.run_import(PUNCHES[1:])["punches"]["deleted"], 1)
		self.assertTrue(
			frappe.db.exists(CHECKIN, own.name)
		)  # a punch made on ERP is not the Base's to remove

	def test_a_dry_run_reports_and_writes_nothing(self):
		report = self.run_import(PUNCHES, apply=0)
		self.assertEqual(report["mode"], "dry-run")
		self.assertEqual(report["punches"]["created"], 5)
		self.assertEqual(self.stored(), [])
		self.assertFalse(frappe.db.exists(workday.DOCTYPE, {"employee": self.a, "month": "2026-12"}))

	def test_a_punch_is_stored_once_with_the_verdict_of_the_base_and_no_position(self):
		report = self.run_import(PUNCHES)
		self.assertEqual(report["punches"]["created"], 5)
		self.assertEqual(report["punches"]["out_of_range"], 1)  # the November punch, not asked for
		self.assertEqual(
			report["skipped"],
			{"no_employee": ["recPY"], "no_time": ["recPZ"], "unknown_employee": ["recPX"]},
		)
		rows = {row[KEY].rpartition(":")[2]: row for row in self.stored()}
		first = rows["recP1"]
		self.assertEqual(str(first.time), "2026-12-03 07:25:40")
		self.assertEqual((first.employee, first.log_type, first.skip_auto_attendance), (self.a, "IN", 1))
		self.assertEqual(
			(
				first[workday.CHECKIN_SOURCE],
				first[workday.CHECKIN_LOCATION_VALID],
				first.custom_vet_distance_m,
			),
			("lark", 1, 12),
		)
		self.assertEqual(rows["recP2"].log_type, "OUT")
		self.assertEqual(
			rows["recP3"].employee, self.b
		)  # by the code of the Base's formula, "tst53" is "TST053"
		self.assertEqual(rows["recP4"][workday.CHECKIN_NO_CREDIT], 1)
		self.assertEqual(
			(rows["recP5"][workday.CHECKIN_LOCATION_VALID], rows["recP5"].custom_vet_distance_m), (0, 950)
		)
		self.assertTrue(all(not (row.latitude or row.longitude or row.geolocation) for row in rows.values()))
		# Two punches of one second are ranked by creation: the Check-ID of the Base is its microseconds.
		self.assertEqual(first.creation, first.time.replace(microsecond=11))

	def test_a_second_run_changes_nothing_and_a_changed_row_is_updated(self):
		self.run_import(PUNCHES)
		again = self.run_import(PUNCHES)
		self.assertEqual(
			(again["punches"]["created"], again["punches"]["updated"], again["punches"]["unchanged"]),
			(0, 0, 5),
		)
		ticked = [dict(row) for row in PUNCHES]
		ticked[0] = punch_row("recP1", "2026-12-03 07:25:40", seq=11, **{"4M_Không tính công": True})
		report = self.run_import(ticked)
		self.assertEqual((report["punches"]["updated"], report["punches"]["unchanged"]), (1, 4))
		self.assertEqual(
			frappe.db.get_value(CHECKIN, {KEY: f"{F.ATTENDANCE}:recP1"}, workday.CHECKIN_NO_CREDIT), 1
		)

	def test_a_punch_gone_from_a_dumped_month_is_deleted_and_one_of_another_month_is_listed(self):
		self.run_import(PUNCHES, wanted=("2026-11", "2026-12"))
		self.assertEqual(len(self.stored()), 6)
		kept = [row for row in PUNCHES if row["record_id"] not in ("recP2", "recP6")]
		report = self.run_import(kept, wanted=("2026-12",))
		self.assertEqual((report["punches"]["deleted"], report["deleted"]), (1, ["recP2"]))
		self.assertEqual(report["missing_from_dump"], ["recP6"])
		self.assertEqual(len(self.stored()), 5)

	def test_a_run_that_would_delete_too_many_punches_lists_them_instead(self):
		self.run_import(PUNCHES)
		with patch.object(lark_2026, "DELETE_FLOOR", 0):
			report = self.run_import(PUNCHES[:1] + PUNCHES[5:6])
		self.assertEqual((report["punches"]["deleted"], report["deletion_refused"]), (0, 4))
		self.assertEqual(report["missing_from_dump"], ["recP2", "recP3", "recP4", "recP5"])
		self.assertEqual(len(self.stored()), 5)

	def test_a_month_the_dump_lacks_or_that_is_locked_is_refused(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			self.run_import(PUNCHES, wanted=("2026-10",))
		self.assertIn("holds no punch of 2026-10", str(caught.exception))
		self.run_import(PUNCHES)
		frappe.db.set_value(workday.DOCTYPE, {"employee": self.a, "month": "2026-12"}, "locked", 1)
		with self.assertRaises(frappe.ValidationError) as caught:
			self.run_import(PUNCHES)
		self.assertIn("2026-12 are locked", str(caught.exception))

	def test_the_run_is_refused_without_the_site_name_and_for_a_month_of_another_year(self):
		with self.assertRaises(frappe.ValidationError):
			lark_2026.run(self.dump(PUNCHES), ["2026-12"], apply=1, confirm="another.site")
		self.assertEqual(self.stored(), [])
		for months in (["2027-01"], [], "2026-12", ["2026-13"]):
			with self.assertRaises(ValueError):
				lark_2026.run(self.dump(PUNCHES), months)

	def test_the_engine_counts_the_imported_punches_and_keeps_the_total_of_the_base_beside_it(self):
		month = month_row("recM1", "2026-12", REC_A, 5.5)
		report = self.run_import(PUNCHES, [month, month_row("recM2", "2026-12", REC_GONE, 3)])
		self.assertEqual(report["recompute"]["2026-12"]["blocked"], 0)
		self.assertEqual(report["workdays"], {"set": 1})
		self.assertEqual(report["workdays_skipped"], {"unknown_employee": ["recM2"]})
		record = frappe.get_doc(workday.DOCTYPE, {"employee": self.a, "month": "2026-12"})
		self.assertEqual((record.lark, record.lark_total), ("compare", 5.5))
		self.assertGreater(record.punch_total, 0)
		self.assertFalse(record.locked)
		other = frappe.get_doc(workday.DOCTYPE, {"employee": self.b, "month": "2026-12"})
		self.assertFalse(other.lark)
		difference = lark_2026.difference(["2026-12"])["2026-12"]
		self.assertEqual(difference["compared"], 1)
		self.assertIn(self.b, difference["no_lark_total"])
		self.assertEqual(self.a in difference["different"], record.month_total != 5.5)
		again = self.run_import(PUNCHES, [month])
		self.assertEqual(again["workdays"], {"unchanged": 1})

	def test_a_month_without_punches_is_the_total_of_the_base_locked_and_recompute_leaves_it(self):
		rows = [month_row("recM3", "2026-07", REC_A, 21.5, 1), month_row("recM4", "2026-07", REC_A, 20)]
		first = self.run_import(PUNCHES, rows[:1], wanted=("2026-07",))
		self.assertEqual(first["workdays"], {"created": 1})
		record = frappe.get_doc(workday.DOCTYPE, {"employee": self.a, "month": "2026-07"})
		self.assertEqual(
			(record.lark, record.locked, record.month_total, record.holiday_credit, record.day_total),
			("copy", 1, 21.5, 1, 20.5),
		)
		self.assertEqual(record.days, [])
		self.assertEqual(
			self.run_import(PUNCHES, rows[:1], wanted=("2026-07",))["workdays"], {"unchanged": 1}
		)
		# The same employee-month twice in the Base has no single total: nothing is changed.
		twice = self.run_import(PUNCHES, rows, wanted=("2026-07",))
		self.assertEqual(twice["workdays_skipped"], {"month_row_repeated": ["recM3", "recM4"]})
		# Neither a recompute that ignores the lock nor the nightly job touches it.
		workday._recompute("2026-07")
		with self.assertRaises(frappe.ValidationError):
			workday.recompute("2026-07")
		queued = []
		with (
			patch.object(workday, "nowdate", return_value="2026-08-10"),
			patch.object(workday, "enqueue_recompute", queued.append),
		):
			workday.nightly()
		self.assertEqual(queued, ["2026-08"])
		after = frappe.get_doc(workday.DOCTYPE, record.name)
		self.assertEqual((after.month_total, after.lark, after.locked), (21.5, "copy", 1))
		# The Base corrects the month: the copy follows, still locked.
		fixed = [month_row("recM3", "2026-07", REC_A, 22, 1)]
		self.assertEqual(self.run_import(PUNCHES, fixed, wanted=("2026-07",))["workdays"], {"updated": 1})
		after = frappe.get_doc(workday.DOCTYPE, record.name)
		self.assertEqual((after.month_total, after.locked), (22, 1))

	def test_a_code_that_names_none_or_several_employees_falls_back_to_the_lark_user(self):
		other = make_employee("Lark Att C")
		frappe.db.set_value("Employee", other, "employee_number", "TST0053")  # the same code as TST053
		punches = [
			punch_row("recQ1", "2026-12-07 07:20:00", employee=None, code="TST053", user="ou_att_b", seq=21),
			punch_row("recQ2", "2026-12-07 11:40:00", employee=None, code="ZZZ9", user="ou_att_b", seq=22),
			punch_row("recQ3", "2026-12-08 07:20:00", employee=None, code="TST053", seq=23),
			punch_row(
				"recQ4", "2026-12-08 11:40:00", employee=None, code="tst0053", user="ou_unknown", seq=24
			),
			# The code names D alone, the Lark user B alone: the Base and ERP disagree, so nobody is guessed.
			punch_row("recQ5", "2026-12-09 07:20:00", employee=None, code="tst77", user="ou_att_b", seq=25),
		]
		frappe.db.set_value("Employee", make_employee("Lark Att D"), "employee_number", "TST077")
		report = self.run_import(punches)
		self.assertEqual(report["punches"]["created"], 2)
		self.assertEqual(
			report["skipped"], {"no_employee": ["recQ3", "recQ4"], "code_user_conflict": ["recQ5"]}
		)
		self.assertEqual({row.employee for row in self.stored()}, {self.b})

	def test_a_punch_moved_to_another_month_waits_until_both_months_are_asked_for(self):
		self.run_import(PUNCHES, wanted=("2026-11", "2026-12"))
		moved = [dict(row) for row in PUNCHES]
		moved[5] = punch_row("recP6", "2026-12-06 07:25:00", seq=16)
		moved.append(punch_row("recP7", "2026-11-06 07:25:00", seq=20))  # the dump still holds November
		report = self.run_import(moved)
		self.assertEqual(report["skipped"]["moved_from_other_month"], ["recP6"])
		self.assertEqual(frappe.db.get_value(CHECKIN, {KEY: f"{F.ATTENDANCE}:recP6"}, "time").month, 11)
		report = self.run_import(moved, wanted=("2026-11", "2026-12"))
		self.assertEqual(report["punches"]["updated"], 1)
		self.assertEqual(frappe.db.get_value(CHECKIN, {KEY: f"{F.ATTENDANCE}:recP6"}, "time").month, 12)

	def test_a_save_cannot_set_the_lark_total_of_a_month_or_clear_the_no_credit_tick_of_a_punch(self):
		self.run_import(PUNCHES, [month_row("recM7", "2026-12", REC_A, 5)])
		record = frappe.get_doc(workday.DOCTYPE, {"employee": self.a, "month": "2026-12"})
		for change in ({"lark": "copy"}, {"lark_total": 9}):
			record.update(change)
			with self.assertRaises(frappe.ValidationError):
				record.save()
			record.reload()
		punch = frappe.get_doc(CHECKIN, {KEY: f"{F.ATTENDANCE}:recP4"})
		for change in ({workday.CHECKIN_NO_CREDIT: 0}, {KEY: f"{F.ATTENDANCE}:recOther"}):
			punch.update(change)
			with self.assertRaises(frappe.PermissionError):
				punch.save()
			punch.reload()

	def test_the_import_sends_no_notification_todo_share_or_email(self):
		before = {doctype: frappe.db.count(doctype) for doctype in NOTICES}
		rows = [month_row("recM5", "2026-07", REC_A, 21), month_row("recM6", "2026-12", REC_A, 5)]
		self.run_import(PUNCHES, rows, wanted=("2026-07", "2026-12"))
		self.assertEqual({doctype: frappe.db.count(doctype) for doctype in NOTICES}, before)

	def test_an_employee_reads_no_imported_punch_of_a_colleague(self):
		self.run_import(PUNCHES)
		own = frappe.db.get_value(CHECKIN, {KEY: f"{F.ATTENDANCE}:recP1"})
		colleague = frappe.db.get_value(CHECKIN, {KEY: f"{F.ATTENDANCE}:recP3"})
		self.assertTrue(frappe.has_permission(CHECKIN, "read", doc=colleague, user="Administrator"))
		self.assertFalse(frappe.has_permission(CHECKIN, "read", doc=colleague, user=self.own_user))
		self.assertTrue(frappe.has_permission(CHECKIN, "read", doc=own, user=self.own_user))
