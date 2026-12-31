"""The derived ledger rows of annual leave (`leave_ledger`) on made-up employees: no real person or record. Each test is
rolled back to a savepoint."""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, getdate
from hrms.hr.doctype.leave_application.leave_application import get_holidays, get_leave_balance_on

from vet_hrm import leave_ledger, leave_opening, leave_payout, portal
from vet_hrm.requests import approval, rules, self_service
from vet_hrm.requests import leave_types as masters
from vet_hrm.requests.guards import NoAnnualLeave, refuse_annual_leave
from vet_hrm.requests.rules import ANNUAL_LEAVE
from vet_hrm.tests import fake_requests as fake

YEAR_END = "2027-12-31"


class TestLeaveLedger(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()
		masters.install()
		cls.failing = fake.make_employee("Ledger Failing", date_of_joining="2020-01-01")
		cls.employee = fake.make_employee("Ledger One", date_of_joining="2020-01-01")

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("leave_ledger_test")
		self.addCleanup(frappe.db.rollback, save_point="leave_ledger_test")

	def allocate(self, days: float, employee: str | None = None) -> str:
		return (
			frappe.get_doc(
				{
					"doctype": "Leave Allocation",
					"employee": employee or self.employee,
					"leave_type": ANNUAL_LEAVE,
					"from_date": "2027-01-01",
					"to_date": YEAR_END,
					"new_leaves_allocated": days,
					"docstatus": 1,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def balance(self) -> float:
		return flt(get_leave_balance_on(self.employee, ANNUAL_LEAVE, YEAR_END))

	def request(self, day: str, status: str = rules.APPROVED, kind: str = "Đi trễ", annual: int = 1) -> str:
		"""A request of the employee, decided as the approval actions would (the controller hook then syncs)."""
		doc = frappe.get_doc(
			{
				"doctype": "VET HR Request",
				"employee": self.employee,
				"request_type": kind,
				"session": rules.MORNING,
				"start_at": f"{day} 07:30:00",
				"end_at": f"{day} 11:30:00",
				"uses_annual_leave": annual,
			}
		).insert(ignore_permissions=True)
		return self.decide(doc.name, status)

	def decide(self, name: str, status: str) -> str:
		doc = frappe.get_doc("VET HR Request", name)
		doc.status = status
		doc.flags[approval.DECISION_FLAG] = approval._DECISION_TOKEN
		doc.save(ignore_permissions=True)
		return name

	def late_rows(self) -> list:
		return frappe.get_all(
			"Leave Ledger Entry",
			{
				"employee": self.employee,
				"transaction_type": leave_ledger.ENCASHMENT,
				"transaction_name": ["like", f"{leave_ledger.MARK}:{leave_ledger.LATE}:%"],
				"docstatus": 1,
			},
			["name", "transaction_name", "leaves", "from_date", "to_date"],
		)

	def test_an_approved_late_or_early_request_takes_a_quarter_day_and_gives_it_back(self):
		self.allocate(10)
		first = self.request("2027-02-01")
		second = self.request("2027-02-02", kind="Về sớm")
		self.request("2027-02-03", annual=0)  # not on annual leave
		self.request("2027-02-04", status=rules.PENDING)  # not decided
		self.request("2027-02-05", status=rules.REJECTED)
		self.assertAlmostEqual(self.balance(), 9.5, places=3)
		self.assertEqual(
			sorted(row.transaction_name for row in self.late_rows()),
			sorted(f"{leave_ledger.MARK}:{leave_ledger.LATE}:{name}" for name in (first, second)),
		)
		# A second run changes nothing: the same rows, the same balance.
		before = {
			row.transaction_name for row in frappe.get_all("Leave Ledger Entry", {"employee": self.employee})
		}
		self.assertEqual(leave_ledger.sync(self.employee), [])
		self.assertEqual(
			{
				row.transaction_name
				for row in frappe.get_all("Leave Ledger Entry", {"employee": self.employee})
			},
			before,
		)
		self.decide(first, rules.CANCELLED)  # withdrawn: the quarter day comes back
		self.assertAlmostEqual(self.balance(), 9.75, places=3)
		self.decide(second, rules.REJECTED)
		self.assertAlmostEqual(self.balance(), 10.0, places=3)
		self.assertEqual(self.late_rows(), [])

	def test_the_nightly_run_repairs_the_rows_and_one_failing_employee_does_not_stop_the_others(self):
		self.allocate(12)
		self.request("2027-02-03")
		self.assertLess(self.failing, self.employee)  # the run goes by id: the failing one comes first
		self.allocate(12, self.failing)
		frappe.db.delete(
			"Leave Ledger Entry", {"name": self.late_rows()[0].name}
		)  # as a crash would leave it
		self.assertEqual(self.late_rows(), [])
		sync = leave_ledger.sync

		def fail_for_one(employee, *args, **kwargs):
			if employee == self.failing:
				raise frappe.ValidationError("made up")
			return sync(employee, *args, **kwargs)

		with patch.object(leave_ledger, "sync", fail_for_one), patch("frappe.log_error") as log:
			leave_ledger.sync_all()
		self.assertEqual([row.leaves for row in self.late_rows()], [-0.25])
		self.assertEqual([call.kwargs["reference_name"] for call in log.call_args_list], [self.failing])

	def test_a_request_of_2026_is_left_to_the_lark_import(self):
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"new_leaves_allocated": 10,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		self.allocate(10)
		self.request("2026-12-30")
		self.assertEqual(self.late_rows(), [])

	def test_the_quarter_days_never_take_the_balance_below_zero_and_the_short_ones_are_listed(self):
		self.allocate(0.5)
		requests = [self.request(day) for day in ("2027-02-01", "2027-02-02", "2027-02-03")]
		self.assertAlmostEqual(self.balance(), 0.0, places=3)
		self.assertEqual(len(self.late_rows()), 2)
		self.assertEqual(leave_ledger.sync(self.employee), [requests[2]])  # the latest one is short
		# A day more of balance: the next run takes the third one too.
		allocation = frappe.get_doc("Leave Allocation", {"employee": self.employee, "docstatus": 1})
		allocation.new_leaves_allocated = 1
		allocation.save(ignore_permissions=True, ignore_version=True)
		self.assertEqual(leave_ledger.sync(self.employee), [])
		self.assertEqual(len(self.late_rows()), 3)
		self.assertAlmostEqual(self.balance(), 0.25, places=3)

	def negative_rows(self) -> list[float]:
		row = {"employee": self.employee, "transaction_name": "VETHRM:NEG::2027", "docstatus": 1}
		return frappe.get_all("Leave Ledger Entry", row, pluck="leaves")

	def test_a_negative_balance_carried_in_stays_and_lets_no_quarter_day_through(self):
		self.allocate(1)
		leave_ledger.set_negative(self.employee, 2027, 3)
		leave_ledger.set_negative(self.employee, 2027, 3)  # the same again writes nothing new
		self.assertEqual(self.negative_rows(), [-3.0])
		self.assertAlmostEqual(self.balance(), -2.0, places=3)
		request = self.request("2027-02-01")
		self.assertEqual(self.late_rows(), [])
		self.assertEqual(leave_ledger.sync(self.employee), [request])
		leave_ledger.set_negative(self.employee, 2027, 0)  # no longer below zero: the row goes
		self.assertEqual(self.negative_rows(), [])
		self.assertAlmostEqual(self.balance(), 1.0, places=3)

	def test_every_saturday_of_a_range_but_the_half_day_gives_half_a_day_back(self):
		self.allocate(20)
		# 2027-02-01 (Monday) to 2027-02-14 (Sunday): Saturdays 6 and 13; filing names the 6th as the half day.
		leave = frappe._dict(
			employee=self.employee,
			from_date=date(2027, 2, 1),
			to_date=date(2027, 2, 14),
			half_day=1,
			half_day_date=date(2027, 2, 6),
		)
		self.assertEqual(leave_ledger.leave_credit(leave), 0.5)
		leave.half_day_date = date(2027, 2, 2)  # a half day on a weekday: both Saturdays are whole in hrms
		self.assertEqual(leave_ledger.leave_credit(leave), 1.0)

	def test_a_posted_leave_gets_its_credit_and_loses_it_when_cancelled(self):
		allocation = self.allocate(20)
		days = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2027-02-01",
				"to_date": "2027-02-14",
				"half_day": 1,
				"half_day_date": "2027-02-06",
				"custom_request_type": rules.OVER_3_DAYS,
				"custom_session": rules.MORNING,
				"company": fake.COMPANY,
				"status": "Approved",
			}
		).insert(ignore_permissions=True)
		# Posted straight to the database: the approval chain and the ledger of hrms are not what is tested here.
		frappe.db.set_value("Leave Application", days.name, {"docstatus": 1, "status": "Approved"})
		leave_ledger.sync(self.employee)
		key = f"{leave_ledger.MARK}:{leave_ledger.SATURDAY}:{days.name}:{allocation}"
		row = frappe.db.get_value(
			"Leave Ledger Entry",
			{"transaction_name": key, "docstatus": 1},
			["leaves", "from_date"],
			as_dict=True,
		)
		self.assertEqual(flt(row.leaves), 0.5)  # the 13th
		leave_ledger.sync(self.employee)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 1)
		frappe.db.set_value("Leave Application", days.name, "docstatus", 2)
		leave_ledger.sync(self.employee)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 0)

	def test_a_leave_over_the_year_end_takes_each_year_its_own_days(self):
		"""hrms posts the leave in one part a year and counts a part of one day as half a day once a half day is named."""
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2026-01-01",
				"to_date": "2026-12-31",
				"new_leaves_allocated": 10,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		self.allocate(10)
		kind = frappe.get_cached_doc("VET Request Type", rules.OVER_3_DAYS)

		def works(day: str) -> int:
			return 1 - int(get_holidays(self.employee, day, day))

		for start, end, old_year, new_year in (
			# Thursday to Saturday: one day of 2026, then 1 January and the Saturday morning.
			("2026-12-31", "2027-01-02", 1, works("2027-01-01") + 0.5),
			# Saturday to Friday: the Saturday morning, Sunday and four days of 2026, then 1 January alone.
			("2026-12-26", "2027-01-01", 0.5 + works("2026-12-27") + 4, works("2027-01-01")),
		):
			with self.subTest(start=start):
				frappe.db.savepoint("one_leave")
				leave = self_service._leave(
					kind, self.employee, f"{start} 00:00:00", f"{end} 23:59:59", None, None, True
				)
				leave.insert(ignore_permissions=True)
				# The approval chain is not what is tested here: the leave is posted, then hrms writes its ledger.
				leave.db_set({"docstatus": 1, "status": "Approved"})
				leave.create_leave_ledger_entry()
				leave_ledger.sync(self.employee)
				left = flt(get_leave_balance_on(self.employee, ANNUAL_LEAVE, "2026-12-31"))
				self.assertAlmostEqual(10 - left, old_year, places=3)
				self.assertAlmostEqual(10 - self.balance(), new_year, places=3)
				frappe.db.rollback(save_point="one_leave")

	def test_the_leave_page_shows_the_pending_days_the_ledger_will_take(self):
		self.allocate(10)
		leave = self_service._leave(
			frappe.get_cached_doc("VET Request Type", rules.OVER_3_DAYS),
			self.employee,
			"2027-02-01 00:00:00",
			"2027-02-14 23:59:59",
			None,
			None,
			True,
		).insert(ignore_permissions=True)  # two Saturdays, one of them named as the half day
		shown = portal._leave(self.employee, 2027)["balance"]["pending"]
		self.assertEqual(shown, leave.total_leave_days - 0.5)

	def test_the_parts_of_the_leave_page_add_up_to_what_is_left(self):
		self.allocate(10)
		self.assertEqual(portal._leave(self.employee, 2027)["balance"]["adjusted"], 0)
		for days in (-1.25, 0.5):
			with self.subTest(days=days):
				frappe.db.savepoint("one_adjustment")
				leave_ledger._insert(self.employee, f"test:ADJ:{days}", days, "2027-01-01", YEAR_END)
				balance = portal._leave(self.employee, 2027)["balance"]
				self.assertEqual(balance["adjusted"], days)
				parts = balance["carried"] + balance["seniority"] + balance["accrued"] + balance["adjusted"]
				self.assertAlmostEqual(
					parts - balance["expired"] - balance["used"], balance["left"], places=3
				)
				frappe.db.rollback(save_point="one_adjustment")

	def test_only_annual_leave_goes_without_its_saturday_over_the_year_end(self):
		"""The ledger gives no other type its Saturdays back, and hrms does not split one that has no allocation."""
		for kind, half_day in (
			(rules.OVER_3_DAYS, None),
			("Nghỉ việc riêng có hưởng lương", date(2027, 1, 2)),
		):
			with self.subTest(kind=kind):
				leave = self_service._leave(
					frappe.get_cached_doc("VET Request Type", kind),
					self.employee,
					"2026-12-31 00:00:00",
					"2027-01-02 23:59:59",
					None,
					None,
					True,
				)
				self.assertEqual(leave.half_day_date and getdate(leave.half_day_date), half_day)

	def test_a_row_carries_the_company_of_the_employee_and_a_duplicate_of_a_key_is_removed(self):
		self.allocate(10)
		request = self.request("2027-02-01")
		key = f"{leave_ledger.MARK}:{leave_ledger.LATE}:{request}"
		row = frappe.get_doc("Leave Ledger Entry", {"transaction_name": key})
		self.assertEqual(row.company, fake.COMPANY)
		twin = frappe.copy_doc(row)  # what two runs at once would leave
		twin.flags.ignore_links = True
		twin.docstatus = 1
		twin.insert(ignore_permissions=True)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 2)
		leave_ledger.sync(self.employee)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 1)
		self.assertAlmostEqual(self.balance(), 9.75, places=3)

	def carried(self, carry: float, new: float) -> str:
		"""An allocation of 2027 that carries `carry` days in until 31 March, as the opening makes it."""
		if changes := leave_opening._leave_type_changes(2027):
			frappe.get_doc("Leave Type", ANNUAL_LEAVE).update(changes).save(ignore_permissions=True)
		period = leave_opening._period(fake.COMPANY, "2027-01-01", YEAR_END) or leave_opening._make_period(
			fake.COMPANY, "2027-01-01", YEAR_END
		)
		row = {
			"employee": self.employee,
			"from_date": "2027-01-01",
			"to_date": YEAR_END,
			"seniority": new,
			"carry": carry,
		}
		leave_opening._create(row, period, "Test opening")
		return frappe.db.get_value("Leave Allocation", {"employee": self.employee, "docstatus": 1})

	def balance_after_expiry(self) -> float:
		"""The balance on the last day of the year as hrms reports it once 31 March has passed."""
		return flt(get_leave_balance_on(self.employee, ANNUAL_LEAVE, YEAR_END, to_date=YEAR_END))

	def test_the_parts_of_the_leave_page_add_up_once_the_carried_days_have_expired(self):
		self.carried(2, 10)
		with patch("vet_hrm.leave_ledger.nowdate", return_value="2027-04-10"):
			self.request("2027-04-01")  # a quarter day: used, not an adjustment
		leave_ledger._insert(self.employee, "test:ADJ:1", -1.25, "2027-01-01", YEAR_END)
		# The page shows the present year as of today and any other year as of its last day: both are 31 December here.
		for today in ("2026-12-20 09:00:00", "2027-12-31 09:00:00"):
			with self.subTest(today=today), self.freeze_time(today):
				answer = portal._leave(self.employee, 2027)
				balance = answer["balance"]
				kinds = [entry["kind"] for entry in answer["ledger"]]
				self.assertEqual((kinds.count("used"), kinds.count("adjustment")), (1, 1))
				self.assertEqual((balance["adjusted"], balance["used"]), (-1.25, 0.25))
				self.assertGreater(balance["expired"], 0)
				parts = balance["carried"] + balance["seniority"] + balance["accrued"] + balance["adjusted"]
				self.assertAlmostEqual(
					parts - balance["expired"] - balance["used"], balance["left"], places=3
				)

	def test_the_quarter_days_come_from_the_carried_days_first_and_31_march_is_still_inside(self):
		self.carried(1, 1)
		days = ("2027-01-05", "2027-03-31", "2027-04-01")
		with patch("vet_hrm.leave_ledger.nowdate", return_value="2027-04-10"):
			names = [self.request(day) for day in days]
			self.assertEqual(len(self.late_rows()), 3)
			# 0.25 + 0.25 inside the carry window fall on the carried days, which expire; only 1 April takes a new day.
			self.assertAlmostEqual(self.balance_after_expiry(), 0.75, places=3)
			self.decide(names[0], rules.CANCELLED)
			self.decide(names[2], rules.CANCELLED)
			self.assertAlmostEqual(self.balance_after_expiry(), 1.0, places=3)  # 31 March alone: carried
			self.decide(names[1], rules.CANCELLED)
			self.decide(names[2], rules.APPROVED)
			self.assertAlmostEqual(self.balance_after_expiry(), 0.75, places=3)  # 1 April alone: new days

	def test_the_cap_counts_the_carried_days_before_31_march_and_the_new_days_after(self):
		self.carried(0.25, 0)
		with patch("vet_hrm.leave_ledger.nowdate", return_value="2027-04-10"):
			first, second = self.request("2027-01-05"), self.request("2027-02-01")
			self.assertEqual(leave_ledger.sync(self.employee), [second])  # 0.25 of carried days, nothing new
			self.assertEqual(len(self.late_rows()), 1)
			self.assertAlmostEqual(self.balance_after_expiry(), 0.0, places=3)
			self.assertEqual(self.late_rows()[0].transaction_name.split(":")[-1], first)

	def test_a_marked_employee_covers_the_days_after_31_march_with_new_days_only(self):
		self.carried(3, 1)
		frappe.db.set_value("Employee", self.employee, "custom_no_annual_leave", 1)

		def refused(start: str, end: str) -> None:
			with self.assertRaises(NoAnnualLeave):
				refuse_annual_leave(self.employee, start, end)

		for today in ("2027-03-01", "2027-04-10"):  # filed before the carried days expire, or late
			with self.subTest(today), patch("vet_hrm.leave_ledger.nowdate", return_value=today):
				refuse_annual_leave(self.employee, "2027-03-29", "2027-03-31")  # inside the window
				refuse_annual_leave(
					self.employee, "2027-03-29", "2027-04-01"
				)  # 3 carried days and the new one
				refused("2027-03-31", "2027-04-02")  # 3 of the 4 days left, but 2 of them after 31 March
				refused("2027-03-26", "2027-04-01")  # one day after 31 March, but more than 4 in all
				refused("2027-04-01", "2027-04-02")
		self.request("2027-04-01")  # a quarter of the new day
		refused("2027-03-30", "2027-04-01")

	def post_leave_over_two_saturdays(self) -> str:
		leave = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": self.employee,
				"leave_type": ANNUAL_LEAVE,
				"from_date": "2027-02-01",
				"to_date": "2027-02-14",
				"half_day": 1,
				"half_day_date": "2027-02-06",
				"custom_request_type": rules.OVER_3_DAYS,
				"custom_session": rules.MORNING,
				"company": fake.COMPANY,
				"status": "Approved",
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Leave Application", leave.name, {"docstatus": 1, "status": "Approved"})
		frappe.get_doc("Leave Application", leave.name).create_leave_ledger_entry()
		return leave.name

	def test_the_saturdays_given_back_for_a_later_leave_count_in_what_a_marked_employee_has_left(self):
		self.allocate(14)
		self.post_leave_over_two_saturdays()  # hrms deducts 13.5 days, half a day of the 13th comes back
		leave_ledger.sync(self.employee)
		frappe.db.set_value("Employee", self.employee, "custom_no_annual_leave", 1)
		refuse_annual_leave(self.employee, "2027-01-05", "2027-01-05")
		with self.assertRaises(NoAnnualLeave):
			refuse_annual_leave(self.employee, "2027-01-05", "2027-01-06")

	def test_leave_booked_after_the_last_day_of_work_is_still_owed(self):
		self.assertEqual(leave_payout.left_on(self.employee, "2027-01-31"), 0)  # no allocation
		self.allocate(20)
		self.post_leave_over_two_saturdays()  # 1 to 14 February, 13.5 days
		for last_day, left in (("2027-01-31", 20), ("2027-02-03", 17), ("2027-02-28", 6.5), (YEAR_END, 6.5)):
			with self.subTest(last_day=last_day):
				self.assertEqual(leave_payout.left_on(self.employee, last_day), left)

	def test_the_carried_days_are_owed_until_they_expire_and_not_lowered_by_later_leave(self):
		self.carried(5, 10)
		self.assertEqual(leave_payout.left_on(self.employee, "2027-03-31"), 15)
		self.assertEqual(leave_payout.left_on(self.employee, "2027-04-01"), 10)
		self.post_leave_over_two_saturdays()
		self.assertEqual(leave_payout.left_on(self.employee, "2027-01-31"), 15)
		self.assertEqual(leave_payout.left_on(self.employee, "2027-02-03"), 12)

	def window_row(self, kind: str, allocation: str):
		return frappe.db.get_value(
			"Leave Ledger Entry",
			{"transaction_name": f"{leave_ledger.MARK}:{kind}:{allocation}", "docstatus": 1},
			["leaves", "to_date"],
			as_dict=True,
		)

	def test_a_saturday_in_the_carry_window_gives_back_only_what_the_carried_days_did_not_cover(self):
		allocation = self.carried(1, 10)
		leave = self.post_leave_over_two_saturdays()
		with patch("vet_hrm.leave_ledger.nowdate", return_value="2027-04-10"):
			leave_ledger.sync(self.employee)
			leave_ledger.sync(self.employee)  # a second run writes nothing more
		# The leave takes more than the one carried day, so the 13th's half day falls on the new days in full.
		self.assertEqual(flt(self.window_row(leave_ledger.SATURDAY_WINDOW, allocation).leaves), 0.5)
		self.assertIsNone(self.window_row(leave_ledger.SATURDAY_CARRIED, allocation))
		self.assertEqual(
			frappe.db.count(
				"Leave Ledger Entry", {"transaction_name": ["like", f"{leave_ledger.MARK}:SAT%"]}
			),
			1,
		)
		self.assertFalse(
			frappe.db.exists("Leave Ledger Entry", {"transaction_name": ["like", f"%:SAT:{leave}:%"]})
		)
		frappe.db.set_value("Leave Application", leave, "docstatus", 2)
		with patch("vet_hrm.leave_ledger.nowdate", return_value="2027-04-10"):
			leave_ledger.sync(self.employee)
		self.assertEqual(
			frappe.db.count(
				"Leave Ledger Entry", {"transaction_name": ["like", f"{leave_ledger.MARK}:SAT%"]}
			),
			0,
		)

	def test_the_carried_part_of_a_give_back_lasts_until_the_carried_days_expire(self):
		allocation = self.carried(20, 10)
		self.post_leave_over_two_saturdays()
		leave_ledger.sync(self.employee)
		row = self.window_row(leave_ledger.SATURDAY_CARRIED, allocation)
		self.assertEqual((flt(row.leaves), str(row.to_date)), (0.5, "2027-03-31"))
		self.assertIsNone(self.window_row(leave_ledger.SATURDAY_WINDOW, allocation))

	def test_manual_used_days_are_one_encashment_line_that_hrms_counts_and_zero_removes_it(self):
		allocation = self.allocate(10)
		start = frappe.db.get_value("Leave Allocation", allocation, "from_date")
		leave_ledger.set_manual(self.employee, "tbl:recManual", 2.5, start)
		leave_ledger.set_manual(
			self.employee, "tbl:recManual", 2.5, start
		)  # the same again writes nothing new
		key = f"{leave_ledger.MARK}:{leave_ledger.MANUAL}:tbl:recManual"
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 1)
		self.assertAlmostEqual(self.balance(), 7.5, places=3)
		leave_ledger.set_manual(self.employee, "tbl:recManual", 1, start)  # HR changed the number in the Base
		self.assertAlmostEqual(self.balance(), 9.0, places=3)
		leave_ledger.sync(self.employee)  # the nightly run leaves it alone
		self.assertAlmostEqual(self.balance(), 9.0, places=3)
		leave_ledger.set_manual(self.employee, "tbl:recManual", 0, start)
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 0)
		self.assertAlmostEqual(self.balance(), 10.0, places=3)

	def test_manual_days_are_refused_on_a_day_that_no_submitted_allocation_starts_on(self):
		"""Outside an allocation hrms never counts the row; on a later day the carried days would still be paid in March."""
		key = f"{leave_ledger.MARK}:{leave_ledger.MANUAL}:tbl:recManual"

		def refused(day: str, **values) -> None:
			with self.assertRaisesRegex(frappe.ValidationError, f"starts on {day}"):
				leave_ledger.set_manual(self.employee, "tbl:recManual", 1, day, **values)
			self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 0)

		self.allocate(10, self.failing)
		refused("2027-01-01")
		allocation = self.allocate(10)
		for docstatus in (0, 2):
			frappe.db.set_value("Leave Allocation", allocation, "docstatus", docstatus)
			refused("2027-01-01")
		frappe.db.set_value("Leave Allocation", allocation, "docstatus", 1)
		refused("2026-12-31")
		refused("2028-01-01")
		refused("2027-04-01")
		refused("2027-01-01", leave_type="Leave Without Pay")
		leave_ledger.set_manual(self.employee, "tbl:recManual", 1, "2027-01-01")
		self.assertAlmostEqual(self.balance(), 9.0, places=3)
		# The days are taken back also when the allocation is gone.
		frappe.db.set_value("Leave Allocation", allocation, "docstatus", 2)
		leave_ledger.set_manual(self.employee, "tbl:recManual", 0, "2027-01-01")
		self.assertEqual(frappe.db.count("Leave Ledger Entry", {"transaction_name": key}), 0)

	def test_posted_leave_of_the_days_to_come_is_off_the_figure_of_the_person_and_of_who_decides(self):
		self.allocate(20)
		self.post_leave_over_two_saturdays()
		with patch("vet_hrm.requests.self_service.nowdate", return_value="2027-01-15"):
			left = self_service.annual_left(self.employee)
			asked = frappe._dict(
				employee=self.employee, start_at="2027-03-01 00:00:00", leave_application=None
			)
			self.assertEqual(self_service._balance_for_decider(asked), left)
		self.assertLess(left, 20)
		self.assertAlmostEqual(left, self.balance(), places=3)  # the balance at the end of the year

	def test_the_payout_days_equal_the_carried_balance_the_portal_shows_on_25_march(self):
		"""The "VET Leave Payout" report reads hrms's carry-forward row: with derived lines in the window (two quarter
		days, a leave over two Saturdays) it must give the days the portal shows left on 25 March, new days aside."""
		self.carried(20, 0)  # no new days: every day left on 25 March is a carried one
		self.post_leave_over_two_saturdays()
		with patch("vet_hrm.leave_ledger.nowdate", return_value="2027-03-25"):
			for day in ("2027-02-16", "2027-02-17"):
				self.request(day)
			leave_ledger.sync(self.employee)
			leave_ledger.sync(self.employee)  # settled: a second run changes nothing
		self.assertEqual(len(self.late_rows()), 2)
		with patch("vet_hrm.requests.self_service.nowdate", return_value="2027-03-25"):
			shown = self_service.annual_left(self.employee)
		paid = {row["employee"]: row["days"] for row in leave_payout.rows(2027)}
		self.assertGreater(shown, 0)
		self.assertAlmostEqual(paid[self.employee], shown, places=3)
		# Without the give-back the report would pay half a day less than the Base's count.
		self.assertGreater(leave_ledger.window_giveback(self.employee, "2027-01-01"), 0)


