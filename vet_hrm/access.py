"""The walls around pay and personal data, from the lists of `access_fields`.

- `apply`: roles, the full permission rules of the pay DocTypes, Employee Grievance, Appraisal Cycle and Tag Link, no rule for
  System Manager on attendance, check-ins and the leave ledger, field levels, list, filter and
  global-search flags, report roles (Custom Role), print format roles, settings and read tracking. Run by a patch, at install and after
  every migrate (hrms re-syncs its standard records on migrate); it writes only what differs.
- `revert`: puts back the rules, Property Setters, report roles and print-format roles kept before `apply` first
  changed them (`access_restore`); the roles and settings stay.
- `inventory`: `bench --site <site> execute vet_hrm.access.inventory`. Reads, prints counts, flags and role names only,
  and records today's date as the "clean" marker when nothing is wrong (`clean_on`), or clears it.
"""

import json

import frappe
import hrms
from frappe.core.doctype.custom_role.custom_role import get_custom_allowed_roles
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_permission, setup_custom_perms, update_permission_property
from frappe.utils import nowdate
from frappe.utils.global_search import rebuild_for_doctype
from vet_erp.contract.history import pending

from vet_hrm import access_fields as A
from vet_hrm import access_restore
from vet_hrm.vet_contract import RESTRICTED_HISTORY

# Rights at level 0; a rule at a higher level reads and, for an HR role, writes.
RIGHTS = {
	"HR Manager": (
		"read",
		"write",
		"create",
		"delete",
		"submit",
		"cancel",
		"amend",
		"print",
		"report",
		"export",
	),
	"HR User": ("read", "write", "create", "submit", "print", "report", "export"),
	"System Manager": ("read", "write", "create", "delete", "print", "report", "export"),
	A.VIEWER: ("read", "print", "report"),
	A.PAYER: ("read",),
}
SUBMIT_RIGHTS = frozenset({"submit", "cancel", "amend"})
READ_RIGHTS = frozenset({"read", "print", "report", "export"})
FLAGS = (
	"read",
	"write",
	"create",
	"delete",
	"submit",
	"cancel",
	"amend",
	"print",
	"report",
	"export",
	"import",
	"email",
	"share",
	"select",
	"if_owner",
)
MARKER = "vet_hrm_access_clean_on"
GUARD = "vet_hrm.guards.refuse_pay_import"


def _child_tables(doctype: str) -> list[str]:
	return [df.options for df in frappe.get_meta(doctype).get_table_fields()]


def _levels(doctype: str) -> set[int]:
	"""The levels of the listed fields of `doctype` and of its child tables."""
	return {level for dt in (doctype, *_child_tables(doctype)) for level in A.FIELDS.get(dt, {})}


def _roles(doctype: str) -> tuple[str, ...]:
	if doctype in A.OWN_ROLES:
		return A.OWN_ROLES[doctype]
	return (*A.HR, A.VIEWER) if doctype in A.PAY_DOCTYPES else A.HR


def rule_set(doctype: str) -> set[tuple]:
	"""The full rules of a DocType of `RULE_DOCTYPES`: (role, level, rights)."""
	submittable = frappe.get_meta(doctype).is_submittable
	roles = _roles(doctype)
	read_only = doctype in A.READ_ONLY
	rules = {
		(
			role,
			0,
			frozenset(
				r
				for r in RIGHTS[role]
				if (submittable or r not in SUBMIT_RIGHTS) and (not read_only or r in READ_RIGHTS)
			),
		)
		for role in roles
	}
	for level in _levels(doctype):
		rules |= {
			(role, level, frozenset(("read", "write") if role in A.HR and not read_only else ("read",)))
			for role in A.LEVEL_ROLES[level]
			if role in roles
		}
	return rules


def _table(doctype: str) -> str:
	"""Where the rules of `doctype` are read from: Custom DocPerm replaces DocPerm once a DocType has any."""
	return "Custom DocPerm" if frappe.db.exists("Custom DocPerm", {"parent": doctype}) else "DocPerm"


def current_rules(doctype: str, table: str = "Custom DocPerm") -> set[tuple]:
	rows = frappe.get_all(table, {"parent": doctype}, ["role", "permlevel", *(f"`{f}`" for f in FLAGS)])
	return {(r.role, r.permlevel, frozenset(f for f in FLAGS if r.get(f))) for r in rows}


