import unicodedata

from vet_hrm import lark_fields as F


def test_no_excluded_field_is_allow_listed():
	for table_id, excluded in F.EXCLUDED.items():
		assert not set(excluded) & set(F.ALLOW.get(table_id, ())), table_id


def test_no_money_salary_or_bank_field_in_the_people_tables():
	for table_id in (F.EMPLOYEES, F.HISTORY, F.LEAVE):
		for name in F.ALLOW[table_id]:
			folded = unicodedata.normalize("NFC", name).casefold()
			assert not [word for word in F.MONEY_WORDS if word in folded], name


def test_every_table_is_a_lark_table_id():
	assert all(table_id.startswith("tbl") and len(table_id) == 16 for table_id in F.ALLOW)
	assert set(F.EXCLUDED) <= set(F.ALLOW)
