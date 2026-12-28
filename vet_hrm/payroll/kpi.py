"""The KPI payment (`VET KPI Payment`): KPI pay that goes out after the salary of its month, typed before tax.

save_payment -> send_payment -> approve_payment -> download_file -> decide_file

Somebody who reads pay (`ROLES`) types the employees and their KPI for a month whose salary is paid; ERP works out the tax
to withhold (`payroll.kpi_rules`) and the net. Somebody else of the same roles approves. The bank file, for the payroll
payer only as the one of the salary, pays the approved lines, and each line keeps for itself whether it is in a file nobody has decided yet, paid, or dropped: a renamed Employee
needs no follow-up, as the line links to it.

The tax pairs by the day of payment: every payslip and every KPI paid to the person in the calendar month of `pay_date`
counts. So the salary paid in that month must be recorded as paid first, the figures are worked out again at the approval,
and the file is made and recorded within that calendar month.

Everything is behind `kpi_payment_enabled` of VET HR Settings, off by default. Errors carry counts and record ids, never an
amount; the ids and amounts of a request leave `form_dict` before anything can fail, as Frappe writes it to the Error Log.
"""

import json
from datetime import date

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.utils import cint, getdate, now_datetime, nowdate

from vet_hrm import vn_payroll
from vet_hrm.access_fields import PAYER
from vet_hrm.attendance import calendar
from vet_hrm.errors import VetHrmError, without_values
from vet_hrm.identity import employee_of
from vet_hrm.notice_rules import previous_month
from vet_hrm.payroll import account_changes, bank_file, dependants_run, misa, run
from vet_hrm.payroll import kpi_rules as K
from vet_hrm.payroll import month as rules
from vet_hrm.payroll.rehearsal_rules import regime_of

DOCTYPE, LINE = "VET KPI Payment", "VET KPI Payment Line"
SETTINGS, SWITCH = "VET HR Settings", "kpi_payment_enabled"
# HR and accounting (payroll readers and the payer) type and approve; only `run.PAYMENT_ROLES` handle the bank file.
ROLES = (run.HR_MANAGER, PAYER, "VET Payroll Reader")
FIGURES = ("regime", "tax", "net")
# The sheet of `download_misa`: for accounting to enter into MISA; not the layout of a MISA import template.
MISA_COLUMNS = ("Mã nhân viên", "Họ và tên", "Lương KPI", "Thuế TNCN", "Thực nhận")


# ---------------------------------------------------------------- shared


def _gate(roles: tuple = ROLES) -> None:
	frappe.only_for(roles)
	if not cint(frappe.db.get_single_value(SETTINGS, SWITCH)):
		frappe.throw(
			_("KPI payments are switched off. HR can switch them on in the HR settings."), VetHrmError
		)


def _approve_block(doc) -> str:
	"""Why the caller may not approve the payment, empty when they may: they typed it, their own KPI is on it, or their
	login has no confirmed employee (a shared account), so nobody can tell whose KPI it would approve."""
	if frappe.session.user in (doc.typed_by or "").split():
		return "typed"
	if not employee_of(frappe.session.user):
		return "no employee"
	mine = frappe.get_all("Employee", {"user_id": frappe.session.user}, pluck="name")
	return "own" if {*mine} & {line.employee for line in doc.lines} else ""


def _open(name: str, *allowed: str, roles: tuple = ROLES):
	"""The payment for a step, locked, in one of the `allowed` statuses. The salary month its tax pairs with is locked
	first: two payments of one calendar month are never worked out at the same time."""
	_gate(roles)
	pay_date = frappe.db.get_value(DOCTYPE, name, "pay_date")
	if not pay_date:
		frappe.throw(_("There is no such KPI payment."), VetHrmError)
	_lock_pay_month(pay_date)
	doc = frappe.get_doc(DOCTYPE, name, for_update=True)
	if doc.status not in allowed:
		frappe.throw(
			_("The KPI payment {0} is no longer at the step this button is for. Reload the page.").format(
				name
			),
			VetHrmError,
		)
	return doc


def _lock_pay_month(pay_date) -> None:
	frappe.db.get_value(run.DOCTYPE, previous_month(getdate(pay_date)), "status", for_update=True)


def _write(doc) -> None:
	"""Nobody has a right to write the DocType: the step checked who asks, and the controller refuses any other save."""
	doc.flags.kpi_step = K.STEP
	doc.save(ignore_permissions=True)


