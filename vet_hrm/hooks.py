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

# --- check-in: staff punch only for themselves; positions dropped once hrms has checked the geofence (begin) ---
# Inside the save of the hrms record only the guards of SAVE_GUARDS and an enqueue; after the commit the job keeps the
# distance and the source and drops the position (vet_hrm.checkin).
doc_events = {
	"Employee Checkin": {
		"before_insert": "vet_hrm.checkin.refuse_punch_for_others",
		"validate": "vet_hrm.checkin.refuse_punch_change",
		"on_trash": "vet_hrm.checkin.refuse_punch_change",
		"after_insert": "vet_hrm.checkin.settle_later",
	},  # check-in
}
# --- check-in (end) ---
