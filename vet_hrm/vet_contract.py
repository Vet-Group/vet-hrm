"""What this app registers with vet_erp through the child-app contract (`vet_erp.contract`).

Pure data, read by vet_erp and by erp's `scripts/child_app_contract.py` without Frappe: import nothing here.
`CONTRACT` is the lowest version of the contract this app needs.
"""

CONTRACT = "1.17"

# Save guards on records of other apps (hooked in `doc_events` of hooks.py): they only check and raise.
SAVE_GUARDS = {
	"Data Import": {
		"before_insert": ("vet_hrm.guards.refuse_pay_import",),
		"before_validate": ("vet_hrm.guards.refuse_personal_employee_import",),
	},
	"Employee": {
		"validate": (
			"vet_hrm.guards.refuse_money_on_employee",
			"vet_hrm.guards.refuse_personal_values_from_import",
		)
	},
	"Leave Application": {
		"validate": ("vet_hrm.requests.guards.saturday_half_day", "vet_hrm.requests.guards.leave_privacy"),
		"before_submit": ("vet_hrm.requests.guards.approved_leave",),
	},
	"Salary Slip": {"validate": ("vet_hrm.patches.payroll_structure.refuse_unverified_payroll",)},
	"Employee Checkin": {
		"before_insert": ("vet_hrm.checkin.refuse_punch_for_others",),
		"validate": ("vet_hrm.checkin.refuse_punch_change",),
		"before_save": ("vet_hrm.checkin.refuse_coordinates",),
		"on_trash": ("vet_hrm.checkin.refuse_punch_delete",),
	},  # check-in
}