def _salary_month(month: str):
	"""The payroll month `month`, refused unless its salary is recorded as paid."""
	if not frappe.db.exists(run.DOCTYPE, month):
		frappe.throw(_("There is no payroll month {0} in ERP.").format(run._month_text(month)), VetHrmError)
	doc = frappe.get_doc(run.DOCTYPE, month)
	if doc.status not in run.RECORD_STATUSES:
		frappe.throw(
			_(
				"The salary of {0} is not marked as paid yet. Finish that month first: the tax on the KPI counts the salary paid in the same month."
			).format(run._month_text(month)),
			VetHrmError,
		)
	return doc


def _refuse(problems: dict[str, list[str]]) -> None:
	"""One message for every reason a line cannot be kept, with the employee ids."""
	texts = {
		"twice": _("Employees on more than one line: {0}."),
		"amount": _("The KPI must be a whole number of dong above zero: {0}."),
		"no_slip": _("No submitted payslip in the month of the KPI: {0}."),
		"salary_unpaid": _("The salary is not recorded as paid yet: {0}."),
		"reason": _("KPI of the month is already on the payslip or in another KPI payment, so say why: {0}."),
		"nothing_left": _(
			"Nothing is left to pay after the tax on everything paid in the month of the pay date: {0}. Take these people off, or choose a pay date in a later month."
		),
	}
	told = [text.format(", ".join(problems[key])) for key, text in texts.items() if problems.get(key)]
	if told:
		frappe.throw(" ".join(told), VetHrmError)


# ---------------------------------------------------------------- the figures


def _paid_slips(company: str, pay_month: str, employees: list[str]) -> list[dict]:
	"""The submitted payslips of `employees` paid in the calendar month `pay_month`, oldest first: by the recorded transfers,
	and the slips of the month before that had nothing to transfer (their income still counts)."""
	last = previous_month(calendar.month_bounds(pay_month)[0])
	pairs, elsewhere = set(), set()
	for month in frappe.get_all(
		run.DOCTYPE,
		{"company": company, "name": [">=", K.FIRST_MONTH], "status": ["in", run.RECORD_STATUSES]},
		["name", "payment_record"],
	):
		for transfer in json.loads(month.payment_record or "{}").get("transfers", []):
			if (statement := transfer.get("statement")) and not frappe.db.exists(
				run.STATEMENT, {"name": statement, "docstatus": 1}
			):
				continue
			here = calendar.month_of(getdate(transfer["paid_on"])) == pay_month
			(pairs if here else elsewhere).update(
				(month.name, employee) for employee in transfer["employees"]
			)
	slips = frappe.get_all(
		run.SLIP,
		{
			"company": company,
			"docstatus": 1,
			"custom_vn_paid_via_lark": 0,
			"employee": ["in", employees or [""]],
			"custom_vn_payroll_month": ["in", sorted({last, *(month for month, _employee in pairs)})],
		},
		[
			"name",
			"employee",
			"end_date",
			"net_pay",
			"salary_structure",
			"custom_vn_payroll_month as month",
			"custom_vn_dependants as dependants",
		],
		order_by="end_date asc",
	)
	return [
		slip
		for slip in slips
		if (key := (slip.month, slip.employee)) in pairs
		or (slip.month == last and slip.net_pay <= 0 and key not in elsewhere)
	]


def _slip_lines(slips: list[str]) -> dict[str, dict[str, dict[str, float]]]:
	"""slip -> its "earnings" and "deductions", each abbreviation -> amount."""
	lines = {name: {"earnings": {}, "deductions": {}} for name in slips}
	for row in frappe.get_all(
		"Salary Detail",
		{
			"parenttype": run.SLIP,
			"parentfield": ["in", ["earnings", "deductions"]],
			"parent": ["in", slips or [""]],
		},
		["parent", "parentfield", "abbr", "amount"],
	):
		table = lines[row.parent][row.parentfield]
		table[row.abbr] = table.get(row.abbr, 0) + row.amount
	return lines


