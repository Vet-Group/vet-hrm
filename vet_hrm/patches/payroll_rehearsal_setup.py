from vet_hrm.access import apply


def execute():
	"""Put the walls of `access_fields` around the rehearsal DocTypes the model sync just made, before anything reads
	them; `apply` writes only what differs, so running it again changes nothing."""
	apply()
