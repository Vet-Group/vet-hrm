import frappe

from vet_hrm import access_fields as A
from vet_hrm import access_restore

# What the access baseline wrote for these reports before vet_erp took them over.
WRITTEN = sorted(A.HR)


def execute():
	"""Take off the Custom Role the access baseline wrote for each report vet_erp now sets the roles of: put back what the
	journal kept, or, with no journal entry, delete the Custom Role only when it holds exactly what the baseline wrote.
	A Custom Role changed by someone since is left alone. Runs again without effect."""
	for report in A.REPORTS_OF_VET_ERP:
		scope = {"report": report}
		if access_restore.give_back("Custom Role", scope) != "not kept":
			continue
		for name in frappe.get_all("Custom Role", scope, pluck="name"):
			roles = frappe.get_all("Has Role", {"parent": name, "parenttype": "Custom Role"}, pluck="role")
			if sorted(roles) == WRITTEN:
				frappe.delete_doc("Custom Role", name, ignore_permissions=True, force=True)
