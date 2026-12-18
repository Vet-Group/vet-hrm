"""Who an ERP user is as an employee.

Minimal stand-in for the identity module of the Lark identity work, under the same name and signature: that module
replaces this file when it lands.
"""

import frappe


def employee_of(user: str) -> str | None:
	"""The active Employee whose `user_id` is `user`, or None."""
	if not user or user in ("Guest", "Administrator"):
		return None
	return frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