def _decided_lines(pay_month: str, employees: list[str], but: str | None) -> list[dict]:
	"""The lines of the other approved payments of the calendar month. A locking read: it sees what an approval committed
	while this request waited for the month."""
	start, end = calendar.month_bounds(pay_month)
	parent, line = frappe.qb.DocType(DOCTYPE), frappe.qb.DocType(LINE)
	return (
		frappe.qb.from_(line)
		.join(parent)
		.on(line.parent == parent.name)
		.select(line.employee, line.kpi, line.tax)
		.where(parent.status.isin(K.DECIDED))
		.where(parent.pay_date[start:end])
		.where(parent.name != (but or ""))
		.where(line.state != K.DROPPED)
		.where(line.employee.isin(employees or [""]))
		.for_update()
		.run(as_dict=True)
	)


def _figures(doc) -> dict[str, dict]:
	"""employee -> the `FIGURES` and the department of their line, worked out from what is recorded now. Refuses the lines
	that cannot be paid."""
	pay_date = getdate(doc.pay_date)
	if calendar.month_of(pay_date) < calendar.month_of(getdate(nowdate())):
		frappe.throw(_("The pay date is after the month of the KPI and not in a past month."), VetHrmError)
	# Two Employees merged since the lines were typed are two lines of one person.
	_refuse(K.line_problems([{"employee": line.employee, "kpi": line.kpi} for line in doc.lines]))
	pay_month, employees = calendar.month_of(pay_date), [line.employee for line in doc.lines]
	salary = _salary_month(doc.month)
	last = previous_month(pay_date)
	paid_months = [salary] if last == doc.month else [salary, _salary_month(last)]
	still_unpaid = set()
	for month in paid_months:
		unpaid = run.unpaid(month)
		still_unpaid |= set(employees if unpaid is None else unpaid)  # None: nobody can say who was paid

	slips = frappe.get_all(
		run.SLIP,
		{
			**rules.month_slips(doc.company, doc.month),
			"docstatus": 1,
			"employee": ["in", employees or [""]],
		},
		["name", "employee", "department", "salary_structure"],
	)
	own = {slip.employee: slip for slip in slips}
	with_kpi = set(
		frappe.get_all(
			"Salary Detail",
			{
				"parenttype": run.SLIP,
				"parent": ["in", [slip.name for slip in slips] or [""]],
				"abbr": K.KPI_COMPONENT,
				"amount": [">", 0],
			},
			pluck="parent",
		)
	)
	again = {slip.employee for slip in slips if slip.name in with_kpi} | _paid_elsewhere(doc, employees)
	_refuse(
		{
			"no_slip": [e for e in employees if e not in own],
			"salary_unpaid": [e for e in employees if e in still_unpaid],
			"reason": [
				line.employee
				for line in doc.lines
				if line.employee in again and not (line.reason or "").strip()
			],
		}
	)

	paid_slips = _paid_slips(doc.company, pay_month, employees)
	amounts = _slip_lines([slip.name for slip in paid_slips])
	paid: dict[str, list[tuple[float, float]]] = {employee: [] for employee in employees}
	latest = {}
	for slip in paid_slips:
		lines = amounts[slip.name]
		withheld = sum(lines["deductions"].get(abbr, 0) for abbr in ("TNCN", "TNCN10"))
		base = K.slip_base(lines["earnings"], lines["deductions"], getdate(slip.end_date))
		paid[slip.employee].append((base, withheld))
		latest[slip.employee] = slip
	for line in _decided_lines(pay_month, employees, doc.name):
		paid[line.employee].append((line.kpi, line.tax))

	people = {
		row.name: row
		for row in frappe.get_all(
			"Employee",
			{"name": ["in", employees or [""]]},
			["name", "relieving_date", "custom_vn_pit_commitment as commitment"],
		)
	}
	dependants = dependants_run.slip_counts(employees, pay_month)
	out = {}
	for line in doc.lines:
		employee, slip = line.employee, latest.get(line.employee)
		left = people[employee].relieving_date
		if slip:
			regime = regime_of(slip.salary_structure or "")
		elif left and getdate(left) < pay_date:
			# No salary in the month and the contract is over: Decree 253/2026 Article 50 clause 2.
			regime = K.FLAT
		else:
			regime = regime_of(own[employee].salary_structure or "")
		if regime not in vn_payroll.STRUCTURES:
			frappe.throw(
				_("The payslip of employee {0} has no known tax rule.").format(employee), VetHrmError
			)
		tax = K.tax(
			line.kpi,
			regime,
			pay_date,
			paid=paid[employee],
			dependants=slip.dependants if slip else dependants[employee],
			commitment=bool(people[employee].commitment),
		)
		out[employee] = {
			"regime": regime,
			"department": own[employee].department,
			"tax": tax,
			"net": line.kpi - tax,
		}
	_refuse({"nothing_left": [employee for employee, figures in out.items() if figures["net"] <= 0]})
	return out


