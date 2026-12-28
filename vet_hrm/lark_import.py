"""The Lark profile import: HR profiles of the Lark Base HRM, read from a dump on disk (never from Lark), written to
hrms/ERPNext with a JSON report.

    bench --site <site> execute vet_hrm.lark_import.run --kwargs '{"dump_dir": ..., "config": ..., "report_path": ...}'

- The dump is made by `scripts/dump_lark_hrm.py` (allow-listed fields only); `lark_map` maps it in pure code.
- A dry-run is the default: the whole run in one transaction, then rolled back.
- `apply=1` needs `confirm` equal to the site name, config `company` (an existing Company), HR Settings "Employee
  Naming By" = "Employee Number" (the Employee id is the Lark staff code), site config `vet_hrm_import_allowed` on
  every site but a test run, no user outside HR who reads every Employee (a User Permission on Employee limits one),
  and the custom fields of `FIELDS` (made by a patch, never inside the import's transaction). Each step commits.
- One run at a time per site: a run that finds the lock of another fails at once, before it reads or writes anything.
- Steps: masters (departments, designations, branches, genders, employment types with the stage rules of table 1.5, the
  leave type), employees with their dependants, education, work history, Lark user id and handover colleague,
  contracts, the holiday lists of the year and the next (once Lark has its holidays) with their Holiday List Assignment
  to config `company`, leave allocations with one Leave Adjustment for the days used. With config `leave_used` =
  `leave_applications` the Leave Applications of `requests.lark_carry_over` deduct the used days and the one adjustment
  holds only 0.25 day per approved late arrival or early leave on annual leave (`late_early_leave`); a run replaces the
  adjustment an earlier run of its own made (never one of HR). The site config key
  `vet_hrm_leave_used` sets it for every run that names none (unset: `lark_adjustment`).
- A record is matched by its Lark legacy key (`custom_lark_legacy_key`, `lark_legacy_key`), a master by its name. A
  known record whose Lark values changed is updated, and the report names the fields that changed (never a value); a
  second run on the same dump changes nothing. Nothing is deleted: what ERP holds and the dump no longer does is listed
  in `missing_from_dump`. `Employee.user_id` is never written here (`vet_hrm.identity` binds it).
- A record that fails is rolled back alone and reported by record id and error type.
- An Employee update writes a Version row, so what the import changed is traced. The other records are saved with
  `ignore_version` and submitted records are inserted submitted. A cancel (the import's own adjustment, or an
  allocation whose period moved) does write a Version row, which holds only the docstatus change.
- An apply refuses a dump older than 48 hours and, from 2027-01-01 (ERP is the master), any dump unless the site
  config `vet_hrm_import_after_cutover` is set. A Lark row with no education leaves the education rows of ERP alone.
- The report holds counts, record ids and Lark company names; never a person's name, e-mail, phone or number.
"""

import collections
import contextlib
import json
import time
from datetime import date, datetime
from pathlib import Path

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import cint, flt
from frappe.utils.synchronization import filelock

from vet_hrm import lark_map, leave_ledger
from vet_hrm import late_early_leave as LE
from vet_hrm.setup import DEPENDANT_PERMLEVEL, DEPENDANT_TABLE

CONTRACT = "VET Employment Contract"
KEY = "custom_lark_legacy_key"
ROW = "lark_hrm_row"
FLAG = "vet_hrm_import_allowed"
# The import and vet_hrm.identity both write Employees: one of them at a time on a site.
LOCK = "vet_hrm_lark_import"
LEAVE_USED_SETTING = "vet_hrm_leave_used"  # site config: `leave_used` of a run whose config names none
CONFIRMED = "custom_vn_user_confirmed_on"
CONFIRMED_USER = "custom_vn_confirmed_user"
PII = DEPENDANT_PERMLEVEL  # personal data: HR Manager and HR User only
# The identity confirmation: a level no role has a rule on, so only code (`ignore_permissions`) writes it, never an API call.
BINDING_PERMLEVEL = 6  # below the levels of the access baseline (7 to 9): no role has a rule on it


def _pii(fieldname: str, label: str, fieldtype: str = "Data", **extra) -> dict:
	return {"fieldname": fieldname, "label": label, "fieldtype": fieldtype, "permlevel": PII, **extra}


