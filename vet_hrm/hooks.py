app_name = "vet_hrm"
app_title = "VET HRM"
app_publisher = "VET Group"
app_description = "HRM and payroll of VET Group on frappe/hrms, with Vietnamese payroll rules"
app_email = ""
app_license = "proprietary"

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

# --- requests: who reads requests and salary advances (begin) ---
# Own records, the approver of the step a request waits on, HR; an advance only its requester, HR and the board.
has_permission = {
	"VET HR Request": "vet_hrm.requests.approval.request_permission",
	"VET Salary Advance": "vet_hrm.requests.approval.advance_permission",
}
permission_query_conditions = {
	"VET HR Request": "vet_hrm.requests.approval.request_query",
	"VET Salary Advance": "vet_hrm.requests.approval.advance_query",
}
doc_events = {
	"Leave Application": {
		"validate": ["vet_hrm.requests.guards.saturday_half_day", "vet_hrm.requests.guards.leave_privacy"],
		"before_submit": "vet_hrm.requests.guards.approved_leave",
	},  # requests
}
# --- requests (end) ---