def _write_rules(doctype: str) -> None:
	wanted = rule_set(doctype)
	if current_rules(doctype) == wanted:
		return
	access_restore.remember("Custom DocPerm", {"parent": doctype})
	frappe.db.delete("Custom DocPerm", {"parent": doctype})
	for role, level, rights in sorted(wanted, key=lambda rule: (rule[0], rule[1])):
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": doctype,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": level,
				# Every right named: a new Custom DocPerm has some on by default (export).
				**dict.fromkeys(FLAGS, 0),
				**dict.fromkeys(rights, 1),
			}
		).insert(ignore_permissions=True)
	frappe.clear_cache(doctype=doctype)


def _parents(child: str) -> set[str]:
	tables = ("Table", "Table MultiSelect")
	return set(
		frappe.get_all("DocField", {"options": child, "fieldtype": ["in", tables]}, pluck="parent")
	) | set(frappe.get_all("Custom Field", {"options": child, "fieldtype": ["in", tables]}, pluck="dt"))


def level_rules_elsewhere() -> set[tuple[str, int]]:
	"""(DocType, level) outside `FULL_RULES` that holds a listed field, itself or in a child table."""
	found = set()
	for doctype, levels in A.FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		holders = _parents(doctype) if frappe.get_meta(doctype).istable else {doctype}
		found |= {(holder, level) for holder in holders - set(A.FULL_RULES) for level in levels}
	return found


def _add_readers() -> None:
	"""The level 0 read of `READERS`, added when missing: the Custom DocPerm of a site replace the rules of the DocType's
	own file, so a row there would not reach it."""
	for doctype, role in A.READERS:
		if not frappe.db.exists(_table(doctype), {"parent": doctype, "role": role, "permlevel": 0}):
			access_restore.remember("Custom DocPerm", {"parent": doctype})
			add_permission(doctype, role)
			# A new Custom DocPerm has export on by default.
			update_permission_property(doctype, role, 0, "export", 0)


def _drop_writes() -> None:
	"""Take the write of `NO_WRITE` out of its rules; the rest of the DocType's rules stays."""
	for doctype, role in A.NO_WRITE:
		rules = {"parent": doctype, "role": role, "write": 1}
		for level in set(frappe.get_all(_table(doctype), filters=rules, pluck="permlevel")):
			access_restore.remember("Custom DocPerm", {"parent": doctype})
			update_permission_property(doctype, role, level, "write", 0)


def rules_left() -> list[tuple[str, str]]:
	"""The (DocType, role) of `NO_RULES` that still have a rule."""
	return [
		(doctype, role)
		for doctype, role in A.NO_RULES
		if frappe.db.exists(_table(doctype), {"parent": doctype, "role": role})
	]


def _drop_rules() -> None:
	"""Take the rules of `NO_RULES` out; the rules of the other roles stay as the site has them."""
	for doctype, role in rules_left():
		access_restore.remember("Custom DocPerm", {"parent": doctype})
		setup_custom_perms(doctype)
		frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": role})
		frappe.clear_cache(doctype=doctype)


def _add_level_rules() -> None:
	"""Rules for the levels of `level_rules_elsewhere`, added when missing (a rule HR changed since is left alone), for
	the roles that read the DocType at level 0."""
	for doctype, level in sorted(level_rules_elsewhere()):
		readers = {
			role
			for role, level, rights in current_rules(doctype, _table(doctype))
			if not level and "read" in rights
		}
		for role in A.LEVEL_ROLES[level]:
			if role not in readers or frappe.db.exists(
				"Custom DocPerm", {"parent": doctype, "role": role, "permlevel": level}
			):
				continue
			access_restore.remember("Custom DocPerm", {"parent": doctype})
			add_permission(doctype, role, permlevel=level)
			if role in A.HR and doctype not in A.READ_LEVELS:
				update_permission_property(doctype, role, level, "write", 1)


def wanted_properties() -> list[tuple[str, str | None, str, int]]:
	"""(DocType, field or None for the DocType itself, property, value): every Property Setter of this baseline."""
	wanted = []
	for doctype, levels in A.FIELDS.items():
		istable = frappe.get_meta(doctype).istable
		for level, fields in levels.items():
			for field in fields:
				wanted.append((doctype, field, "permlevel", level))
				if level == A.PAY and not istable:  # in a child table in_list_view is a grid column
					wanted += [(doctype, field, "in_list_view", 0), (doctype, field, "in_standard_filter", 0)]
				if level == A.PII:
					wanted.append((doctype, field, "in_global_search", 0))
	wanted += [(doctype, None, "track_views", 1) for doctype in A.TRACK_VIEWS]
	return wanted


def _current(doctype: str, field: str | None, prop: str):
	"""The property as the site has it now; None for a field the DocType lacks."""
	meta = frappe.get_meta(doctype)
	owner = meta if field is None else meta.get_field(field)
	return None if owner is None else owner.get(prop) or 0


