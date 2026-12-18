"""What this app registers with vet_erp through the child-app contract (`vet_erp.contract`).

Pure data, read by vet_erp and by erp's `scripts/child_app_contract.py` without Frappe: import nothing here.
`CONTRACT` is the lowest version of the contract this app needs.
"""

CONTRACT = "1.17"

# Save guards on records of other apps (hooked in `doc_events` of hooks.py): they only check and raise.
SAVE_GUARDS = {
	"Data Import": {"before_insert": ("vet_hrm.guards.refuse_pay_import",)},
	"Employee": {"validate": ("vet_hrm.guards.refuse_money_on_employee",)},
}
