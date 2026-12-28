"""Which ERP User is which Employee: `Employee.user_id`, bound once per employee by `provision`, read by everything
self-service through `employee_of`.

    bench --site <site> execute vet_hrm.identity.provision --kwargs '{"dump_dir": ..., "report_path": ...}'

- The identity e-mail of an active Employee is its Lark user's e-mail from table 19 when the dump carries one, else
  `company_email`. Both set and different: refused (`email_mismatch`), HR decides.
- `provision` binds every active, unbound Employee with an identity e-mail: it creates the ERP User when missing
  (enabled, no welcome mail; staff log in with the Lark button, which links by e-mail), sets `user_id` with
  `create_user_permission` (a User Permission limits the user to their own Employee) and stamps
  `custom_vn_user_confirmed_on`. It refuses an e-mail on two Employees, a disabled User, a User bound to another
  Employee, a User holding another Employee User Permission and a User holding Administrator, System Manager,
  HR Manager or HR User, and lists them by employee id.
- The one Employee User Permission of a bound user is what `vet_erp` calls bound (`employee_bound`): for every DocType
  and with `hide_descendants` (Employee is a tree: without it the permission reaches every report below). A bound
  Employee whose permission differs (scoped to a DocType, without `hide_descendants`, a duplicate) is corrected in place.
- A bound `user_id` is never changed here: an identity e-mail that differs from it is listed as `drift`. A bound
  Employee missing its User Permission gets it (the Lark import refuses to run while an Employee-role user reads every
  profile). A `user_id` HR set by hand is listed in `needs_confirm` by employee id and confirmed only when the
  operator names that id in `confirm_manual`.
- A dry-run (the default) writes nothing and lists in `planned` the employee ids it would bind, give a new User,
  permit and confirm. `apply=1` needs `confirm` equal to the site name and the site config flag of the Lark import,
  and a dump (when given) that is fresh and before the cutover. It takes the import's lock: the two never run at once.
- HR provisions one joiner with the POST method `provision_employee` (HR Manager): a dry-run unless `apply=1`, with the
  same guards.
- HR also links by hand an account that exists to an Employee without one: `link_options` (the preview) and
  `link_account`. Only the account of an e-mail of the profile (company first, else personal) that no other Employee
  has. Never replaces a link; accounts with elevated roles and HR's own stay with an administrator. Writes a sensitive action log.
- `possible_duplicate` lists the employee ids of a planned bind where another enabled, unbound User has the same name or
  the company mailbox name inside its own: the person may already work on that account. A warning only: HR corrects
  the identity e-mail to the account in use, or goes on. A hand-set `user_id` alone ends in `drift`.
- The confirmation fields sit at a permlevel no role has a rule on: only this code writes them.
- The report holds counts and employee ids, never a name or an e-mail.
"""

import collections
import json
import unicodedata

import frappe
from frappe import _
from frappe.permissions import add_user_permission
from frappe.utils import cint, now_datetime
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock

from vet_hrm import access_fields, lark_map
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER, FLAG, KEY, LOCK, dump_problems

ROW = "vet_hrm_identity_row"
# An Employee is never bound to an account that can see or change everyone's data.
PRIVILEGED = {"Administrator", "System Manager", "HR Manager", "HR User"}
# `link_account` also leaves to an administrator an account that reads pay or the books.
ELEVATED = PRIVILEGED | {
	access_fields.VIEWER,
	access_fields.PAYER,
	"VET Payroll Reader",
	"Accounts Manager",
	"Accounts User",
	"VET Accountant",
	"VET Accounting Approver",
	"VET Accounting Deputy",
	"VET Accounting Operator",
	"VET Finance",
}


def employee_of(user: str | None) -> str | None:
	"""The Employee whose confirmed `user_id` is `user`, or None (Guest, an unbound or unconfirmed user)."""
	if not user or user == "Guest":
		return None
	names = frappe.get_all(
		"Employee",
		{"user_id": user, CONFIRMED_USER: user, CONFIRMED: ["is", "set"], "status": ["!=", "Left"]},
		pluck="name",
		limit=2,
	)
	return names[0] if len(names) == 1 else None