def not_in_this_hrms(doctype: str, field: str | None) -> bool:
	"""A listed field of a later hrms, not there yet: nothing to write and nothing wrong."""
	return (
		field is not None
		and frappe.get_meta(doctype).get_field(field) is None
		and A.may_be_absent(doctype, field, hrms.__version__)
	)


def properties_that_differ() -> list[str]:
	"""Includes a listed field the DocType lacks, unless `not_in_this_hrms`."""
	return [
		f"{doctype}.{field or ''}.{prop}"
		for doctype, field, prop, value in wanted_properties()
		if _current(doctype, field, prop) != value and not not_in_this_hrms(doctype, field)
	]


def _properties() -> set[str]:
	"""Write the Property Setters that differ; the DocTypes whose global-search flags changed."""
	# All read before the first write: a write clears the meta of its DocType.
	differing = [
		(doctype, field, prop, value)
		for doctype, field, prop, value in wanted_properties()
		if _current(doctype, field, prop) not in (None, value)
	]
	access_restore.remember(
		"Property Setter",
		*(
			{
				"doc_type": doctype,
				"property": prop,
				**({"field_name": field} if field else {"doctype_or_field": "DocType"}),
			}
			for doctype, field, prop, _value in differing
		),
	)
	for doctype, field, prop, value in differing:
		kind = "Int" if prop == "permlevel" else "Check"
		make_property_setter(
			doctype, field, prop, value, kind, for_doctype=field is None, validate_fields_for_doctype=False
		)
	return {doctype for doctype, _field, prop, _value in differing if prop == "in_global_search"}


def _report_roles() -> None:
	for report, roles in A.REPORT_ROLES.items():
		if not frappe.db.exists("Report", report):
			continue
		name = frappe.db.get_value("Custom Role", {"report": report})
		doc = frappe.get_doc("Custom Role", name) if name else frappe.new_doc("Custom Role")
		if name and sorted(r.role for r in doc.roles) == sorted(roles):
			continue
		access_restore.remember("Custom Role", {"report": report})
		doc.report = report
		doc.ref_doctype = frappe.db.get_value("Report", report, "ref_doctype")
		doc.set("roles", [{"role": role} for role in roles])
		doc.save(ignore_permissions=True)


def print_roles(doctype: str) -> tuple[str, ...]:
	"""The roles that read every listed level of `doctype` (Employee: HR Manager only, the one that reads bank)."""
	roles = set(_roles(doctype))
	for level in _levels(doctype):
		roles &= set(A.LEVEL_ROLES[level])
	return tuple(sorted(roles))


def _print_formats(roles_of=print_roles) -> dict[str, list[str]]:
	"""Print Format -> the roles it should carry, for every DocType that holds a listed field or has full rules. A format
	of its own (Jinja) prints fields whatever their level, and a share key opens the print view to anyone; a user without
	one of these roles gets the standard layout, which hides what their levels do not read."""
	doctypes = {*A.FULL_RULES, *(doctype for doctype, _ in level_rules_elsewhere())}
	return {
		name: sorted(roles_of(doctype))
		for doctype in sorted(doctypes)
		for name in frappe.get_all("Print Format", {"doc_type": doctype}, pluck="name")
	}


def print_formats_that_differ() -> list[str]:
	return [
		name
		for name, roles in _print_formats().items()
		if sorted(frappe.get_all("Has Role", {"parenttype": "Print Format", "parent": name}, pluck="role"))
		!= roles
	]


def _set_print_format_roles(roles_of=print_roles) -> None:
	for name, roles in _print_formats(roles_of).items():
		doc = frappe.get_doc("Print Format", name)
		if sorted(row.role for row in doc.roles) == roles:
			continue
		access_restore.remember("Has Role", {"parent": name, "parenttype": "Print Format"})
		doc.set("roles", [{"role": role} for role in roles])
		doc.flags.ignore_validate = True  # a standard format refuses a save outside a migrate
		doc.save(ignore_permissions=True)


def report_roles_that_differ() -> list[str]:
	"""Reports whose Custom Role is not the one listed, and reports of vet_erp that have one (it would override the roles
	vet_erp sets)."""
	return [
		report
		for report, roles in A.REPORT_ROLES.items()
		if frappe.db.exists("Report", report)
		and sorted(get_custom_allowed_roles("report", report)) != sorted(roles)
	] + [report for report in A.REPORTS_OF_VET_ERP if frappe.db.exists("Custom Role", {"report": report})]


def settings_that_differ() -> list[str]:
	return [
		f"{doctype}.{field}"
		for (doctype, field), value in A.SETTINGS.items()
		if frappe.db.get_single_value(doctype, field) != value
	]


