"""The Lark pay import: the salary history, bank accounts and closed payslip months of the Lark Base HRM, read from two
dumps on disk (never from Lark) and written to hrms/ERPNext with a JSON report that holds counts and Lark record keys,
never an amount, a name or an account number.

    bench --site <site> execute vet_hrm.lark_pay_import.run --kwargs \\
        '{"dump_dir": ..., "pay_dir": ..., "config": ..., "report_path": ...}'

- `dump_dir` is the profile dump of `scripts/dump_lark_hrm.py` and `pay_dir` the pay dump of the same script with
  `--pay` (no field is in both): tables 20 and 21 are joined by record id, so the employee, the effective date and the
  stage of a salary row come from the profile dump. The profile import ran before: the Employees exist.
- A dry-run is the default: the whole run in one transaction, then rolled back. `apply=1` needs everything the profile
  import needs (`confirm` equal to the site name, config `company`, ...), site config `vet_hrm_pay_import_allowed` on
  every site but a test run, a clean `vet_hrm.access.inventory` of the same day, the DocTypes and custom fields of the
  pay import (made by a patch), and the salary structures of config `company` for the first verified policy (January 2027).
- Steps: Banks (table 3.1: the VietQR code of each Vietnamese bank), `VET Employee Bank` (table 20: bank, account
  number and holder; Employee keeps none), one Salary Structure Assignment per table 21 row (the structure of the stage's
  regime, submitted, `from_date` of the row), the cancelling of assignments whose row left the Base, and one
  `VET Lark Payslip` per employee and closed month from 2025-07 to config `payslips_through` (`YYYY-MM`; none without it).
- An assignment is matched by `custom_lark_legacy_key`. A second run on the same dumps changes nothing; a row whose
  values changed is amended (cancelled and made again); a row in neither dump is cancelled, unless a slip exists since its
  date (then it is only counted for HR). A row written although a slip already pays days of it is listed under
  `backdated`. Two rows of one employee and day are reported and none is written. A closed
  month is frozen: a payslip that exists is never rewritten, a difference is counted as drift.
- Config `december_only` runs the payslip step alone, for the month 2026-12 alone: banks, employee banks and salary
  assignments are ERP's from the cutover, and a copy of the Base would undo what HR changed there since. Unless
  `vet_hrm_import_after_cutover` is set, it is the only pay import allowed after the cutover: until 2027-01-31, with the
  site config `vet_hrm_december_load_allowed`.
- A record that fails is rolled back alone and reported by record key and error type. Anything else that fails is raised
  as `VetHrmError` (error class and step only, `from None`): a database error quotes the row it refused.
- Left out: the OT piece rates of table 37.6, the exchange rates, and the amounts of tables 37, 37.5 and 38.
"""

import json
import time
from datetime import timedelta
from pathlib import Path

import frappe
from frappe.utils import cint, flt, get_first_day, getdate, nowdate
from frappe.utils.synchronization import filelock

from vet_hrm import access, lark_import, lark_map, lark_pay_map, vn_payroll
from vet_hrm import access_fields as A
from vet_hrm import lark_fields as F
from vet_hrm.errors import safe_error
from vet_hrm.payroll.fields import CUSTOM_FIELDS

FLAG = "vet_hrm_pay_import_allowed"
SSA = "Salary Structure Assignment"
# Lark key of an assignment `period_rollover` generated; a real Lark row of the same day replaces it.
CARRY_PREFIX = "rollover:"
BANK = "Bank"
KEY = lark_import.KEY
DUMPS_APART = timedelta(hours=6)
MAX_GONE_MIN = 3  # imported salary rows that may leave the dumps in one run; above it a tenth of them
AMOUNTS = tuple(field for _, field in F.SALARY_COLUMNS)
SSA_VALUES = (*AMOUNTS, "custom_vn_full_cong", "custom_vn_union_exempt")
# Custom fields and DocTypes the import writes to: made by a patch, never inside the import's transaction.
NEEDED_FIELDS = {doctype: [df["fieldname"] for df in CUSTOM_FIELDS[doctype]] for doctype in (SSA, BANK)}


