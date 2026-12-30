"""What the request form asks of the server, on the made-up people of `fake_requests`: the one choice of annual leave is
stored as the type its days ask for, the preview refuses what filing refuses and says it in the same words, the days
left are those of the screen Phép năm, and the list starts with the types people file. Nothing here files a request the
test does not take back."""

from unittest import mock

import frappe
from frappe.utils import add_days, nowdate

from vet_hrm import leave_ledger, leave_opening, portal
from vet_hrm.requests import rules
from vet_hrm.requests import self_service as screens
from vet_hrm.tests.test_request_screens import HEALTH, ScreensCase
from vet_hrm.tests.test_requests import OTHER, REQUEST, REQUESTER

DAY, HALF_1, HALF_2 = rules.FULL_DAY, rules.MORNING, rules.AFTERNOON
# (first day, last day, session). January 2027: the 1st is a Friday and a holiday, the 20th a holiday of the test.
SPANS = (
	("2027-01-04", "2027-01-04", DAY),
	("2027-01-04", "2027-01-04", HALF_1),
	("2027-01-04", "2027-01-04", HALF_2),
	("2027-01-04", "2027-01-05", HALF_1),  # half a day over two days: refused
	("2027-01-04", "2027-01-06", DAY),
	("2027-01-04", "2027-01-07", DAY),
	("2027-01-08", "2027-01-09", DAY),  # Friday and Saturday
	("2027-01-08", "2027-01-11", DAY),  # over a weekend
	("2027-01-07", "2027-01-11", DAY),
	("2027-01-09", "2027-01-09", DAY),  # a Saturday alone
	("2027-01-09", "2027-01-09", HALF_1),
	("2027-01-09", "2027-01-09", HALF_2),  # its afternoon is off: refused
	("2027-01-10", "2027-01-10", DAY),  # a Sunday: refused
	("2027-01-08", "2027-01-16", DAY),  # two Saturdays
	("2027-01-01", "2027-01-01", DAY),  # a holiday: refused
	("2027-01-18", "2027-01-21", DAY),  # a holiday in the middle
	("2027-01-18", "2027-01-22", DAY),
	("2027-01-29", "2027-02-01", DAY),  # over the end of a month
	("2027-01-28", "2027-02-01", DAY),
	("2026-12-31", "2027-01-02", DAY),  # over the end of a year
	("2026-12-30", "2027-01-04", DAY),
	("2026-12-28", "2027-01-04", DAY),
)
# The same, beside a leave of Monday 11 to Wednesday 13 January that is waiting.
BESIDE = (
	("2027-01-14", "2027-01-14", HALF_1),  # runs on from it: three days and a half
	("2027-01-14", "2027-01-14", DAY),
	("2027-01-09", "2027-01-09", HALF_1),  # only a Sunday between
	("2027-01-15", "2027-01-15", HALF_1),  # a workday between: on its own
	("2027-01-15", "2027-01-18", DAY),
	("2027-01-13", "2027-01-14", DAY),  # on a day already asked for: refused
)