def apply() -> None:
	for role in (A.VIEWER, A.PAYER):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True
			)
	for doctype in A.RULE_DOCTYPES:
		_write_rules(doctype)
	_add_readers()
	_add_level_rules()
	_drop_writes()
	_drop_rules()
	# Rebuilding drops the rows that hold the fields just taken out (a child's: its parents').
	for doctype in sorted(_properties()):
		rebuild_for_doctype(doctype)
	_report_roles()
	_set_print_format_roles()
	for (doctype, field), value in A.SETTINGS.items():
		if frappe.db.get_single_value(doctype, field) != value:
			frappe.db.set_single_value(doctype, field, value)
	access_restore.seal()


def managed_scopes() -> dict[str, set]:
	"""The configuration scopes this baseline writes, which alone a rollback may write back."""
	return {
		"Custom DocPerm": {
			*A.RULE_DOCTYPES,
			*(doctype for doctype, _ in level_rules_elsewhere()),
			*(doctype for doctype, _ in (*A.READERS, *A.NO_WRITE, *A.NO_RULES)),
		},
		"Property Setter": {(doctype, field, prop) for doctype, field, prop, _ in wanted_properties()},
		"Custom Role": set(A.REPORT_ROLES),
		"Has Role": set(_print_formats()),
	}


def revert() -> list[str]:
	"""Restore the configuration kept before this baseline first changed it; keep roles and settings. A scope changed
	since the last `apply` is left as it is and listed (its journal entry stays)."""
	drifted = access_restore.restore(managed_scopes())
	frappe.clear_cache()
	for doctype, levels in A.FIELDS.items():
		if A.PII in levels:
			rebuild_for_doctype(doctype)
	if drifted:
		print(json.dumps({"skipped_as_changed_since_apply": drifted}, indent=1))
	return drifted


def history_guarded(doctype: str) -> bool:
	"""Whether vet_erp (contract 1.20, `vet_governance/restricted_history.in_scope`) takes restricted entries out of the
	Versions of `doctype`: only a DocType registered in `RESTRICTED_HISTORY`, or one with a registered child table. For
	those it moves every field above level 0 as well; any other DocType keeps its raw Version data."""
	return doctype in RESTRICTED_HISTORY or any(
		field.options in RESTRICTED_HISTORY for field in frappe.get_meta(doctype).get_table_fields()
	)


def version_history_open() -> dict[str, bool]:
	"""Holder DocTypes whose form history shows a level-0 reader values of levels it does not read:
	`desk/form/load.get_versions` returns raw Version data. A holder that `history_guarded` is closed; `track_changes`
	stays on (the audit trail) for the others and nothing scrubs their Version rows. While a Version still holds a
	restricted value (`pending()`, e.g. a restored backup or a Version written without the hook) no holder is closed."""
	opened = {}
	scrubbed = not pending()
	for doctype in sorted({*A.FULL_RULES, *(d for d, _ in level_rules_elsewhere())}):
		if not frappe.get_meta(doctype).track_changes or (scrubbed and history_guarded(doctype)):
			continue
		rules = current_rules(doctype, _table(doctype))
		readers = {role for role, level, rights in rules if not level and "read" in rights}
		reads = {(role, level) for role, level, rights in rules if "read" in rights}
		if any((role, level) not in reads for role in readers for level in _levels(doctype)):
			opened[doctype] = True
	return opened


def unexpected_level_grants() -> list[dict]:
	"""Rules on every holder that read or write a listed level beyond `LEVEL_ROLES`. Reported, never deleted: the grant
	may be an administrator's. Above level 0 Frappe uses only read and write, so other flags are not grants."""
	from vet_hrm.lark_import import BINDING_PERMLEVEL

	holders = {*A.FULL_RULES, *(d for d, _ in level_rules_elsewhere())}
	found = []
	# The identity confirmation of Employee sits at a level no role has a rule on: only the identity module writes it.
	for table in ("DocPerm", "Custom DocPerm"):
		found += [
			{"doctype": "Employee", "role": role, "level": BINDING_PERMLEVEL}
			for role in sorted(
				frappe.get_all(table, {"parent": "Employee", "permlevel": BINDING_PERMLEVEL}, pluck="role")
			)
		]
	for doctype in sorted(holders):
		for role, level, rights in sorted(
			current_rules(doctype, _table(doctype)), key=lambda r: (r[0], r[1])
		):
			if (doctype, role, level) in A.OWN_RECORD_GRANTS:
				continue
			listed = A.LEVEL_ROLES.get(level, ())
			allowed = ({"read", "write"} if role in A.HR else {"read"}) if role in listed else set()
			if level in A.LEVEL_ROLES and (rights & {"read", "write"}) - allowed:
				found.append({"doctype": doctype, "role": role, "level": level})
	return found


