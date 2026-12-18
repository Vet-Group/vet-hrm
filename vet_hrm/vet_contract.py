"""What this app registers with vet_erp through the child-app contract (`vet_erp.contract`).

Pure data, read by vet_erp and by erp's `scripts/child_app_contract.py` without Frappe: import nothing here.
`CONTRACT` is the lowest version of the contract this app needs."""

CONTRACT = "1.17"
# --- requests (begin) ---
SAVE_GUARDS = {
	"Leave Application": {
		"validate": ("vet_hrm.requests.guards.saturday_half_day", "vet_hrm.requests.guards.leave_privacy"),
		"before_submit": ("vet_hrm.requests.guards.approved_leave",),
	},  # requests
}
# --- requests (end) ---