def _paid_elsewhere(doc, employees: list[str]) -> set[str]:
	"""Who already has a line for the same month in another payment that is not cancelled."""
	others = frappe.get_all(
		DOCTYPE,
		{"month": doc.month, "status": ["!=", K.CANCELLED], "name": ["!=", doc.name or ""]},
		pluck="name",
	)
	return set(
		frappe.get_all(
			LINE,
			{
				"parenttype": DOCTYPE,
				"parent": ["in", others or [""]],
				"employee": ["in", employees or [""]],
				"state": ["!=", K.DROPPED],
			},
			pluck="employee",
		)
	)


def _work_out(doc) -> None:
	for employee, figures in _figures(doc).items():
		next(line for line in doc.lines if line.employee == employee).update(figures)


# ---------------------------------------------------------------- the steps


def _lines(text: str) -> list[dict]:
	"""The typed lines: a JSON list of {employee, kpi, reason}."""
	try:
		lines = json.loads(text)
		lines = [
			{"employee": line["employee"], "kpi": line["kpi"], "reason": line.get("reason") or ""}
			for line in lines
		]
	except (ValueError, TypeError, KeyError, AttributeError):
		lines = None
	if lines is None or not all(
		isinstance(line[key], str) for line in lines for key in ("employee", "reason")
	):
		frappe.throw(_("Send the lines as a list of employee, KPI and reason."), VetHrmError)
	if not lines or len(lines) > K.MAX_LINES:
		frappe.throw(
			_("A KPI payment has between 1 and {0} employees.").format(K.MAX_LINES),
			VetHrmError,
		)
	return lines


@frappe.whitelist(methods=["POST"])
def save_payment(month: str, pay_date: str, lines: str, name: str = "") -> dict:
	"""Make a payment, or write the draft `name` again, with the tax and the net worked out. `lines` is the JSON list of
	{employee, kpi, reason}: the KPI before tax in whole dong, and why, for somebody whose KPI of the month was already on
	the payslip or in another payment."""
	frappe.form_dict.pop("lines", None)
	_gate()
	try:
		day = date.fromisoformat(pay_date)
	except ValueError:
		day = None
	problem = K.month_problem(month, day) if day else "pay_date"
	if problem == "month":
		frappe.throw(_("Choose a month from {0} on.").format(run._month_text(K.FIRST_MONTH)), VetHrmError)
	if problem:
		frappe.throw(_("The pay date is after the month of the KPI and not in a past month."), VetHrmError)

	def make() -> str:
		typed = _lines(lines)
		ids = [line["employee"] for line in typed]
		if unknown := sorted(set(ids) - set(frappe.get_all("Employee", {"name": ["in", ids]}, pluck="name"))):
			frappe.throw(_("There is no employee {0}.").format(", ".join(unknown)), VetHrmError)
		if name:
			# Two calendar months are locked in the order of their names, as a rename locks them (`run.rename_in_payments`).
			for when in sorted({day, frappe.db.get_value(DOCTYPE, name, "pay_date") or day}):
				_lock_pay_month(when)
			doc = _open(name, K.DRAFT)
			if doc.month != month:  # its number names the month, and the ledger reads it there
				frappe.throw(
					_("A KPI payment keeps its month. Cancel this one and make another for the other month."),
					VetHrmError,
				)
		else:
			_lock_pay_month(day)
			doc = frappe.new_doc(DOCTYPE)
		doc.update({"month": month, "pay_date": day, "company": _salary_month(month).company})
		doc.set("lines", typed)
		# User ids as text: a user renamed by a System Manager is another person here.
		doc.typed_by = "\n".join(sorted({*(doc.typed_by or "").split(), frappe.session.user}))
		_work_out(doc)
		_write(doc)
		return doc.name

	return payment(without_values(make, "a KPI payment", DOCTYPE, name or month))


@frappe.whitelist(methods=["POST"])
def send_payment(name: str) -> dict:
	"""Send a draft to be approved, with its figures worked out again."""

	def make() -> None:
		doc = _open(name, K.DRAFT)
		_work_out(doc)
		doc.update({"status": K.PENDING, "note": ""})
		_write(doc)

	without_values(make, "sending a KPI payment", DOCTYPE, name)
	return payment(name)


