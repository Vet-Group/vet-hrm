import pytest

from vet_hrm.requests import rules as R


def test_every_seeded_chain_parses_into_known_steps():
	for kind in R.REQUEST_TYPES:
		assert R.steps(kind["approval_chain"])[-1] in (R.QLTT, R.HCNS, R.CEO), kind["request_type"]
	assert R.steps(R.CHAINS[2]) == (R.QLTT, R.HCNS, R.CEO)
	assert R.steps(R.CHAINS[3]) == (R.HCNS, R.CEO)


def test_an_unknown_chain_is_refused():
	with pytest.raises(ValueError):
		R.steps("Quản lý trực tiếp → Kế toán")
	with pytest.raises(ValueError):
		R.steps("")


def test_labels_are_unique_and_leave_types_known():
	labels = [kind["request_type"] for kind in R.REQUEST_TYPES]
	assert len(labels) == len(set(labels))
	for kind in R.REQUEST_TYPES:
		on_leave = kind["target_doctype"] == R.LEAVE_APPLICATION
		assert bool(kind["leave_type"]) == on_leave, kind["request_type"]
		assert not kind["leave_type"] or kind["leave_type"] in R.LEAVE_TYPES


def test_health_types_and_overtime():
	health = {kind["request_type"] for kind in R.REQUEST_TYPES if kind["is_health"]}
	assert "Nghỉ khám sức khoẻ định kỳ" in health
	assert all(
		kind["leave_type"] in (R.SICK, R.CHILD_SICK, R.MATERNITY)
		for kind in R.REQUEST_TYPES
		if kind["is_health"] and kind["leave_type"]
	)
	overtime = [kind for kind in R.REQUEST_TYPES if kind["is_overtime"]]
	assert [kind["request_type"] for kind in overtime] == ["Tăng ca"]
	assert not overtime[0]["counts_as_workday"]


def test_no_seed_field_holds_an_amount():
	words = ("amount", "salary", "pay", "rate", "price")
	assert not [key for key in R.REQUEST_TYPES[0] if any(word in key for word in words)]


def test_labels_are_valid_frappe_names():
	for kind in R.REQUEST_TYPES:
		assert not set("<>") & set(kind["request_type"]), kind["request_type"]
	assert set(R.LARK_LABELS.values()) <= {kind["request_type"] for kind in R.REQUEST_TYPES}
