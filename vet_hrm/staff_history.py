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
from vet_hrm.lark_map import CUTOVER
from vet_hrm.payroll.fields import SSA_FIELDS
from vet_hrm.workspace import EMPLOYEE, PAY_ROLES, SPACE_ROLES

ASSIGNMENT = "Salary Structure Assignment"
# Everything `Employee Internal Work History` holds.
POSITION_FIELDS = ("from_date", "to_date", "department", "designation", "branch")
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


@frappe.whitelist(methods=["GET"])
def employee_history(employee: str) -> dict:
	"""The positions and the pay of one employee, newest first. `pay` is None for who may not read pay, which says nothing of
	whether there is any. `lark_until`: the last day changes are still made in the Lark Base, None from the cutover on."""
	frappe.only_for(SPACE_ROLES)
	doc = frappe.get_doc(EMPLOYEE, employee)
	doc.check_permission("read")
	positions = [{field: row.get(field) for field in POSITION_FIELDS} for row in doc.internal_work_history]
	return {
		"employee": doc.name,
		"employee_name": doc.employee_name,
		"positions": sorted(positions, key=lambda row: str(row["from_date"] or ""), reverse=True),
		"pay": _pay(doc.name) if _may_read_pay() else None,
		"lark_until": CUTOVER - timedelta(days=1) if getdate(nowdate()) < CUTOVER else None,
	}