# Fields of allow-list v2 and of the identity binding, created by the patch `lark_profile_v2` and at install.
FIELDS = {
	"Employee": [
		{
			"fieldname": "custom_vn_work_status",
			"label": "Tình trạng làm việc",
			"fieldtype": "Select",
			"options": "\n" + "\n".join(lark_map.WORK_STATUSES),
			"permlevel": PII,  # "Nghỉ thai sản" is maternity leave
			"insert_after": "status",
		},
		{
			"fieldname": "custom_vn_position",
			"label": "Chức vụ",
			"fieldtype": "Data",
			"insert_after": "designation",
		},
		{
			"fieldname": "custom_probation_start",
			"label": "Bắt đầu thử việc",
			"fieldtype": "Date",
			"insert_after": "date_of_joining",
		},
		{
			"fieldname": "custom_handover_to",
			"label": "Người nhận bàn giao",
			"fieldtype": "Link",
			"options": "Employee",
			"insert_after": "reason_for_leaving",
		},
		{
			"fieldname": "custom_lark_user_id",
			"label": "Lark user ID",
			"fieldtype": "Data",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "user_id",
		},
		{
			"fieldname": CONFIRMED,
			"label": "Tài khoản xác nhận lúc",
			"fieldtype": "Datetime",
			"read_only": 1,
			"permlevel": BINDING_PERMLEVEL,
			"no_copy": 1,
			"insert_after": "custom_lark_user_id",
		},
		{
			"fieldname": CONFIRMED_USER,
			"label": "Confirmed identity user",
			"fieldtype": "Link",
			"options": "User",
			"read_only": 1,
			"permlevel": BINDING_PERMLEVEL,
			"no_copy": 1,
			"insert_after": CONFIRMED,
		},
		_pii(
			"custom_vn_identity_section", "Giấy tờ và bảo hiểm", "Section Break", insert_after=DEPENDANT_TABLE
		),
		_pii("custom_vn_citizen_id", "Số CCCD/Mã định danh", insert_after="custom_vn_identity_section"),
		_pii("custom_vn_citizen_id_date", "Ngày cấp CCCD", "Date", insert_after="custom_vn_citizen_id"),
		_pii("custom_vn_citizen_id_place", "Nơi cấp CCCD", insert_after="custom_vn_citizen_id_date"),
		_pii(
			"custom_vn_hometown_province", "Quê quán: tỉnh/thành", insert_after="custom_vn_citizen_id_place"
		),
		_pii("custom_vn_hometown_ward", "Quê quán: phường/xã", insert_after="custom_vn_hometown_province"),
		_pii("custom_vn_insurance_column", "", "Column Break", insert_after="custom_vn_hometown_ward"),
		_pii("custom_vn_social_insurance_no", "Số sổ BHXH", insert_after="custom_vn_insurance_column"),
		_pii(
			"custom_vn_health_insurance_place",
			"Nơi đăng ký khám chữa bệnh",
			insert_after="custom_vn_social_insurance_no",
		),
		_pii(
			"custom_vn_si_registered",
			"Đã báo tăng BHXH",
			"Check",
			insert_after="custom_vn_health_insurance_place",
		),
		_pii(
			"custom_vn_si_deregistered_on",
			"Ngày báo giảm BHXH",
			"Date",
			insert_after="custom_vn_si_registered",
		),
		_pii(
			"custom_vn_si_deregister_reason",
			"Lý do báo giảm BHXH",
			insert_after="custom_vn_si_deregistered_on",
		),
	],
	# Table 1.5: read by payroll (regime, insurance) and the workday rules.
	"Employment Type": [
		{
			"fieldname": "custom_vn_is_official",
			"label": "Chính thức",
			"fieldtype": "Check",
			"insert_after": "employee_type_name",
		},
		{
			"fieldname": "custom_vn_tax_method",
			"label": "Cách tính thuế TNCN",
			"fieldtype": "Select",
			"options": "\n".join(("", lark_map.TAX_PROGRESSIVE, lark_map.TAX_TEN_PERCENT, lark_map.TAX_NONE)),
			"insert_after": "custom_vn_is_official",
		},
		{
			"fieldname": "custom_vn_standard_day_reduction",
			"label": "Ngày giảm trừ công chuẩn",
			"fieldtype": "Float",
			"insert_after": "custom_vn_tax_method",
		},
	],
}
# Fields of owned DocTypes the import writes (their JSON makes them).
OWN_FIELDS = {CONTRACT: ("document_kind",)}


# Personal Employee fields the import writes: an apply is refused while any is readable below the HR-only level.
# The standard ones get their level from the access baseline (`access_fields`); the custom ones carry it.
PERSONAL_FIELDS = (
	"date_of_birth",
	"cell_number",
	"personal_email",
	"permanent_address",
	"current_address",
	"emergency_phone_number",
	"bio",
	"reason_for_leaving",
	"education",
	DEPENDANT_TABLE,
	*(
		f["fieldname"]
		for f in FIELDS["Employee"]
		if f.get("permlevel") == PII and "Break" not in f["fieldtype"]
	),
)


def _open_personal_fields() -> list[str]:
	meta = frappe.get_meta("Employee")
	return [
		f"Employee.{field}"
		for field in PERSONAL_FIELDS
		if (df := meta.get_field(field)) and cint(df.permlevel) < PII
	]


