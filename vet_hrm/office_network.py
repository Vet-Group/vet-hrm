"""Whether an address is one of the offices' own public addresses. No Frappe here: `checkin.on_office_network` gives the
address of the request and the list of the site."""

from ipaddress import ip_address, ip_network

# The shortest prefix taken, by IP version: a wider range holds other customers of the provider.
WIDEST = {4: 29, 6: 56}


def is_listed(address: str | None, networks) -> bool:
	"""An entry that is not a public address, or a small range of them, is passed over: the position is then required."""
	try:
		spot = ip_address(address or "")
	except ValueError:
		return False
	for listed in networks if isinstance(networks, list | tuple) else ():
		try:
			network = ip_network(listed)
		except ValueError:
			continue
		if network.is_global and network.prefixlen >= WIDEST[network.version] and spot in network:
			return True
	return False
