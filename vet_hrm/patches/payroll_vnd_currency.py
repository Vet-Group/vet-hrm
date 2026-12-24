"""Put VND on the submitted salary structures of the verified periods (2027 on) and on the assignments pointing at them:
both took the company's default currency while pay is whole VND. Only `currency` changes. A structure of 2026 and every
Salary Slip stay as they are. Run again, it changes nothing. It prints counts only."""

import frappe

from vet_hrm import vn_payroll


def execute():
	# Every company: the structure names carry its abbreviation, and the payroll scope may not be configured yet.
	names = [
		vn_payroll.structure_name(regime, policy["from"], abbr, region)
		for abbr in frappe.get_all("Company", pluck="abbr")
		for policy in vn_payroll.VERIFIED_POLICIES
		for region in policy["caps"]
		for regime in vn_payroll.STRUCTURES
	]
	structures = frappe.get_all("Salary Structure", {"name": ["in", names], "docstatus": 1}, pluck="name")
	counts = []
	for doctype, key, values in (
		("Salary Structure", "name", structures),
		("Salary Structure Assignment", "salary_structure", structures),
	):
		where = {key: ["in", values], "docstatus": ["<", 2], "currency": ["!=", "VND"]}
		changed = frappe.get_all(doctype, where, pluck="name") if values else []
		if changed:
			frappe.db.set_value(doctype, {"name": ["in", changed]}, "currency", "VND")
		counts.append(len(changed))
	print(f"vet_hrm: VND set on {counts[0]} salary structures and {counts[1]} salary structure assignments")