def provision(
	dump_dir: str | None = None,
	report_path: str | None = None,
	apply: int = 0,
	confirm: str | None = None,
	employee: str | None = None,
	confirm_manual: list[str] | None = None,
) -> dict:
	"""Bind the active Employees (or only `employee`) to their ERP Users; the e-mails of table 19 come from the dump at
	`dump_dir` when given. `confirm_manual` names the Employees whose hand-set `user_id` the operator reviewed (see
	`needs_confirm`). Returns the report, also written to `report_path` (0600) when given. A dry-run unless `apply`."""
	apply = bool(cint(apply))
	problems = _apply_problems(confirm) if apply else []
	lark_emails = {}
	if dump_dir:
		dump = lark_map.load_dump(dump_dir)
		problems += dump_problems(dump) if apply else []
		users, _problems = lark_map.lark_users(dump)
		lark_emails = {
			lark_map.legacy_key(lark_map.F.EMPLOYEES, record_id): user["email"]
			for record_id, user in users.items()
			if user["email"]
		}
	if problems:
		raise frappe.ValidationError("Identity provisioning refused: " + "; ".join(problems))
	report = _provision(lark_emails, apply, employee, frozenset(confirm_manual or ()))
	if report_path:
		lark_map.write_private(report_path, json.dumps(report, indent=1, default=str))
	return report


@frappe.whitelist(methods=["POST"])
def provision_employee(employee: str, apply: int = 0, confirm: str | None = None) -> dict:
	"""HR binds one active Employee (a joiner) to its ERP User by its company e-mail: a dry-run unless `apply`."""
	frappe.only_for("HR Manager")
	if not isinstance(employee, str) or not employee.strip():
		raise frappe.ValidationError("employee must be a nonempty Employee identifier")
	apply = bool(cint(apply))
	if apply and (problems := _apply_problems(confirm)):
		raise frappe.ValidationError("Identity provisioning refused: " + "; ".join(problems))
	return _provision({}, apply, employee)


@frappe.whitelist(methods=["GET"])
def link_options(employee: str) -> dict:
	"""The preview of `link_account`: the employee, and the account of an e-mail of the profile or why HR cannot link
	it."""
	frappe.only_for("HR Manager")
	row = _linkable(employee)
	user, matched = _account_of(row)
	problem = _account_problem(user, row)
	account = None
	if not problem:
		full_name = frappe.db.get_value("User", user, "full_name") or ""
		account = {"user": user, "full_name": full_name, "matched": matched}
	return {"employee": _shown(row), "account": account, "problem": problem}


@frappe.whitelist(methods=["POST"])
def link_account(employee: str, user: str, shown: dict) -> dict:
	"""HR Manager links `user` to an Active Employee without an account. `shown` is what the preview showed (the
	employee of `link_options`, the account's `user` and `full_name`): a change since is refused."""
	frappe.only_for("HR Manager")
	from vet_erp.contract.access import log_sensitive_action  # here: see `own_employee` of checkin

	try:
		# The lock of `provision`, held over the commit, and locking reads: two employees never get one account.
		with filelock(LOCK, timeout=0):
			row = _linkable(employee, for_update=True)
			if problem := _account_problem(user, row, for_update=True):
				frappe.throw(problem)
			full_name = frappe.db.get_value("User", user, "full_name") or ""
			if shown != {**_shown(row), "user": user, "full_name": full_name}:
				frappe.throw(_("Thông tin đã đổi từ lúc xem trước. Đóng cửa sổ, mở lại và kiểm tra."))
			_bind(row.name, user, create=False)
			frappe.get_doc("Employee", row.name).add_comment("Info", _("Gắn tài khoản {0}.").format(user))
			# `full_name` is the one from before the bind, which may rewrite the User's name.
			log_sensitive_action(
				"Link employee account",
				f"Employee/{row.name}",
				f"account {user}, former full name {full_name}",
			)
			_commit()
	except LockTimeoutError:
		frappe.throw(_("Hệ thống đang cập nhật tài khoản. Thử lại sau ít phút."))
	return {"employee": row.name, "user": user}


