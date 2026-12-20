from vet_hrm import checkin


def execute():
	# Fills Shift Location DD01 with the registered office position when it has none; typed values stay.
	checkin.install()