class TestOneChoiceOfAnnualLeave(ScreensCase):
	def setUp(self):
		super().setUp()
		# The holiday list of the company names every Sunday; that of the test only 1 January.
		for sunday in ("2027-01-03", "2027-01-10", "2027-01-17", "2027-01-24", "2027-01-31"):
			self.holiday(sunday)

	def tried(self, kind: str, start: str, end: str, session: str, annual: int):
		"""(what filing stores, None) or (None, its refusal); the filing itself is taken back."""
		frappe.db.savepoint("tried")
		try:
			name = self.as_user(
				REQUESTER,
				screens.file_request,
				kind,
				f"{start} 00:00:00",
				f"{end} 23:59:59",
				session,
				annual,
				"made-up reason",
			)["name"]
			stored = frappe.db.get_value(
				REQUEST,
				name,
				[
					"request_type",
					"session",
					"start_at",
					"end_at",
					"uses_annual_leave",
					"approval_chain",
					"status",
				],
			)
			leave = frappe.db.get_value(
				"Leave Application",
				frappe.db.get_value(REQUEST, name, "leave_application"),
				["leave_type", "from_date", "to_date", "half_day", "half_day_date", "total_leave_days"],
			)
			return (*stored, *leave), None
		except frappe.ValidationError as error:
			return None, frappe.utils.strip_html(str(error))
		finally:
			frappe.db.rollback(save_point="tried")
			frappe.clear_messages()

	def preview(self, kind: str, start: str, end: str, session: str, annual: int) -> dict | None:
		try:
			return self.as_user(
				REQUESTER,
				portal.my_request_preview,
				kind,
				f"{start} 00:00:00",
				f"{end} 23:59:59",
				session,
				annual,
			)
		except frappe.ValidationError:
			return None  # values the form does not offer
		finally:
			frappe.clear_messages()

	def check(self, spans) -> dict:
		"""Every span filed as each of the three types, then as the one choice; answers the types by span."""
		found = {}
		for annual in (1, 0):
			for span in spans:
				with self.subTest(span=span, annual=annual):
					exact = [self.tried(kind, *span, annual) for kind in rules.ANNUAL_LEAVE_TYPES]
					accepted = [stored for stored, _ in exact if stored]
					stored, refusal = self.tried(rules.ANNUAL_CHOICE, *span, annual)
					answer = self.preview(rules.ANNUAL_CHOICE, *span, annual)
					if not accepted:
						# No type takes these days: refused in the words of the type that has no limit of days.
						self.assertEqual((stored, refusal), exact[-1])
						self.assertIsNone(stored)
						if answer:
							self.assertEqual(answer["refusal"]["message"], refusal)
						found[(*span, annual)] = None
						continue
					# The first type the checks take, stored to the last field as filing that type stores it.
					self.assertEqual(stored, accepted[0])
					self.assertEqual((answer["request_type"], answer["refusal"]), (stored[0], None))
					found[(*span, annual)] = stored[0]
		return found

	def test_the_type_is_the_first_one_the_checks_take_for_the_days(self):
		self.holiday("2027-01-20")
		found = self.check(SPANS)
		half, short, long = rules.ANNUAL_LEAVE_TYPES
		# The grid reaches every answer, and says so where the calendar decides.
		self.assertEqual(set(found.values()), {half, short, long, None})
		self.assertEqual(found[("2027-01-09", "2027-01-09", DAY, 1)], half)
		self.assertEqual(found[("2027-01-08", "2027-01-11", DAY, 1)], short)
		self.assertEqual(found[("2027-01-07", "2027-01-11", DAY, 1)], long)
		self.assertEqual(found[("2027-01-18", "2027-01-21", DAY, 1)], short)
		self.assertEqual(found[("2026-12-31", "2027-01-02", DAY, 1)], short)
		self.assertIsNone(found[("2027-01-10", "2027-01-10", DAY, 1)])

	def test_the_leave_beside_it_counts_as_the_checks_count_it(self):
		self.file(
			kind=rules.SHORT_LEAVE,
			start_at="2027-01-11 00:00:00",
			end_at="2027-01-13 23:59:59",
			session=DAY,
		)
		found = self.check(BESIDE)
		half, short, long = rules.ANNUAL_LEAVE_TYPES
		self.assertEqual([found[(*span, 1)] for span in BESIDE], [long, long, long, half, short, None])

	def test_a_type_out_of_use_is_not_chosen(self):
		frappe.db.set_value("VET Request Type", rules.HALF_DAY_LEAVE, "disabled", 1)
		stored, _ = self.tried(rules.ANNUAL_CHOICE, "2027-01-04", "2027-01-04", HALF_1, 1)
		self.assertEqual(stored[0], rules.SHORT_LEAVE)

	def test_the_choice_is_no_type_of_the_list_and_is_never_stored(self):
		self.assertFalse(frappe.db.exists("VET Request Type", rules.ANNUAL_CHOICE))
		self.assertNotIn(rules.ANNUAL_CHOICE, {row["request_type"] for row in rules.REQUEST_TYPES})