def _linkable(employee: str, for_update: bool = False) -> dict:
	"""The Active Employee without an account that the session user may write, or a refusal."""
	frappe.has_permission("Employee", "write", doc=employee, throw=True)
	row = frappe.db.get_value(
		"Employee",
		employee,
		[
			"name",
			"status",
			"user_id",
			"employee_number",
			"employee_name",
			"department",
			"date_of_joining",
			"company_email",
			"personal_email",
		],
		as_dict=True,
		for_update=for_update,
	)
	if not row or row.status != "Active":
		frappe.throw(_("Chỉ gắn được tài khoản cho nhân viên đang làm việc."))
	if row.user_id:
		frappe.throw(_("Nhân viên này đã có tài khoản. Đổi hoặc gỡ tài khoản là việc của quản trị viên."))
	return row


def _shown(row: dict) -> dict:
	"""What the preview says about the employee: no pay, personal or bank value."""
	return {
		"employee": row.name,
		"employee_number": row.employee_number or "",
		"employee_name": row.employee_name or "",
		"department": row.department or "",
		"date_of_joining": str(row.date_of_joining or ""),
		"company_email": lark_map.email(row.company_email) or "",
	}


def _addresses(employee: dict) -> dict[str, str]:
	"""The e-mails of the profile, normalised as `provision` does, the company one first."""
	both = {
		"company": lark_map.email(employee.company_email),
		"personal": lark_map.email(employee.personal_email),
	}
	return {kind: address for kind, address in both.items() if address}


def _account_of(employee: dict) -> tuple[str | None, str | None]:
	"""The account of an e-mail of the profile and which e-mail: an enabled one first, the company one before the
	personal one. An enabled one that is refused is not replaced by the other."""
	found = [
		(account, kind)
		for kind, address in _addresses(employee).items()
		if (account := frappe.db.get_value("User", address, ["name", "enabled"], as_dict=True))
	]
	account, kind = min(found, key=lambda pair: not pair[0].enabled, default=(None, None))
	return account and account.name, kind


def _account_problem(user: str | None, employee: dict, for_update: bool = False) -> str | None:
	"""Why HR may not link `user` to the row `employee`, or None."""
	from vet_erp.contract.access import is_partner  # here: see `own_employee` of checkin
	from vet_erp.contract.payroll import ROLE as LEDGER_ROLE

	addresses = _addresses(employee).values()
	if not addresses:
		return _("Hồ sơ chưa có email. Ghi email người này dùng để đăng nhập vào hồ sơ trước.")
	account = user and frappe.db.get_value(
		"User", user, ["name", "enabled", "user_type"], as_dict=True, for_update=for_update
	)
	# The exact name: the database ignores case, the role and session checks below do not.
	if not account or account.name != user or user in ("Administrator", "Guest"):
		return _("Chưa có tài khoản nào dùng email trên hồ sơ. Nhờ quản trị viên tạo.")
	if not account.enabled or account.user_type != "System User":
		return _("Tài khoản đã khoá hoặc không phải tài khoản nội bộ.")
	if user == frappe.session.user:
		return _("Không tự gắn tài khoản của chính mình. Nhờ quản trị viên.")
	if frappe.db.get_value("Employee", {"user_id": user}, "name", for_update=for_update):
		return _("Tài khoản đã gắn với một hồ sơ nhân viên.")
	if set(frappe.get_roles(user)) & (ELEVATED | {LEDGER_ROLE}):
		return _("Tài khoản có quyền quản trị, nhân sự, lương hoặc kế toán. Nhờ quản trị viên gắn.")
	# shortcut: the field is read by name; `vet_erp.contract` should export the agent check.
	if not frappe.get_meta("User").has_field("vet_agent_kind"):
		return _("Không kiểm tra được tài khoản máy tự động. Nhờ quản trị viên gắn.")
	if frappe.db.get_value("User", user, "vet_agent_kind") or is_partner(user):
		return _("Tài khoản của đối tác hoặc máy tự động, không phải của nhân viên.")
	if _other_employee_permission(employee.name, user):
		return _("Tài khoản đang được cấp quyền xem hồ sơ của nhân viên khác. Nhờ quản trị viên.")
	if user.lower() not in addresses:
		return _("Chỉ gắn được tài khoản đúng email trên hồ sơ. Nhờ quản trị viên gắn.")
	others = frappe.get_all("Employee", {"name": ["!=", employee.name]}, ["company_email", "personal_email"])
	if user.lower() in {
		lark_map.email(value) for row in others for value in (row.company_email, row.personal_email)
	}:
		return _("Email này cũng ghi trên hồ sơ của nhân viên khác. Nhờ quản trị viên gắn.")
	if user != _account_of(employee)[0]:
		return _("Email công ty trên hồ sơ đã có tài khoản. Chỉ gắn được tài khoản đó.")
	return None