def install() -> None:
	create_custom_fields(FIELDS, update=True)


def _missing_fields() -> list[str]:
	wanted = {
		doctype: [f["fieldname"] for f in fields if f["fieldtype"] not in ("Section Break", "Column Break")]
		for doctype, fields in FIELDS.items()
	} | OWN_FIELDS
	return [
		f"{doctype}.{field}"
		for doctype, fields in wanted.items()
		for field in fields
		if not frappe.get_meta(doctype).has_field(field)
	]


def _commit() -> None:
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- one step of a resumable import


def _norm(value):
	if isinstance(value, date):
		return value.isoformat()
	if isinstance(value, float) and value.is_integer():
		return int(value)
	return None if value in ("", None) else value


def _set(doc, values: dict) -> list[str]:
	"""Put `values` on `doc` where they differ; the names of the fields that changed."""
	changed = []
	for field, value in values.items():
		if _norm(doc.get(field)) != _norm(value):
			doc.set(field, value)
			changed.append(field)
	return changed


def _rows(doc, field: str, rows: list[dict]) -> list[str]:
	"""Replace the child rows of `field` with `rows` when their values differ; `[field]` when they did."""
	keys = sorted({key for row in rows for key in row})
	have = [tuple(_norm(row.get(key)) for key in keys) for row in doc.get(field)]
	if have == [tuple(_norm(row.get(key)) for key in keys) for row in rows]:
		return []
	doc.set(field, [])
	for row in rows:
		doc.append(field, row)
	return [field]


def _changed(ctx: frappe._dict, step: str, key: str, fields: list[str]) -> None:
	"""Name the fields of a record the run changed: what Lark changed since the last run, no value."""
	ctx.report["changed"].setdefault(step, []).append({"record": key, "fields": sorted(set(fields))})


def _count(ctx: frappe._dict, step: str, result: str) -> None:
	counts = ctx.report["steps"].setdefault(step, {})
	counts[result] = counts.get(result, 0) + 1


def _guarded(ctx: frappe._dict, step: str, key: str, work) -> str | None:
	"""Run one record's write; on an error roll back that record alone and report it (type only: a message can hold
	personal data)."""
	frappe.db.savepoint(ROW)
	try:
		result = work()
	except Exception as e:
		frappe.db.rollback(save_point=ROW)
		frappe.local.message_log = []
		ctx.report["errors"].append({"step": step, "record": key, "error": type(e).__name__})
		result = "error"
	_count(ctx, step, result)
	return result


SEES_ALL_EMPLOYEES = {"HR Manager", "HR User", "System Manager", "Administrator"}


def _employee_read_roles() -> set[str]:
	table = "Custom DocPerm" if frappe.db.exists("Custom DocPerm", {"parent": "Employee"}) else "DocPerm"
	return set(frappe.get_all(table, {"parent": "Employee", "permlevel": 0, "read": 1}, pluck="role"))


def _unrestricted_employee_readers() -> int:
	"""Enabled users who read Employee at permlevel 0 through a role other than HR's, without a User Permission that
	limits them to their own Employee record (and not its reports). ERPNext lets the role Employee read every profile;
	once profiles are imported such a user would read all of them. (Limiting it in a has_permission hook needs an erp contract exception: phase 3.)"""
	roles = _employee_read_roles() - SEES_ALL_EMPLOYEES
	if not roles:
		return 0
	users = set(
		frappe.get_all("User", {"enabled": 1, "name": ["not in", ("Administrator", "Guest")]}, pluck="name")
	)
	if "All" not in roles:
		readers = set(
			frappe.get_all("Has Role", {"parenttype": "User", "role": ["in", list(roles)]}, pluck="parent")
		)
		if "Desk User" in roles:
			readers |= set(frappe.get_all("User", {"user_type": "System User"}, pluck="name"))
		users &= readers
	users -= set(
		frappe.get_all(
			"Has Role", {"parenttype": "User", "role": ["in", list(SEES_ALL_EMPLOYEES)]}, pluck="parent"
		)
	)
	permissions = frappe.get_all(
		"User Permission",
		{"allow": "Employee"},
		["user", "apply_to_all_doctypes", "hide_descendants"],
	)
	# The rule of `vet_erp` employee_bound and `vet_hrm.identity`: Employee is a tree, so without hide_descendants the
	# permission reaches every report below; a second Employee permission widens what the first one limits.
	count = collections.Counter(p.user for p in permissions)
	limited = {
		p.user for p in permissions if count[p.user] == 1 and p.apply_to_all_doctypes and p.hide_descendants
	}
	return len(users - limited)


def _now() -> datetime:
	return datetime.now(lark_map.TZ)