class TestPreviewRefusals(ScreensCase):
	def preview(self, kind: str, start: str, end: str, session: str | None = None, annual: int = 0) -> dict:
		return self.as_user(REQUESTER, portal.my_request_preview, kind, start, end, session, annual)

	def same_as_filing(
		self, field: str, kind: str, start: str, end: str, session=None, annual: int = 0
	) -> str:
		"""The preview refuses beside `field`, in the words filing refuses with, and still counts the request."""
		answer = self.preview(kind, start, end, session, annual)
		self.assertEqual(frappe.get_message_log(), [])  # an answer, not a message for the person
		with self.assertRaises((frappe.ValidationError, frappe.PermissionError)) as refused:
			self.as_user(REQUESTER, screens.file_request, kind, start, end, session, annual)
		frappe.clear_messages()
		self.assertEqual(
			answer["refusal"], {"message": frappe.utils.strip_html(str(refused.exception)), "field": field}
		)
		self.assertIn("cong", answer)
		return answer["refusal"]["message"]

	def test_overtime_over_another_request_is_said_before_it_is_sent(self):
		evening = ("Tăng ca", "2027-01-04 18:00:00", "2027-01-04 20:00:00")
		self.assertIsNone(self.preview(*evening)["refusal"])
		self.file(kind=evening[0], start_at=evening[1], end_at=evening[2], session=None)
		message = self.same_as_filing("dates", "Tăng ca", "2027-01-04 19:00:00", "2027-01-04 21:00:00")
		self.assertIn("18:00 04/01/2027", message)
		self.assertIsNone(self.preview("Tăng ca", "2027-01-04 20:00:00", "2027-01-04 21:00:00")["refusal"])

	def test_each_refusal_names_the_field_it_is_about(self):
		self.same_as_filing(
			"session", rules.ANNUAL_CHOICE, "2027-01-09 00:00:00", "2027-01-09 23:59:59", HALF_2, 1
		)
		self.same_as_filing(
			"session", "Ra ngoài trong giờ làm việc", "2027-01-04 08:00:00", "2027-01-04 11:00:00"
		)
		self.same_as_filing("dates", rules.SHORT_LEAVE, "2027-01-04 00:00:00", "2027-01-08 23:59:59", DAY, 1)
		frappe.db.set_value("Employee", self.requester, "custom_no_annual_leave", 1)
		for kind in (rules.ANNUAL_CHOICE, "Đi trễ"):
			self.same_as_filing("annual", kind, "2027-01-04 00:00:00", "2027-01-04 23:59:59", HALF_1, 1)
			self.assertIsNone(
				self.preview(kind, "2027-01-04 00:00:00", "2027-01-04 23:59:59", HALF_1, 0)["refusal"]
			)

	def test_a_refusal_without_words_gets_a_sentence(self):
		with mock.patch.object(screens.approval, "check_send", side_effect=frappe.PermissionError):
			answer = self.preview("Tăng ca", "2027-01-04 18:00:00", "2027-01-04 20:00:00")
		self.assertEqual(
			answer["refusal"], {"message": "Đơn này chưa gửi được. Hãy báo HR.", "field": "dates"}
		)

	def test_the_preview_saves_and_sends_nothing(self):
		counted = ("Leave Application", REQUEST, "ToDo", "Notification Log", "Version", "Leave Ledger Entry")
		before = {doctype: frappe.db.count(doctype) for doctype in counted}
		for kind, session in ((rules.ANNUAL_CHOICE, DAY), ("Giải trình công", HALF_1), ("Tăng ca", None)):
			answer = self.preview(kind, "2027-01-04 07:30:00", "2027-01-04 16:30:00", session)
			self.assertIsNone(answer["refusal"], kind)
		self.assertEqual({doctype: frappe.db.count(doctype) for doctype in counted}, before)