class TestLeaveLedgerTwoTransactions(IntegrationTestCase):
	"""Two database connections on one employee. The fixtures are committed so both see them, and deleted after."""

	allocate = TestLeaveLedger.allocate
	request = TestLeaveLedger.request
	decide = TestLeaveLedger.decide
	late_rows = TestLeaveLedger.late_rows

	def setUp(self):
		super().setUp()
		fake.ensure_company()
		had_department = frappe.db.exists("Department", {"department_name": fake.DEPARTMENT_NAME})
		self.made: list[str] = []
		self.jobs: list[tuple[str, dict]] = []
		enqueue = frappe.enqueue

		def hold(method, *args, **kwargs):
			if not str(method).startswith("vet_hrm.leave_ledger."):
				return enqueue(method, *args, **kwargs)
			self.jobs.append((method, kwargs))

		patched = patch("frappe.enqueue", hold)
		patched.start()
		self.addCleanup(patched.stop)
		self.addCleanup(self.delete_made, had_department)

	def person(self, first_name: str) -> str:
		self.made.append(fake.make_employee(first_name, date_of_joining="2020-01-01"))
		return self.made[-1]

	def run_jobs(self) -> None:
		"""As a worker would: each held job, then its commit."""
		queue_options = ("queue", "job_id", "deduplicate", "enqueue_after_commit")
		jobs, self.jobs = self.jobs, []
		for method, kwargs in jobs:
			frappe.get_attr(method)(**{k: v for k, v in kwargs.items() if k not in queue_options})
			frappe.db.commit()

	def delete_made(self, had_department) -> None:
		frappe.db.rollback()
		for employee in self.made:
			if requests := frappe.get_all("VET HR Request", {"employee": employee}, pluck="name"):
				frappe.db.delete("Version", {"ref_doctype": "VET HR Request", "docname": ["in", requests]})
			for doctype in ("VET HR Request", "Leave Ledger Entry", "Leave Allocation"):
				frappe.db.delete(doctype, {"employee": employee})
			frappe.delete_doc(
				"Employee", employee, force=True, ignore_permissions=True, delete_permanently=True
			)
		if not had_department:
			frappe.delete_doc(
				"Department", fake.department(), force=True, ignore_permissions=True, delete_permanently=True
			)
		frappe.db.commit()

	def test_two_approvals_at_once_take_the_only_quarter_day_once(self):
		self.employee = self.person("Ledger Two Writers")
		self.allocate(0.25)
		first, second = (self.request(day, status=rules.PENDING) for day in ("2027-02-01", "2027-02-02"))
		frappe.db.commit()
		self.jobs.clear()
		# The stale writer must be corrected also where MariaDB 11.6+ snapshot isolation is off.
		frappe.db.sql("set session innodb_snapshot_isolation = off")
		self.addCleanup(frappe.db.sql, "set session innodb_snapshot_isolation = default")
		self.assertEqual(
			self.late_rows(), []
		)  # this transaction has read, as a request has before the ledger

		with self.primary_connection(), self.secondary_connection():
			self.decide(first, rules.APPROVED)
			frappe.db.commit()
		self.decide(second, rules.APPROVED)
		frappe.db.commit()
		queued = [kwargs for _, kwargs in self.jobs]
		self.run_jobs()

		self.assertEqual(
			[row.transaction_name for row in self.late_rows()],
			[f"{leave_ledger.MARK}:{leave_ledger.LATE}:{first}"],
		)
		# A job queued before its commit could run before the other writer's rows are there.
		self.assertTrue(all(kwargs["enqueue_after_commit"] for kwargs in queued))

	def test_the_nightly_run_lets_go_of_one_employee_before_the_next(self):
		first, second = sorted(self.person(name) for name in ("Ledger Night One", "Ledger Night Two"))
		for employee in (first, second):
			self.allocate(1, employee)
		frappe.db.commit()
		sync, locked_by_another = leave_ledger.sync, []

		def probe(employee):
			if employee == second:
				with self.primary_connection(), self.secondary_connection():
					row = frappe.db.get_value("Employee", first, "name", for_update=True, skip_locked=True)
					locked_by_another.append(row is None)
					frappe.db.rollback()
			return sync(employee) if employee in (first, second) else []

		leave_ledger.nightly()
		with patch.object(leave_ledger, "sync", probe):
			self.run_jobs()

		self.assertEqual(locked_by_another, [False])

	def test_the_nightly_run_undoes_a_failing_employee_and_goes_on(self):
		failing, self.employee = sorted(
			self.person(name) for name in ("Ledger Night Bad", "Ledger Night Good")
		)
		for employee in (failing, self.employee):
			self.allocate(1, employee)
		self.request("2027-02-01")
		frappe.db.delete("Leave Ledger Entry", {"name": self.late_rows()[0].name})
		frappe.db.commit()
		self.jobs.clear()
		sync = leave_ledger.sync

		def fail_for_one(employee):
			if employee == failing:
				frappe.db.set_value("Employee", failing, "last_name", "Half written")
				raise frappe.ValidationError("made up")
			return sync(employee) if employee == self.employee else []

		leave_ledger.nightly()
		with patch.object(leave_ledger, "sync", fail_for_one), patch("frappe.log_error") as log:
			self.run_jobs()

		self.assertEqual([call.kwargs["reference_name"] for call in log.call_args_list], [failing])
		with self.primary_connection(), self.secondary_connection():
			self.assertEqual([row.leaves for row in self.late_rows()], [-0.25])
			self.assertNotEqual(frappe.db.get_value("Employee", failing, "last_name"), "Half written")
			frappe.db.rollback()

	def test_a_deadlock_reaches_the_job_runner_which_runs_the_job_again(self):
		employee = self.person("Ledger Deadlock")
		with (
			patch.object(leave_ledger, "sync", side_effect=frappe.QueryDeadlockError("made up")),
			self.assertRaises(frappe.QueryDeadlockError),
		):
			leave_ledger.resync(employee)
