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

# --- access and secrecy: walls around pay and personal data (begin) ---
# hrms re-syncs its standard records on migrate (its Employee Self Service rules among them), so the walls of
# vet_hrm.access are written again after each one; it writes only what differs. Guards declared in SAVE_GUARDS.
after_migrate = "vet_hrm.access.apply"
doc_events = {
	"Data Import": {
		"before_insert": "vet_hrm.guards.refuse_pay_import",
		"before_validate": "vet_hrm.guards.refuse_personal_employee_import",
	},
	"Employee": {
		"validate": [
			"vet_hrm.guards.refuse_money_on_employee",
			"vet_hrm.guards.refuse_personal_values_from_import",
		]
	},
}
# --- access and secrecy (end) ---
