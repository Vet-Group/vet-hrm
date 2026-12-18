"""Which ERP User is which Employee: `Employee.user_id`, bound once per employee by `provision`, read by everything
self-service through `employee_of`.

    bench --site <site> execute vet_hrm.identity.provision --kwargs '{"dump_dir": ..., "report_path": ...}'

- The identity e-mail of an active Employee is its Lark user's e-mail from table 19 when the dump carries one, else
  `company_email`. Both set and different: refused (`email_mismatch`), HR decides.
- `provision` binds every active, unbound Employee with an identity e-mail: it creates the ERP User when missing
  (enabled, no role, no welcome mail; staff log in with the Lark button, which links by e-mail), sets `user_id` with
  `create_user_permission` (a User Permission limits the user to their own Employee) and stamps
  `custom_vn_user_confirmed_on`. It refuses an e-mail on two Employees, a disabled User and a User bound to another
  Employee, and lists them by employee id.
- A bound `user_id` is never changed here: an identity e-mail that differs from it is listed as `drift`. A bound
  Employee missing its User Permission gets it (the Lark import refuses to run while an Employee-role user reads every
  profile), and a `user_id` HR set by hand is confirmed once an identity e-mail agrees with it.
- A dry-run (the default) writes nothing. `apply=1` needs `confirm` equal to the site name and the site config flag of
  the Lark import. It takes the import's lock: the two never run at once.
- HR provisions one joiner with the POST method `provision_employee` (HR Manager).
- The report holds counts and employee ids, never a name or an e-mail.
"""

import collections
import json

import frappe
from frappe.permissions import add_user_permission
from frappe.utils import cint, now_datetime
from frappe.utils.synchronization import filelock

from vet_hrm import lark_map
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER, FLAG, KEY, LOCK

ROW = "vet_hrm_identity_row"


def employee_of(user: str | None) -> str | None:
	"""The Employee whose confirmed `user_id` is `user`, or None (Guest, an unbound or unconfirmed user)."""
	if not user or user == "Guest":
		return None
	names = frappe.get_all(
		"Employee", {"user_id": user, CONFIRMED_USER: user, CONFIRMED: ["is", "set"]}, pluck="name", limit=2
	)
	return names[0] if len(names) == 1 else None


def provision(
	dump_dir: str | None = None,
	report_path: str | None = None,
	apply: int = 0,
	confirm: str | None = None,
	employee: str | None = None,
) -> dict:
	"""Bind the active Employees (or only `employee`) to their ERP Users; the e-mails of table 19 come from the dump at
	`dump_dir` when given. Returns the report, also written to `report_path` (0600) when given. A dry-run unless
	`apply`."""
	apply = bool(cint(apply))
	if apply:
		problems = []
		if confirm != frappe.local.site:
			problems.append("confirm must be the site name")
		if not frappe.conf.get(FLAG) and not frappe.in_test:
			problems.append(f"site config {FLAG} is not set")
		if problems:
			raise frappe.ValidationError("Identity provisioning refused: " + "; ".join(problems))
	lark_emails = {}
	if dump_dir:
		users, _problems = lark_map.lark_users(lark_map.load_dump(dump_dir))
		lark_emails = {
			lark_map.legacy_key(lark_map.F.EMPLOYEES, record_id): user["email"]
			for record_id, user in users.items()
			if user["email"]
		}
	report = _provision(lark_emails, apply, employee)
	if report_path:
		lark_map.write_private(report_path, json.dumps(report, indent=1, default=str))
	return report


@frappe.whitelist(methods=["POST"])
def provision_employee(employee: str) -> dict:
	"""HR binds one active Employee (a joiner) to its ERP User by its company e-mail."""
	frappe.only_for("HR Manager")
	if not isinstance(employee, str) or not employee.strip():
		raise frappe.ValidationError("employee must be a nonempty Employee identifier")
	return _provision({}, True, employee)


def _provision(lark_emails: dict[str, str], apply: bool, only: str | None) -> dict:
	"""The counts are what the run planned; `errors` lists the employees whose writes failed and were rolled back."""
	with filelock(LOCK, timeout=0):
		report = _bind_all(lark_emails, only)
		to_bind, to_fix = report.pop("to_bind"), report.pop("to_fix")
		report["mode"] = "apply" if apply else "dry-run"
		if apply:
			for name, (address, create) in to_bind.items():
				_guarded(report, name, lambda n=name, a=address, c=create: _bind(n, a, c))
			for name, fix in to_fix.items():
				_guarded(report, name, lambda n=name, f=fix: _fix(n, **f))
			try:
				_commit()
			except Exception:
				frappe.db.rollback()
				raise
	return report


