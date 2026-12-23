"""Pure part of the Lark pay import: map the pay dump (and the profile dump it is joined to by record id) to ERP values.

No frappe here, so the mapping is tested without a site; `lark_pay_import` writes what `plan` returns. The plan's report
holds counts, field names and Lark record keys only: never an amount, a name or an account number. A pay dump is what
`scripts/dump_lark_hrm.py --pay` writes; the non-pay columns of tables 20 and 21 (the link to the employee, the effective
date, the stage) come from the profile dump of the same day, because no field is in both allow-lists.
"""

import math
import re

from vet_hrm import lark_fields as F
from vet_hrm import lark_map as M
from vet_hrm import vn_payroll

KEY = "custom_lark_legacy_key"
PAYSLIP_TABLE = (
	"payslip"  # the table part of a payslip's Lark key: one row per employee and month, not a Base table
)
PAYSLIPS_FROM = "2025-07"  # the first month of the Base that is imported as a payslip
MONTH = re.compile(r"(\d{4})\s*[-/_.]\s*(\d{1,2})(?:\s*[-/_.]\s*\d{1,2})?|(\d{1,2})\s*[-/_.]\s*(\d{4})")
THROUGH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def month_of(value) -> str | None:
	"""`YYYY-MM` of a month cell ("2026-07", "07/2026", a date of the month), or None."""
	found = MONTH.fullmatch(M.text(value))
	if not found:
		return None
	year, month = (found.group(1), found.group(2)) if found.group(1) else (found.group(4), found.group(3))
	return f"{year}-{int(month):02d}" if 1 <= int(month) <= 12 else None


def ticked(cell) -> int:
	"""A tick or a select option that is set (any text but 0 and false) as 0 or 1."""
	return int(cell is True or M.text(cell).lower() not in ("", "0", "false"))


def amount(cell) -> float | None:
	"""A pay cell as a number; None when empty or not a finite number."""
	value = M.number(cell)
	return value if value is not None and math.isfinite(value) else None


def _present(profile: dict, pay: dict, table_id: str) -> tuple[dict[str, dict], dict[str, dict], list[str]]:
	"""The records of `table_id` in the profile dump and in the pay dump by record id, and the record ids found in only
	one of the two (the dumps were made at different times)."""
	of_profile = {r["record_id"]: r["fields"] for r in profile["tables"][table_id]}
	of_pay = {r["record_id"]: r["fields"] for r in pay["tables"][table_id]}
	return of_profile, of_pay, sorted(of_profile.keys() ^ of_pay.keys())


def assignments(profile: dict, pay: dict) -> dict:
	"""One Salary Structure Assignment per table 21 row: the rows to write, the keys of every Lark row the dumps hold
	(an assignment whose key is in neither dump is a deleted row), the skipped rows with their reasons and the
	duplicates of one employee and day (none of them is written: the Base does not say which one pays)."""
	of_profile, of_pay, unmatched = _present(profile, pay, F.HISTORY)
	codes = {
		M.text(r["fields"].get("21. Giai đoạn")): M.text(r["fields"].get("21. Mã giai đoạn"))
		for r in profile["tables"][F.STAGES]
	}
	skipped, candidates = [], {}
	for record_id in sorted(of_profile.keys() & of_pay.keys()):
		profile_fields, cells = of_profile[record_id], of_pay[record_id]
		key = M.legacy_key(F.HISTORY, record_id)
		employee_ids = M.link_ids(profile_fields.get("NV-ID"))
		from_date = M.day(profile_fields.get("4M_Ngày áp dụng"))
		code = codes.get(M.text(profile_fields.get("4M_LS-Giai đoạn")))
		values = {field: amount(cells.get(column)) for column, field in F.SALARY_COLUMNS}
		reasons = []
		if not employee_ids:
			reasons.append("employee")
		if not from_date:
			reasons.append("from_date")
		if code not in vn_payroll.STAGES:
			reasons.append("stage")
		if values["base"] is None:
			reasons.append("base_missing")
		if any(v is not None and v < 0 for v in values.values()):
			reasons.append("amount_negative")
		if reasons:
			skipped.append({"record": key, "reasons": reasons})
			continue
		candidates[key] = {
			KEY: key,
			"employee_key": M.legacy_key(F.EMPLOYEES, employee_ids[0]),
			"from_date": from_date.isoformat(),
			"regime": vn_payroll.regime_of_stage(code),
			**{field: value or 0 for field, value in values.items()},
			"custom_vn_full_cong": ticked(cells.get(F.FULL_CONG)),
			"custom_vn_union_exempt": ticked(cells.get(F.UNION_EXEMPT)),
		}
	days: dict[tuple[str, str], list[str]] = {}
	for key, row in candidates.items():
		days.setdefault((row["employee_key"], row["from_date"]), []).append(key)
	duplicates = sorted(sorted(keys) for keys in days.values() if len(keys) > 1)
	repeated = {key for keys in duplicates for key in keys}
	skipped += [{"record": key, "reasons": ["same_date_duplicate"]} for key in sorted(repeated)]
	return {
		"rows": [row for key, row in sorted(candidates.items()) if key not in repeated],
		"present": {M.legacy_key(F.HISTORY, rid) for rid in of_profile.keys() | of_pay.keys()},
		"skipped": skipped,
		"duplicates": duplicates,
		"unmatched": [M.legacy_key(F.HISTORY, rid) for rid in unmatched],
	}


