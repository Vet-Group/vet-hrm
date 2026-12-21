app_name = "vet_hrm"
app_title = "VET HRM"
app_publisher = "VET Group"
app_description = "HRM and payroll of VET Group on frappe/hrms, with Vietnamese payroll rules"
app_email = ""
app_license = "gpl-3.0"

# Frappe installs these first. `bench init --apps_path` does not fetch them, so the erp image lists every app.
required_apps = ["erpnext", "hrms", "vet_erp"]

# Each task adds its hooks in a block of its own and edits no other task's block:
#
# # --- <task>: <what the block holds> (begin) ---
# ...
# # --- <task> (end) ---
#
# Every hook is one `name = value` literal of this file, assigned once. What this app registers with vet_erp lives in
# `vet_contract.py`, not here, and this file imports nothing of vet_erp.

# --- payroll setup: Employee fields and salary components at install (begin) ---
# A fresh install marks every patch done without running it, so the install runs the same setup as the patch.
after_install = "vet_hrm.setup.install"
# --- payroll setup (end) ---

# --- access and secrecy: walls around pay and personal data (begin) ---
# hrms re-syncs its standard records on migrate (its Employee Self Service rules among them), so the walls of
# vet_hrm.access are written again after each one; it writes only what differs. Guards declared in SAVE_GUARDS.
after_migrate = "vet_hrm.access.apply"
# --- access and secrecy (end) ---
# --- record read rules: requests and the workday engine share these two hooks (begin) ---
# Requests: own records, the approver of the step a request waits on, HR; an advance only its requester, HR and the
# board. Workday engine: own-record access to the monthly workdays.
has_permission = {
	"VET HR Request": "vet_hrm.requests.approval.request_permission",  # requests
	"VET Salary Advance": "vet_hrm.requests.approval.advance_permission",  # requests
	"VET Monthly Workday": "vet_hrm.attendance.workday.has_permission",  # workday engine
}
permission_query_conditions = {
	"VET HR Request": "vet_hrm.requests.approval.request_query",  # requests
	"VET Salary Advance": "vet_hrm.requests.approval.advance_query",  # requests
	"VET Monthly Workday": "vet_hrm.attendance.workday.query_conditions",  # workday engine
}
# --- record read rules (end) ---
# --- workday engine: nightly recompute of the open months (begin) ---
scheduler_events = {
	"daily": [
		"vet_hrm.attendance.workday.nightly",  # workday engine
		"vet_hrm.leave_ledger.nightly",  # leave: derived ledger rows, the net of the approval hooks
		"vet_hrm.leave_month.nightly",  # leave: monthly accrual and the missing allocations
	],
}
# --- workday engine (end) ---
# --- save guards: access, requests, payroll and check-in share the one doc_events (begin) ---
# Every entry is declared in SAVE_GUARDS of vet_contract.py.
doc_events = {
	"Data Import": {
		"before_insert": "vet_hrm.guards.refuse_pay_import",
		"before_validate": "vet_hrm.guards.refuse_personal_employee_import",
	},  # access and secrecy
	"Employee": {
		"validate": [
			"vet_hrm.guards.refuse_money_on_employee",
			"vet_hrm.guards.refuse_personal_values_from_import",
		]
	},  # access and secrecy
	"Employee Promotion": {"validate": "vet_hrm.guards.refuse_restricted_property"},  # access and secrecy
	"Employee Transfer": {"validate": "vet_hrm.guards.refuse_restricted_property"},  # access and secrecy
	"Leave Application": {
		"validate": ["vet_hrm.requests.guards.saturday_half_day", "vet_hrm.requests.guards.leave_privacy"],
		"before_submit": "vet_hrm.requests.guards.approved_leave",
	},  # requests
	# Payroll policy: check and refuse only; no writes during another app's save.
	"Salary Slip": {
		"validate": "vet_hrm.patches.payroll_structure.refuse_unverified_payroll"
	},  # payroll structure
	"Employee Checkin": {
		"before_insert": "vet_hrm.checkin.refuse_punch_for_others",
		"before_validate": "vet_hrm.checkin.refuse_punch_change",
		"on_trash": "vet_hrm.checkin.refuse_punch_delete",
	},  # check-in
}
# --- save guards (end) ---
