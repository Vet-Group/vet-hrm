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
	# A staging site allows tests too, and its prices would go with the table.
	_check(not frappe.db.count(PRICE), "the site holds prices")
	for item in (PRICED, UNPRICED):
		frappe.get_doc({"doctype": RATE, "item": item}).insert(ignore_permissions=True)
	# The older version had no price DocType, and its item list had the price as a field.
	for doctype, field in (
		("DocField", "parent"),
		("DocPerm", "parent"),
		("Custom DocPerm", "parent"),
		("DocType", "name"),
	):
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
	# As Frappe makes a Currency column: an item without a price holds 0, never null.
	frappe.db.sql_ddl(f"alter table `tab{RATE}` add column `unit_price` decimal(21,9) not null default 0")
	frappe.db.sql(f"update `tab{RATE}` set unit_price = 1234 where name = %s", PRICED)
	frappe.clear_cache()


def after() -> None:
	frappe.client_cache.delete_value(patch.COLUMNS_KEY)
	_check(frappe.db.exists("Patch Log", {"patch": PATCH, "skipped": 0}), "the migrate did not run the patch")
	_check(not frappe.db.has_column(RATE, "unit_price"), "the old column is still there")
	_check(not frappe.get_meta(RATE).has_field("unit_price"), "the item list still has the price field")
	_check(frappe.db.get_value(PRICE, PRICED, "unit_price") == 1234, "the price was not moved")
	# Its row holds 0, which the payroll reads as no price.
	_check(not frappe.db.get_value(PRICE, UNPRICED, "unit_price"), "an item without a price got one")
	_check(frappe.db.exists(RATE, UNPRICED), "an item was lost")
	readers = {(row.role, row.permlevel) for row in frappe.get_meta(PRICE).permissions if row.read}
	wanted = {(role, level) for role in ("HR Manager", "HR User") for level in (0, 8)}
	_check(readers == wanted, f"the prices are read by {sorted(readers)}")
	for doctype in (PRICE, RATE):  # the made-up items go, so the site can take another run
		frappe.db.delete(doctype, {"name": ["in", (PRICED, UNPRICED)]})