@frappe.whitelist(methods=["POST"])
def approve_payment(name: str, version: str) -> dict:
	"""Approve a payment as it was shown, typed by others and without the KPI of the approver: `version` is that of `payment`. Refused when it was sent back and
	sent again since, and when a figure is no longer the one that was sent: a salary or another KPI of the calendar month
	was recorded since."""

	def make() -> None:
		doc = _open(name, K.PENDING)
		if version != str(doc.modified):
			frappe.throw(
				_(
					"The KPI payment {0} changed since you opened it. Reload the page and read it again."
				).format(name),
				VetHrmError,
			)
		if block := _approve_block(doc):
			frappe.throw(
				{
					"typed": _("You typed this KPI payment, so somebody else has to approve it."),
					"own": _("Your own KPI is on this payment, so somebody else has to approve it."),
					"no employee": _(
						"This login is not linked to an employee, so it cannot approve a KPI payment. Use your own login."
					),
				}[block],
				frappe.PermissionError,
			)
		now = _figures(doc)
		changed = [
			line.employee
			for line in doc.lines
			if any((line.get(field) or "") != (now[line.employee][field] or "") for field in FIGURES)
		]
		if changed:
			frappe.throw(
				_(
					"The tax of {0} changed since the payment was sent. Send it back and have it sent again."
				).format(", ".join(changed)),
				VetHrmError,
			)
		doc.update({"status": K.APPROVED, "approved_by": frappe.session.user, "approved_on": now_datetime()})
		_write(doc)

	without_values(make, "approving a KPI payment", DOCTYPE, name)
	return payment(name)


@frappe.whitelist(methods=["POST"])
def send_back(name: str, note: str) -> dict:
	"""Back to a draft, with the reason: a payment that waits, or an approved one nothing was paid from."""
	frappe.form_dict.pop("note", None)

	def make() -> None:
		doc = _open(name, K.PENDING, K.APPROVED)
		if not note.strip():
			frappe.throw(_("Say what has to change."), VetHrmError)
		if any(line.state for line in doc.lines):
			frappe.throw(
				_("The KPI payment {0} already has a bank file or paid lines.").format(name), VetHrmError
			)
		doc.update({"status": K.DRAFT, "note": note.strip()[:500], "approved_by": None, "approved_on": None})
		_write(doc)

	without_values(make, "sending back a KPI payment", DOCTYPE, name)
	return payment(name)


@frappe.whitelist(methods=["POST"])
def cancel_payment(name: str) -> dict:
	def make() -> None:
		doc = _open(name, K.DRAFT, K.PENDING)
		doc.status = K.CANCELLED
		_write(doc)

	without_values(make, "cancelling a KPI payment", DOCTYPE, name)
	return payment(name)


# ---------------------------------------------------------------- the money


def _file_undecided(doc) -> bool:
	return any(line.state == K.IN_FILE for line in doc.lines)


def _settle(doc) -> None:
	"""A payment with nobody left to pay is finished: paid, or cancelled when every line was dropped."""
	states = {line.state for line in doc.lines}
	if not states & {K.OPEN, K.IN_FILE}:
		doc.status = K.PAID if K.SENT in states else K.CANCELLED


@frappe.whitelist(methods=["POST"])
def download_file(name: str) -> None:
	"""The bank transfer sheet of everybody still to be paid with a complete bank account, as an .xlsx that is never stored.
	While a file is not decided another is refused."""

	def make() -> bytes:
		doc = _open(name, K.APPROVED, roles=run.PAYMENT_ROLES)
		if _file_undecided(doc):
			frappe.throw(
				_("A bank file of this payment is not decided yet. Say first whether it was sent."),
				VetHrmError,
			)
		if calendar.month_of(getdate(nowdate())) != calendar.month_of(getdate(doc.pay_date)):
			frappe.throw(
				_(
					"The tax was worked out for a payment in {0}. Take the people left off this payment, or send it back when nobody was paid, and pay them with a new pay date."
				).format(run._month_text(calendar.month_of(getdate(doc.pay_date)))),
				VetHrmError,
			)
		waiting = [line for line in doc.lines if line.state == K.OPEN]
		read_at = now_datetime()  # before the accounts are read
		rows, _problems = run._bank_transfers(
			[frappe._dict(employee=line.employee, net_pay=line.net) for line in waiting], for_file=True
		)
		if not rows:
			frappe.throw(_("Nobody left to pay has a complete bank account."), VetHrmError)
		people = {row[bank_file.COLUMNS[0]] for row in rows}
		for line in waiting:
			line.state = K.IN_FILE if line.employee in people else K.OPEN
			line.filed_on = read_at if line.employee in people else None
		doc.update(
			{
				"file": frappe.generate_hash(length=10),
				"file_on": now_datetime(),
				"file_by": frappe.session.user,
			}
		)
		_write(doc)
		make_access_log(doctype=DOCTYPE, document=name, file_type="xlsx", method="KPI bank transfer sheet")
		return bank_file.workbook_bytes(rows)

	content = without_values(make, "the KPI bank file", DOCTYPE, name)
	run._send(content, f"bank-transfer-{name}.xlsx")