def dump_problems(dump: dict, december: bool = False) -> list[str]:
	"""Why an apply must not use `dump` now (too old, or past the cutover); shared with `vet_hrm.identity`. `december` is
	set by a run that writes only the month `lark_map.DECEMBER`, which has a site config of its own after the cutover."""
	return lark_map.dump_problems(
		dump["dumped_at"],
		_now(),
		bool(frappe.conf.get(lark_map.CUTOVER_FLAG)),
		december and cint(frappe.conf.get(lark_map.DECEMBER_FLAG)) == 1,  # "0" typed as text is off
	)


def _problems(conf: dict, confirm: str | None, dump: dict, december: bool = False) -> list[str]:
	"""What an apply needs; a dry-run reports them and goes on."""
	problems = dump_problems(dump, december)
	if dump["ignored_fields"]:
		# A field Lark no longer knows would empty its ERP field on every record: fix the allow-list and dump again.
		problems.append("the dump lacks allow-listed fields (ignored_fields)")
	if confirm != frappe.local.site:
		problems.append("confirm must be the site name")
	if not conf["company"]:
		problems.append("config.company is not set")
	wanted = {conf["company"], *conf["companies"].values()} - {None, ""}
	missing = sorted(c for c in wanted if not frappe.db.exists("Company", c))
	if missing:
		problems.append(f"Companies not on this site: {', '.join(missing)}")
	if "Guest" in _employee_read_roles():
		# A User Permission cannot limit an anonymous visitor.
		problems.append("employee_read_public: the Guest role reads Employee")
	if unrestricted := _unrestricted_employee_readers():
		problems.append(f"employee_read_unrestricted: {unrestricted} user(s)")
	if frappe.db.get_single_value("HR Settings", "emp_created_by") != "Employee Number":
		problems.append('HR Settings "Employee Naming By" must be "Employee Number"')
	if missing := _missing_fields():
		# The patch makes them; DDL inside the import would commit its transaction (MariaDB).
		problems.append(f"fields missing, run bench migrate: {', '.join(missing)}")
	if open_fields := _open_personal_fields():
		# Fails closed: an Employee who reads their own record would see these.
		problems.append(f"personal_fields_open (permlevel < {PII}): {', '.join(open_fields)}")
	# Fails closed: every site needs the flag, the test runner aside. Not `vet_env`: a restore-drill site holds a copy of
	# production with vet_env "test".
	if not frappe.conf.get(FLAG) and not frappe.in_test:
		problems.append(f"site config {FLAG} is not set")
	return problems


# ---------------------------------------------------------------- steps


def _master(ctx: frappe._dict, step: str, doctype: str, values: dict, key: str | None = None) -> None:
	def write() -> str:
		if frappe.db.exists(doctype, values):
			return "unchanged"
		doc = frappe.get_doc({"doctype": doctype, **values})
		if key:
			doc.set(KEY, key)
		doc.insert(ignore_permissions=True)
		return "created"

	_guarded(ctx, step, str(key or next(iter(values.values()))), write)


def _department_key(name: str, company: str) -> str:
	return f"{lark_map.F.DEPARTMENTS}:{company}/{name}"


def _stage(values: dict) -> str:
	# --- lark stage mapping (begin) ---
	# Payroll owns the Select field; table 1.5 supplies its stage code.
	values = dict(values)
	if not frappe.get_meta("Employment Type").has_field("custom_vn_stage_code"):
		values.pop("custom_vn_stage_code", None)
	# --- lark stage mapping (end) ---
	name = values["employee_type_name"]
	if not frappe.db.exists("Employment Type", name):
		frappe.get_doc({"doctype": "Employment Type", **values}).insert(ignore_permissions=True)
		return "created"
	doc = frappe.get_doc("Employment Type", name)
	if not _set(doc, values):
		return "unchanged"
	doc.save(ignore_permissions=True, ignore_version=True)
	return "updated"


def masters(ctx: frappe._dict) -> None:
	plan = ctx.plan
	for name, company in plan["departments"]:
		_master(
			ctx,
			"departments",
			"Department",
			{"department_name": name, "company": company},
			_department_key(name, company),
		)
	for name in plan["designations"]:
		_master(
			ctx, "designations", "Designation", {"designation_name": name}, f"{lark_map.F.HISTORY}:{name}"
		)
	for name in plan["branches"]:
		_master(ctx, "branches", "Branch", {"branch": name})
	# A site set up without Frappe's setup wizard has no Gender records, and every Employee links one.
	for name in sorted(set(lark_map.GENDER.values())):
		_master(ctx, "genders", "Gender", {"gender": name})
	for values in plan["stages"]:
		_guarded(
			ctx,
			"stages",
			f"{lark_map.F.STAGES}:{values['employee_type_name']}",
			lambda values=values: _stage(values),
		)
	for name in plan["employment_types"]:
		_master(ctx, "employment_types", "Employment Type", {"employee_type_name": name})
	if not frappe.db.exists("Leave Type", ctx.conf["leave_type"]):
		_master(
			ctx,
			"leave_type",
			"Leave Type",
			{"leave_type_name": ctx.conf["leave_type"], "is_carry_forward": 1},
		)


