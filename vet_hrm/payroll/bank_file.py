"""The bank transfer file of one payroll month: one row per paid employee with the bank, the account, the holder and the net
pay, to upload to the bank's payroll product (design: payment hand-off), and what to look at before it is downloaded. Pure
rules, no Frappe: `run` reads the records.

Nothing here stores a file: the .xlsx is built in memory and streamed to the payer.
"""

import io
import re

from vet_hrm.payroll.sheet import net_changed

COLUMNS = ("Mã nhân viên", "Ngân hàng", "Số tài khoản", "Tên chủ tài khoản", "Số tiền")
SHEET = "Chuyển lương"
# A second sheet, after the transfer sheet, names the employees whose slip they have not confirmed (HR decides; it blocks
# nothing, and the bank reads the first sheet).
UNCONFIRMED_SHEET = "Chưa xác nhận"
# The same for the employees whose pay HR withholds: they have no row in the transfer sheet.
WITHHELD_SHEET = "Đang giữ lương"
# The three parts of the bank record a transfer needs, in the sheet's order.
BANK_PARTS = ("bank", "account", "holder")
# The reasons of the check before the download, in the order a person reads them: who has no row until HR fixes it, then
# what needs no fix but deserves a look. `on_leave`: nothing to pay, as an approved leave covers the whole month.
# `account_changed`: the bank account changed since the last recorded pay. `in_statement`: the Full and Final Statement of a leaver holds the slip.
BLOCKERS = ("no_bank", "duplicate_bank", "no_net_pay")
WARNINGS = (
	"account_changed",
	"shared_account",
	"odd_account",
	"net_changed",
	"first_pay",
	"no_slip",
	"on_leave",
	"unconfirmed",
	"withheld",
	"in_statement",
)


def rows(slips: list[dict], banks: dict[str, dict]) -> tuple[list[dict], dict[str, list[str]]]:
	"""(the sheet rows, the problems). `slips`: `employee` and `net_pay`; `banks`: employee -> `bank`, `account`, `holder`.
	Problems map a reason to employee ids, never a value: `no_bank` (no record, or a part of it empty) and `no_net_pay`
	(nothing to transfer on any slip). Such an employee has no row."""
	problems = {"no_bank": [], "no_net_pay": []}
	with_pay = {slip["employee"] for slip in slips if (slip["net_pay"] or 0) > 0}
	out = []
	for slip in sorted(slips, key=lambda s: s["employee"]):
		employee = slip["employee"]
		if not slip["net_pay"] or slip["net_pay"] < 0:
			if employee not in with_pay:
				problems["no_net_pay"].append(employee)
			continue
		bank = banks.get(employee) or {}
		if not all(str(bank.get(part) or "").strip() for part in BANK_PARTS):
			problems["no_bank"].append(employee)
			continue
		amount = slip["net_pay"]
		out.append(
			{
				COLUMNS[0]: employee,
				COLUMNS[1]: str(bank["bank"]).strip(),
				COLUMNS[2]: str(bank["account"]).strip(),
				COLUMNS[3]: str(bank["holder"]).strip(),
				COLUMNS[4]: int(amount) if float(amount).is_integer() else amount,
			}
		)
	return out, {reason: ids for reason, ids in problems.items() if ids}


def transfers(slips: list[dict], records: list[tuple[str, dict]]) -> tuple[list[dict], dict[str, list[str]]]:
	"""`rows` from the bank records as they are read, one (employee, `BANK_PARTS`) pair each. Two records of one employee
	give no row and the problem `duplicate_bank`: HR picks the account."""
	banks, duplicate = {}, set()
	for employee, bank in records:
		if employee in banks:
			duplicate.add(employee)
		banks[employee] = bank
	out, problems = rows(slips, {e: b for e, b in banks.items() if e not in duplicate})
	if duplicate:
		problems["no_bank"] = [e for e in problems.get("no_bank", []) if e not in duplicate]
		problems = {reason: ids for reason, ids in problems.items() if ids}
		problems["duplicate_bank"] = sorted(duplicate)
	return out, problems


