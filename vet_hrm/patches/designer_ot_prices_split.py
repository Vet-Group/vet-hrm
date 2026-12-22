import frappe

RATE, PRICE = "VET Designer OT Rate", "VET Designer OT Price"
# `has_column` reads the column list from a cache that a raw ALTER TABLE does not clear.
COLUMNS_KEY = f"table_columns::tab{RATE}"


def execute():
	"""A site that ran the version which kept the unit price on the item list (`VET Designer OT Rate`) still has that
	column: Frappe never drops one, and a column that stays can still be filtered on. Copy each price into its own
	DocType, then drop the column. A site that never had it is left as it is."""
	frappe.client_cache.delete_value(COLUMNS_KEY)
	if not frappe.db.has_column(RATE, "unit_price"):
		return
	for item, unit_price in frappe.db.sql(
		f"select name, unit_price from `tab{RATE}` where unit_price is not null"
	):
		if not frappe.db.exists(PRICE, item):
			frappe.get_doc({"doctype": PRICE, "item": item, "unit_price": unit_price}).insert(
				ignore_permissions=True
			)
	frappe.db.sql_ddl(f"alter table `tab{RATE}` drop column `unit_price`")
	frappe.client_cache.delete_value(COLUMNS_KEY)