def _apply_problems(confirm: str | None) -> list[str]:
	problems = []
	if confirm != frappe.local.site:
		problems.append("confirm must be the site name")
	if not frappe.conf.get(FLAG) and not frappe.in_test:
		problems.append(f"site config {FLAG} is not set")
	return problems


def _provision(
	lark_emails: dict[str, str], apply: bool, only: str | None, confirm_manual: frozenset[str] = frozenset()
) -> dict:
	"""The counts are what the run planned; `errors` lists the employees whose writes failed and were rolled back."""
	with filelock(LOCK, timeout=0):
		report = _bind_all(lark_emails, only, confirm_manual)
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


def _privileged(user: str) -> bool:
	return user == "Administrator" or bool(PRIVILEGED & set(frappe.get_roles(user)))


def _bind_all(lark_emails: dict[str, str], only: str | None, confirm_manual: frozenset[str]) -> dict:
	"""What to do for each active Employee, from reads only."""
	report = {
		"site": frappe.local.site,
		"counts": collections.Counter(),
		"refused": collections.defaultdict(list),
		"drift": [],
		"needs_confirm": [],
		"errors": [],
		"possible_duplicate": [],
		"to_bind": {},
		"to_fix": {},
	}
	active = frappe.get_all(
		"Employee",
		{"status": "Active"},
		["name", "employee_name", "company_email", "user_id", KEY, CONFIRMED, CONFIRMED_USER],
		order_by="name",
	)
	bound_to = collections.defaultdict(list)  # Employees of any status
	for user, name in frappe.get_all(
		"Employee", {"user_id": ["is", "set"]}, ["user_id", "name"], as_list=True
	):
		bound_to[user.lower()].append(name)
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
			# A user_id HR set by hand: confirmed once an identity e-mail agrees with it and the operator names it.
			fix = {
				"permit": not _permitted(row.name, row.user_id),
				"confirm": bool(known[row.name])
				and (not row[CONFIRMED] or row[CONFIRMED_USER] != row.user_id),
			}
			if not any(fix.values()):
				report["counts"]["already_bound"] += 1
				continue
			if _privileged(row.user_id):
				report["refused"]["user_privileged"].append(row.name)
				continue
			if len(bound_to[row.user_id.lower()]) > 1:
				report["refused"]["user_bound_elsewhere"].append(row.name)
				continue
			if _other_employee_permission(row.name, row.user_id):
				report["refused"]["employee_permission_elsewhere"].append(row.name)
				continue
			if fix["confirm"] and row.name not in confirm_manual:
				report["needs_confirm"].append(row.name)
				fix["confirm"] = False
			if any(fix.values()):
				report["to_fix"][row.name] = fix
				report["counts"]["permission_added"] += fix["permit"]
				report["counts"]["confirmed"] += fix["confirm"]
			continue
		if "@" not in address:
			reason = address
		elif per_address[address] > 1:
			reason = "email_on_two_employees"
		elif address in bound_to:
			reason = "user_bound_elsewhere"
		elif (enabled := frappe.db.get_value("User", address, "enabled")) is not None and not enabled:
			reason = "user_disabled"
		elif enabled is not None and _privileged(address):
			reason = "user_privileged"
		elif _other_employee_permission(row.name, address):
			reason = "employee_permission_elsewhere"
		else:
			create = enabled is None
			report["to_bind"][row.name] = (address, create)
			report["counts"]["bound"] += 1
			report["counts"]["user_created"] += create
			continue
		report["refused"][reason].append(row.name)
	if report["to_bind"]:
		names = {row.name: row.employee_name for row in active}
		free = [
			user
			for user in frappe.get_all("User", {"enabled": 1}, ["name", "full_name"])
			if user.name.lower() not in bound_to and user.name.lower() not in per_address
		]
		report["possible_duplicate"] = sorted(
			name
			for name, (address, _create) in report["to_bind"].items()
			if any(_same_person(names[name], address, user) for user in free)
		)
	report["planned"] = {  # employee ids only: what an apply would do, for the operator to review
		"bind": sorted(report["to_bind"]),
		"create_user": sorted(name for name, (_, create) in report["to_bind"].items() if create),
		"permit": sorted(name for name, fix in report["to_fix"].items() if fix["permit"]),
		"confirm": sorted(name for name, fix in report["to_fix"].items() if fix["confirm"]),
	}
	report["counts"], report["refused"] = dict(report["counts"]), dict(report["refused"])
	return report


