"""Which addresses count as the office network. Addresses of public DNS services stand in for an office's."""

import pytest

from vet_hrm.office_network import is_listed

OFFICE = ["8.8.8.8", "2001:4860:4860::/56"]


@pytest.mark.parametrize("address", ["8.8.8.8", "2001:4860:4860::8888"])
def test_an_address_of_the_list_is_the_office(address):
	assert is_listed(address, OFFICE)


@pytest.mark.parametrize(
	"address", ["8.8.4.4", "2001:4860:4861::1", "", None, "not an address", "8.8.8.8, 1.1.1.1"]
)
def test_any_other_address_is_not(address):
	assert not is_listed(address, OFFICE)


@pytest.mark.parametrize(
	"networks",
	[None, [], "8.8.8.8", ["0.0.0.0/0"], ["8.8.8.0/24"], ["::/0"], ["8.8.8.8/24"], ["office"]],
	ids=["unset", "empty", "a text", "everyone", "a wide range", "every IPv6", "a mistyped range", "a word"],
)
def test_a_list_that_names_no_office_lets_nobody_in(networks):
	assert not is_listed("8.8.8.8", networks)


@pytest.mark.parametrize("private", ["192.168.1.0/24", "10.0.0.5", "127.0.0.1", "172.18.0.0/24"])
def test_a_private_address_is_never_the_office(private):
	"""Every request would match it if a proxy ever hid the address of the client."""
	assert not is_listed(private.split("/")[0], [private])