def summary(sheet_rows: list[dict], rows_before: list[dict] | None) -> dict:
	"""How many people the file pays and how much in all, beside the file of the month before (None: that month has no
	slips to compare)."""
	total = sum(row[COLUMNS[4]] for row in sheet_rows)
	previous = None if rows_before is None else sum(row[COLUMNS[4]] for row in rows_before)
	return {
		"people": len({row[COLUMNS[0]] for row in sheet_rows}),
		"total": total,
		"previous_total": previous,
		"change": None if previous is None else total - previous,
	}


def shared_accounts(sheet_rows: list[dict]) -> list[list[str]]:
	"""The employees of each account that is given for more than one of them. Only the digits of the number are compared:
	one bank is written in several ways, and the rest of the number is a way of typing it."""
	holders: dict[str, set[str]] = {}
	for row in sheet_rows:
		if digits := re.sub(r"[^0-9]", "", row[COLUMNS[2]]):
			holders.setdefault(digits, set()).add(row[COLUMNS[0]])
	return [sorted(people) for people in holders.values() if len(people) > 1]


def odd_accounts(sheet_rows: list[dict]) -> list[str]:
	"""The employees whose account number holds anything but digits, spaces, dots and dashes, or no digit at all."""
	return [
		row[COLUMNS[0]] for row in sheet_rows if not re.fullmatch(r"[ .-]*[0-9][0-9 .-]*", row[COLUMNS[2]])
	]


def changes(
	sheet_rows: list[dict],
	now: dict[str, float],
	before: dict[str, float],
	flags: dict[str, list[str]],
	paid_earlier: set[str],
) -> dict[str, list[str]]:
	"""Whose pay differs from the month before, as reason -> employee ids. `now` and `before` are the net pay of each person
	with a slip in the two months (`before` empty: nothing to compare), `flags` those of the pay sheet: `net_changed` names
	the people the sheet flags. The sheet does not compare who had no slip then: they are a `first_pay` here, and so is,
	with nothing to compare, who is not in `paid_earlier` (had a slip in any month before this one)."""
	return {
		"net_changed": [e for e, net in now.items() if net_changed(before.get(e), net, flags[e])],
		"first_pay": [
			row[COLUMNS[0]] for row in sheet_rows if row[COLUMNS[0]] not in (before or paid_earlier)
		],
	}


def without_slip(
	now: dict[str, float], before: dict[str, float], staff: set[str], employed: set[str]
) -> list[str]:
	"""Who works in the month and has no slip in it (`now`): the `staff` of the month, also who the run could make no slip
	for, and who had pay the month before and is `employed` up to the end of this one."""
	return sorted((staff | {e for e, net in before.items() if net > 0 and e in employed}) - set(now))


def workbook_bytes(sheet_rows: list[dict], unconfirmed: list[str] = (), withheld: list[str] = ()) -> bytes:
	"""An .xlsx with `COLUMNS` in row 1 and one row per entry, then a sheet of the `unconfirmed` and one of the `withheld`
	employee ids, each when there are any. Text stays text: an account number keeps its leading zeros and a holder starting with "=" is never a
	formula."""
	from openpyxl import Workbook  # frappe ships it; the pure tests skip what needs it
	from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

	book = Workbook()
	sheet = book.active
	sheet.title = SHEET
	sheet.append(list(COLUMNS))
	for values in sheet_rows:
		sheet.append(
			[
				ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v
				for v in (values[c] for c in COLUMNS)
			]
		)
	for cells in sheet.iter_rows(min_row=2):
		for cell in cells:
			if isinstance(cell.value, str):
				cell.data_type = "s"
	for title, employees in ((UNCONFIRMED_SHEET, unconfirmed), (WITHHELD_SHEET, withheld)):
		if not employees:
			continue
		extra = book.create_sheet(title)
		extra.append([COLUMNS[0]])
		for employee in employees:
			extra.append([employee])
			extra.cell(row=extra.max_row, column=1).data_type = "s"
	buffer = io.BytesIO()
	book.save(buffer)
	return buffer.getvalue()