def _known(doctype: str, field: str = KEY) -> dict[str, str]:
	"""Legacy key -> name; a cancelled record is not known (a submittable one is imported again)."""
	filters = {field: ["is", "set"], "docstatus": ["<", 2]}
	return dict(frappe.get_all(doctype, filters=filters, fields=[field, "name"], as_list=True))


# Employee links to masters the import creates in its first step.
LOOKUPS = {"designation": "Designation", "branch": "Branch", "employment_type": "Employment Type"}


def employees(ctx: frappe._dict) -> None:
	known = _known("Employee")
	departments: dict[tuple, str | None] = {}

	def department(name: str | None, company: str | None) -> str | None:
		if name and (name, company) not in departments:
			departments[name, company] = frappe.db.get_value(
				"Department", {"department_name": name, "company": company}
			)
		return departments.get((name, company))

	def master(doctype: str, name: str | None) -> str | None:
		return name if name and frappe.db.exists(doctype, name) else None

	handovers = {}
	for row in ctx.plan["employees"]:
		values = dict(row)
		name = known.get(values[KEY])
		handovers[values[KEY]] = values.pop("handover_key")
		education = values.pop("education")
		# A master Lark names but ERP lacks leaves that column of a past position empty.
		history = [
			{
				"from_date": r["from_date"],
				"to_date": r["to_date"],
				"department": department(r["department_name"], r["company"]),
				"designation": master("Designation", r["designation"]),
				"branch": master("Branch", r["branch"]),
			}
			for r in values.pop("internal_work_history")
		]
		department_name = values.pop("department_name")
		values["department"] = department(department_name, values["company"])
		missing = [] if values["department"] or not department_name else ["department"]
		missing += [f for f in LOOKUPS if values[f] and not frappe.db.exists(LOOKUPS[f], values[f])]
		for field in missing:
			# A master that failed: empty on a new Employee, kept as it is on a known one, never cleared.
			_count(ctx, "employees", f"{field}_not_found")
			if name:
				values.pop(field)
			else:
				values[field] = None
		rows = ctx.plan["dependants"].get(values[KEY], [])
		if not name and frappe.db.exists("Employee", values["employee_number"]):
			ctx.report["skipped"].setdefault("employees", []).append(
				{"record": values[KEY], "reasons": ["employee_number_taken"]}
			)
			continue

		def write(name=name, values=values, rows=rows, education=education, history=history) -> str:
			if not name:
				doc = frappe.get_doc(
					{
						"doctype": "Employee",
						**values,
						"education": education,
						"internal_work_history": history,
					}
				)
				for dependant in rows:
					doc.append(DEPENDANT_TABLE, dependant)
				doc.insert(ignore_permissions=True)
				known[values[KEY]] = doc.name
				return "created"
			doc = frappe.get_doc("Employee", name)
			values.pop("employee_number")  # the Employee id: never renamed by an import
			# ERP owns the dependants count once the Employee exists (the slips count the dated rows).
			values.pop("custom_vn_dependants", None)
			# An empty or invalid Base cell never clears the company e-mail ERP already has (filled from the Lark directory).
			if not values.get("company_email"):
				values.pop("company_email", None)
			# An empty Lark cell never clears the education HR keeps in ERP.
			changed = _set(doc, values) + (_rows(doc, "education", education) if education else [])
			changed += _rows(doc, "internal_work_history", history)
			have = {r.lark_legacy_key: r for r in doc.get(DEPENDANT_TABLE) if r.lark_legacy_key}
			for dependant in rows:
				if existing := have.get(dependant["lark_legacy_key"]):
					changed += [DEPENDANT_TABLE] if _set(existing, dependant) else []
				else:
					doc.append(DEPENDANT_TABLE, dependant)
					changed.append(DEPENDANT_TABLE)
			if not changed:
				return "unchanged"
			doc.save(ignore_permissions=True)
			_changed(ctx, "employees", values[KEY], changed)
			return "updated"

		_guarded(ctx, "employees", values[KEY], write)
	ctx.employees = known
	# The colleague who took over a leaver's work: a link to an Employee, set once every Employee exists.
	for key, target_key in handovers.items():
		if not (name := known.get(key)):
			continue
		target = known.get(target_key) if target_key else None
		if target_key and not target:
			_count(ctx, "handovers", "employee_not_imported")
			continue

		def link(name=name, target=target) -> str:
			if frappe.db.get_value("Employee", name, "custom_handover_to") == target:
				return "unchanged"
			frappe.db.set_value("Employee", name, "custom_handover_to", target, update_modified=False)
			return "updated"

		_guarded(ctx, "handovers", key, link)
	for employee_key, rows in ctx.plan["dependants"].items():
		if employee_key not in known:
			ctx.report["skipped"].setdefault("dependants", []).extend(
				{"record": row["lark_legacy_key"], "reasons": ["employee_not_imported"]} for row in rows
			)