class TestDaysLeft(ScreensCase):
	def years(self, start: str, end: str, kind: str = rules.ANNUAL_CHOICE, annual: int = 1) -> list[dict]:
		answer = self.preview(kind, start, end, DAY if kind == rules.ANNUAL_CHOICE else HALF_1, annual)
		self.assertIsNone(answer["refusal"])
		return answer["annual_years"]

	def allocate(self, days: float, year: int = 2027) -> None:
		frappe.get_doc(
			{
				"doctype": "Leave Allocation",
				"employee": self.requester,
				"leave_type": rules.ANNUAL_LEAVE,
				"from_date": f"{year}-01-01",
				"to_date": f"{year}-12-31",
				"new_leaves_allocated": days,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)

	def test_before_the_year_opens_there_is_no_figure_and_leave_is_filed_all_the_same(self):
		"""The year opens once, after the pay of December. Until then a person has no allocation, or one that holds only the
		day of five years of service: neither is their balance, and neither holds the request back."""
		waiting = {"year": 2027, "asked": 3.0, "opening": True, "left": None, "pending": 0.0}
		self.assertEqual(self.years("2027-01-04", "2027-01-06"), [waiting])
		self.allocate(1)
		self.assertEqual(self.years("2027-01-04", "2027-01-06"), [waiting])
		name = self.file(
			kind=rules.ANNUAL_CHOICE,
			start_at="2027-01-04 00:00:00",
			end_at="2027-01-06 23:59:59",
			session=rules.FULL_DAY,
			uses_annual_leave=1,
		)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.PENDING)

	def test_once_the_year_is_open_the_figures_are_those_of_the_leave_screen(self):
		self.allocate(7)
		leave_ledger.set_opened(self.requester, 2027)
		self.file(
			kind=rules.ANNUAL_CHOICE,
			start_at="2027-01-11 00:00:00",
			end_at="2027-01-12 23:59:59",
			session=rules.FULL_DAY,
			uses_annual_leave=1,
		)
		[year] = self.years("2027-01-04", "2027-01-06")
		shown = self.as_user(REQUESTER, portal.my_leave, 2027)["balance"]
		self.assertEqual((year["opening"], year["left"], year["pending"]), (False, 7.0, 2.0))
		self.assertEqual((year["left"], year["pending"]), (shown["left"], shown["pending"]))
		# A late arrival that may take annual leave says what is left too, before the switch is turned on.
		[late] = self.years("2027-01-04", "2027-01-04", "Đi trễ", annual=0)
		self.assertEqual((late["asked"], late["left"]), (0.0, 7.0))

	def test_a_person_without_days_in_an_open_year_is_told_so_and_not_that_it_waits(self):
		leave_ledger.set_opened(self.other, 2027)
		[year] = self.years("2027-01-04", "2027-01-06")
		self.assertEqual((year["opening"], year["left"]), (False, None))

	def test_a_leave_over_the_year_end_asks_each_year_for_its_own_days(self):
		self.allocate(4, 2026)
		old, new = self.years("2026-12-30", "2027-01-05")
		self.assertEqual((old["year"], old["asked"], old["opening"], old["left"]), (2026, 2.0, False, 4.0))
		self.assertEqual((new["year"], new["opening"], new["left"]), (2027, True, None))
		self.assertEqual(old["asked"] + new["asked"], 4.5)  # the holiday takes none, the Saturday half a day

	def test_a_waiting_leave_over_the_year_end_shows_each_year_only_its_own_days(self):
		self.allocate(4, 2026)
		self.allocate(7)
		# the year is open, and this person's 2026 is not settled yet
		leave_ledger.set_opened(self.other, 2027)
		name = self.file(
			kind=rules.ANNUAL_CHOICE,
			start_at="2026-12-30 00:00:00",
			end_at="2027-01-02 23:59:59",  # no Sunday: the holiday list of the tests names none
			session=rules.FULL_DAY,
			uses_annual_leave=1,
		)

		def waiting() -> tuple[list[float], list[float]]:
			screen = [self.as_user(REQUESTER, portal.my_leave, y)["balance"]["pending"] for y in (2026, 2027)]
			return screen, [self.years(day, day)[0]["pending"] for day in ("2026-12-29", "2027-01-11")]

		self.assertEqual(waiting(), ([2.0, 0.5], [2.0, 0.5]))
		# approved and not posted by HR yet: the form takes it off the days left, the screen still shows it open
		frappe.db.set_value(REQUEST, name, "status", rules.APPROVED)
		self.assertEqual(waiting(), ([2.0, 0.5], [0.0, 0.0]))

	def test_the_days_left_are_those_of_the_first_day_of_the_request(self):
		"""Carried days end on 31 March: a request for May is told what is left then, as its approver is, while the leave
		screen goes on showing today."""
		kind = frappe.get_doc("Leave Type", rules.ANNUAL_LEAVE)
		kind.update(leave_opening._leave_type_changes(2027)).save(ignore_permissions=True)
		row = {"employee": self.requester, "from_date": "2027-01-01", "to_date": "2027-12-31"}
		leave_opening._create(row | {"seniority": 5, "carry": 5}, None, "made up")
		leave_ledger.set_opened(self.requester, 2027)
		with mock.patch.object(portal, "nowdate", return_value="2027-02-01"):
			[may] = self.years("2027-05-10", "2027-05-13")
			[march] = self.years("2027-03-29", "2027-03-29")
			shown = self.as_user(REQUESTER, portal.my_leave)["balance"]
		self.assertEqual((may["asked"], may["left"], may["pending"]), (4.0, 5.0, 0.0))
		self.assertEqual((march["left"], shown["left"]), (10.0, 10.0))
		name = self.file(
			kind=rules.ANNUAL_CHOICE,
			start_at="2027-05-10 00:00:00",
			end_at="2027-05-13 23:59:59",
			session=rules.FULL_DAY,
			uses_annual_leave=1,
		)
		self.assertEqual(screens._balance_for_decider(frappe.get_doc(REQUEST, name)), may["left"])
		[next_one] = self.years("2027-05-17", "2027-05-17")
		self.assertEqual((next_one["left"], next_one["pending"]), (5.0, 4.0))
		# approved, and not posted by HR yet: gone for the approver of the next request, and here too
		frappe.db.set_value(REQUEST, name, "status", rules.APPROVED)
		[next_one] = self.years("2027-05-17", "2027-05-17")
		self.assertEqual((next_one["left"], next_one["pending"]), (1.0, 0.0))
		after = self.file(
			kind=rules.ANNUAL_CHOICE,
			start_at="2027-05-17 00:00:00",
			end_at="2027-05-17 23:59:59",
			session=rules.FULL_DAY,
			uses_annual_leave=1,
		)
		self.assertEqual(screens._balance_for_decider(frappe.get_doc(REQUEST, after)), next_one["left"])

	def test_annual_leave_of_a_closed_year_is_refused_before_it_is_sent(self):
		self.allocate(3, 2026)
		self.allocate(1)
		leave_ledger.set_opened(self.requester, 2027)
		message = frappe._(
			"The annual leave of {0} is closed, so a request takes no day of it any more. Turn off the annual leave "
			"switch or ask HR."
		).format(2026)
		refused = {"message": message, "field": "annual"}
		for kind, start, end, session in (
			(rules.ANNUAL_CHOICE, "2026-12-29", "2026-12-29", DAY),
			(rules.ANNUAL_CHOICE, "2026-12-31", "2027-01-02", DAY),
			("Đi trễ", "2026-12-29", "2026-12-29", HALF_1),
		):
			with self.subTest(kind=kind, start=start):
				answer = self.preview(kind, start, end, session, 1)
				self.assertEqual(answer["refusal"], refused)
				self.assertNotIn(2026, [year["year"] for year in answer["annual_years"]])
				self.assertIsNone(self.preview(kind, start, end, session, 0)["refusal"])
		[new] = self.years("2027-01-04", "2027-01-04")
		self.assertEqual((new["year"], new["left"]), (2027, 1.0))

	def preview(self, kind: str, start: str, end: str, session: str, annual: int) -> dict:
		return self.as_user(
			REQUESTER,
			portal.my_request_preview,
			kind,
			f"{start} 00:00:00",
			f"{end} 23:59:59",
			session,
			annual,
		)


