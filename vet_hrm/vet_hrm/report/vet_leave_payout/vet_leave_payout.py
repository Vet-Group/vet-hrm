"""Old annual leave to pay out in the March payroll: the days left of the carry-forward that expires on 31 March, per
employee (Base 26.A1). HR only; days, never an amount."""

import frappe
from frappe import _

from vet_hrm import leave_payout

HR_ROLES = ("HR Manager", "HR User")


def execute(filters=None):  # no filter: the year is the current one
	frappe.only_for(HR_ROLES)
	columns = [
		{
			"fieldname": "employee",
			"label": _("Nhân viên"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 130,
		},
		{"fieldname": "employee_name", "label": _("Họ tên"), "fieldtype": "Data", "width": 200},
		{
			"fieldname": "department",
			"label": _("Phòng ban"),
			"fieldtype": "Link",
			"options": "Department",
			"width": 200,
		},
		{
			"fieldname": "carried",
			"label": _("Phép tồn chuyển sang"),
			"fieldtype": "Float",
			"precision": 2,
			"width": 150,
		},
		{
			"fieldname": "days",
			"label": _("Ngày cần thanh lý"),
			"fieldtype": "Float",
			"precision": 2,
			"width": 150,
		},
	]
	return columns, leave_payout.rows()
