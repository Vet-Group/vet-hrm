"""The history of one person for the employees screen of the HR space: the positions held, and the pay for who may read it.

Apart from `vet_hrm.workspace`, whose lists hold no pay field. Only submitted Salary Structure Assignments are read,
through `frappe.get_list`, so the permission rules, the User Permissions and the field levels apply as in the Desk.
"""

from datetime import timedelta

import frappe
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.utils import getdate, nowdate

from vet_hrm import access_fields
from vet_hrm.errors import without_values
from vet_hrm.lark_map import CUTOVER, LAST_PAY_COPY, _kept
from vet_hrm.payroll.fields import SSA_FIELDS
from vet_hrm.workspace import EMPLOYEE, PAY_ROLES, SPACE_ROLES

ASSIGNMENT = "Salary Structure Assignment"
# Everything `Employee Internal Work History` holds.
PLACE = ("department", "designation", "branch")
POSITION_FIELDS = ("from_date", "to_date", *PLACE)
AMOUNTS = ("base", *(field["fieldname"] for field in SSA_FIELDS if field["fieldtype"] == "Currency"))
PAY_FIELDS = ("name", "from_date", *AMOUNTS)


def _may_read_pay() -> bool:
	"""The readers of the pay screens (`PAY_ROLES`), as long as the site still lets them read the assignments and their pay
	level: a rule taken away in Role Permissions Manager counts here too."""
	return (
		bool(set(frappe.get_roles()) & set(PAY_ROLES))
		and bool(frappe.has_permission(ASSIGNMENT, "read"))
		and access_fields.PAY in frappe.get_meta(ASSIGNMENT).get_permlevel_access("read")
	)


def _pay(employee: str) -> list[dict]:
	# Logged first, as the pay sheet: a read that cannot be audited does not happen.
	make_access_log(doctype=EMPLOYEE, document=employee, file_type="json", method="Pay history read")
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return without_values(
		lambda: frappe.get_list(
			ASSIGNMENT,
			filters={"employee": employee, "docstatus": 1},
			fields=list(PAY_FIELDS),
			order_by="from_date desc",
			limit_page_length=0,
		),
		"the pay history",
		EMPLOYEE,
		employee,
	)


def _positions(rows: list) -> list[dict]:
	"""The positions held, oldest first. The Lark Base keeps position and pay in one table, so a row that only changes the
	pay leaves cells empty or repeats the row before it: `_kept` fills the cells and equal neighbours become one position.
	That also keeps the dates of pay from who may not read it. A row after a gap starts a position of its own: the Base
	leaves none, so the person was away. A row of ERP (from the cutover on) is one of an Employee Transfer, which names only
	what changed: the rest is that of the position before it, in another department too."""
	rows = sorted(rows, key=lambda row: str(row.get("from_date") or ""))
	held = []
	for index, row in enumerate(rows):
		place = {field: _kept(rows[: index + 1], field) for field in PLACE}
		if held and row.get("from_date") and row.get("from_date") >= CUTOVER:
			place = {field: row.get(field) or held[-1][field] for field in PLACE}
		if held and row.get("from_date") and held[-1]["from_date"] == row.get("from_date"):
			held.pop()  # Replaced on the day it started.
		ended, start = held[-1]["to_date"] if held else None, row.get("from_date")
		away = bool(ended and start and start > ended + timedelta(days=1))
		if held and not away and all(held[-1][field] == place[field] for field in PLACE):
			held[-1]["to_date"] = row.get("to_date")
		else:
			held.append({"from_date": row.get("from_date"), "to_date": row.get("to_date"), **place})
	return held


def _with_ends(rows: list[dict], left_on) -> list[dict]:
	"""`rows` (oldest first) newest first, each with its last day, so that one row at most reads as the current one, and
	whether it is still to start. A row ends the day before the next at the latest, and on the day the person left."""
	today = getdate(nowdate())
	for index, row in enumerate(rows):
		start, ends = row["from_date"], [row.get("to_date")]
		if index + 1 < len(rows) and rows[index + 1]["from_date"]:
			ends.append(rows[index + 1]["from_date"] - timedelta(days=1))
		if left_on and (not start or start <= left_on):
			ends.append(left_on)
		row.update(to_date=min(filter(None, ends), default=None), upcoming=bool(start and start > today))
	return rows[::-1]


@frappe.whitelist(methods=["GET"])
def employee_history(employee: str) -> dict:
	"""The positions and the pay of one employee, newest first. `pay` is None for who may not read pay, which says nothing of
	whether there is any. `positions_lark_until` and `pay_lark_until`: the last day such a change is still made in the Lark
	Base, None after it; the one of pay is None too for who may not read pay."""
	frappe.only_for(SPACE_ROLES)
	doc = frappe.get_doc(EMPLOYEE, employee)
	doc.check_permission("read")
	doc.apply_fieldlevel_read_permissions()
	left_on = doc.get("relieving_date") if doc.get("status") == "Left" else None
	pay = _pay(doc.name) if _may_read_pay() else None
	today = getdate(nowdate())
	return {
		"employee": doc.name,
		"employee_name": doc.get("employee_name"),
		"positions": _with_ends(_positions(doc.get("internal_work_history") or []), left_on),
		"pay": None if pay is None else _with_ends(pay[::-1], left_on),
		"positions_lark_until": CUTOVER - timedelta(days=1) if today < CUTOVER else None,
		"pay_lark_until": LAST_PAY_COPY if pay is not None and today <= LAST_PAY_COPY else None,
	}