def _employee(ctx: frappe._dict, step: str, row: dict) -> str | None:
	name = ctx.employees.get(row["employee_key"])
	if not name:
		ctx.report["skipped"].setdefault(step, []).append(
			{"record": row.get(KEY) or row.get("lark_legacy_key"), "reasons": ["employee_not_imported"]}
		)
	return name


def contracts(ctx: frappe._dict) -> None:
	known = _known(CONTRACT, "lark_legacy_key")
	for row in ctx.plan["contracts"]:
		employee = _employee(ctx, "contracts", row)
		if not employee:
			continue
		values = {k: v for k, v in row.items() if k != "employee_key"} | {"employee": employee}

		def write(values=values) -> str:
			if name := known.get(values["lark_legacy_key"]):
				doc = frappe.get_doc(CONTRACT, name)
				# Lark does not say that a contract ended with its person's last day; the daily job of the ERP does.
				if doc.status == lark_map.CONTRACT_EXPIRED and _norm(doc.end_date) == _norm(
					values["end_date"]
				):
					values = {**values, "status": doc.status}
				if not (changed := _set(doc, values)):
					return "unchanged"
				doc.save(ignore_permissions=True, ignore_version=True)
				_changed(ctx, "contracts", values["lark_legacy_key"], changed)
				return "updated"
			frappe.get_doc({"doctype": CONTRACT, **values}).insert(ignore_permissions=True)
			return "created"

		_guarded(ctx, "contracts", values["lark_legacy_key"], write)


def holidays(ctx: frappe._dict) -> None:
	for year, rows in ctx.plan["holidays"].items():
		name = ctx.conf["holiday_list_name"] if year == ctx.conf["year"] else f"VET {year}"
		key = f"{lark_map.F.HOLIDAYS}:{year}"
		if _guarded(ctx, "holidays", key, lambda n=name, y=year, r=rows: _holiday_list(n, y, r)) != "error":
			_guarded(
				ctx,
				"holiday_assignment",
				key,
				lambda n=name, y=year: _assign_holidays(ctx.conf["company"], n, y),
			)


def _holiday_list(name: str, year: int, rows: list[dict]) -> str:
	if not frappe.db.exists("Holiday List", name):
		doc = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": name,
				"from_date": f"{year}-01-01",
				"to_date": f"{year}-12-31",
				KEY: f"{lark_map.F.HOLIDAYS}:{year}",
				"holidays": rows,
			}
		)
		doc.insert(ignore_permissions=True)
		return "created"
	doc = frappe.get_doc("Holiday List", name)
	have = {_norm(h.holiday_date): h for h in doc.holidays}
	changed = False
	for row in rows:
		if existing := have.get(row["holiday_date"]):
			changed |= bool(_set(existing, {k: v for k, v in row.items() if k != "holiday_date"}))
		else:
			doc.append("holidays", row)
			changed = True
	if not changed:
		return "unchanged"
	doc.save(ignore_permissions=True, ignore_version=True)
	return "updated"


def _assign_holidays(company: str, name: str, year: int) -> str:
	"""hrms finds an employee's holidays through a Holiday List Assignment (employee, else company): assign the year's
	list to config `company` from 1 January. An assignment HR made that already covers the year is left alone."""
	start = date(year, 1, 1)
	mine = {"applicable_for": "Company", "assigned_to": company, "docstatus": 1}
	if frappe.db.exists("Holiday List Assignment", {**mine, "holiday_list": name}):
		return "unchanged"
	for other in frappe.get_all(
		"Holiday List Assignment",
		filters={**mine, "holiday_list": ["!=", name], "from_date": ["<=", date(year, 12, 31)]},
		fields=["holiday_list", "from_date"],
	):
		if (
			other.from_date >= start
			or frappe.db.get_value("Holiday List", other.holiday_list, "to_date") >= start
		):
			return "holiday_assignment_conflict"
	frappe.get_doc(
		{
			"doctype": "Holiday List Assignment",
			"applicable_for": "Company",
			"assigned_to": company,
			"holiday_list": name,
			"from_date": start,
			"docstatus": 1,
		}
	).insert(ignore_permissions=True)
	return "created"


@contextlib.contextmanager
def quiet():
	"""A sync tells nobody (the people it copies were told on Lark): while it runs no e-mail goes out."""
	before = frappe.flags.get("mute_emails")
	frappe.flags.mute_emails = True
	try:
		yield
	finally:
		frappe.flags.mute_emails = before


