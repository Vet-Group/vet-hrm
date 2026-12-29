"""HR names the direct manager of a person on the employees screen of the HR space (`/hr/employees`).

The manager is `reports_to` of the Employee, the one the requests of the portal and the payment requests of accounting go
to. Frappe HR's own `leave_approver` comes before it (`requests.approval.first_approver`), so it is emptied with the
change: a new manager beside an approver from before would get no request. The Lark import carries neither field.
"""

import frappe
from frappe import _

from vet_hrm import access_fields
from vet_hrm.workspace import EMPLOYEE


@frappe.whitelist(methods=["GET"])
def manager_options(employee: str) -> dict:
	"""The direct manager of `employee`, and who may be named: whoever works here but the person and those under them.
	Nobody for a person who has left."""
	frappe.only_for(access_fields.HR)
	frappe.has_permission(EMPLOYEE, "write", doc=employee, throw=True)
	status, manager = frappe.db.get_value(EMPLOYEE, employee, ["status", "reports_to"])
	manager = manager or ""
	return {
		"manager": manager,
		"manager_name": (manager and frappe.db.get_value(EMPLOYEE, manager, "employee_name")) or "",
		"people": _may_manage(employee) if status == "Active" else [],
	}


@frappe.whitelist(methods=["POST"])
def set_manager(employee: str, manager: str, shown: str = "") -> dict:
	"""HR names `manager` for a person who works here. `shown` is the manager the screen showed: a change since is refused.
	The waiting requests follow in the job of `requests.approval.employee_saved`."""
	frappe.only_for(access_fields.HR)
	doc = frappe.get_doc(EMPLOYEE, employee, for_update=True)
	doc.check_permission("write")
	if doc.status != "Active":
		frappe.throw(_("Chỉ đổi được quản lý của nhân viên đang làm việc."))
	if (doc.reports_to or "") != shown:
		frappe.throw(_("Quản lý của người này vừa được đổi ở nơi khác. Tải lại trang rồi kiểm tra."))
	named = next((person for person in _may_manage(employee) if person["name"] == manager), None)
	if not named:
		frappe.throw(_("Hãy chọn một người đang làm việc, không phải chính người này hay cấp dưới của họ."))
	doc.reports_to = manager
	doc.leave_approver = None
	doc.save()
	return named


def _may_manage(employee: str) -> list[dict]:
	rows = frappe.get_list(
		EMPLOYEE,
		filters={"status": "Active"},
		fields=["name", "employee_name", "department", "reports_to", "user_id"],
		order_by="employee_name asc",
		limit_page_length=0,
	)
	above = {row["name"]: row["reports_to"] for row in rows}
	logins = [row["user_id"] for row in rows if row["user_id"]]
	enabled = set(
		frappe.get_all("User", filters={"name": ["in", logins or [""]], "enabled": 1}, pluck="name")
	)
	return [
		{
			"name": row["name"],
			"employee_name": row["employee_name"],
			"department": row["department"],
			"has_account": row["user_id"] in enabled,
		}
		for row in rows
		if not reaches(row["name"], employee, above)
	]


def reaches(person: str | None, top: str, above: dict[str, str | None]) -> bool:
	"""Whether `person` is `top` or stands under them; `above` holds the manager of each. A loop in old data ends the walk."""
	seen = set()
	while person and person not in seen:
		if person == top:
			return True
		seen.add(person)
		person = above.get(person)
	return False
