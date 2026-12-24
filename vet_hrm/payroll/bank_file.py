"""The bank transfer file of one payroll month: one row per paid employee with the bank, the account, the holder and the net
pay, to upload to the bank's payroll product (design: payment hand-off). Pure rules, no Frappe: `run` reads the records.

Nothing here stores a file: the .xlsx is built in memory and streamed to the payer.
"""

import io

COLUMNS = ("Mã nhân viên", "Ngân hàng", "Số tài khoản", "Tên chủ tài khoản", "Số tiền")
SHEET = "Chuyển lương"
# A second sheet, after the transfer sheet, names the employees whose slip they have not confirmed (HR decides; it blocks
# nothing, and the bank reads the first sheet).
UNCONFIRMED_SHEET = "Chưa xác nhận"
# The same for the employees whose pay HR withholds: they have no row in the transfer sheet.
WITHHELD_SHEET = "Đang giữ lương"
# The three parts of the bank record a transfer needs, in the sheet's order.
BANK_PARTS = ("bank", "account", "holder")


def rows(slips: list[dict], banks: dict[str, dict]) -> tuple[list[dict], dict[str, list[str]]]:
	"""(the sheet rows, the problems). `slips`: `employee` and `net_pay`; `banks`: employee -> `bank`, `account`, `holder`.
	Problems map a reason to employee ids, never a value: `no_bank` (no record, or a part of it empty) and `no_net_pay`
	(nothing to transfer). Such an employee has no row."""
	problems = {"no_bank": [], "no_net_pay": []}
	out = []
	for slip in sorted(slips, key=lambda s: s["employee"]):
		employee = slip["employee"]
		if not slip["net_pay"] or slip["net_pay"] < 0:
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
