import frappe

from vet_hrm import access_fields as A
from vet_hrm import access_restore

# What the access baseline wrote for these reports before vet_erp took them over.
WRITTEN = sorted(A.HR)


def execute():
	"""Take off the Custom Role the access baseline wrote for each report vet_erp now sets the roles of. The rows kept
	before the baseline are never put back: any Custom Role would override vet_erp's roles. One the baseline wrote and
	nobody changed since (or, with no journal entry, one holding exactly what it wrote) is deleted; another is left and
	`access.inventory` reports it. Runs again without effect."""
	for report in A.REPORTS_OF_VET_ERP:
		scope = {"report": report}
		kept = access_restore.forget("Custom Role", scope)
		for name in frappe.get_all("Custom Role", scope, pluck="name"):
			roles = sorted(
				frappe.get_all("Has Role", {"parent": name, "parenttype": "Custom Role"}, pluck="role")
			)
			if kept == "unchanged" or (kept == "not kept" and roles == WRITTEN):
				frappe.delete_doc("Custom Role", name, ignore_permissions=True, force=True)
