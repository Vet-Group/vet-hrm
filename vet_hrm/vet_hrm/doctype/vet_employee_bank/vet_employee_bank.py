from frappe.model.document import Document


class VETEmployeeBank(Document):
	# One record per employee (its name is the employee). The Version rows of `track_changes` keep the account: every
	# role that reads the record reads level 9 too (`vet_hrm.access_fields.OWN_ROLES`).
	pass