def banks(pay: dict) -> dict:
	"""The Vietnamese banks of table 3.1 with their VietQR code; a bank of two rows keeps the first."""
	rows, skipped, seen = [], [], set()
	for record in pay["tables"][F.BANKS]:
		cells = record["fields"]
		key = M.legacy_key(F.BANKS, record["record_id"])
		name, code = M.text(cells.get(F.BANK_ENGLISH_NAME)), M.text(cells.get(F.BANK_CODE))
		if M.text(cells.get(F.BANK_KIND)) != F.VN_BANK:
			skipped.append({"record": key, "reasons": ["not_a_vn_bank"]})
		elif not name or not code:
			skipped.append({"record": key, "reasons": ["name_or_code"]})
		elif name in seen:
			skipped.append({"record": key, "reasons": ["name_repeated"]})
		else:
			seen.add(name)
			rows.append({"key": key, "bank_name": name, "custom_vietqr_code": code})
	return {"rows": rows, "skipped": skipped}


def employee_banks(profile: dict, pay: dict) -> dict:
	"""The bank fields of table 20, one row per employee that has any."""
	of_profile, of_pay, unmatched = _present(profile, pay, F.EMPLOYEES)
	rows, empty = [], 0
	for record_id in sorted(of_profile.keys() & of_pay.keys()):
		cells = of_pay[record_id]
		row = {
			"bank_name": M.text(cells.get(F.BANK_NAME)) or None,
			"bank_account_no": M.text(cells.get(F.BANK_ACCOUNT)) or None,
			"account_holder": M.text(cells.get(F.BANK_HOLDER)) or None,
		}
		if any(row.values()):
			rows.append({"employee_key": M.legacy_key(F.EMPLOYEES, record_id), **row})
		else:
			empty += 1
	return {
		"rows": rows,
		"empty": empty,
		"unmatched": [M.legacy_key(F.EMPLOYEES, rid) for rid in unmatched],
	}


def line_value(name: str, cell) -> float | str | None:
	"""A payslip line from a cell: a number, a tick as 0 or 1, a marker line with any text as 1; None for an empty
	cell, "text" for a cell that is not a number."""
	if isinstance(cell, bool):
		return float(cell)
	if (value := amount(cell)) is not None:
		return value
	if not M.text(cell):
		return None
	return 1.0 if name in F.PAY_MARKERS else "text"