USED_REASON = "Ngày phép đã dùng, ghi nhận trên Lark"  # marks the import's own Leave Adjustment


def _short(ctx: frappe._dict, row: dict, days: float) -> None:
	"""Late-arrival and early-leave days beyond the balance are not deducted: listed by Lark record, with the days."""
	ctx.report["late_early_leave_short"].append(
		{"record": row[KEY], "days": round(days, lark_map.DAY_PRECISION)}
	)


def _manual_days(row: dict, employee: str, allocation, by_applications: bool) -> bool:
	"""HR's own used days (no request behind them) as a ledger line of their own when Leave Applications carry the rest;
	with Lark's used days in the one adjustment there is none."""
	days = row["manual_used"] if by_applications else 0
	return leave_ledger.set_manual(employee, row[KEY], days, allocation.from_date, allocation.leave_type)


def leave(ctx: frappe._dict) -> None:
	known = _known("Leave Allocation")
	leave_type = ctx.conf["leave_type"]
	# The one adjustment of an allocation: Lark's used days, or, when Leave Applications carry the used days, the days of
	# the approved late arrivals and early leaves on annual leave (`late_early_leave`).
	by_applications = ctx.conf["leave_used"] == lark_map.LEAVE_APPLICATIONS
	reason = LE.REASON if by_applications else USED_REASON
	for row in ctx.plan["leave"]:
		employee = _employee(ctx, "leave", row)
		if not employee:
			continue

		def write(row=row, employee=employee) -> str:
			name = known.get(row[KEY])
			allocation = frappe.get_doc("Leave Allocation", name) if name else None
			# hrms allows one submitted Leave Adjustment per allocation: the import's reduces by the days used in Lark.
			adjustments = (
				frappe.get_all(
					"Leave Adjustment",
					{"leave_allocation": allocation.name, "docstatus": 1},
					["name", "leaves_to_adjust", "adjustment_type", "reason_for_adjustment", "amended_from"],
				)
				if allocation
				else []
			)
			# An amendment copies the reason of the adjustment it amends: only HR amends, the import cancels and replaces.
			if any(
				a.amended_from
				or (a.adjustment_type, a.reason_for_adjustment)
				not in (("Reduce", USED_REASON), ("Reduce", LE.REASON))
				for a in adjustments
			):
				# HR adjusted this allocation by hand: the import leaves it, and its adjustment, alone.
				ctx.report["skipped"].setdefault("leave", []).append(
					{"record": row[KEY], "reasons": ["leave_adjustment_of_hr"]}
				)
				return "skipped"
			current = adjustments[0] if adjustments else None
			period = (row["from_date"], row["to_date"])
			same_period = (
				allocation is not None and (_norm(allocation.from_date), _norm(allocation.to_date)) == period
			)
			same_days = (
				allocation is not None
				and same_period
				and flt(allocation.new_leaves_allocated) == flt(row["new_leaves_allocated"])
			)
			# Before the quarter days are capped on the balance: HR's days are part of it.
			manual_changed = bool(
				allocation and same_period and _manual_days(row, employee, allocation, by_applications)
			)
			used, wanted = row["used"], 0.0
			if by_applications:
				wanted = LE.days(employee, row["from_date"], row["to_date"])
				# Within the balance, which is known now only while the allocation stays as it is.
				given_back = flt(current.leaves_to_adjust) if current else 0
				used = (
					LE.within_balance(employee, leave_type, row["to_date"], wanted, given_back)
					if same_days
					else None
				)
			if used is not None and used < wanted:
				_short(ctx, row, wanted - used)
			same_used = (
				current.reason_for_adjustment == reason and flt(current.leaves_to_adjust) == flt(used)
				if current
				else not used
			)
			if same_days and same_used:
				return "updated" if manual_changed else "unchanged"
			# Anything changed: the adjustment goes, then comes back against the allocation as it now is.
			if current:
				frappe.get_doc("Leave Adjustment", current.name).cancel()
			if allocation and not same_period:
				allocation.cancel()  # the period of a submitted allocation cannot change
				allocation = None
			if allocation is None:
				# The key is unique: a cancelled allocation gives it up to the new one.
				for cancelled in frappe.get_all(
					"Leave Allocation", {KEY: row[KEY], "docstatus": 2}, pluck="name"
				):
					frappe.db.set_value("Leave Allocation", cancelled, KEY, None, update_modified=False)
				allocation = frappe.get_doc(
					{
						"doctype": "Leave Allocation",
						"employee": employee,
						"leave_type": leave_type,
						"from_date": row["from_date"],
						"to_date": row["to_date"],
						"new_leaves_allocated": row["new_leaves_allocated"],
						"carry_forward": 0,
						KEY: row[KEY],
					}
				)
				allocation.docstatus = 1  # submitted on insert: a separate submit would save a Version row
				allocation.insert(ignore_permissions=True)
				known[row[KEY]] = allocation.name
			elif not same_days:
				allocation.new_leaves_allocated = row["new_leaves_allocated"]
				allocation.save(ignore_permissions=True, ignore_version=True)
			_manual_days(row, employee, allocation, by_applications)  # an allocation made or moved just now
			if used is None:  # the allocation changed: its balance is read now, with no adjustment left
				used = LE.within_balance(employee, leave_type, row["to_date"], wanted)
				if used < wanted:
					_short(ctx, row, wanted - used)
			if used:
				frappe.get_doc(
					{
						"doctype": "Leave Adjustment",
						"employee": employee,
						"leave_type": leave_type,
						"leave_allocation": allocation.name,
						"from_date": allocation.from_date,
						"to_date": allocation.to_date,
						"allocated_leaves": allocation.total_leaves_allocated,
						"posting_date": allocation.from_date,
						"adjustment_type": "Reduce",
						"leaves_to_adjust": used,
						"reason_for_adjustment": reason,
						"docstatus": 1,
					}
				).insert(ignore_permissions=True)
			return "updated" if name else "created"

		_guarded(ctx, "leave", row[KEY], write)