@frappe.whitelist(methods=["POST"])
def download_misa(name: str) -> None:
	"""The KPI, tax and net of everybody a finished payment paid, by MISA code, as an .xlsx that is never stored. Refused, with
	the employee ids, while somebody has no MISA code."""

	def make() -> bytes:
		doc = _open(name, K.PAID)
		sent = [line for line in doc.lines if line.state == K.SENT]
		people = {
			row.name: row
			for row in frappe.get_all(
				"Employee",
				{"name": ["in", [line.employee for line in sent]]},
				["name", "employee_name", "custom_misa_code"],
			)
		}
		if missing := sorted(line.employee for line in sent if not people[line.employee].custom_misa_code):
			frappe.throw(
				_("Employees {0} have no MISA code. Add it on their employee record, then try again.").format(
					", ".join(missing)
				),
				VetHrmError,
			)
		rows = [
			dict(
				zip(
					MISA_COLUMNS,
					(
						people[line.employee].custom_misa_code,
						people[line.employee].employee_name,
						line.kpi,
						line.tax,
						line.net,
					),
					strict=True,
				)
			)
			for line in sent
		]
		make_access_log(doctype=DOCTYPE, document=name, file_type="xlsx", method="KPI sheet for MISA")
		return misa.workbook_bytes(rows, MISA_COLUMNS, "Lương KPI")

	content = without_values(make, "the KPI sheet for MISA", DOCTYPE, name)
	run._send(content, f"misa-kpi-{name}.xlsx")


@frappe.whitelist(methods=["POST"])
def decide_file(name: str, file: str, sent: int, paid_on: str = "") -> dict:
	"""Say whether the bank file `file` was sent. Sent: its people are paid on `paid_on`, a day of the month of the pay date up
	to today. Not sent: they are still to be paid."""

	def make() -> None:
		doc = _open(name, K.APPROVED, roles=run.PAYMENT_ROLES)
		if not _file_undecided(doc) or file != doc.file:
			frappe.throw(_("This bank file was already decided or replaced. Reload the page."), VetHrmError)
		day = None
		if cint(sent):
			try:
				day = date.fromisoformat(paid_on)
			except ValueError:
				day = None
			pay_month = calendar.month_of(getdate(doc.pay_date))
			if not day or calendar.month_of(day) != pay_month or day > getdate(nowdate()):
				frappe.throw(
					_("Enter the day of the transfer: a day of {0}, up to today.").format(
						run._month_text(pay_month)
					),
					VetHrmError,
				)
		for line in doc.lines:
			if line.state == K.IN_FILE:
				line.update({"state": K.SENT if day else K.OPEN, "paid_on": day})
		doc.update({"file": None, "file_on": None, "file_by": None})
		_settle(doc)
		_write(doc)

	without_values(make, "a decided KPI bank file", DOCTYPE, name)
	return payment(name)


@frappe.whitelist(methods=["POST"])
def drop_lines(name: str, employees: str) -> dict:
	"""Take people who are still to be paid off an approved payment: they can then be paid with a new one."""
	# shortcut: another KPI of the same calendar month keeps the tax worked out with the dropped line; the yearly tax return
	# settles it. Work it out again when that happens in practice.
	frappe.form_dict.pop("employees", None)

	def make() -> None:
		doc = _open(name, K.APPROVED, roles=run.BANK_ROLES)
		chosen = run._chosen(employees)
		if chosen - {line.employee for line in doc.lines if line.state == K.OPEN}:
			frappe.throw(
				_("Only people who are still to be paid can be taken off. Reload the page."), VetHrmError
			)
		for line in doc.lines:
			if line.state == K.OPEN and line.employee in chosen:
				line.state = K.DROPPED
		_settle(doc)
		_write(doc)

	without_values(make, "taking people off a KPI payment", DOCTYPE, name)
	return payment(name)