def payslips(pay: dict, through: str | None, first: str = PAYSLIPS_FROM) -> dict:
	"""The closed months from `first` to `through` (`YYYY-MM`), one payslip per employee and month with every
	line of tables 40, 41 and 39.5 as a final value. A month row that repeats is skipped with its twins."""
	report = {"out_of_range": 0, "no_month_or_employee": 0, "text_cells": {}, "months": {}}
	if not through:
		return {"rows": [], "skipped": [], "report": {**report, "no_closed_month": True}}
	grouped: dict[tuple[str, str], dict[str, list[tuple[str, dict]]]] = {}
	for table_id in F.PAYSLIP_LINES:
		for record in pay["tables"][table_id]:
			cells = record["fields"]
			ids, month = M.link_ids(cells.get("NV-ID")), month_of(cells.get("4M_Year-Month"))
			if not ids or not month:
				report["no_month_or_employee"] += 1
			elif not first <= month <= through:
				report["out_of_range"] += 1
			else:
				grouped.setdefault((ids[0], month), {}).setdefault(table_id, []).append(
					(record["record_id"], cells)
				)
	rows, skipped = [], []
	for (employee_id, month), tables in sorted(grouped.items()):
		key = M.legacy_key(PAYSLIP_TABLE, f"{employee_id}/{month}")
		repeated = [t for t in (F.PAY_MONTH, F.PAY_EXTRAS) if len(tables.get(t, ())) > 1]
		if repeated:
			skipped.append({"record": key, "reasons": ["month_row_repeated"]})
			continue
		lines, ls_key = {}, None
		for table_id, records in tables.items():
			source = F.PAYSLIP_SOURCE[table_id]
			# The parts of a split month: the old salary row first, then the new one (`2M_LS mới`).
			parts = sorted(records, key=lambda r: (ticked(r[1].get("2M_LS mới")), r[0]))
			for ordinal, (_, cells) in enumerate(parts, 1):
				label = f"{source}#{ordinal}" if len(parts) > 1 or table_id == F.PAY_SPLIT else source
				for name in F.PAYSLIP_LINES[table_id]:
					value = line_value(name, cells.get(name))
					if value == "text":
						report["text_cells"][name] = report["text_cells"].get(name, 0) + 1
					elif value is not None:
						lines[label, name] = value
				if table_id == F.PAY_MONTH and (link := M.link_ids(cells.get(F.PAY_LS_LINK[table_id]))):
					ls_key = M.legacy_key(F.HISTORY, link[0])
		report["months"][month] = report["months"].get(month, 0) + 1
		rows.append(
			{
				"key": key,
				"employee_key": M.legacy_key(F.EMPLOYEES, employee_id),
				"month": f"{month}-01",
				"ls_key": ls_key,
				"lines": [
					{"source": source, "line": name, "value": value}
					for (source, name), value in sorted(lines.items())
				],
			}
		)
	return {"rows": rows, "skipped": skipped, "report": report}


def plan(profile: dict, pay: dict, through: str | None, first: str = PAYSLIPS_FROM) -> dict:
	"""Everything the pay import writes, as plain values, with the skipped records and their reasons."""
	assigned = assignments(profile, pay)
	bank_rows = banks(pay)
	employee_rows = employee_banks(profile, pay)
	slips = payslips(pay, through, first)
	skipped = {
		step: found
		for step, found in (
			("assignments", assigned["skipped"]),
			("banks", bank_rows["skipped"]),
			("payslips", slips["skipped"]),
		)
		if found
	}
	return {
		"assignments": assigned["rows"],
		"present": assigned["present"],
		"banks": bank_rows["rows"],
		"employee_banks": employee_rows["rows"],
		"payslips": slips["rows"],
		"report": {
			"dumped_at": profile["dumped_at"].isoformat(),
			"pay_dumped_at": pay["dumped_at"].isoformat(),
			"payslips_through": through,
			"read": {table_id: len(records) for table_id, records in pay["tables"].items()},
			"ignored_fields": pay["ignored_fields"],  # field names of the pay allow-list, no values
			"skipped": skipped,
			"same_date_duplicates": assigned["duplicates"],  # record keys, for HR to settle in the Base
			"not_in_both_dumps": {
				"assignments": assigned["unmatched"],
				"employee_banks": employee_rows["unmatched"],
			},
			"employee_banks_empty": employee_rows["empty"],
			"payslips": slips["report"],
		},
	}
