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

# --- workday engine: nightly recompute of the open months, own-record access to the monthly workdays (begin) ---
scheduler_events = {
	"daily": [
		"vet_hrm.attendance.workday.nightly",  # workday engine
	],
}
has_permission = {"VET Monthly Workday": "vet_hrm.attendance.workday.has_permission"}
permission_query_conditions = {"VET Monthly Workday": "vet_hrm.attendance.workday.query_conditions"}
# --- workday engine (end) ---