def _structure_day(from_date=None):
	"""The rule period the assignments point at. Without a date, the first verified one, where the first payroll run is:
	the structures the import requires. For a salary row, the verified period its `from_date` falls in (the first one for
	a date before it, None after the last, so the row waits). A later period's structures and its carried-over
	assignments come from `period_rollover`."""
	periods = sorted(vn_payroll.VERIFIED_POLICIES, key=lambda policy: policy["from"])
	if from_date is None or getdate(from_date) < periods[0]["from"]:
		return periods[0]["from"]
	day = getdate(from_date)
	return next((policy["from"] for policy in periods if policy["from"] <= day <= policy["through"]), None)


def _pay_problems(
	conf: dict, dump: dict, pay: dict, plan: dict, allow_mass_cancel: bool, december: bool
) -> list[str]:
	"""What an apply of the pay import needs besides the profile import's own conditions."""
	problems = [f"pay dump: {problem}" for problem in lark_import.dump_problems(pay, december)]
	if pay["ignored_fields"]:
		problems.append("the pay dump lacks allow-listed fields (ignored_fields)")
	if abs(dump["dumped_at"] - pay["dumped_at"]) > DUMPS_APART:
		problems.append("the profile dump and the pay dump are 6 hours or more apart, dump again")
	if access.clean_on() != nowdate():
		problems.append("the access inventory is not clean today: run vet_hrm.access.inventory")
	if not frappe.conf.get(FLAG) and not frappe.in_test:
		problems.append(f"site config {FLAG} is not set")
	for doctype in (A.PAYSLIP, A.EMPLOYEE_BANK):
		if not frappe.db.exists("DocType", doctype):
			problems.append(f"DocType missing, run bench migrate: {doctype}")
	problems += [
		f"fields missing, run bench migrate: {doctype}.{field}"
		for doctype, fields in NEEDED_FIELDS.items()
		for field in fields
		if not frappe.get_meta(doctype).has_field(field)
	]
	if december:
		return problems  # neither makes nor cancels an assignment: the checks below do not matter
	known = [key for key in lark_import._known(SSA) if key.startswith(f"{F.HISTORY}:")]
	gone = [key for key in known if key not in plan["present"]]
	if len(gone) > max(MAX_GONE_MIN, len(known) // 10) and not allow_mass_cancel:
		# A dump cut by row permissions, or of another Base, would cancel what was imported.
		problems.append(
			f"{len(gone)} of {len(known)} imported salary rows are in neither dump: the dump looks cut or wrong "
			"(config allow_mass_cancel confirms a real deletion)"
		)
	if conf["company"] and (abbr := frappe.db.get_value("Company", conf["company"], "abbr")):
		for regime in vn_payroll.STRUCTURES:
			name = vn_payroll.structure_name(regime, _structure_day(), abbr, vn_payroll.PAYROLL_REGION)
			if not frappe.db.exists("Salary Structure", {"name": name, "docstatus": 1}):
				problems.append(f"salary structure missing (make_structures): {name}")
	return problems


# ---------------------------------------------------------------- steps


def _employee(ctx: frappe._dict, step: str, key: str, employee_key: str) -> str | None:
	name = ctx.employees.get(employee_key)
	if not name:
		ctx.report["skipped"].setdefault(step, []).append(
			{"record": key, "reasons": ["employee_not_imported"]}
		)
	return name


def banks(ctx: frappe._dict) -> None:
	for row in ctx.plan["banks"]:

		def write(row=row) -> str:
			values = {"custom_vietqr_code": row["custom_vietqr_code"]}
			if not frappe.db.exists(BANK, row["bank_name"]):
				frappe.get_doc({"doctype": BANK, "bank_name": row["bank_name"], **values}).insert(
					ignore_permissions=True
				)
				return "created"
			doc = frappe.get_doc(BANK, row["bank_name"])
			if not lark_import._set(doc, values):
				return "unchanged"
			doc.save(ignore_permissions=True, ignore_version=True)
			return "updated"

		lark_import._guarded(ctx, "banks", row["key"], write)


def employee_banks(ctx: frappe._dict) -> None:
	for row in ctx.plan["employee_banks"]:
		employee = _employee(ctx, "employee_banks", row["employee_key"], row["employee_key"])
		if not employee:
			continue

		def write(row=row, employee=employee) -> str:
			if row["bank_name"] and not frappe.db.exists(BANK, row["bank_name"]):
				# Never an account beside the bank of an older dump: the record waits until the bank exists.
				return "bank_not_found"
			values = {
				"bank": row["bank_name"] or None,
				"bank_account_no": row["bank_account_no"],
				"account_holder": row["account_holder"],
			}
			if not frappe.db.exists(A.EMPLOYEE_BANK, employee):
				frappe.get_doc({"doctype": A.EMPLOYEE_BANK, "employee": employee, **values}).insert(
					ignore_permissions=True
				)
				return "created"
			doc = frappe.get_doc(A.EMPLOYEE_BANK, employee)
			if not (changed := lark_import._set(doc, values)):
				return "unchanged"
			doc.save(ignore_permissions=True)
			lark_import._changed(ctx, "employee_banks", row["employee_key"], changed)
			return "updated"

		lark_import._guarded(ctx, "employee_banks", row["employee_key"], write)


def _structure(ctx: frappe._dict, company: str, regime: str, from_date: str) -> str | None:
	"""The submitted structure of `regime` for `company` in the rule period of a row dated `from_date`, or None."""
	day = _structure_day(from_date)
	if (company, regime, day) not in ctx.structures:
		abbr = frappe.db.get_value("Company", company, "abbr")
		name = (
			vn_payroll.structure_name(regime, day, abbr, vn_payroll.PAYROLL_REGION) if abbr and day else None
		)
		found = name and frappe.db.exists("Salary Structure", {"name": name, "docstatus": 1})
		ctx.structures[company, regime, day] = name if found else None
	return ctx.structures[company, regime, day]


def _differs(doc, values: dict) -> list[str]:
	"""The fields of `values` the document holds differently; amounts at the precision the document stores."""
	changed = []
	for field, value in values.items():
		if field in AMOUNTS:
			same = flt(doc.get(field), doc.precision(field)) == flt(value, doc.precision(field))
		else:
			same = lark_import._norm(doc.get(field)) == lark_import._norm(value)
		if not same:
			changed.append(field)
	return changed


def _slip_since(employee: str, from_date) -> bool:
	"""A Salary Slip of the employee starts on or after `from_date`: its assignment stays as it is."""
	return bool(
		frappe.db.exists(
			"Salary Slip", {"employee": employee, "docstatus": ["<", 2], "start_date": [">=", from_date]}
		)
	)


def _has_slip_days(name: str) -> bool:
	"""A Salary Slip of the employee pays days on which this assignment is the one in force. A slip pays its month from
	the first day: after a raise it starts on the newest row, and the days before come in as inputs."""
	employee, start = frappe.db.get_value(SSA, name, ["employee", "from_date"])
	filters = {"employee": employee, "docstatus": ["<", 2], "end_date": [">=", start]}
	later = {"employee": employee, "docstatus": 1, "from_date": [">", start]}
	following = frappe.db.get_value(SSA, later, "from_date", order_by="from_date asc")
	return any(
		not following or get_first_day(day) < following
		for day in frappe.get_all("Salary Slip", filters, pluck="start_date")
	)


def assignments(ctx: frappe._dict) -> None:
	known, written = lark_import._known(SSA), []
	for row in ctx.plan["assignments"]:
		employee = _employee(ctx, "assignments", row[KEY], row["employee_key"])
		if not employee:
			continue

		def write(row=row, employee=employee) -> str:
			company, joined, relieved = frappe.db.get_value(
				"Employee", employee, ["company", "date_of_joining", "relieving_date"]
			)
			structure = _structure(ctx, company, row["regime"], row["from_date"])
			# One assignment per day: another one on this date blocks the row, unless it can be replaced.
			held = frappe.db.get_value(
				SSA,
				{
					"employee": employee,
					"from_date": row["from_date"],
					"docstatus": 1,
					"name": ["!=", known.get(row[KEY], "")],
				},
				["name", KEY],
				as_dict=True,
			)
			replaceable = bool(held) and (held[KEY] or "").startswith(CARRY_PREFIX)
			# hrms refuses a start before the joining day or after the relieving day: counted for HR, not an error.
			reasons = [
				reason
				for reason, bad in (
					("structure_missing", not structure),
					("before_joining", bool(joined) and row["from_date"] < str(joined)),
					("after_relieving", bool(relieved) and row["from_date"] > str(relieved)),
					("date_taken", bool(held) and not replaceable),
				)
				if bad
			]
			if reasons:
				ctx.report["skipped"].setdefault("assignments", []).append(
					{"record": row[KEY], "reasons": reasons}
				)
				return "skipped"
			values = {
				"employee": employee,
				"company": company,
				"salary_structure": structure,
				"from_date": row["from_date"],
				**{field: row[field] for field in SSA_VALUES},
			}
			# A generated carry-over gives way to the real salary row, unless a slip was made on it.
			if replaceable and _slip_since(employee, row["from_date"]):
				ctx.report["skipped"].setdefault("assignments", []).append(
					{"record": row[KEY], "reasons": ["slip_since_start"]}
				)
				return "blocked"
			name = known.get(row[KEY])
			if name:
				doc = frappe.get_doc(SSA, name)
				if not (changed := _differs(doc, values)):
					return "unchanged"
				if _slip_since(doc.employee, doc.from_date):
					ctx.report["skipped"].setdefault("assignments", []).append(
						{"record": row[KEY], "reasons": ["slip_since_start"]}
					)
					return "blocked"
				doc.cancel()
				lark_import._changed(ctx, "assignments", row[KEY], changed)
			# Only now that nothing blocks the row: a "blocked" return keeps what was cancelled before it.
			if replaceable:
				frappe.get_doc(SSA, held.name).cancel()
				frappe.db.set_value(SSA, held.name, KEY, None, update_modified=False)
			# The key is unique: a cancelled assignment gives it up to the new one.
			for cancelled in frappe.get_all(SSA, {KEY: row[KEY], "docstatus": 2}, pluck="name"):
				frappe.db.set_value(SSA, cancelled, KEY, None, update_modified=False)
			doc = frappe.get_doc(
				{
					"doctype": SSA,
					"currency": frappe.db.get_value("Salary Structure", structure, "currency"),
					**values,
					KEY: row[KEY],
				}
			)
			doc.docstatus = 1  # submitted on insert, as the leave allocations of the profile import
			doc.insert(ignore_permissions=True)
			known[row[KEY]] = doc.name
			written.append(row[KEY])
			return "amended" if name else "created"

		lark_import._guarded(ctx, "assignments", row[KEY], write)
	# Written all the same, but HR has to know: these slips were made before the row. Read once every row is in place.
	ctx.report["backdated"] = [key for key in written if _has_slip_days(known[key])]


def deleted_assignments(ctx: frappe._dict) -> None:
	"""Cancel the assignments of a salary row that is in neither dump any more (deleted in the Base)."""
	prefix = f"{F.HISTORY}:"
	for key, name in sorted(lark_import._known(SSA).items()):
		if not key.startswith(prefix) or key in ctx.plan["present"]:
			continue

		def cancel(key=key, name=name) -> str:
			if _slip_since(*frappe.db.get_value(SSA, name, ["employee", "from_date"])):
				ctx.report["skipped"].setdefault("assignments_deleted", []).append(
					{"record": key, "reasons": ["slip_since_start"]}
				)
				return "blocked"
			frappe.get_doc(SSA, name).cancel()
			return "cancelled"

		lark_import._guarded(ctx, "assignments_deleted", key, cancel)


def payslips(ctx: frappe._dict) -> None:
	known = lark_import._known(A.PAYSLIP, "lark_legacy_key")
	for row in ctx.plan["payslips"]:
		employee = _employee(ctx, "payslips", row["key"], row["employee_key"])
		if not employee:
			continue

		def write(row=row, employee=employee) -> str:
			if name := known.get(row["key"]):
				have = {
					(line.source, line.line): flt(line.value, 3)
					for line in frappe.get_doc(A.PAYSLIP, name).lines
				}
				if have == {(line["source"], line["line"]): flt(line["value"], 3) for line in row["lines"]}:
					return "unchanged"
				# A closed month is frozen: a later dump never rewrites it, HR settles the difference.
				ctx.report["drift"].setdefault("payslips", []).append(row["key"])
				return "drift"
			doc = frappe.get_doc(
				{
					"doctype": A.PAYSLIP,
					"employee": employee,
					"month": row["month"],
					"ls_key": row["ls_key"],
					"lark_legacy_key": row["key"],
					"lines": row["lines"],
				}
			)
			doc.insert(ignore_permissions=True)
			known[row["key"]] = doc.name
			return "created"

		lark_import._guarded(ctx, "payslips", row["key"], write)


# A row deleted and made again on the same day: the old assignment goes first, hrms allows one per day.
STEPS = (banks, employee_banks, deleted_assignments, assignments, payslips)


# ---------------------------------------------------------------- run


def run(
	dump_dir: str,
	pay_dir: str,
	config: str | dict,
	report_path: str,
	apply: int = 0,
	confirm: str | None = None,
) -> dict:
	"""Import the dumps at `dump_dir` (profile) and `pay_dir` (pay) with `config` (a JSON file or a dict) and write the
	JSON report to `report_path`; returns the step counts. A dry-run unless `apply`. Raises `LockTimeoutError` at once
	while another import holds the lock."""
	with filelock(lark_import.LOCK, timeout=0):
		return _run(dump_dir, pay_dir, config, report_path, apply, confirm)


def _run(
	dump_dir: str, pay_dir: str, config: str | dict, report_path: str, apply: int, confirm: str | None
) -> dict:
	started = time.monotonic()
	apply = bool(cint(apply))
	if not Path(report_path).parent.is_dir():
		# Refused before any write: an apply must leave its report.
		raise ValueError("the folder of report_path does not exist")
	dump, pay = lark_map.load_dump(dump_dir), lark_map.load_dump(pay_dir, pay=True)
	data = config if isinstance(config, dict) else json.loads(Path(config).read_text(encoding="utf-8"))
	through = data.get("payslips_through") or None
	if through is not None and not lark_pay_map.THROUGH.fullmatch(str(through)):
		raise ValueError("config.payslips_through must be a month as YYYY-MM")
	december = data.get("december_only", False)
	if not isinstance(december, bool):
		raise ValueError("config.december_only must be true or false")
	if december and through != lark_map.DECEMBER:
		raise ValueError(f"config.december_only needs payslips_through {lark_map.DECEMBER}")
	conf = lark_map.config(data, dump["dumped_at"].astimezone(lark_map.TZ).date())
	plan = lark_pay_map.plan(
		dump, pay, through, lark_map.DECEMBER if december else lark_pay_map.PAYSLIPS_FROM
	)
	problems = [
		*lark_import._problems(conf, confirm, dump, december),
		*_pay_problems(conf, dump, pay, plan, bool(data.get("allow_mass_cancel")), december),
	]
	if apply and problems:
		raise frappe.ValidationError("Lark pay import refused: " + "; ".join(problems))
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		**plan["report"],
		"apply_problems": problems,
		"steps": {},
		"changed": {},
		"backdated": [],
		"drift": {},
		"errors": [],
	}
	ctx = frappe._dict(
		conf=conf,
		plan=plan,
		report=report,
		employees=lark_import._known("Employee"),
		structures={},
	)
	step, done, failure = None, {}, None
	try:
		for step in (payslips,) if december else STEPS:
			done = json.loads(json.dumps(report["steps"]))
			step(ctx)
			frappe.local.message_log = []
			if apply:
				lark_import._commit()
	except Exception as e:
		failure = e
		frappe.db.rollback()
		# What this step counted was rolled back with it; earlier steps of an apply stay committed.
		for key, counted in list(report["steps"].items()):
			if done.get(key) != counted:
				report["steps"][key] = {"rolled_back": counted}
				report["changed"].pop(key, None)
				if key == "assignments":
					report["backdated"] = []
		report["failed_step"] = f"{step.__name__ if step else '-'}: {type(e).__name__}"
		# A database error quotes the row it refused: only its class leaves here.
		raise safe_error(e, name=f"in {step.__name__ if step else 'the run'}") from None
	finally:
		report["seconds"] = round(time.monotonic() - started, 1)
		try:
			lark_map.write_private(report_path, json.dumps(report, ensure_ascii=False, indent=1, default=str))
		except OSError as write_error:
			# Type only (a message names the path); the error of the run, if any, is the one that propagates.
			frappe.logger("vet_hrm").error(
				f"Lark pay import report not written: {type(write_error).__name__}"
			)
			if failure is None:
				raise
	if not apply:
		frappe.db.rollback()
	return {
		"mode": report["mode"],
		"steps": report["steps"],
		"skipped": {step: len(records) for step, records in report["skipped"].items()},
		"backdated": len(report["backdated"]),
		"errors": len(report["errors"]),
	}