# ---------------------------------------------------------------- reads


@frappe.whitelist(methods=["GET"])
def payments() -> dict:
	"""Whether KPI payments are on, the months one can be made for, and the payments, newest first. No amount."""
	frappe.only_for(ROLES)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	rows = frappe.get_all(
		DOCTYPE,
		fields=["name", "month", "pay_date", "status"],
		order_by="pay_date desc, creation desc",
		limit_page_length=100,
	)
	people: dict[str, int] = {}
	for parent in frappe.get_all(
		LINE, {"parenttype": DOCTYPE, "parent": ["in", [row.name for row in rows] or [""]]}, pluck="parent"
	):
		people[parent] = people.get(parent, 0) + 1
	return {
		"enabled": bool(cint(frappe.db.get_single_value(SETTINGS, SWITCH))),
		"months": frappe.get_all(
			run.DOCTYPE,
			{"name": [">=", K.FIRST_MONTH], "status": ["in", run.RECORD_STATUSES]},
			pluck="name",
			order_by="name desc",
			limit_page_length=12,
		),
		"payments": [{**row, "people": people.get(row.name, 0)} for row in rows],
	}


@frappe.whitelist(methods=["GET"])
def payment(name: str) -> dict:
	"""One payment with the KPI, tax and net of everybody on it. Writes an Access Log row: it is pay."""
	frappe.only_for(ROLES)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"

	# Who was paid, and by which file, is of the bank level.
	bank = bool({*run.BANK_ROLES} & {*frappe.get_roles()})
	pays = bool({*run.PAYMENT_ROLES} & {*frappe.get_roles()})

	def make() -> dict:
		doc = frappe.get_doc(DOCTYPE, name)
		ids = [line.employee for line in doc.lines]
		names = dict(
			frappe.get_all("Employee", {"name": ["in", ids or [""]]}, ["name", "employee_name"], as_list=True)
		)
		# Asked of the database: a reader of pay does not read the bank level, and gets no value of it.
		complete = {field: ["is", "set"] for field in run.BANK_FIELDS.values()}
		banked = frappe.get_all(
			run.BANK_DOCTYPE, {"employee": ["in", ids or [""]], **complete}, pluck="employee"
		)
		# What to look at before the money goes: of who is still to be paid, and of who is in a file not yet decided, whose
		# account may have changed after this was read and before the file was made.
		waiting = [line.employee for line in doc.lines if line.state in (K.OPEN, K.IN_FILE)]
		moved = account_changes.since_last_pay(waiting) if bank and doc.status == K.APPROVED else {}
		make_access_log(doctype=DOCTYPE, document=name, file_type="json", method="KPI payment read")
		return {
			"name": doc.name,
			"version": str(doc.modified),
			"month": doc.month,
			"pay_date": str(doc.pay_date),
			"status": doc.status,
			"note": doc.note or "",
			"typed_by": [frappe.utils.get_fullname(user) for user in (doc.typed_by or "").split()],
			"approved_by": frappe.utils.get_fullname(doc.approved_by) if doc.approved_by else None,
			"approve_block": _approve_block(doc),
			"can_pay": pays,
			# May correct an approved payment: send it back, take the unpaid off it.
			"can_correct": bank,
			"file": {
				"id": doc.file,
				"on": str(doc.file_on),
				"by": frappe.utils.get_fullname(doc.file_by),
			}
			if bank and doc.file
			else None,
			"lines": [
				{
					"employee": line.employee,
					"employee_name": names.get(line.employee) or line.employee,
					"kpi": line.kpi,
					"tax": line.tax,
					"net": line.net,
					"flat": line.regime == K.FLAT,
					"reason": line.reason or "",
					"state": line.state if line.state and (bank or line.state == K.DROPPED) else "",
					"paid_on": str(line.paid_on) if bank and line.paid_on else None,
					"no_bank": bank and line.employee not in banked,
					"account_changed": moved.get(line.employee),
				}
				for line in doc.lines
			],
		}

	return without_values(make, "a KPI payment", DOCTYPE, name)