def _commit() -> None:
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- finish the standalone operation before releasing its lock


def _bind_all(lark_emails: dict[str, str], only: str | None) -> dict:
	"""What to do for each active Employee, from reads only."""
	report = {
		"site": frappe.local.site,
		"counts": collections.Counter(),
		"refused": collections.defaultdict(list),
		"drift": [],
		"errors": [],
		"to_bind": {},
		"to_fix": {},
	}
	active = frappe.get_all(
		"Employee",
		{"status": "Active"},
		["name", "company_email", "user_id", KEY, CONFIRMED, CONFIRMED_USER],
		order_by="name",
	)
	bound_to = {  # Employees of any status
		user.lower(): name
		for user, name in frappe.get_all(
			"Employee", {"user_id": ["is", "set"]}, ["user_id", "name"], as_list=True
		)
	}
	identity, known = {}, {}
	for row in active:
		lark, company = lark_emails.get(row.get(KEY)), lark_map.email(row.company_email)
		known[row.name] = {lark, company} - {None}
		if lark and company and lark != company:
			identity[row.name] = "email_mismatch"
		else:
			identity[row.name] = lark or company or "no_email"
	# A refused mismatch still claims both addresses; neither may be assigned to another employee.
	per_address = collections.Counter(address for claims in known.values() for address in claims)
	if only and only not in identity:
		report["refused"]["not_active"].append(only)
	for row in active:
		if only and row.name != only:
			continue
		address = identity[row.name]
		if row.user_id:
			if known[row.name] - {row.user_id.lower()}:
				report["drift"].append(row.name)
				continue
			# A user_id HR set by hand: confirmed once an identity e-mail agrees with it.
			fix = {
				"permit": not _permitted(row.name, row.user_id),
				"confirm": bool(known[row.name])
				and (not row[CONFIRMED] or row[CONFIRMED_USER] != row.user_id),
			}
			if any(fix.values()):
				report["to_fix"][row.name] = fix
				report["counts"]["permission_added"] += fix["permit"]
				report["counts"]["confirmed"] += fix["confirm"]
			else:
				report["counts"]["already_bound"] += 1
			continue
		if "@" not in address:
			reason = address
		elif per_address[address] > 1:
			reason = "email_on_two_employees"
		elif address in bound_to:
			reason = "user_bound_elsewhere"
		elif (enabled := frappe.db.get_value("User", address, "enabled")) is not None and not enabled:
			reason = "user_disabled"
		else:
			create = enabled is None
			report["to_bind"][row.name] = (address, create)
			report["counts"]["bound"] += 1
			report["counts"]["user_created"] += create
			continue
		report["refused"][reason].append(row.name)
	report["counts"], report["refused"] = dict(report["counts"]), dict(report["refused"])
	return report


def _permitted(employee: str, user: str) -> bool:
	return any(
		row.apply_to_all_doctypes or row.applicable_for == "Employee"
		for row in frappe.get_all(
			"User Permission",
			{"allow": "Employee", "for_value": employee, "user": user},
			["apply_to_all_doctypes", "applicable_for"],
		)
	)


def _fix(employee: str, permit: bool, confirm: bool) -> None:
	if permit:
		add_user_permission(
			"Employee",
			employee,
			frappe.db.get_value("Employee", employee, "user_id"),
			ignore_permissions=True,
		)
	if confirm:
		frappe.db.set_value(
			"Employee",
			employee,
			{CONFIRMED: now_datetime(), CONFIRMED_USER: frappe.db.get_value("Employee", employee, "user_id")},
			update_modified=False,
		)


def _bind(employee: str, address: str, create: bool) -> None:
	doc = frappe.get_doc("Employee", employee)
	if create:
		frappe.get_doc(
			{
				"doctype": "User",
				"email": address,
				"first_name": doc.first_name,
				"enabled": 1,
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
	doc.user_id = address
	doc.create_user_permission = 1
	doc.set(CONFIRMED, now_datetime())
	doc.set(CONFIRMED_USER, address)
	doc.save(ignore_permissions=True, ignore_version=True)
	# ERPNext adds it only for an editor allowed to write User Permissions.
	if not _permitted(employee, address):
		_fix(employee, permit=True, confirm=False)


def _guarded(report: dict, employee: str, work) -> None:
	"""One employee's writes, rolled back alone on an error reported by type only (a message can name the person)."""
	frappe.db.savepoint(ROW)
	try:
		work()
	except Exception as e:
		frappe.db.rollback(save_point=ROW)
		frappe.local.message_log = []
		report["errors"].append({"employee": employee, "error": type(e).__name__})
