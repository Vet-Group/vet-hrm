"""Made-up people of the request tests: a company, users and employees with invented names, no real person or amount.

Builders only (no test case here); the bench tests of requests call them inside their class transaction.
"""

import unittest
from datetime import datetime, timedelta, timezone

import frappe
from frappe.utils import now_datetime

from vet_hrm import leave_ledger
from vet_hrm.lark_import import CONFIRMED, CONFIRMED_USER
from vet_hrm.requests import rules

COMPANY = "VET HRM Requests Test Company"
DEPARTMENT_NAME = "Phòng Đơn Thử"
HOLIDAY_LIST = "VET HRM Requests Test 2027"
NEW_YEAR = "2027-01-01"
# A made-up advance: the tests look for it in what a reader gets back.
FAKE_AMOUNT = 4321987


def ensure_company() -> None:
	"""The company, the genders and a 2027 holiday list (1 January) assigned to the company, committed once: a Company
	is too heavy to make per test."""
	for gender in ("Male", "Female"):
		if not frappe.db.exists("Gender", gender):
			frappe.get_doc({"doctype": "Gender", "gender": gender}).insert(ignore_permissions=True)
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": COMPANY,
				"abbr": "VHRQ",
				"default_currency": "VND",
				"country": "Vietnam",
			}
		).insert(ignore_permissions=True)
	if not frappe.db.exists("Holiday List", HOLIDAY_LIST):
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": HOLIDAY_LIST,
				"from_date": NEW_YEAR,
				"to_date": "2027-12-31",
				"holidays": [{"holiday_date": NEW_YEAR, "description": "Tết Dương lịch"}],
			}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Company",
				"assigned_to": COMPANY,
				"holiday_list": HOLIDAY_LIST,
				"from_date": NEW_YEAR,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a test fixture shared by the classes


def give_holiday_lists(year: int) -> str:
	"""Assign a list of `year` to every company that has none from that year, and name it: the lock of a month refuses a
	company without one, and other test classes leave people in theirs. Not committed: not for a class that commits."""
	name = f"VET HRM Lock Test {year}"
	if not frappe.db.exists("Holiday List", name):
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": name,
				"from_date": f"{year}-01-01",
				"to_date": f"{year}-12-31",
				"holidays": [{"holiday_date": f"{year}-01-01", "description": "Tết Dương lịch"}],
			}
		).insert(ignore_permissions=True)
	has = frappe.get_all(
		"Holiday List Assignment",
		{"docstatus": 1, "from_date": ["between", [f"{year}-01-01", f"{year}-12-31"]]},
		pluck="assigned_to",
	)
	for company in frappe.get_all("Company", {"name": ["not in", has or [""]]}, pluck="name"):
		assign_holiday_list(company, name, f"{year}-01-01", "Company")
	return name


def assign_holiday_list(who: str, holiday_list: str, day: str, kind: str = "Employee") -> None:
	frappe.get_doc(
		{
			"doctype": "Holiday List Assignment",
			"applicable_for": kind,
			"assigned_to": who,
			"holiday_list": holiday_list,
			"from_date": day,
			"docstatus": 1,
		}
	).insert(ignore_permissions=True)


def ensure_role(role: str) -> str:
	if not frappe.db.exists("Role", role):
		frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
			ignore_permissions=True
		)
	return role


_with_roles: set[str] = set()  # the users the module that is running gave roles to


def _take_roles_back() -> None:
	"""At the end of a module: an HR Manager left on the site would be an approver and a reader in the later modules."""
	users = list(_with_roles)
	_with_roles.clear()  # first, so that a delete that fails does not stop the cleanup of the modules after this one
	frappe.db.delete("Has Role", {"parenttype": "User", "parent": ("in", users)})
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the classes that made them committed them
	for user in users:
		frappe.clear_cache(user=user)
		frappe.clear_document_cache("User", user)


def make_user(email: str, *roles: str) -> str:
	"""A user holding exactly ROLES until its module ends."""
	if not _with_roles:
		unittest.addModuleCleanup(_take_roles_back)
	_with_roles.add(email)
	if frappe.db.exists("User", email):
		held = frappe.get_all("Has Role", {"parenttype": "User", "parent": email}, pluck="role")
		if set(held) != set(roles):
			user = frappe.get_doc("User", email)
			user.flags.ignore_permissions = True
			user.set("roles", [])
			user.add_roles(*(ensure_role(role) for role in roles))
		# kept from an earlier class, whose rolled back tests can have left other roles in the caches
		frappe.clear_cache(user=email)
	else:
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Requests Test",
				"send_welcome_email": 0,
				"roles": [{"role": ensure_role(role)} for role in roles],
			}
		).insert(ignore_permissions=True)
	return email


def department() -> str:
	name = frappe.db.get_value("Department", {"department_name": DEPARTMENT_NAME, "company": COMPANY})
	if name:
		return name
	return (
		frappe.get_doc({"doctype": "Department", "department_name": DEPARTMENT_NAME, "company": COMPANY})
		.insert(ignore_permissions=True)
		.name
	)


def make_employee(first_name: str, user: str | None = None, **values) -> str:
	name = (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": first_name,
				"gender": "Female",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2025-01-01",
				"company": COMPANY,
				"department": department(),
				"status": "Active",
				"user_id": user,
				**values,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)
	if user:  # the identity of a user is its confirmed binding, which only the identity module writes
		frappe.db.set_value("Employee", name, {CONFIRMED: now_datetime(), CONFIRMED_USER: user})
	return name


def open_annual_leave(employee: str, days: float = 20, year: int = 2027) -> None:
	"""The annual leave of `year` is opened for the employee, with `days`: a leave of it can be posted from now on."""
	leave_ledger.set_opened(employee, year)
	frappe.get_doc(
		{
			"doctype": "Leave Allocation",
			"employee": employee,
			"leave_type": rules.ANNUAL_LEAVE,
			"from_date": f"{year}-01-01",
			"to_date": f"{year}-12-31",
			"new_leaves_allocated": days,
			"docstatus": 1,
		}
	).insert(ignore_permissions=True)


def lark_ms(moment: str) -> int:
	"""Epoch milliseconds of an Asia/Bangkok time, as Lark gives a date cell."""
	return int(datetime.fromisoformat(moment).replace(tzinfo=timezone(timedelta(hours=7))).timestamp() * 1000)


def lark_request(
	record_id: str,
	employee_number: str,
	kind: str,
	start: str,
	end: str,
	status: str = "Approved",
	annual: bool = False,
):
	"""One made-up record of Lark table 37 (the carried fields only)."""
	return {
		"record_id": record_id,
		"fields": {
			"4M_Request No": f"9999{record_id[-4:]}",
			"4L_NV-ID": [{"type": "text", "text": employee_number}],
			"4M_Loại đơn từ": kind,
			"4M_Ca làm việc": "Cả ngày",
			"4M_Ngày bắt đầu": lark_ms(start),
			"4M_Ngày kết thúc": lark_ms(end),
			"4M_Sử dụng phép năm": "Có" if annual else "Không",
			"2M_Status": status,
		},
	}