def _users_with(role: str) -> int:
	enabled = frappe.get_all(
		"User", {"enabled": 1, "name": ["not in", ("Administrator", "Guest")]}, pluck="name"
	)
	return frappe.db.count(
		"Has Role", {"parenttype": "User", "role": role, "parent": ["in", enabled or [""]]}
	)


def projects_costing_in_use() -> int:
	"""How many cost rates are filled in Activity Cost and Timesheet Detail (a count, never a value).

	VET does not use Projects costing, so these hold no salary; the access baseline lists the cost fields at the pay
	level as defense in depth only, and `get_activity_cost` (whitelisted, erpnext) would return a rate to any user."""
	return sum(
		frappe.db.count(doctype, {"costing_rate": [">", 0]})
		for doctype in ("Activity Cost", "Timesheet Detail")
	)


def restricted_property_rows() -> int:
	"""How many Employee Property History rows name a field that `guards.refuse_restricted_property` refuses (a count,
	never a value): rows saved before the guard, which still show the values at level 0."""
	from vet_hrm.guards import property_refused_fields

	return frappe.db.count(
		"Employee Property History", {"fieldname": ["in", sorted(property_refused_fields())]}
	)


def inventory() -> dict:
	from vet_hrm.lark_import import _unrestricted_employee_readers

	effective = {doctype: current_rules(doctype, _table(doctype)) for doctype in A.RULE_DOCTYPES}
	foreign = {
		doctype: sorted(roles)
		for doctype, rules in effective.items()
		if (
			roles := {r for r, level, rights in rules if not level and "read" in rights}
			- set(_roles(doctype))
		)
	}
	for doctype, role in rules_left():
		foreign.setdefault(doctype, []).append(role)
	email_or_share = sum(
		1 for rules in effective.values() for _, _, rights in rules if rights & {"email", "share"}
	)
	report = {
		"users_per_role": {
			role: _users_with(role) for role in ("System Manager", "HR Manager", "HR User", A.VIEWER, A.PAYER)
		},
		"employee_read_unrestricted": _unrestricted_employee_readers(),
		"foreign_readers": foreign,
		"rules_differ": [d for d, rules in effective.items() if rules != rule_set(d)],
		"email_or_share_rules": email_or_share,
		# Field levels, list/filter/global-search flags and view logging.
		"unexpected_level_grants": unexpected_level_grants(),
		"version_history_open": version_history_open(),
		"properties_differ": properties_that_differ(),
		"report_roles_differ": report_roles_that_differ(),
		"settings_differ": settings_that_differ(),
		"print_formats_differ": print_formats_that_differ(),
		"data_import_guard": GUARD
		in frappe.get_hooks("doc_events").get("Data Import", {}).get("before_insert", []),
		"pulse_api_key_set": bool(frappe.conf.get("pulse_api_key")),
		# An unexpected error stores the request body in Error Log, and developer mode adds local variables to it.
		"developer_mode_on": bool(frappe.conf.get("developer_mode")),
		"journal_signature_invalid": not access_restore.signature_ok(),
		"projects_costing_in_use": projects_costing_in_use(),
		"restricted_property_rows": restricted_property_rows(),
	}
	problems = [
		key
		for key, bad in (
			("employee_read_unrestricted", report["employee_read_unrestricted"]),
			("foreign_readers", foreign),
			("rules_differ", report["rules_differ"]),
			("email_or_share_rules", email_or_share),
			("unexpected_level_grants", report["unexpected_level_grants"]),
			("version_history_open", report["version_history_open"]),
			("properties_differ", report["properties_differ"]),
			("report_roles_differ", report["report_roles_differ"]),
			("settings_differ", report["settings_differ"]),
			("print_formats_differ", report["print_formats_differ"]),
			("data_import_guard", not report["data_import_guard"]),
			("pulse_api_key_set", report["pulse_api_key_set"]),
			("developer_mode_on", report["developer_mode_on"]),
			("journal_signature_invalid", report["journal_signature_invalid"]),
			("projects_costing_in_use", report["projects_costing_in_use"]),
			("restricted_property_rows", report["restricted_property_rows"]),
		)
		if bad
	]
	report |= {"problems": problems, "clean": not problems}
	frappe.db.set_global(MARKER, "" if problems else nowdate())
	print(json.dumps(report, indent=1, sort_keys=True))
	return report


def clean_on() -> str | None:
	"""The day of the last clean inventory, or None."""
	return frappe.db.get_global(MARKER) or None
