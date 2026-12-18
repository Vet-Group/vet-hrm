"""What this app registers with vet_erp through the child-app contract (`vet_erp.contract`).

Pure data, read by vet_erp and by erp's `scripts/child_app_contract.py` without Frappe: import nothing here.
`CONTRACT` is the lowest version of the contract this app needs. The app registers nothing yet.
"""

CONTRACT = "1.17"

SAVE_GUARDS = {
	"Salary Slip": {"validate": ("vet_hrm.patches.payroll_structure.refuse_unverified_payroll",)},
}
