"""Two people who file, decide, cancel or post something of the same employee at the same moment, each on a database
connection of its own (`approval.take_turn`). They commit for real, so the class makes its own people and removes them.

`meet` is where two calls that only lock their own record would both stand before each asks for what the other holds: the
database then ends one of them. With the turn taken first, one call waits outside instead and `meet` times out alone."""

import threading
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request

from vet_hrm import leave_ledger
from vet_hrm.requests import approval, rules, self_service
from vet_hrm.requests import leave_types as masters
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_requests import HR, MANAGER, REQUEST

LEAVE = "Leave Application"
MEET_SECONDS = 1.5
# Off on production (`infra/host/mariadb.cnf` of erp), on by default since MariaDB 11.6.
SNAPSHOT_ISOLATION = ("OFF", "ON")


def commit() -> None:
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the other connection has to see it


class Call(threading.Thread):
	"""`work` as `user`, in one request of its own: it commits, or rolls back and keeps the error."""

	def __init__(self, user: str, work, isolation: str):
		super().__init__(daemon=True)
		self.site, self.user, self.work, self.isolation = frappe.local.site, user, work, isolation
		self.answer = self.error = None

	def run(self):
		frappe.init(site=self.site)
		frappe.connect()
		frappe.flags.in_test = True
		try:
			frappe.db.sql(
				f"set session innodb_snapshot_isolation = {self.isolation}"
			)  # nosemgrep: constant SQL
			frappe.db.rollback()
			frappe.set_user(self.user)
			set_request(method="POST", path="/")
			frappe.get_all(
				REQUEST, limit=1
			)  # as every web request: something was read before the work starts
			self.answer = self.work()
			commit()
		except Exception as error:
			frappe.db.rollback()
			self.error = error
		finally:
			frappe.destroy()