STEPS = (masters, employees, contracts, holidays, leave)


def _missing_from_dump(plan: dict) -> dict[str, list[str]]:
	"""Records ERP holds from Lark that the dump no longer has (a leaver deleted in the Base, a renamed department):
	listed for HR, never deleted."""
	departments = {_department_key(name, company) for name, company in plan["departments"]}
	return {
		"employees": sorted(set(_known("Employee")) - plan["keys"]["employees"]),
		"contracts": sorted(set(_known(CONTRACT, "lark_legacy_key")) - plan["keys"]["contracts"]),
		"departments": sorted(set(_known("Department")) - departments),
	}


def run(
	dump_dir: str,
	config: str | dict,
	report_path: str,
	apply: int = 0,
	confirm: str | None = None,
) -> dict:
	"""Import the dump at `dump_dir` with `config` (a JSON file or a dict) and write the JSON report to `report_path`;
	returns the step counts. A dry-run unless `apply`. Raises `LockTimeoutError` at once while another run holds the
	lock."""
	with filelock(LOCK, timeout=0), quiet():
		return _run(dump_dir, config, report_path, apply, confirm)


def _run(dump_dir: str, config: str | dict, report_path: str, apply: int, confirm: str | None) -> dict:
	started = time.monotonic()
	apply = bool(cint(apply))
	if not Path(report_path).parent.is_dir():
		# Refused before any write: an apply must leave its report.
		raise ValueError("the folder of report_path does not exist")
	dump = lark_map.load_dump(dump_dir)
	data = config if isinstance(config, dict) else json.loads(Path(config).read_text(encoding="utf-8"))
	if "leave_used" not in data and (site_value := frappe.conf.get(LEAVE_USED_SETTING)):
		data = {**data, "leave_used": site_value}  # the site's switch, for a nightly run that names none
	conf = lark_map.config(data, dump["dumped_at"].astimezone(lark_map.TZ).date())
	plan = lark_map.plan(dump, conf)
	problems = _problems(conf, confirm, dump)
	if apply and problems:
		raise frappe.ValidationError("Lark HRM import refused: " + "; ".join(problems))
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		**plan["report"],
		"apply_problems": problems,
		"missing_from_dump": _missing_from_dump(plan),
		"late_early_leave_short": [],
		"steps": {},
		"changed": {},
		"errors": [],
	}
	ctx = frappe._dict(conf=conf, plan=plan, report=report, employees={})
	step, done, failure = None, {}, None
	try:
		for step in STEPS:
			done = json.loads(json.dumps(report["steps"]))
			step(ctx)
			if apply:
				_commit()
	except Exception as e:
		failure = e
		frappe.db.rollback()
		# What this step counted was rolled back with it; earlier steps of an apply stay committed.
		for key, counted in list(report["steps"].items()):
			if done.get(key) != counted:
				report["steps"][key] = {"rolled_back": counted}
				report["changed"].pop(key, None)
		report["failed_step"] = f"{step.__name__ if step else '-'}: {type(e).__name__}"
		raise
	finally:
		report["seconds"] = round(time.monotonic() - started, 1)
		try:
			lark_map.write_private(report_path, json.dumps(report, ensure_ascii=False, indent=1, default=str))
		except OSError as write_error:
			# Type only (a message names the path); the error of the run, if any, is the one that propagates.
			frappe.logger("vet_hrm").error(
				f"Lark HRM import report not written: {type(write_error).__name__}"
			)
			if failure is None:
				raise
	if not apply:
		frappe.db.rollback()
	return {"mode": report["mode"], "steps": report["steps"], "errors": len(report["errors"])}
