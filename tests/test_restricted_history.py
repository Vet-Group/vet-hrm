import json
import re
from pathlib import Path

from vet_hrm import access_fields as A
from vet_hrm import vet_contract

APP = Path(__file__).resolve().parents[1] / "vet_hrm"
# Fields no longer in their DocType, whose older Version rows still hold a value: they stay listed so those rows stay hidden.
RETIRED = {("VET Designer OT Rate", "unit_price")}
# The custom fields of Employee that the app makes: every `"custom_..."` name in the files that define them.
CUSTOM_SOURCES = ("setup.py", "lark_import.py", "payroll/misa.py", "payroll/fields.py")


def own_doctypes() -> dict[str, set[str]]:
	docs = (
		json.loads(path.read_text(encoding="utf8")) for path in (APP / "vet_hrm" / "doctype").glob("*/*.json")
	)
	return {doc["name"]: {field["fieldname"] for field in doc["fields"]} for doc in docs}


def custom_names() -> set[str]:
	return {
		name
		for source in CUSTOM_SOURCES
		for name in re.findall(r'"(custom_\w+)"', (APP / source).read_text(encoding="utf8"))
	}


def test_it_needs_the_contract_that_reads_it():
	assert tuple(map(int, vet_contract.CONTRACT.split("."))) >= (1, 20)


def test_every_listed_field_exists_once_per_doctype():
	own, custom = own_doctypes(), custom_names()
	for doctype, fields in vet_contract.RESTRICTED_HISTORY.items():
		assert fields and len(fields) == len(set(fields)), doctype
		known = {f for level in A.FIELDS.get(doctype, {}).values() for f in level}
		for field in fields:
			if (doctype, field) in RETIRED:
				assert field not in own[doctype], (doctype, field)
			elif doctype in own:
				assert field in own[doctype], (doctype, field)
			else:
				# hrms and ERPNext fields are the ones `access_fields` sorts into a level, whose existence the bench
				# tests check; a custom field is made by this app.
				assert field in known or field in custom, (doctype, field)


# erpnext DocTypes vet_erp does not let an app restrict (`_may_restrict` of `vet_erp/contract/registry.py`).
NOT_OURS = {"Activity Cost", "Timesheet", "Timesheet Detail", "Task", "Project"}


def test_every_field_of_a_level_is_listed():
	for doctype, levels in A.FIELDS.items():
		if doctype in NOT_OURS:
			assert doctype not in vet_contract.RESTRICTED_HISTORY, doctype
			continue
		listed = set(vet_contract.RESTRICTED_HISTORY.get(doctype, ()))
		assert {f for level in levels.values() for f in level} <= listed, doctype


def test_every_personal_custom_field_is_listed():
	import vet_hrm.payroll.fields as payroll_fields

	listed = set(vet_contract.RESTRICTED_HISTORY["Employee"])
	source = (APP / "lark_import.py").read_text(encoding="utf8")
	personal = {
		n for n in re.findall(r'_pii\(\s*"(custom_\w+)"', source) if not n.endswith(("_section", "_column"))
	}
	assert personal and personal <= listed
	assert {"custom_vn_dependants", "custom_vn_pit_commitment", "custom_vn_dependant_details"} <= listed
	pay = {f["fieldname"] for f in payroll_fields.SSA_FIELDS if f.get("permlevel") == payroll_fields.PAY}
	assert pay <= set(vet_contract.RESTRICTED_HISTORY["Salary Structure Assignment"])


def test_the_retirement_date_is_as_closed_as_the_birth_date():
	# hrms fills date_of_retirement as date_of_birth + retirement age, so it gives the birth date away.
	levels = {level: fields for level, fields in A.FIELDS["Employee"].items() if "date_of_birth" in fields}
	assert levels and all("date_of_retirement" in fields for fields in levels.values())
	assert "date_of_retirement" in vet_contract.RESTRICTED_HISTORY["Employee"]


def test_the_retired_price_column_of_the_item_list_stays_hidden_in_old_versions():
	assert "unit_price" in vet_contract.RESTRICTED_HISTORY["VET Designer OT Rate"]
	assert "unit_price" not in own_doctypes()["VET Designer OT Rate"]
	assert "unit_price" in vet_contract.RESTRICTED_HISTORY["VET Designer OT Price"]
