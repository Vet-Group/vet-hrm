from vet_hrm import checkin


def execute():
	"""The "lark" check-in source and the two fields of the attendance import (`custom_vet_no_credit`,
	`custom_lark_legacy_key`) on sites that have the check-in fields already."""
	checkin.install()
