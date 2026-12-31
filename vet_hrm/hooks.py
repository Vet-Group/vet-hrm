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
# --- check-in: one page, the portal's; the hrms app reads the position before the consent and shows it to Google (begin) ---
website_redirects = [
	{"source": r"/hrms(/.*)?", "target": "/workspace/hr/my/home", "redirect_http_status": 302},
]
# --- check-in (end) ---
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
		# contracts past their end or of people who left
		"vet_hrm.vet_hrm.doctype.vet_employment_contract.vet_employment_contract.expire_ended",
	],
	# Staff notices that replace Base workflows: the check-in reminders (30.A1-A4; `attendance.day_plan` says
	# whose punch is due) and the leave payout reminder of 25 March (26.A1). Each checks its own switch of VET HR Settings (off by default)
	# and queues its work on the notify queue.
	"cron": {
		"*/5 6-21 * * 1-6": ["vet_hrm.reminders.tick"],
		"35 9 25 3 *": ["vet_hrm.notices.remind_leave_payout"],
		# Requests that came to wait on a person right after a push to them (switch `approver_notices`).
		"* * * * *": ["vet_hrm.notices.remind_waiting"],
		# The monthly cards of the confirmation (41.W1, 41.W2, 41.W8), behind one switch of VET HR Settings.
		"30 7 1 * *": ["vet_hrm.notices.remind_workday_confirm"],
		"0 8-12 1 * *": ["vet_hrm.notices.remind_workday_confirm"],  # the retries, until noon
		"0 9 5 * *": ["vet_hrm.notices.remind_payslip"],
		"30 9 6 * *": ["vet_hrm.notices.remind_unconfirmed"],
	},
}
# --- workday engine (end) ---
# --- save guards: access, requests, payroll and check-in share the one doc_events (begin) ---
# Every entry is declared in SAVE_GUARDS of vet_contract.py, but `on_update` and `after_rename` of an Employee and
# `on_update` of a Department, which only queue a job.
# What the check-in reminders remember of today (who turned them off, what was told) outlives a cleared cache.
persistent_cache_keys = ["vet_hrm:punch"]

doc_events = {
	"Data Import": {
		"before_insert": "vet_hrm.guards.refuse_pay_import",
		"before_validate": "vet_hrm.guards.refuse_personal_employee_import",
	},  # access and secrecy
	"Employee": {
		"before_insert": "vet_hrm.guards.refuse_unlike_employee_code",  # one form of code for everybody
		"validate": [
			"vet_hrm.guards.refuse_money_on_employee",
			"vet_hrm.guards.refuse_personal_values_from_import",
		],  # access and secrecy
		"on_update": "vet_hrm.requests.approval.employee_saved",  # requests: the waiting ones follow a new approver
		"after_rename": [
			"vet_hrm.payroll.run.employee_renamed",  # payroll: the payment records keep employee ids
			"vet_hrm.employee_rename.employee_renamed",  # the records named after the employee, approved leaves
		],
	},
	"Department": {"on_update": "vet_hrm.requests.approval.department_saved"},  # requests: as on an Employee
	"Employee Promotion": {
		"validate": [
			"vet_hrm.guards.refuse_restricted_property",  # access and secrecy
			"vet_hrm.guards.refuse_position_change_that_cannot_be_undone",
		],
		"before_cancel": "vet_hrm.guards.refuse_cancel_of_position_change",
	},
	"Employee Transfer": {
		"validate": [
			"vet_hrm.guards.refuse_restricted_property",  # access and secrecy
			"vet_hrm.guards.refuse_position_change_that_cannot_be_undone",
		],
		"before_cancel": "vet_hrm.guards.refuse_cancel_of_position_change",
	},
	"Leave Allocation": {"validate": "vet_hrm.requests.guards.no_annual_allocation"},  # requests
	"Leave Ledger Entry": {"validate": "vet_hrm.requests.guards.no_annual_days_added"},  # requests
	"Leave Application": {
		"validate": [
			"vet_hrm.requests.guards.saturday_half_day",
			"vet_hrm.requests.guards.leave_privacy",
			"vet_hrm.requests.guards.annual_leave_held",
		],
		"before_submit": "vet_hrm.requests.guards.approved_leave",
	},  # requests
	# Payroll policy: check and refuse only; no writes during another app's save.
	"Salary Slip": {
		"validate": [
			"vet_hrm.patches.payroll_structure.refuse_unverified_payroll",
			"vet_hrm.payroll.dependants_run.refuse_wrong_dependants",
			"vet_hrm.guards.refuse_confirmed_slip_change",
		],
		"before_submit": "vet_hrm.guards.refuse_dong_posted_as_company_currency",
		"on_trash": "vet_hrm.guards.refuse_deleting_the_only_slip",
	},  # payroll structure
	"Employee Checkin": {
		"before_insert": "vet_hrm.checkin.refuse_punch_for_others",
		"before_validate": "vet_hrm.checkin.refuse_punch_change",
		"on_trash": "vet_hrm.checkin.refuse_punch_delete",
	},  # check-in
	"Shift Location": {"validate": "vet_hrm.checkin.refuse_moving_the_office"},  # check-in
}
# --- save guards (end) ---

# --- payslip complaints: the Desk form of one whose slip is gone (begin) ---
doctype_js = {"Employee Grievance": "public/js/employee_grievance.js"}
# --- payslip complaints (end) ---
