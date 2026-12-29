"""A contract in force stops being so after its end date or the person's last day (made-up employees)."""

from types import SimpleNamespace

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from vet_hrm import lark_import
from vet_hrm.lark_import import CONTRACT
from vet_hrm.lark_map import CONTRACT_ACTIVE, CONTRACT_EXPIRED
from vet_hrm.tests import fake_requests as fake
from vet_hrm.vet_hrm.doctype.vet_employment_contract.vet_employment_contract import expire_ended


class TestContractStatus(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fake.ensure_company()  # it commits: called for each test, it would keep the employees of the one before

	def setUp(self):
		super().setUp()
		self.staying = fake.make_employee("Contract Stays", date_of_joining="2025-03-01")
		self.leaver = fake.make_employee("Contract Leaves", date_of_joining="2025-03-01")

	def contract(self, employee: str, end: str | None = None, key: str | None = None) -> str:
		values = {"employee": employee, "start_date": "2025-03-01", "end_date": end, "lark_legacy_key": key}
		return frappe.get_doc({"doctype": CONTRACT, "status": CONTRACT_ACTIVE, **values}).insert().name

	def leave(self, day: str) -> None:
		frappe.db.set_value("Employee", self.leaver, {"status": "Left", "relieving_date": day})

	def status(self, name: str) -> str:
		return frappe.db.get_value(CONTRACT, name, "status")

	def test_it_expires_after_the_last_day_and_not_on_it(self):
		cases = {
			self.contract(self.staying): CONTRACT_ACTIVE,
			self.contract(self.staying, today()): CONTRACT_ACTIVE,
			self.contract(self.staying, add_days(today(), -1)): CONTRACT_EXPIRED,
		}
		gone = self.contract(self.leaver, add_days(today(), 100))
		self.leave(today())
		expire_ended()
		self.assertEqual({name: self.status(name) for name in cases}, cases)
		self.assertEqual(self.status(gone), CONTRACT_ACTIVE)
		self.leave(add_days(today(), -1))
		expire_ended()
		self.assertEqual(self.status(gone), CONTRACT_EXPIRED)
		self.assertEqual(expire_ended(), 0)

	def test_the_nightly_copy_does_not_open_it_again(self):
		end = add_days(today(), 100)
		name = self.contract(self.leaver, end, "contract-status-test")
		self.leave(add_days(today(), -1))
		expire_ended()

		def copy(end_date: str) -> None:
			row = {"employee_key": "k", "lark_legacy_key": "contract-status-test", "start_date": "2025-03-01"}
			plan = {"contracts": [{**row, "end_date": end_date, "status": CONTRACT_ACTIVE}]}
			ctx = SimpleNamespace(plan=plan, employees={"k": self.leaver}, report=frappe._dict(changed={}))
			ctx.report.update(skipped={}, errors=[], steps={})
			lark_import.contracts(ctx)
			self.assertFalse(ctx.report.errors)

		copy(end)
		self.assertEqual(self.status(name), CONTRACT_EXPIRED)
		copy(add_days(end, 30))
		self.assertEqual(self.status(name), CONTRACT_EXPIRED)
		frappe.db.set_value("Employee", self.leaver, {"status": "Active", "relieving_date": None})
		copy(end)  # marked as left by mistake: the contract is in force again
		self.assertEqual(self.status(name), CONTRACT_ACTIVE)
