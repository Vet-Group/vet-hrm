"""The 2026 attendance of the Lark Base on ERP, as if ERP had always kept it: the punches of table 35 as `Employee
Checkin`, and a `VET Monthly Workday` for every employee-month of the year. Lark stays the source until the cutover and
ERP copies it, read from a dump on disk (never from Lark):

    bench --site <site> execute vet_hrm.attendance.lark_2026.run \
        --kwargs '{"dump_dir": "...", "months": ["2026-09", "2026-10"], "report_path": "...", "apply": 1, "confirm": "<site>"}'

- The dump is made by `scripts/dump_lark_hrm.py`; `vet_hrm.attendance.lark_attendance_map` reads it in pure code.
- A dry-run is the default and rolls everything back. `apply=1` needs `confirm` equal to the site name, a dump younger
  than 48 hours, the site config `vet_hrm_import_allowed` and the fields of `checkin.FIELDS` (`bench migrate`). From
  2027-01-01 (ERP is the master) it needs the same site config as the profile import; until 2027-01-31 a run of
  `["2026-12"]` alone takes `vet_hrm_december_load_allowed` instead. The report holds counts and Lark record ids or
  employee ids only: no name, time or position.
- From `PUNCH_FROM` the Base holds the punches. Each one is stored once, found again by `custom_lark_legacy_key`, with
  the Base's own verdict: the source "lark" (the engine counts it like the employee's own punch), whether the place is
  valid (the Base's 200 m rule), the distance in metres and its "no credit" tick. No position is read or kept. The
  employee is the Base's own attribution of the punch (its formula returns the employee code, matched to the
  `employee_number` by its letters and the integer of its digits, so "VET053" is "VET53"); a code that names none or
  several employees falls back to the Lark user (the `custom_lark_user_id` of the profile import), and a punch that
  matches none is skipped and listed.
- A punch is written straight to the table (`db_insert`), never through a save: vet_erp certifies a punch in its save
  from a position and the time of the server, which a copy of the Base has neither of, and the guards of this app
  refuse a source typed by anyone. Only this code writes it, and nothing a client sends reaches it.
- A stored punch whose Lark row is gone is deleted when its month is in `months` (the dump holds that month, which
  `run` checks), and listed under `missing_from_dump` otherwise. A month whose workdays are locked is refused.
- A month of the engine (from `PUNCH_FROM`) is recomputed after the punches and keeps the Base's total beside it
  (`lark` = "compare", `lark_total`), for `difference`. An earlier month has no punches: its record is the Base's total,
  locked, with no day rows (`lark` = "copy"), and no recompute touches it.
- One run at a time per site.
"""

import collections
import json
from pathlib import Path

import frappe
from frappe.utils import cint, flt
from frappe.utils.synchronization import filelock

from vet_hrm import checkin, lark_import, lark_map
from vet_hrm import lark_fields as F
from vet_hrm.attendance import calendar, engine, workday
from vet_hrm.attendance import lark_attendance_map as A

CHECKIN = "Employee Checkin"
KEY = lark_import.KEY
LOCK = "vet_hrm_lark_2026"
ROW = "lark_2026_row"
SAVEPOINT = "lark_2026"
SOURCE = "lark"
LOCATION_OK, DISTANCE, NO_CREDIT = (
	workday.CHECKIN_LOCATION_VALID,
	"custom_vet_distance_m",
	workday.CHECKIN_NO_CREDIT,
)
# What an update of a stored punch compares, field by field.
PUNCH_FIELDS = ("employee", "time", "log_type", workday.CHECKIN_SOURCE, LOCATION_OK, DISTANCE, NO_CREDIT)
# A run deletes at most this many punches, or one in twenty of the stored ones of its months, whichever is more: a dump
# that came out short must not wipe a month. More is listed, not deleted.
DELETE_FLOOR = 20


def _months(months) -> list[str]:
	if not isinstance(months, list | tuple) or not months:
		raise ValueError("months must be a list of YYYY-MM")
	for month in months:
		calendar.month_bounds(month)
		if not month.startswith(A.YEAR):
			raise ValueError(f"{month} is not a month of {A.YEAR}")
	return sorted(set(months))


def _missing_fields() -> list[str]:
	wanted = {
		CHECKIN: [field["fieldname"] for field in checkin.FIELDS[CHECKIN]],
		workday.DOCTYPE: ("lark", "lark_total"),
	}
	return [
		f"{doctype}.{field}"
		for doctype, fields in wanted.items()
		for field in fields
		if not frappe.get_meta(doctype).has_field(field)
	]


def _blocked() -> str | None:
	"""Why the engine cannot run here (no trusted check-in ingress, a wrong time zone), or None."""
	try:
		workday.assert_ready()
	except frappe.ValidationError as error:
		frappe.clear_messages()
		return str(error)
	return None