def _name_words(name: str | None) -> list[str]:
	"""The words of a name without accents, case or order: accounts write names in both orders, some without accents."""
	plain = unicodedata.normalize("NFD", (name or "").lower().replace("đ", "d"))
	return sorted("".join(c for c in plain if not unicodedata.combining(c)).split())


def _same_person(employee_name: str | None, address: str, user: dict) -> bool:
	"""Whether `user`, another account than `address`, looks like the same person: the same name, or the mailbox name of
	`address` inside its own (five letters or more, shorter ones match by chance)."""
	if user.name.lower() == address.lower():
		return False
	mailbox, words = address.lower().split("@")[0], _name_words(employee_name)
	return bool(words and words == _name_words(user.full_name)) or (
		len(mailbox) >= 5 and mailbox in user.name.lower().split("@")[0]
	)


def _permitted(employee: str, user: str) -> bool:
	"""What `vet_erp` accepts as bound (`employee_bound`): the user's only Employee User Permission, on `employee`, for
	every DocType and without its reports."""
	rows = frappe.get_all(
		"User Permission",
		{"allow": "Employee", "user": user},
		["for_value", "apply_to_all_doctypes", "hide_descendants"],
	)
	return (
		len(rows) == 1
		and rows[0].for_value == employee
		and bool(rows[0].apply_to_all_doctypes)
		and bool(rows[0].hide_descendants)
	)


def _other_employee_permission(employee: str, user: str) -> bool:
	"""An Employee User Permission of `user` on another Employee: the role would read it too, and `_permit` does not
	delete what someone else granted."""
	return bool(
		frappe.db.exists(
			"User Permission", {"allow": "Employee", "user": user, "for_value": ["!=", employee]}
		)
	)


def _permit(employee: str, user: str) -> None:
	"""Leave `user` with exactly one User Permission on `employee`, for every DocType and with `hide_descendants`: the
	one that is already right, else the oldest one corrected in place, else a new one; duplicates are deleted."""
	own = frappe.get_all(
		"User Permission",
		{"allow": "Employee", "user": user, "for_value": employee},
		["name", "apply_to_all_doctypes", "hide_descendants"],
		order_by="creation, name",
	)
	if not own:
		add_user_permission("Employee", employee, user, ignore_permissions=True, hide_descendants=1)
		return
	keep = next((row for row in own if row.apply_to_all_doctypes and row.hide_descendants), own[0])
	for row in own:
		if row.name != keep.name:
			frappe.delete_doc("User Permission", row.name, ignore_permissions=True, force=True)
	permission = frappe.get_doc("User Permission", keep.name)
	if not (permission.apply_to_all_doctypes and permission.hide_descendants) or permission.applicable_for:
		permission.update({"apply_to_all_doctypes": 1, "applicable_for": None, "hide_descendants": 1})
		permission.save(ignore_permissions=True)


def _fix(employee: str, permit: bool, confirm: bool) -> None:
	if permit:
		_permit(employee, frappe.db.get_value("Employee", employee, "user_id"))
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
	doc.save(ignore_permissions=True)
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
