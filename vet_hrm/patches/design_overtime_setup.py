from vet_hrm.requests import leave_types


def execute():
	"""Make the request type of designer overtime on a site that already has the others: `install` creates the missing
	types and leaves the ones HR edited."""
	leave_types.install()