def run(
	dump_dir: str, months: list, report_path: str | None = None, apply: int = 0, confirm: str | None = None
) -> dict:
	"""Copy the punches of `months` and the workdays of `months` from the dump at `dump_dir`; a dry-run unless `apply`.
	Returns the report, also written to `report_path` when given. Raises `LockTimeoutError` at once while another run
	holds the lock."""
	with filelock(LOCK, timeout=0):
		return _run(dump_dir, _months(months), report_path, bool(cint(apply)), confirm)


def _run(dump_dir: str, months: list[str], report_path: str | None, apply: bool, confirm: str | None) -> dict:
	if report_path and not Path(report_path).parent.is_dir():
		raise ValueError("the folder of report_path does not exist")  # an apply must leave its report
	dump = lark_map.load_dump(dump_dir)
	punch_months = [m for m in months if m >= A.PUNCH_FROM]
	copy_months = [m for m in months if m < A.PUNCH_FROM]
	punches = [A.punch(record) for record in dump["tables"][F.ATTENDANCE]]
	held = {calendar.month_of(p["time"].date()) for p in punches if p["time"]}
	problems = lark_import.dump_problems(dump, december=months == [lark_map.DECEMBER])
	if dump["ignored_fields"]:
		problems.append("the dump lacks allow-listed fields (ignored_fields)")
	if confirm != frappe.local.site:
		problems.append("confirm must be the site name")
	if not frappe.conf.get(lark_import.FLAG) and not frappe.in_test:
		problems.append(f"site config {lark_import.FLAG} is not set")
	if fields := _missing_fields():
		problems.append(f"fields missing, run bench migrate: {', '.join(fields)}")
	problems += [f"the dump holds no punch of {m}" for m in punch_months if m not in held]
	problems += [f"the workdays of {m} are locked" for m in punch_months if workday.is_locked(m)]
	blocked = _blocked() if punch_months else None
	if blocked:
		problems.append(f"workday calculation is blocked: {blocked}")
	report = {
		"site": frappe.local.site,
		"mode": "apply" if apply else "dry-run",
		"months": months,
		"apply_problems": problems,
	}
	if apply and problems:
		_write(report, report_path)
		raise frappe.ValidationError("Lark attendance import refused: " + "; ".join(problems))
	if fields:  # nothing below can read what is not there
		return _write(report, report_path)
	frappe.db.savepoint(SAVEPOINT)
	try:
		employees = lark_import._known("Employee")
		report["punches"] = _punches(punches, punch_months, employees, report)
		report["recompute"] = {m: workday.recompute(m) for m in punch_months} if not blocked else "blocked"
		report["workdays"] = _workdays(dump, months, copy_months, employees, report)
	except Exception as error:
		frappe.db.rollback(save_point=SAVEPOINT)
		report["failed"] = type(error).__name__
		_write(report, report_path)
		raise
	if not apply:
		frappe.db.rollback(save_point=SAVEPOINT)  # an apply is committed by `bench execute`
	return _write(report, report_path)


def _write(report: dict, report_path: str | None) -> dict:
	if report_path:
		lark_map.write_private(report_path, json.dumps(report, ensure_ascii=False, indent=1, default=str))
	return report


def _guarded(counts: collections.Counter, skipped: dict, record: str, write) -> None:
	"""One record's write in a savepoint: a refusal rolls back that record alone and lists it (the error type only)."""
	frappe.db.savepoint(ROW)
	try:
		counts[write()] += 1
	except Exception as error:
		frappe.db.rollback(save_point=ROW)
		frappe.clear_messages()
		skipped.setdefault(type(error).__name__, []).append(record)


# ---------------------------------------------------------------- punches


def _employee(punch: dict, employees: dict[str, str], by_code: dict, by_user: dict) -> tuple[str | None, str]:
	"""The employee of a punch and, without one, why: the Base's own attribution (a link to the employee, else the
	employee code its formula returns, which must name one employee), else the one employee of its Lark users. A code
	and a Lark user that each name one employee, and not the same one, are a conflict: nobody is guessed."""
	if punch["employee_record"]:
		name = employees.get(lark_map.legacy_key(F.EMPLOYEES, punch["employee_record"]))
		return name, "unknown_employee"
	named = [
		found
		for found in (
			by_code.get(punch["employee_code"], ()),
			{n for u in punch["lark_users"] for n in by_user.get(u, ())},
		)
		if len(found) == 1
	]
	if len({next(iter(found)) for found in named}) > 1:
		return None, "code_user_conflict"
	return (next(iter(named[0])) if named else None), "no_employee"


