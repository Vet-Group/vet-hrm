"""Whose bank account changed since ERP last recorded paying them, for accounting to look at before a bank file: HR keeps the
accounts and accounting makes the transfers, so nobody else would tell them. It answers who changed it and when, never an
account: the numbers are in the file itself."""

import json

import frappe
from frappe.utils import get_datetime
from vet_erp.contract.history import LOG_DOCTYPE

from vet_hrm.payroll import kpi_rules as K

BANK_DOCTYPE = "VET Employee Bank"


def _last_paid(people: list[str]) -> dict:
	"""employee -> when the account of their last recorded pay was read: the bank file that paid them, else the start of the
	day the payer says the money went (a change of that day is named rather than missed). A leaver statement is left out:
	accounting pays it outside ERP, and it may be cancelled since."""
	last: dict = {}

	def paid(employee: str, when) -> None:
		if when and employee in wanted:
			last[employee] = max(get_datetime(when), last.get(employee, get_datetime(when)))

	wanted = set(people)
	for record in frappe.get_all(
		"VET Payroll Month", {"payment_record": ["is", "set"]}, pluck="payment_record"
	):
		for transfer in json.loads(record).get("transfers", []):
			if "statement" not in transfer:
				for employee in transfer["employees"]:
					paid(employee, transfer.get("as_of") or transfer["paid_on"])
	for line in frappe.get_all(
		"VET KPI Payment Line",
		{"employee": ["in", people], "state": K.SENT},
		["employee", "filed_on", "paid_on"],
	):
		paid(line.employee, line.filed_on or line.paid_on)
	return last


def since_last_pay(people) -> dict[str, dict]:
	"""employee -> `on` and `by` of the last change of their account since their last recorded pay (every change on record
	for who was never paid here), a record made anew included. Who has no change is not in it."""
	people = list(people)
	if not people:
		return {}
	last = _last_paid(people)
	records = {
		record.name: record
		for record in frappe.get_all(
			BANK_DOCTYPE, {"employee": ["in", people]}, ["name", "employee", "creation", "owner"]
		)
	}
	changes = [
		(record.creation, record.owner, record.employee)
		for record in records.values()
		if record.employee in last  # who was never paid here has a first account, not a changed one
	]
	changes += [
		(row.changed_at, row.actor, records[row.source_name].employee)
		for row in frappe.get_all(
			LOG_DOCTYPE,
			{"source_doctype": BANK_DOCTYPE, "source_name": ["in", [*records] or [""]], "kind": "changed"},
			["source_name", "changed_at", "actor"],
		)
	]
	found: dict[str, dict] = {}
	for when, user, employee in sorted(changes, key=lambda change: change[0]):
		if employee not in last or when > last[employee]:
			found[employee] = {"on": str(when), "by": frappe.utils.get_fullname(user)}
	return found
