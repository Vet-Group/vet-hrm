"""Who reads, files and decides a request (`VET HR Request`) or a salary advance (`VET Salary Advance`).

- A requester files for the Employee of their own login (`identity.employee_of`); HR may file for anyone.
- A requester reads their own; an approver reads a request only while it waits on them; HR reads all. An advance is
  read by its requester, HR and the board (`VET HR Viewer`): every reader of an advance also reads its amount, and no
  line manager is in its way.
- Status and decision fields change only through this module (`DECISION_FLAG`), never by a save of the form.

The permission hooks only deny (Frappe's rule), each ends with `return True`, and every value in SQL goes through
`frappe.db.escape`.
"""

import json
from pathlib import Path

import frappe
from frappe import _
from vet_erp.contract.notices import notify_record
from vet_erp.contract.ops import log_error_without_locals

from vet_hrm.identity import employee_of
from vet_hrm.requests import private
from vet_hrm.requests import rules as R

REQUEST, ADVANCE = "VET HR Request", "VET Salary Advance"
DECISION_FLAG = "vet_hrm_decision"
_DECISION_TOKEN = object()
# The Lark carry-over alone may rewrite what a carried request (one with `lark_legacy_key`) says, after it was sent.
CARRY_FLAG = "vet_hrm_carry"
_CARRY_TOKEN = object()
DECISION_FIELDS = {
	REQUEST: (
		"status",
		"waiting_on",
		"current_approver",
		"approval_chain",
		"leave_application",
		"leave_fingerprint",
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
# What the requester typed: frozen for everyone once the request left Draft (the carry-over aside).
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
	or the board for the CEO step (HR Manager while nobody holds the board role). Never the requester: a step the
	requester alone could decide goes to the other HR Managers (`deciders`)."""
	user = user or frappe.session.user
	if doc.status != R.PENDING or is_requester(doc, user):
		return False
	roles = set(frappe.get_roles(user))
	return _decides(doc, user, roles) or ("HR Manager" in roles and user in deciders(doc))


def decided_by(rows: list, user: str | None = None) -> set[str]:
	"""The names of the requests among `rows` (name, employee, status, waiting_on, current_approver) that `user` decides
	now: `waits_on` for a whole list, with a few queries for all the rows and none for each. It leaves out the step that
	the requester alone could decide and goes to another HR Manager (`deciders`): `waits_on` still says yes there."""
	user = user or frappe.session.user
	pending = [row for row in rows if row.status == R.PENDING]
	if not pending:
		return set()
	roles = set(frappe.get_roles(user))
	own = set(frappe.get_all("Employee", filters={"user_id": user}, pluck="name"))
	named = {row.current_approver for row in pending if row.waiting_on == R.QLTT and row.current_approver}
	enabled = (
		set(frappe.get_all("User", filters={"name": ["in", sorted(named)], "enabled": 1}, pluck="name"))
		if named
		else set()
	)
	decides: dict[tuple, bool] = {}
	for row in pending:
		step = (row.waiting_on, row.current_approver)
		if step not in decides:
			decides[step] = _decides(row, user, roles, enabled)
	return {
		row.name
		for row in pending
		if row.employee not in own and decides[row.waiting_on, row.current_approver]
	}


def _decides(doc, user: str, roles: set, enabled: set | None = None) -> bool:
	"""`enabled`: the enabled logins among the named approvers, when the caller has read them for many requests."""
	if doc.waiting_on == R.QLTT:
		named = doc.current_approver
		if named and (frappe.db.get_value("User", named, "enabled") if enabled is None else named in enabled):
			return user == named
		return bool(roles & set(R.HR_ROLES))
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
	if doc.is_health and not private.allowed():
		return False
	# Whoever took the last decision still reads what they decided; a later step's decider takes their place. Never a
	# health request, not on a screen that leaves the type out either: its state after the decision would tell the type.
	return ptype == "read" and ((doc.decided_by == user and not doc.is_health) or waits_on(doc, user))


def request_query(user=None):
	user = user or frappe.session.user
	if user == "Administrator" or is_hr(user):
		return ""
	# The same steps as `waits_on`: the named direct manager at that step, the board at the CEO step. And the last
	# decider, as in `request_permission`.
	table = f"`tab{REQUEST}`"
	pending = f"{table}.status = {frappe.db.escape(R.PENDING)}"
	if not private.allowed():
		pending += f" and {table}.is_health = 0"
	conditions = [
		f"({table}.decided_by = {frappe.db.escape(user)} and {table}.is_health = 0)",
		f"({pending} and {table}.waiting_on = {frappe.db.escape(R.QLTT)}"
		f" and {table}.current_approver = {frappe.db.escape(user)})",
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
	before = doc.get_doc_before_save()
	# First, so whoever saves the form (requester, approver or HR) gets the same answer.
	carry = doc.flags.get(CARRY_FLAG) is _CARRY_TOKEN and doc.get("lark_legacy_key")
	if before is not None and before.status != R.DRAFT and not carry:
		if changed := _changed(doc, before, CONTENT_FIELDS[doc.doctype]):
			frappe.throw(_("{0} cannot change after the record was sent.").format(", ".join(changed)))
	if not is_hr(user) and user != "Administrator" and doc.flags.get(DECISION_FLAG) is not _DECISION_TOKEN:
		own = employee_of(user)
		if not own or (doc.is_new() and frappe.db.get_value("Employee", own, "status") != "Active"):
			frappe.throw(_("Your login is not linked to an active Employee."), frappe.PermissionError)
		if doc.employee and doc.employee != own:
			frappe.throw(_("You can only file for yourself."), frappe.PermissionError)
		doc.employee = own
	if doc.doctype == REQUEST and doc.waiting_on != R.QLTT:
		doc.current_approver = None  # the named manager decides only their own step
	if doc.flags.get(DECISION_FLAG) is not _DECISION_TOKEN:
		if before is None:
			changed = [f for f in DECISION_FIELDS[doc.doctype] if f != "status" and doc.get(f)]
			changed += ["status"] if doc.status != R.DRAFT else []
		else:
			changed = _changed(doc, before, DECISION_FIELDS[doc.doctype])
		if changed:
			frappe.throw(_("{0} change only through the approval actions.").format(", ".join(changed)))


def check_delete(doc) -> None:
	"""Only a draft or a cancelled record is deleted: a decided one is the audit trail of a leave or an advance, and a
	deleted advance would keep its amount in Deleted Document. Cancel it instead."""
	if doc.status not in (R.DRAFT, R.CANCELLED):
		frappe.throw(_("Cancel the record instead of deleting it."))


def _changed(doc, before, fields) -> list[str]:
	# A form sends dates as text and the stored copy holds date objects: compare what they print.
	return [f for f in fields if str(doc.get(f) or "") != str(before.get(f) or "")]


# ---------------------------------------------------------------- deciders


def _hr_users() -> list[str]:
	return sorted({user for role in R.HR_ROLES for user in _enabled_holders(role)})


def first_approver(employee: str) -> str | None:
	"""The direct manager of the first step: the Employee's own leave approver, else the login of the Employee they
	report to, else the first leave approver of the nearest department up the tree that has one (hrms's order), never
	the requester; None leaves the step to HR."""
	own_user, leave_approver, reports_to, department = frappe.db.get_value(
		"Employee", employee, ["user_id", "leave_approver", "reports_to", "department"]
	)
	manager_user = (
		frappe.db.get_value("Employee", {"name": reports_to, "status": "Active"}, "user_id")
		if reports_to
		else None
	)
	department_approvers = []
	if department and (bounds := frappe.db.get_value("Department", department, ["lft", "rgt"])):
		for parent in frappe.get_all(
			"Department",
			filters={"lft": ["<=", bounds[0]], "rgt": [">=", bounds[1]]},
			order_by="lft desc",
			pluck="name",
		):
			department_approvers += frappe.get_all(
				"Department Approver",
				filters={"parent": parent, "parenttype": "Department", "parentfield": "leave_approvers"},
				order_by="idx asc",
				pluck="approver",
			)
	candidates = R.approver_candidates(leave_approver, manager_user, department_approvers)
	enabled = set(
		frappe.get_all("User", filters={"name": ["in", candidates or [""]], "enabled": 1}, pluck="name")
	)
	return next((user for user in candidates if user in enabled and user != own_user), None)


def employee_saved(doc, method=None) -> None:
	"""`on_update` of an Employee, another app's record: the waiting requests follow in a job of their own."""
	# Every save queues it: erp's hook gate (`child_app_hooks.py`) allows here a bare enqueue, no condition or `try`.
	frappe.enqueue(
		"vet_hrm.requests.approval.move_to_new_approver",
		queue="resolve",
		enqueue_after_commit=True,
		employee=doc.name,
		commit=True,
	)


def department_saved(doc, method=None) -> None:
	"""`on_update` of a Department: the requests that wait on its approvers follow in a job of their own."""
	frappe.enqueue(
		"vet_hrm.requests.approval.move_department_to_new_approver",
		queue="resolve",
		enqueue_after_commit=True,
		department=doc.name,
		commit=True,
	)


def move_to_new_approver(employee: str, commit: bool = False) -> None:
	"""The requests of `employee`, and of those who report to them, that wait on the direct manager go to the one named
	now, or to HR when there is none: otherwise a manager who is away holds a request that nobody else may decide. Safe
	to run again. `commit` is for the job (`_move_each`)."""
	_move_each([employee], commit)
	_move_each(_waiting_employees(reports_to=employee), commit)


def move_department_to_new_approver(department: str, commit: bool = False) -> None:
	"""The same for everyone in `department` and the departments under it, which take its approvers when they have none."""
	if bounds := frappe.db.get_value("Department", department, ["lft", "rgt"]):
		subtree = frappe.get_all(
			"Department", filters={"lft": [">=", bounds[0]], "rgt": ["<=", bounds[1]]}, pluck="name"
		)
		_move_each(_waiting_employees(department=["in", subtree]), commit)


def _waiting_employees(**filters) -> list[str]:
	"""The employees matching `filters` with a request that waits on their direct manager."""
	waiting = frappe.get_all(REQUEST, filters={"status": R.PENDING, "waiting_on": R.QLTT}, pluck="employee")
	return frappe.get_all(
		"Employee", filters={"name": ["in", waiting or [""]], **filters}, pluck="name", order_by="name"
	)


def _move_each(employees: list[str], commit: bool) -> None:
	for employee in employees:
		if commit:
			# One transaction per employee: no lock outlives its employee, and no read is older than its locks.
			frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the job's own, each move is complete
		_move(employee)


def _move(employee: str) -> None:
	"""A request that its own rules refuse to save (its leave was edited since) stays where it is and holds back no
	other."""
	# After the turn no `send` of theirs is half done, and of two quick saves the job that ends last has read the last
	# approver.
	_hold(employee)
	rows = frappe.db.get_values(
		REQUEST,
		{"employee": employee},
		["name", "status", "waiting_on"],
		order_by="name",
		for_update=True,
		as_dict=True,
	)
	waiting = [row.name for row in rows if row.status == R.PENDING and row.waiting_on == R.QLTT]
	if not waiting:
		return
	approver = first_approver(employee)
	for name in waiting:
		doc = _load(REQUEST, name)
		if doc.current_approver == approver:
			continue
		frappe.db.savepoint("vet_hrm_new_approver")
		try:
			_save(doc, current_approver=approver)
			bell(doc, deciders(doc), subject(doc, _("chờ bạn duyệt")))
		except frappe.ValidationError:
			frappe.db.rollback(save_point="vet_hrm_new_approver")
			log_error_without_locals(f"vet_hrm request {name} not moved to the new approver")


def deciders(doc) -> list[str]:
	"""Who decides what `doc` waits on now. Nobody decides their own request: when the requester is the only one a
	step names (the only holder of the board role at the CEO step, the only HR user at the HR step), the other enabled
	HR Managers decide it (Administrator holds that role too, so a step never has nobody)."""
	if doc.status != R.PENDING:
		return []
	if doc.doctype == ADVANCE:
		return sorted({*_hr_users(), *_enabled_holders(R.VIEWER)})
	if (
		doc.waiting_on == R.QLTT
		and doc.current_approver
		and frappe.db.get_value("User", doc.current_approver, "enabled")
	):
		users = [doc.current_approver]
	elif doc.waiting_on == R.CEO:
		users = _enabled_holders(R.VIEWER) or _enabled_holders("HR Manager")
	else:
		users = _hr_users()
	own = requester_user(doc)
	if set(users) - {own}:
		return users
	return [user for user in _enabled_holders("HR Manager") if user != own]


def actions(doc, user: str | None = None) -> dict:
	"""Which approval actions `user` may take on `doc` now: the buttons of the Desk form (`onload`); the actions check
	again."""
	user = user or frappe.session.user
	own = is_requester(doc, user)
	return {
		"send": doc.status == R.DRAFT and (own or is_hr(user)),
		"decide": may_decide(doc, user),
		"cancel": doc.status != R.CANCELLED and (is_hr(user) or (own and doc.status in R.OPEN)),
	}


def may_decide(doc, user: str | None = None) -> bool:
	user = user or frappe.session.user
	if doc.doctype == REQUEST:
		return waits_on(doc, user)
	own = is_requester(doc, user)
	return doc.status == R.PENDING and not own and reads_all_advances(user)


# ---------------------------------------------------------------- bell


def is_requester(doc, user: str) -> bool:
	return bool(doc.employee and frappe.db.get_value("Employee", doc.employee, "user_id") == user)


def pending_chain(doc) -> tuple:
	try:
		chain = R.steps(doc.approval_chain)
	except (ValueError, TypeError):
		frappe.throw(_("The request has no valid approval chain; cancel and file it again."))
	if doc.status != R.PENDING or doc.waiting_on not in chain:
		frappe.throw(_("The request is not waiting on a valid approval step."))
	return chain


def requester_user(doc) -> str | None:
	return frappe.db.get_value("Employee", doc.employee, "user_id")


def _what(doc) -> str:
	if doc.doctype == ADVANCE:
		return _("Đề nghị tạm ứng")
	return _("Đơn từ") if doc.get("is_health") else doc.request_type


def subject(doc, event: str) -> str:
	"""The bell's sentence: the kind of record, its state and the requester's name; never an amount or a reason, and
	never a health type (HR's to know: the bell of a manager or the board says "Đơn từ")."""
	return f"{_what(doc)} — {doc.employee_name or doc.employee}: {event}"


def phone(doc, approved: bool) -> None:
	"""The decision on the requester's phone (Web Push), once HR turned decision notices on in VET HR Settings: the
	kind of record only, never a name, a reason or an amount. The bell above is the one that always goes."""
	from vet_hrm import notices

	notices.decided(requester_user(doc), doc.name, _what(doc), approved)


def bell(doc, users, text: str) -> None:
	"""A notice in the Workspace bell (`NOTICE_SUBJECTS` of vet_contract.py) about `doc` to each of `users` who may read
	it, never to oneself: `notify_record` checks both again and opens the request's page."""
	with private.without_type():  # `subject` names no health type
		for user in sorted(set(filter(None, users)) - {frappe.session.user}):
			notify_record(doc.doctype, user, doc.name, text)


# ---------------------------------------------------------------- actions


def take_turn(*employees: str) -> None:
	"""Whatever files, sends, decides or cancels a request of an employee, or posts their leave, calls this before its
	first write: one at a time per employee, the others wait here. The order of the locks is the Employee, then the Leave
	Application, then the requests, so no two calls wait for each other. The Employee and not their requests: two people
	who both file the first one would find no row to wait on.

	Only the outermost call takes the turn, what it calls has it (`send_in_turn`, `approve_in_turn`): a rollback to a
	savepoint sets the counter below back to zero, so a second one could commit half of the work. A job keeps its own
	transaction and savepoints: only a web request is ended here, at its start."""
	if getattr(frappe.local, "request", None) and not frappe.db.transaction_writes:
		# What this call read before it had to wait is old by then: the next read sees what the one before it saved.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- nothing is written yet, only the read snapshot ends
	_hold(*employees)


def _hold(*employees: str) -> None:
	names = {"name": ["in", sorted({*employees})]}
	frappe.db.get_values("Employee", names, "name", order_by="name", for_update=True)


def _check_doctype(doctype: str) -> None:
	if doctype not in (REQUEST, ADVANCE):
		frappe.throw(_("Not a request DocType."), frappe.PermissionError)


def _load(doctype: str, name: str):
	"""The record, locked after the Leave Application it approves: the order of a submit, which reads its approval."""
	_check_doctype(doctype)
	if doctype == REQUEST and (leave := frappe.db.get_value(REQUEST, name, "leave_application")):
		frappe.db.get_value("Leave Application", leave, "name", for_update=True)
	return frappe.get_doc(doctype, name, for_update=True)


def _load_in_turn(doctype: str, name: str):
	_check_doctype(doctype)
	if employee := frappe.db.get_value(doctype, name, "employee"):
		take_turn(employee)
	return _load(doctype, name)


def _save(doc, **values) -> None:
	doc.update(values)
	doc.flags[DECISION_FLAG] = _DECISION_TOKEN
	try:
		doc.save(ignore_permissions=True, ignore_version=False)
	finally:
		doc.flags.pop(DECISION_FLAG, None)
	if not doc.flags.get(HOLD_TODO_FLAG):
		_sync_todo(doc)


# Set while `approve` walks several steps of one approver: the ToDo follow the last step only.
HOLD_TODO_FLAG = "vet_hold_todo"


def _sync_todo(doc) -> None:
	from vet_hrm.requests import my_work

	my_work.sync(doc)


def _close_leave(doc, status: str) -> None:
	"""A rejected or cancelled leave request leaves no open draft Leave Application behind: hrms counts an Open
	draft in its overlap check, so the person could not file the same days again."""
	if doc.doctype != REQUEST or not doc.leave_application:
		return
	if frappe.db.get_value("Leave Application", doc.leave_application, "docstatus") == 0:
		# `modified` moves on, so a form opened before cannot save its old Open status back.
		frappe.db.set_value("Leave Application", doc.leave_application, "status", status)


def _enter(doc, step: str | None) -> dict:
	"""The fields of a request that waits on `step` (none: decided)."""
	return {
		"waiting_on": step,
		"current_approver": first_approver(doc.employee) if step == R.QLTT else None,
	}


class SameRequest(frappe.ValidationError):
	"""The request asks again what another one of the same person asks."""


def _refuse_overlap(doc, statuses: tuple[str, ...], lock: bool = True) -> None:
	"""Every approved request counts (its pay, its workday credit, its leave), so none is sent or approved over another one
	of the same person in `statuses`: hourly overtime over the same hours, designer overtime with the same items on the
	same day, a leave over the same time and half of the day as any leave, any other as one of its own type. Touching ends
	are no overlap."""
	kinds = {
		row.name: row
		for row in frappe.get_all(
			"VET Request Type", fields=["name", "is_overtime", "is_health", "target_doctype"]
		)
	}
	kind = kinds[doc.request_type]
	start, end = frappe.utils.get_datetime(doc.start_at), frappe.utils.get_datetime(doc.end_at)
	# A locking read: a plain one could be older than the turn (`take_turn`) and miss what the call before just saved. By
	# employee alone, as `_move` reads them: a filter on the hours could lock the rows of other people.
	rows = frappe.db.get_values(
		REQUEST,
		{"employee": doc.employee},
		["name", "status", "request_type", "session", "start_at", "end_at", "leave_application", "is_health"],
		order_by="name",
		for_update=lock,
		as_dict=True,
	)
	rows = [row for row in rows if row.name != doc.name and row.status in statuses]
	if kind.is_overtime:
		for row in rows:
			if kinds[row.request_type].is_overtime and row.start_at < end and row.end_at > start:
				times = [at.strftime("%H:%M %d/%m/%Y") for at in (row.start_at, row.end_at)]
				frappe.throw(_("Trùng giờ với một đơn tăng ca khác, từ {0} đến {1}.").format(*times))
		return
	leave = kind.target_doctype == R.LEAVE_APPLICATION
	rows = [
		row
		for row in rows
		if row.request_type == doc.request_type
		or (leave and kinds[row.request_type].target_doctype == R.LEAVE_APPLICATION)
	]
	if doc.request_type == R.DESIGN_OVERTIME:
		rows = _with_the_items_of(doc, [row for row in rows if row.start_at.date() == start.date()], lock)
	else:
		by_day = leave or doc.request_type in R.ONE_DAY_TYPES
		asked = (start, end, doc.session)
		rows = [row for row in rows if R.overlap(asked, (row.start_at, row.end_at, row.session), by_day)]
		if leave:
			rows = _with_live_leave(rows)
	if not rows:
		return
	# Who decides a health request learns neither its type nor what became of another one (`self_service._without_type`).
	# HR may have changed the mark of the type since a request was sent, so any of the three marks makes it private.
	health = kind.is_health or doc.get("is_health") or any(row.is_health for row in rows)
	if health and not (is_hr() or is_requester(doc, frappe.session.user)):
		frappe.throw(_("Đơn này trùng với một đơn khác của người này. Hãy hỏi HR."), SameRequest)
	text = (
		_("Trùng với đơn {0} ngày {1} đã được duyệt. Cần sửa đơn đó thì nhờ HR huỷ trước.")
		if rows[0].status == R.APPROVED
		else _("Trùng với đơn {0} ngày {1} đang chờ duyệt.")
	)
	frappe.throw(text.format(rows[0].request_type, rows[0].start_at.strftime("%d/%m/%Y")), SameRequest)


def _with_the_items_of(doc, rows: list, lock: bool) -> list:
	"""The designer overtime requests among `rows` that list the items of `doc` with the same quantities."""
	items: dict[str, list] = {row.name: [] for row in rows}
	if rows:
		where = {"parent": ["in", list(items)], "parenttype": REQUEST}
		for row in frappe.db.get_values(
			"VET Designer OT Item", where, ["parent", "item", "quantity"], for_update=lock, as_dict=True
		):
			items[row.parent].append((row.item, int(row.quantity)))
	asked = sorted((row.item, int(row.quantity)) for row in doc.design_items)
	return [row for row in rows if sorted(items[row.name]) == asked]


def _with_live_leave(rows: list) -> list:
	"""The leave requests among `rows` whose Leave Application stands: HR may have cancelled a posted leave, and its
	approval stays approved. hrms refuses overlapping leaves itself, but not the same half of a day twice."""
	names = [row.leave_application for row in rows if row.leave_application]
	gone = names and frappe.get_all(
		"Leave Application",
		filters={"name": ["in", names]},
		or_filters={"docstatus": 2, "status": ["in", ["Cancelled", "Rejected"]]},
		pluck="name",
	)
	return [row for row in rows if row.leave_application not in gone]


def check_send(doc, lock: bool = True) -> str | None:
	"""The refusals of sending `doc`, and the approval chain a request is sent on. `lock` is off for an answer that sends
	nothing (`self_service.if_filed`): it holds up nobody's send."""
	# Locked, so that the approver is not named while the Employee is being saved.
	if frappe.db.get_value("Employee", doc.employee, "status", for_update=lock) != "Active":
		frappe.throw(_("Only an active employee can send a request."))
	if doc.doctype != REQUEST:
		return None
	_refuse_overlap(doc, (R.PENDING, R.APPROVED), lock)
	kind = frappe.db.get_value(
		"VET Request Type", doc.request_type, ["approval_chain", "chain_with_annual_leave"], as_dict=True
	)
	chain = (
		R.chain_of(kind.approval_chain, kind.chain_with_annual_leave, doc.uses_annual_leave) if kind else None
	)
	try:
		R.steps(chain)
	except ValueError:
		frappe.throw(_("The request type {0} has no valid approval chain.").format(doc.request_type))
	return chain


@frappe.whitelist(methods=["POST"])
def send(doctype: str, name: str) -> str:
	"""The requester (or HR) sends a draft for approval."""
	return _send(_load_in_turn(doctype, name))


def send_in_turn(doctype: str, name: str) -> str:
	"""`send` for a caller that took the turn of the employee (`take_turn`)."""
	return _send(_load(doctype, name))


def _send(doc) -> str:
	doc.check_permission("write")
	if doc.status != R.DRAFT:
		frappe.throw(_("Only a draft is sent."))
	values = {"status": R.PENDING}
	if chain := check_send(doc):
		values |= _enter(doc, R.steps(chain)[0])
		values["approval_chain"] = chain
	_save(doc, **values)
	bell(doc, deciders(doc), subject(doc, _("chờ bạn duyệt")))
	return doc.status


def _advance(doc, note: str | None = None) -> None:
	"""The current decider approves the step `doc` waits on: it moves to the next step of its chain, or is approved."""
	chain = pending_chain(doc)
	following = chain[chain.index(doc.waiting_on) + 1 :]
	values = {"decided_by": frappe.session.user, "decided_on": frappe.utils.now_datetime()}
	if note:
		values["decision_note"] = note
	values |= _enter(doc, following[0] if following else None)
	if not following:
		values["status"] = R.APPROVED
	_save(doc, **values)


@frappe.whitelist(methods=["POST"])
def approve(doctype: str, name: str) -> str:
	"""The decider of the current step approves: the request moves to the next step of its chain, or is approved.
	When the same user decides the next step too, that approval completes it: each such step is saved as approved by
	them with the note "same approver as the previous step" (one Version row each), so the audit trail keeps every step.
	Only consecutive steps: a later step another person decides still waits."""
	return _approve(_load_in_turn(doctype, name))


def approve_in_turn(name: str) -> str:
	"""`approve` of a request, for a caller that took the turn of the employee (`take_turn`)."""
	return _approve(_load(REQUEST, name))


def _approve(doc) -> str:
	doctype = doc.doctype
	if doctype == REQUEST:
		pending_chain(doc)
	if not may_decide(doc):
		frappe.throw(_("This request does not wait on you."), frappe.PermissionError)
	if doctype == REQUEST:
		# they reach this module on import
		from vet_hrm.requests.leave_split import refuse_over_balance
		from vet_hrm.requests.self_service import refuse_closed_year

		refuse_closed_year(doc)
		refuse_over_balance(doc)
		_refuse_overlap(doc, (R.APPROVED,))  # of two that wait, the first one approved stands
		doc.flags[HOLD_TODO_FLAG] = True
		try:
			_advance(doc)
			while doc.status == R.PENDING and waits_on(doc):
				_advance(doc, _("Same approver as the previous step"))
		finally:
			doc.flags.pop(HOLD_TODO_FLAG, None)
		_sync_todo(doc)
	else:
		_save(doc, status=R.APPROVED, decided_by=frappe.session.user, decided_on=frappe.utils.now_datetime())
	if doc.status == R.PENDING:
		bell(doc, deciders(doc), subject(doc, _("chờ bạn duyệt")))
	else:
		bell(doc, [requester_user(doc)], subject(doc, _("đã được duyệt")))
		phone(doc, True)
	return doc.status


@frappe.whitelist(methods=["POST"])
def reject(doctype: str, name: str, note: str | None = None) -> str:
	"""The decider of the current step rejects, with a reason (owner rule: no rejection without one); the requester is
	told, without the reason."""
	doc = _load_in_turn(doctype, name)
	if doctype == REQUEST:
		pending_chain(doc)
	if not may_decide(doc):
		frappe.throw(_("This request does not wait on you."), frappe.PermissionError)
	note = (note or "").strip()
	if not note:
		frappe.throw(_("Nhập lý do từ chối."))
	values = {
		"status": R.REJECTED,
		"decided_by": frappe.session.user,
		"decided_on": frappe.utils.now_datetime(),
		"decision_note": note,
	}
	if doctype == REQUEST:
		values |= _enter(doc, None)
	_save(doc, **values)
	_close_leave(doc, "Rejected")
	bell(doc, [requester_user(doc)], subject(doc, _("bị từ chối")))
	phone(doc, False)
	return doc.status


@frappe.whitelist(methods=["POST"])
def cancel(doctype: str, name: str) -> str:
	"""The requester cancels a draft or a pending request; HR cancels any that is not cancelled yet."""
	# A submit of the leave that read this approval finishes first, or waits for the cancel.
	doc = _load_in_turn(doctype, name)
	doc.check_permission("read")
	own = is_requester(doc, frappe.session.user)
	if doc.status == R.CANCELLED or not (is_hr() or (own and doc.status in R.OPEN)):
		frappe.throw(_("You cannot cancel this request."), frappe.PermissionError)
	leave = doc.leave_application if doctype == REQUEST else None
	if leave and frappe.db.get_value("Leave Application", leave, "docstatus", for_update=True) == 1:
		frappe.throw(_("Cancel the submitted Leave Application before cancelling its approval."))
	values = {"status": R.CANCELLED}
	if doctype == REQUEST:
		values |= _enter(doc, None)
	_save(doc, **values)
	_close_leave(doc, "Cancelled")
	bell(doc, [requester_user(doc)], subject(doc, _("đã bị huỷ")))  # HR's cancel: `bell` never rings oneself
	return doc.status


# ---------------------------------------------------------------- department approvers


def set_department_approvers(path: str, apply: int = 0) -> dict:
	"""Leave approvers of Departments from a JSON file `{department name: [user, ...]}` (the Base's `Người duyệt` of
	table 53 plus HR's list), in order; the first is the direct manager of a request and hrms's default leave
	approver. A dry-run (the default) only counts; `apply=1` replaces each listed department's leave approvers.

		bench --site <site> execute vet_hrm.requests.approval.set_department_approvers --kwargs '{"path": ...}'

	The report holds counts and department names only."""
	wanted = json.loads(Path(path).read_text(encoding="utf-8"))
	report = {"apply": bool(apply), "unchanged": 0, "changed": 0, "missing_department": [], "missing_user": 0}
	for department, users in sorted(wanted.items()):
		if not frappe.db.exists("Department", department):
			report["missing_department"].append(department)
			continue
		known = [u for u in users if frappe.db.exists("User", {"name": u, "enabled": 1})]
		report["missing_user"] += len(users) - len(known)
		doc = frappe.get_doc("Department", department)
		if [row.approver for row in doc.leave_approvers] == known:
			report["unchanged"] += 1
			continue
		report["changed"] += 1
		if apply:
			doc.set("leave_approvers", [{"approver": user} for user in known])
			doc.save(ignore_permissions=True)
	return report


def leave_request(leave, request_type: str) -> dict:
	"""What the request of a Leave Application asks."""
	return {
		"doctype": REQUEST,
		"employee": leave.employee,
		"request_type": request_type,
		# As the workday reads a half day that names no session (`api.py`).
		"session": (leave.custom_session or R.MORNING) if leave.half_day else R.FULL_DAY,
		"start_at": f"{leave.from_date} 00:00:00",
		"end_at": f"{leave.to_date} 23:59:59",
		"uses_annual_leave": int(leave.leave_type == R.ANNUAL_LEAVE),
	}


# Native leave keeps its ledger; the companion records only the approval chain.
@frappe.whitelist(methods=["POST"])
def request_leave_approval(name: str) -> str:
	if employee := frappe.db.get_value("Leave Application", name, "employee"):
		take_turn(employee)
	return request_leave_approval_in_turn(name)


def request_leave_approval_in_turn(name: str) -> str:
	"""`request_leave_approval` for a caller that took the turn of the employee (`take_turn`)."""
	from vet_hrm.requests.guards import leave_fingerprint, leave_kind

	leave = frappe.get_doc("Leave Application", name, for_update=True)
	leave.check_permission("write")
	if leave.docstatus != 0 or leave.status not in ("Open", "Approved"):
		frappe.throw(_("Only a draft Leave Application can request approval."))
	kind = leave_kind(leave)
	fingerprint = leave_fingerprint(leave)
	# One live approval per leave: an approval of details the leave no longer has is cancelled, so it can neither be
	# decided later nor come back when the leave is edited back.
	current = None
	live = [R.DRAFT, R.PENDING, R.APPROVED]
	table = frappe.qb.DocType(REQUEST)
	for row in (  # a locking read sees the rows a concurrent ask committed meanwhile
		frappe.qb.from_(table)
		.select(table.name, table.leave_fingerprint)
		.where((table.leave_application == name) & table.status.isin(live))
		.orderby(table.creation)
		.for_update()
		.run(as_dict=True)
	):
		if row.leave_fingerprint == fingerprint and current is None:
			current = row.name
			continue
		stale = frappe.get_doc(REQUEST, row.name, for_update=True)
		if stale.status in live:
			_save(stale, status=R.CANCELLED, **_enter(stale, None))
	if current:
		return current
	doc = frappe.get_doc(
		leave_request(leave, kind.name)
		| {"status": R.DRAFT, "leave_application": name, "leave_fingerprint": fingerprint}
	)
	# Check filing identity before granting the server-only initialization token.
	if not is_hr() and not is_requester(doc, frappe.session.user):
		frappe.throw(_("You can only file for yourself."), frappe.PermissionError)
	doc.flags[DECISION_FLAG] = _DECISION_TOKEN
	try:
		doc.insert(ignore_permissions=True)
	finally:
		doc.flags.pop(DECISION_FLAG, None)
	send_in_turn(REQUEST, doc.name)
	return doc.name


@frappe.whitelist(methods=["GET"])
def leave_awaiting_submit() -> list[dict]:
	"""HR's list of Leave Applications whose approval is done but which are not submitted yet (no ledger row): the
	leave name and its dates only. Submitting stays HR's step."""
	if not is_hr():
		frappe.throw(_("Only HR reads this list."), frappe.PermissionError)
	from vet_hrm.requests.guards import leave_fingerprint

	leave, request = frappe.qb.DocType("Leave Application"), frappe.qb.DocType(REQUEST)
	# shortcut: the oldest 500 only, enough while HR submits daily; page it if the backlog ever grows past that.
	rows = (
		frappe.qb.from_(leave)
		.join(request)
		.on(request.leave_application == leave.name)
		.select(
			leave.name,
			leave.employee,
			leave.leave_type,
			leave.custom_request_type,
			leave.from_date,
			leave.to_date,
			leave.half_day,
			leave.half_day_date,
			leave.custom_session,
			leave.total_leave_days,
			request.leave_fingerprint,
		)
		.where((request.status == R.APPROVED) & (leave.docstatus == 0))
		.orderby(leave.from_date)
		.orderby(leave.name)
		.limit(500)
		.run(as_dict=True)
	)
	# An edited leave needs a new approval first: only a leave that still has the approved fingerprint is listed.
	return [
		{"name": row.name, "from_date": row.from_date, "to_date": row.to_date}
		for row in rows
		if leave_fingerprint(row) == row.leave_fingerprint
	]