class TestTwoAtOnce(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()
		masters.install()
		fake.make_user(MANAGER, "Employee")
		fake.make_user(HR, "HR User", "Employee")
		commit()

	def setUp(self):
		super().setUp()
		patcher = patch("frappe.enqueue")  # no bell, push or ledger job of made-up people
		patcher.start()
		self.addCleanup(patcher.stop)
		self.people: list[str] = []
		self.addCleanup(self.remove_people)
		self.addCleanup(frappe.set_user, "Administrator")

	def remove_people(self) -> None:
		frappe.db.rollback()
		of_them = {"employee": ["in", self.people]}
		names = [
			name for doctype in (REQUEST, LEAVE) for name in frappe.get_all(doctype, of_them, pluck="name")
		]
		for doctype, field in (
			("ToDo", "reference_name"),
			("Notification Log", "document_name"),
			("Version", "docname"),
			("Comment", "reference_name"),
			("DocShare", "share_name"),
		):
			frappe.db.delete(doctype, {field: ["in", [*names, *self.people]]})
		for doctype in ("Leave Ledger Entry", "Attendance", LEAVE, REQUEST):
			frappe.db.delete(doctype, of_them)
		frappe.db.delete("Employee", {"name": ["in", self.people]})
		commit()

	def person(self) -> str:
		name = fake.make_employee("Test Turn", leave_approver=MANAGER)
		self.people.append(name)
		commit()
		return name

	def file(self, employee: str, day: int = 4, kind: str = "Giải trình công", **values) -> str:
		"""HR files for the employee; the direct manager decides first."""
		asked = {
			"start_at": f"2027-01-{day:02} 07:30:00",
			"end_at": f"2027-01-{day:02} 11:30:00",
			"session": rules.MORNING,
		}
		return self_service.file_request(kind, employee=employee, **asked | values)["name"]

	def filed(self, employee: str, day: int = 4, **values) -> str:
		frappe.set_user(HR)
		name = self.file(employee, day, **values)
		frappe.set_user("Administrator")
		commit()
		return name

	def together(self, isolation: str, *calls) -> list[Call]:
		"""Runs the (user, work) pairs at once and answers their calls, ended."""
		barrier = threading.Barrier(2)
		load, sync = approval._load, leave_ledger.sync_leave

		def meet():
			try:
				barrier.wait(MEET_SECONDS)
			except threading.BrokenBarrierError:
				pass  # the other call waits for its turn, or was here before

		def load_and_meet(*args):
			doc = load(*args)
			meet()
			return doc

		def meet_and_sync(*args):
			meet()
			return sync(*args)

		running = [Call(user, work, isolation) for user, work in calls]
		with (
			patch.object(approval, "_load", load_and_meet),
			patch.object(leave_ledger, "sync_leave", meet_and_sync),
		):
			for call in running:
				call.start()
			for call in running:
				call.join(60)
		self.assertFalse(any(call.is_alive() for call in running))
		frappe.db.rollback()  # reads what they committed
		return running

	def assert_both_done(self, calls: list[Call]) -> None:
		self.assertEqual([call.error for call in calls], [None, None])

	def status(self, name: str) -> str:
		return frappe.db.get_value(REQUEST, name, "status")

	def test_two_requests_of_one_person_are_decided_at_once(self):
		for isolation in SNAPSHOT_ISOLATION:
			with self.subTest(isolation):
				person = self.person()
				first, second = self.filed(person, 4), self.filed(person, 5)
				self.assert_both_done(
					self.together(
						isolation,
						(MANAGER, lambda first=first: approval.approve(REQUEST, first)),
						(
							MANAGER,
							lambda second=second: approval.reject(REQUEST, second, note="Chưa đủ thông tin"),
						),
					)
				)
				self.assertEqual(frappe.db.get_value(REQUEST, first, "waiting_on"), rules.HCNS)
				self.assertEqual(self.status(second), rules.REJECTED)

	def test_the_first_requests_of_one_person_are_filed_at_once(self):
		for isolation in SNAPSHOT_ISOLATION:
			with self.subTest(isolation):
				person = self.person()
				calls = self.together(
					isolation,
					(HR, lambda person=person: self.file(person, 4)),
					(HR, lambda person=person: self.file(person, 5)),
				)
				self.assert_both_done(calls)
				self.assertEqual({self.status(call.answer) for call in calls}, {rules.PENDING})

	def test_of_the_same_request_filed_twice_at_once_one_is_refused_in_words(self):
		for isolation in SNAPSHOT_ISOLATION:
			with self.subTest(isolation):
				person = self.person()
				calls = self.together(isolation, *[(HR, lambda person=person: self.file(person))] * 2)
				self.assertEqual(
					sorted(type(call.error).__name__ for call in calls), ["NoneType", "SameRequest"]
				)
				self.assertEqual(frappe.db.count(REQUEST, {"employee": person}), 1)

	def test_a_batch_and_one_decision_of_the_same_people(self):
		for isolation in SNAPSHOT_ISOLATION:
			with self.subTest(isolation):
				one, other = self.person(), self.person()
				batch = [self.filed(other, 4), self.filed(one, 4)]
				single = self.filed(one, 5)
				calls = self.together(
					isolation,
					(MANAGER, lambda batch=batch: self_service.approve_many(batch)),
					(MANAGER, lambda single=single: approval.approve(REQUEST, single)),
				)
				self.assert_both_done(calls)
				self.assertTrue(all(row["approved"] for row in calls[0].answer["results"]))
				for name in (*batch, single):
					self.assertEqual(frappe.db.get_value(REQUEST, name, "waiting_on"), rules.HCNS)

	def test_hr_posts_or_cancels_a_leave_while_another_request_is_decided(self):
		for isolation in SNAPSHOT_ISOLATION:
			with self.subTest(isolation):
				person = self.person()
				day = {
					"start_at": "2027-01-12 00:00:00",
					"end_at": "2027-01-12 23:59:59",
					"session": rules.FULL_DAY,
				}
				posted = self.filed(person, kind=rules.SHORT_LEAVE, uses_annual_leave=0, **day)
				day = {field: str(value).replace("-12 ", "-13 ") for field, value in day.items()}
				cancelled = self.filed(person, kind=rules.SHORT_LEAVE, uses_annual_leave=0, **day)
				first, second = self.filed(person, 4), self.filed(person, 5)
				frappe.set_user(MANAGER)
				approval.approve(REQUEST, posted)
				frappe.set_user("Administrator")
				commit()
				self.assertEqual(self.status(posted), rules.APPROVED)
				leave = frappe.db.get_value(REQUEST, posted, "leave_application")
				self.assert_both_done(
					self.together(
						isolation,
						(HR, lambda leave=leave: self_service.submit_leave(leave)),
						(MANAGER, lambda first=first: approval.approve(REQUEST, first)),
					)
				)
				self.assertEqual(frappe.db.get_value(LEAVE, leave, "docstatus"), 1)
				self.assert_both_done(
					self.together(
						isolation,
						(HR, lambda cancelled=cancelled: approval.cancel(REQUEST, cancelled)),
						(MANAGER, lambda second=second: approval.approve(REQUEST, second)),
					)
				)
				self.assertEqual(self.status(cancelled), rules.CANCELLED)

	def test_a_batch_commits_nothing_after_its_start(self):
		"""One refused is rolled back to its savepoint, which makes the transaction look as if nothing was written."""
		person = self.person()
		done, refused, approved = (self.filed(person, day) for day in (4, 5, 6))
		same = {"start_at": "2027-01-04 07:30:00", "end_at": "2027-01-04 11:30:00"}
		frappe.db.set_value(REQUEST, done, "status", rules.APPROVED)
		frappe.db.set_value(REQUEST, refused, same)
		commit()
		set_request(method="POST", path="/")
		self.addCleanup(delattr, frappe.local, "request")
		frappe.set_user(MANAGER)
		with patch.object(frappe.db, "commit") as ended:
			results = self_service.approve_many([refused, approved])["results"]
		self.assertEqual([row["approved"] for row in results], [False, True])
		ended.assert_called_once_with()

	def test_who_waited_reads_what_the_one_before_saved(self):
		person = self.person()
		name = self.filed(person)
		frappe.db.rollback()
		approval.take_turn(person)  # this connection is the one before
		seen = []

		def wait_and_read():
			seen.append(self.status(name))
			waiting.set()
			approval.take_turn(person)
			seen.append(self.status(name))

		waiting = threading.Event()
		call = Call(HR, wait_and_read, "OFF")
		call.start()
		self.assertTrue(waiting.wait(30))
		call.join(0.5)
		self.assertTrue(call.is_alive())  # it waits
		frappe.db.set_value(REQUEST, name, "status", rules.CANCELLED)
		commit()
		call.join(30)
		self.assertIsNone(call.error)
		self.assertEqual(seen, [rules.PENDING, rules.CANCELLED])