def _insert(key: str, values: dict, employee_name: str, seq: int) -> str:
	doc = frappe.new_doc(CHECKIN)
	doc.update(
		{
			**values,
			"employee_name": employee_name,
			KEY: key,
			"skip_auto_attendance": 1,  # công is computed by vet_hrm, never by hrms
		}
	)
	doc.set_new_name()
	doc.set_user_and_timestamp()
	# The engine ranks two punches of one second by creation: the Base's Check-ID decides there, so it is the creation.
	doc.creation = doc.modified = values["time"].replace(microsecond=seq % 10**6)
	doc.db_insert()
	return "created"


def _update(name: str, values: dict) -> str:
	frappe.db.set_value(CHECKIN, name, values, update_modified=False)
	return "updated"


def _punches(punches: list[dict], months: list[str], employees: dict[str, str], report: dict) -> dict:
	"""Store the punches of `months`; the counts, with the skipped and the gone listed in `report`."""
	counts = collections.Counter(created=0, updated=0, unchanged=0, deleted=0)
	skipped: dict[str, list[str]] = {}
	by_user: dict[str, set[str]] = collections.defaultdict(set)
	for user, name in frappe.get_all(
		"Employee",
		filters={"custom_lark_user_id": ["is", "set"]},
		fields=["custom_lark_user_id", "name"],
		as_list=True,
	):
		by_user[user].add(name)  # a rehired person may hold the same Lark user twice: then no one
	by_code: dict[tuple[str, int], set[str]] = collections.defaultdict(set)
	for name, number in frappe.get_all("Employee", fields=["name", "employee_number"], as_list=True):
		if key := A.employee_key(number):
			by_code[key].add(name)
	names = dict(frappe.get_all("Employee", fields=["name", "employee_name"], as_list=True))
	stored = {
		row[KEY]: row
		for row in frappe.get_all(
			CHECKIN, filters={KEY: ["like", f"{F.ATTENDANCE}:%"]}, fields=["name", KEY, *PUNCH_FIELDS]
		)
	}
	in_dump = {p["key"] for p in punches}
	counts["out_of_range"] = 0
	for punch in sorted((p for p in punches if p["time"]), key=lambda p: (p["time"], p["seq"])):
		if calendar.month_of(punch["time"].date()) not in months:
			counts["out_of_range"] += 1
			continue
		employee, reason = _employee(punch, employees, by_code, by_user)
		if not employee:
			skipped.setdefault(reason, []).append(punch["record"])
			continue
		values = {
			"employee": employee,
			"time": punch["time"],
			"log_type": punch["log_type"],
			workday.CHECKIN_SOURCE: SOURCE,  # restored when HR edited the row: the Base is the source
			LOCATION_OK: punch["location_ok"],
			DISTANCE: punch["distance_m"],
			NO_CREDIT: punch["no_credit"],
		}
		have = stored.get(punch["key"])
		if have is None:
			_guarded(
				counts,
				skipped,
				punch["record"],
				lambda p=punch, v=values, e=employee: _insert(p["key"], v, names.get(e) or "", p["seq"]),
			)
		elif any((have[field] or None) != (values[field] or None) for field in PUNCH_FIELDS):
			if calendar.month_of(have["time"].date()) not in months:
				# Moved from a month not asked for: that month would lose a punch without being recomputed.
				skipped.setdefault("moved_from_other_month", []).append(punch["record"])
				continue
			_guarded(counts, skipped, punch["record"], lambda n=have["name"], v=values: _update(n, v))
		else:
			counts["unchanged"] += 1
	skipped["no_time"] = [p["record"] for p in punches if not p["time"]]
	report["skipped"] = {reason: sorted(ids) for reason, ids in skipped.items() if ids}
	gone = [row for key, row in stored.items() if key not in in_dump]
	# The dump holds every punch of a month in `months` (`_run` checked it): a stored punch it lacks was deleted in the Base.
	deleted = [row for row in gone if calendar.month_of(row["time"].date()) in months]
	inside = sum(calendar.month_of(row["time"].date()) in months for row in stored.values())
	if len(deleted) > max(DELETE_FLOOR, inside // 20):
		report["deletion_refused"] = len(deleted)
		deleted = []
	if deleted:
		frappe.db.delete(CHECKIN, {"name": ["in", [row["name"] for row in deleted]]})
	counts["deleted"] = len(deleted)
	report["deleted"] = sorted(row[KEY].rpartition(":")[2] for row in deleted)
	report["missing_from_dump"] = sorted(row[KEY].rpartition(":")[2] for row in gone if row not in deleted)
	return dict(counts)


# ---------------------------------------------------------------- workdays


def _copy(employee: str, month: str, row: dict) -> str:
	"""The Base's month as a locked record with no day rows."""
	total, holiday = flt(row["total"], engine.PLACES), flt(row["holiday_credit"], engine.PLACES)
	values = {
		"lark": workday.LARK_COPY,
		"lark_total": total,
		"holiday_credit": holiday,
		"day_total": max(total - holiday, 0.0),
		"month_total": total,
	}
	found = frappe.db.get_value(
		workday.DOCTYPE, {"employee": employee, "month": month}, ["name", "lark"], as_dict=True
	)
	if not found:
		doc = frappe.get_doc({"doctype": workday.DOCTYPE, "employee": employee, "month": month, **values})
		doc.flags.workday_calculation = True
		doc.insert(ignore_permissions=True)
		frappe.db.set_value(
			workday.DOCTYPE, doc.name, "locked", 1
		)  # not a save: a locked record refuses saves
		return "created"
	if found.lark != workday.LARK_COPY:
		return "erp_record"  # computed by ERP: the Base's total does not replace it
	stored = frappe.db.get_value(workday.DOCTYPE, found.name, list(values), as_dict=True)
	if all(flt(stored[field], engine.PLACES) == values[field] for field in values if field != "lark"):
		return "unchanged"
	frappe.db.set_value(workday.DOCTYPE, found.name, values)
	return "updated"


def _beside(employee: str, month: str, row: dict) -> str:
	"""The Base's total kept beside the record the engine computed."""
	found = frappe.db.get_value(
		workday.DOCTYPE, {"employee": employee, "month": month}, ["name", "lark", "lark_total"], as_dict=True
	)
	if not found:
		return "lark_only"
	total = flt(row["total"], engine.PLACES)
	if found.lark == workday.LARK_COPY or (
		found.lark == workday.LARK_COMPARE and flt(found.lark_total, engine.PLACES) == total
	):
		return "unchanged"
	frappe.db.set_value(workday.DOCTYPE, found.name, {"lark": workday.LARK_COMPARE, "lark_total": total})
	return "set"


def _workdays(
	dump: dict, months: list[str], copy_months: list[str], employees: dict[str, str], report: dict
) -> dict:
	counts = collections.Counter()
	skipped: dict[str, list[str]] = {}
	rows = collections.defaultdict(list)
	for record in dump["tables"][F.WORKDAYS]:
		row = A.month_row(record)
		if row["month"] in months:
			rows[(row["employee_record"], row["month"])].append(row)
	for (employee_record, month), twins in sorted(
		rows.items(), key=lambda item: (item[0][1], item[0][0] or "")
	):
		records = [row["record"] for row in twins]
		employee = (
			employees.get(lark_map.legacy_key(F.EMPLOYEES, employee_record)) if employee_record else None
		)
		if not employee_record:
			reason = "no_employee"
		elif len(twins) > 1:
			reason = "month_row_repeated"  # the Base has no single total for it
		elif not employee:
			reason = "unknown_employee"
		elif twins[0]["total"] is None:
			reason = "no_total"
		else:
			reason = None
		if reason:
			skipped.setdefault(reason, []).extend(records)
			continue
		write = _copy if month in copy_months else _beside
		frappe.db.savepoint(ROW)
		try:
			result = write(employee, month, twins[0])
		except Exception as error:
			frappe.db.rollback(save_point=ROW)
			frappe.clear_messages()
			skipped.setdefault(type(error).__name__, []).extend(records)
			continue
		counts[result] += 1
		if result in ("erp_record", "lark_only"):
			skipped.setdefault(result, []).append(f"{month}/{employee}")
	report["workdays_skipped"] = {reason: sorted(ids) for reason, ids in skipped.items()}
	return dict(counts)


def difference(months: list) -> dict:
	"""Read-only: per month, how many records hold the Base's total, how many of them equal ERP's and the employees whose
	total differs, the records copied from the Base, and the employees without a Base total (counts and employee ids)."""
	months = _months(months)
	out = {
		m: {"records": 0, "copied": 0, "compared": 0, "equal": 0, "different": [], "no_lark_total": []}
		for m in months
	}
	for row in frappe.get_all(
		workday.DOCTYPE,
		filters={"month": ["in", months]},
		fields=["employee", "month", "lark", "month_total", "lark_total"],
		order_by="month asc, employee asc",
	):
		month = out[row.month]
		month["records"] += 1
		if row.lark == workday.LARK_COPY:
			month["copied"] += 1
		elif row.lark != workday.LARK_COMPARE:
			month["no_lark_total"].append(row.employee)
		else:
			month["compared"] += 1
			if round(abs(flt(row.month_total) - flt(row.lark_total)), engine.PLACES):
				month["different"].append(row.employee)
			else:
				month["equal"] += 1
	return out
