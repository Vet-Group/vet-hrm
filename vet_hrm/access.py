"""The walls around pay and personal data, from the lists of `access_fields`.

- `apply`: roles, the full permission rules of the pay DocTypes and Employee Grievance, field levels, list, filter and
  global-search flags, report roles (Custom Role), print format roles, settings and read tracking. Run by a patch, at install and after
  every migrate (hrms re-syncs its standard records on migrate); it writes only what differs.
- `revert`: removes what `apply` wrote (rules, Property Setters, Custom Roles); the roles and settings stay.
"""

import frappe
from frappe.core.doctype.custom_role.custom_role import get_custom_allowed_roles
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import add_permission, update_permission_property
from frappe.utils.global_search import rebuild_for_doctype

from vet_hrm import access_fields as A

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
	A.VIEWER: ("read", "print", "report"),
}
SUBMIT_RIGHTS = frozenset({"submit", "cancel", "amend"})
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


def _child_tables(doctype: str) -> list[str]:
	return [df.options for df in frappe.get_meta(doctype).get_table_fields()]


def _levels(doctype: str) -> set[int]:
	"""The levels of the listed fields of `doctype` and of its child tables."""
	return {level for dt in (doctype, *_child_tables(doctype)) for level in A.FIELDS.get(dt, {})}


def _roles(doctype: str) -> tuple[str, ...]:
	return (*A.HR, A.VIEWER) if doctype in A.PAY_DOCTYPES else A.HR


def rule_set(doctype: str) -> set[tuple]:
	"""The full rules of a DocType of `FULL_RULES`: (role, level, rights)."""
	submittable = frappe.get_meta(doctype).is_submittable
	roles = _roles(doctype)
	rules = {
		(role, 0, frozenset(r for r in RIGHTS[role] if submittable or r not in SUBMIT_RIGHTS))
		for role in roles
	}
	for level in _levels(doctype):
		rules |= {
			(role, level, frozenset(("read", "write") if role in A.HR else ("read",)))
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
			add_permission(doctype, role, permlevel=level)
			if role in A.HR:
				update_permission_property(doctype, role, level, "write", 1)


def _holders() -> list[str]:
	"""The DocTypes that hold a listed field, themselves or in a child table, or have full rules."""
	return sorted({*A.FULL_RULES, *(doctype for doctype, _ in level_rules_elsewhere())})


def _history_open(doctype: str) -> bool:
	"""A role reads `doctype` at level 0 but not every listed level of it. Its form history would show that role the
	values of those levels: `desk/form/load.get_versions` returns raw Version data, with no field levels."""
	rules = current_rules(doctype, _table(doctype))
	readers = {role for role, level, rights in rules if not level and "read" in rights}
	levels = {(role, level) for role, level, rights in rules if "read" in rights}
	return any((role, level) not in levels for role in readers for level in _levels(doctype))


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
	# The history of a record is not shown at all once track_changes is off, the Version rows already written included.
	wanted += [(doctype, None, "track_changes", 0) for doctype in _holders() if _history_open(doctype)]
	return wanted


def _current(doctype: str, field: str | None, prop: str):
	"""The property as the site has it now; None for a field the installed hrms lacks (a test fails on it)."""
	meta = frappe.get_meta(doctype)
	owner = meta if field is None else meta.get_field(field)
	return None if owner is None else owner.get(prop) or 0


def properties_that_differ() -> list[str]:
	return [
		f"{doctype}.{field or ''}.{prop}"
		for doctype, field, prop, value in wanted_properties()
		if _current(doctype, field, prop) != value
	]


def _properties() -> set[str]:
	"""Write the Property Setters that differ; the DocTypes whose global-search flags changed."""
	search_changed = set()
	for doctype, field, prop, value in wanted_properties():
		current = _current(doctype, field, prop)
		if current is None or current == value:
			continue
		kind = "Int" if prop == "permlevel" else "Check"
		make_property_setter(
			doctype, field, prop, value, kind, for_doctype=field is None, validate_fields_for_doctype=False
		)
		if prop == "in_global_search":
			search_changed.add(doctype)
	return search_changed


def _report_roles() -> None:
	for report, roles in A.REPORT_ROLES.items():
		if not frappe.db.exists("Report", report):
			continue
		name = frappe.db.get_value("Custom Role", {"report": report})
		doc = frappe.get_doc("Custom Role", name) if name else frappe.new_doc("Custom Role")
		if name and sorted(r.role for r in doc.roles) == sorted(roles):
			continue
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
		doc.set("roles", [{"role": role} for role in roles])
		doc.flags.ignore_validate = True  # a standard format refuses a save outside a migrate
		doc.save(ignore_permissions=True)


def report_roles_that_differ() -> list[str]:
	return [
		report
		for report, roles in A.REPORT_ROLES.items()
		if frappe.db.exists("Report", report)
		and sorted(get_custom_allowed_roles("report", report)) != sorted(roles)
	]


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
	for doctype in A.FULL_RULES:
		_write_rules(doctype)
	_add_level_rules()
	# Rebuilding drops the rows that hold the fields just taken out (a child's: its parents').
	for doctype in sorted(_properties()):
		rebuild_for_doctype(doctype)
	_report_roles()
	_set_print_format_roles()
	for (doctype, field), value in A.SETTINGS.items():
		if frappe.db.get_single_value(doctype, field) != value:
			frappe.db.set_single_value(doctype, field, value)


def revert() -> None:
	"""Undo `apply` (before pinning a release without it, whose next migrate would not undo it): the standard rules
	and open print formats come back. The two roles, given to nobody, and the settings stay."""
	setters = wanted_properties()  # read while the rules it depends on are still there
	for doctype in A.FULL_RULES:
		frappe.db.delete("Custom DocPerm", {"parent": doctype})
	for doctype, level in level_rules_elsewhere():
		if level != A.PII or doctype != "Employee":  # Employee level 7 (dependants) is the install's
			frappe.db.delete("Custom DocPerm", {"parent": doctype, "permlevel": level})
	# Only the setters of this baseline, at the value it wrote: other setters on the same fields (labels, HR's) stay.
	for doctype, field, prop, value in setters:
		where = {"doc_type": doctype, "property": prop, "value": str(value)}
		where |= {"field_name": field} if field else {"doctype_or_field": "DocType"}
		frappe.db.delete("Property Setter", where)
	for name in frappe.get_all("Custom Role", {"report": ["in", list(A.REPORT_ROLES)]}, pluck="name"):
		frappe.delete_doc("Custom Role", name, ignore_permissions=True)
	_set_print_format_roles(lambda doctype: ())
	frappe.clear_cache()
	for doctype, levels in A.FIELDS.items():
		if A.PII in levels:
			rebuild_for_doctype(doctype)
