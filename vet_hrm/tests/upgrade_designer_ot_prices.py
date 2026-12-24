"""The upgrade of a site whose item list of designer overtime still holds the unit price, by a real `bench migrate`. CI
runs it on its test site after the tests, since a migrate cannot run inside one:

    bench --site <site> execute vet_hrm.tests.upgrade_designer_ot_prices.before
    bench --site <site> migrate
    bench --site <site> execute vet_hrm.tests.upgrade_designer_ot_prices.after

`before` puts the site back to the older version (it drops the price DocType), so it refuses any site that does not
allow tests. The patch alone is covered by `test_designer_ot_prices_split`.
"""

import frappe

from vet_hrm.patches import designer_ot_prices_split as patch

RATE, PRICE = patch.RATE, patch.PRICE
PATCH = patch.__name__
PRICED, UNPRICED = "VET Test Upgrade Priced", "VET Test Upgrade Unpriced"


def _check(ok, message: str) -> None:
	if not ok:  # not `assert`, which PYTHONOPTIMIZE removes
		raise frappe.ValidationError(message)


def before() -> None:
	_check(frappe.conf.allow_tests, "only a site that allows tests is put back to the older version")
	_check(not frappe.db.has_column(RATE, "unit_price"), "the site already has the old column")
	for item in (PRICED, UNPRICED):
		frappe.get_doc({"doctype": RATE, "item": item}).insert(ignore_permissions=True)
	# The older version had no price DocType, and its item list had the price as a field.
	for doctype, field in (("DocField", "parent"), ("DocPerm", "parent"), ("DocType", "name")):
		frappe.db.delete(doctype, {field: PRICE})
	frappe.get_doc(
		{
			"doctype": "DocField",
			"name": frappe.generate_hash(length=10),
			"parent": RATE,
			"parenttype": "DocType",
			"parentfield": "fields",
			"idx": 3,
			"fieldname": "unit_price",
			"fieldtype": "Currency",
			"label": "Unit price",
			"permlevel": 8,
		}
	).db_insert()
	frappe.db.set_value(
		"DocType", RATE, {"migration_hash": None, "modified": "2026-01-01"}, update_modified=False
	)
	frappe.db.delete("Patch Log", {"patch": PATCH})
	frappe.db.sql_ddl(f"drop table `tab{PRICE}`")
	frappe.db.sql_ddl(f"alter table `tab{RATE}` add column `unit_price` decimal(21,9) default null")
	frappe.db.sql(f"update `tab{RATE}` set unit_price = 1234 where name = %s", PRICED)
	frappe.clear_cache()


def after() -> None:
	frappe.client_cache.delete_value(patch.COLUMNS_KEY)
	_check(frappe.db.exists("Patch Log", {"patch": PATCH, "skipped": 0}), "the migrate did not run the patch")
	_check(not frappe.db.has_column(RATE, "unit_price"), "the old column is still there")
	_check(not frappe.get_meta(RATE).has_field("unit_price"), "the item list still has the price field")
	_check(frappe.db.get_value(PRICE, PRICED, "unit_price") == 1234, "the price was not moved")
	_check(not frappe.db.exists(PRICE, UNPRICED), "an item without a price got a price row")
	_check(frappe.db.exists(RATE, UNPRICED), "an item was lost")
	readers = {row.role for row in frappe.get_meta(PRICE).permissions if row.read}
	_check(readers == {"HR Manager", "HR User"}, "someone outside HR reads the prices")
