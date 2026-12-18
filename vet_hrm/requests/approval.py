"""Who reads, files and decides a request (`VET HR Request`) or a salary advance (`VET Salary Advance`).

- A requester files for the Employee of their own login (`identity.employee_of`); HR may file for anyone.
- A requester reads their own; an approver reads a request only while it waits on them; HR reads all. An advance is
  read by its requester, HR and the board (`VET HR Viewer`): every reader of an advance also reads its amount, and no
  line manager is in its way.
- Status and decision fields change only through this module (`DECISION_FLAG`), never by a save of the form.

The permission hooks only deny (Frappe's rule), each ends with `return True`, and every value in SQL goes through
`frappe.db.escape`.
"""

import frappe
from frappe import _

from vet_hrm.identity import employee_of
from vet_hrm.requests import rules as R

REQUEST, ADVANCE = "VET HR Request", "VET Salary Advance"
DECISION_FLAG = "vet_hrm_decision"
DECISION_FIELDS = {
	REQUEST: (
		"status",
		"waiting_on",
		"decided_by",
		"decided_on",
		"decision_note",
		"lark_request_no",
		"lark_legacy_key",
	),
	ADVANCE: ("status", "decided_by", "decided_on", "decision_note"),
}
# What the board does with an advance it does not own: it reads, never writes.
VIEWER_RIGHTS = ("read", "print", "report")
# What the requester typed: frozen once the request left Draft, except for HR.
CONTENT_FIELDS = {
	REQUEST: ("employee", "request_type", "session", "start_at", "end_at", "uses_annual_leave", "reason"),
	ADVANCE: ("employee", "advance_date", "kind", "amount"),
}


def is_hr(user: str | None = None) -> bool:
	return bool(set(frappe.get_roles(user or frappe.session.user)) & set(R.HR_ROLES))


def reads_all_advances(user: str | None = None) -> bool:
	return bool(set(frappe.get_roles(user or frappe.session.user)) & {*R.HR_ROLES, R.VIEWER})


def _enabled_holders(role: str) -> list[str]:
	users = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent")
	return frappe.get_all("User", filters={"name": ["in", users or [""]], "enabled": 1}, pluck="name")


def waits_on(doc, user: str | None = None) -> bool:
	"""Whether `user` decides the step request `doc` waits on: the named direct manager (HR when none is named), HR,
	or the board for the CEO step (HR Manager while nobody holds the board role). Never the requester."""
	user = user or frappe.session.user
	if doc.status != R.PENDING or (doc.employee and doc.employee == employee_of(user)):
		return False
	roles = set(frappe.get_roles(user))
	if doc.waiting_on == R.QLTT:
		return user == doc.current_approver if doc.current_approver else bool(roles & set(R.HR_ROLES))
	if doc.waiting_on == R.HCNS:
		return bool(roles & set(R.HR_ROLES))
	if doc.waiting_on == R.CEO:
		return R.VIEWER in roles if _enabled_holders(R.VIEWER) else "HR Manager" in roles
	return False


# ---------------------------------------------------------------- permission hooks


def request_permission(doc, ptype=None, user=None):
	user = user or frappe.session.user
	if ptype == "create" or is_hr(user):
		return True
	if doc.employee and doc.employee == employee_of(user):
		return True
	if ptype == "read" and waits_on(doc, user):
		return True
	return False


def request_query(user=None):
	user = user or frappe.session.user
	if user == "Administrator" or is_hr(user):
		return ""
	# The same steps as `waits_on`: the named direct manager at that step, the board at the CEO step.
	table = f"`tab{REQUEST}`"
	pending = f"{table}.status = {frappe.db.escape(R.PENDING)}"
	conditions = [
		f"({pending} and {table}.waiting_on = {frappe.db.escape(R.QLTT)}"
		f" and {table}.current_approver = {frappe.db.escape(user)})"
	]
	if employee := employee_of(user):
		conditions.append(f"{table}.employee = {frappe.db.escape(employee)}")
	if R.VIEWER in frappe.get_roles(user):
		conditions.append(f"({pending} and {table}.waiting_on = {frappe.db.escape(R.CEO)})")
	return f"({' or '.join(conditions)})"


def advance_permission(doc, ptype=None, user=None):
	user = user or frappe.session.user
	if ptype == "create" or is_hr(user):
		return True
	if ptype in VIEWER_RIGHTS and R.VIEWER in frappe.get_roles(user):
		return True
	if doc.employee and doc.employee == employee_of(user):
		return True
	return False


def advance_query(user=None):
	user = user or frappe.session.user
	if user == "Administrator" or reads_all_advances(user):
		return ""
	employee = employee_of(user)
	return f"`tab{ADVANCE}`.employee = {frappe.db.escape(employee)}" if employee else "1 = 0"


# ---------------------------------------------------------------- save rules of both DocTypes


def check_save(doc) -> None:
	"""The rules every save of a request or an advance keeps, whoever saves it."""
	user = frappe.session.user
	if not is_hr(user) and user != "Administrator":
		own = employee_of(user)
		if not own:
			frappe.throw(_("Your login is not linked to an active Employee."), frappe.PermissionError)
		if doc.employee and doc.employee != own:
			frappe.throw(_("You can only file for yourself."), frappe.PermissionError)
		doc.employee = own
	if doc.doctype == REQUEST and doc.waiting_on != R.QLTT:
		doc.current_approver = None  # the named manager decides only their own step
	before = doc.get_doc_before_save()
	if not doc.flags.get(DECISION_FLAG):
		if before is None:
			changed = [f for f in DECISION_FIELDS[doc.doctype] if f != "status" and doc.get(f)]
			changed += ["status"] if doc.status != R.DRAFT else []
		else:
			changed = _changed(doc, before, DECISION_FIELDS[doc.doctype])
		if changed:
			frappe.throw(_("{0} change only through the approval actions.").format(", ".join(changed)))
	if before is not None and before.status != R.DRAFT and not is_hr(user):
		if changed := _changed(doc, before, CONTENT_FIELDS[doc.doctype]):
			frappe.throw(_("{0} cannot change after the record was sent.").format(", ".join(changed)))


def _changed(doc, before, fields) -> list[str]:
	# A form sends dates as text and the stored copy holds date objects: compare what they print.
	return [f for f in fields if str(doc.get(f) or "") != str(before.get(f) or "")]