class TestTypeList(ScreensCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(REQUEST)  # the test site may hold requests of an earlier class

	def filed(self, kind: str, *people: str, status: str = rules.PENDING) -> None:
		"""One request of `kind` for each of `people`, as the list counts them: written past the checks of filing."""
		soon = add_days(nowdate(), 30)
		for person in people:
			request = self.request(start_at=f"{soon} 07:30:00", end_at=f"{soon} 11:30:00")
			values = {"employee": person, "request_type": kind, "status": status}
			frappe.db.set_value(REQUEST, request.name, values)

	def common(self) -> list[str]:
		return self.as_user(OTHER, screens.request_types)["common"]

	def test_the_company_types_come_most_filed_first(self):
		three = (self.requester, self.manager, self.hr)
		self.filed("Đi trễ", *three, *three[:2])
		self.filed("Giải trình công", *three, *three)
		answer = self.as_user(OTHER, screens.request_types)
		self.assertEqual((answer["recent"], answer["common"]), ([], ["Giải trình công", "Đi trễ"]))

	def test_what_few_people_filed_is_not_shown(self):
		three = (self.requester, self.manager, self.hr)
		self.filed("Đi trễ", *three[:2], *three[:2], *three[:2])  # six requests of two people
		self.filed("Về sớm", *three, self.requester)  # four requests of three people
		self.assertEqual(self.common(), [])
		self.filed("Về sớm", self.requester)
		self.assertEqual(self.common(), ["Về sớm"])

	def test_a_request_never_sent_or_taken_back_does_not_count(self):
		three = (self.requester, self.manager, self.hr)
		self.filed("Đi trễ", *three, self.requester)
		for status in (rules.DRAFT, rules.CANCELLED):
			self.filed("Đi trễ", *three, status=status)
		self.assertEqual(self.common(), [])

	def test_leaving_the_company_and_health_are_never_shown(self):
		three = (self.requester, self.manager, self.hr)
		health = frappe.get_all("VET Request Type", filters={"is_health": 1}, pluck="name")
		self.assertIn(HEALTH, health)
		for kind in ("Nghỉ việc", "Tạm hoãn Hợp đồng lao động", *health):
			self.assertTrue(frappe.db.exists("VET Request Type", kind))
			self.filed(kind, *three, *three)
		self.assertEqual(self.common(), [])
