"""The patch that moves the unit prices off the item list of designer overtime into `VET Designer OT Price`."""

import frappe
from frappe.tests import IntegrationTestCase

from vet_hrm.patches import designer_ot_prices_split as patch

RATE, PRICE = patch.RATE, patch.PRICE
KEPT, MOVED, UNPRICED = "VET Test Split Kept", "VET Test Split Moved", "VET Test Split Unpriced"


class TestDesignerOTPricesSplit(IntegrationTestCase):
	def tearDown(self):
		# The DDL of the patch commits, so the rows are removed by hand.
		for doctype in (PRICE, RATE):
			frappe.db.delete(doctype, {"name": ["in", (KEPT, MOVED, UNPRICED)]})
		frappe.client_cache.delete_value(patch.COLUMNS_KEY)
		if frappe.db.has_column(RATE, "unit_price"):
			frappe.db.sql_ddl(f"alter table `tab{RATE}` drop column `unit_price`")
			frappe.client_cache.delete_value(patch.COLUMNS_KEY)
		frappe.db.commit()
		super().tearDown()

	def test_a_site_without_the_column_is_left_as_it_is(self):
		self.assertFalse(frappe.db.has_column(RATE, "unit_price"))
		patch.execute()
		patch.execute()
		self.assertFalse(frappe.db.has_column(RATE, "unit_price"))

	def test_the_prices_move_once_and_the_column_goes(self):
		for item in (KEPT, MOVED, UNPRICED):
			frappe.get_doc({"doctype": RATE, "item": item}).insert(ignore_permissions=True)
		frappe.db.sql_ddl(f"alter table `tab{RATE}` add column `unit_price` decimal(21,9) default null")
		frappe.client_cache.delete_value(patch.COLUMNS_KEY)
		frappe.db.sql(f"update `tab{RATE}` set unit_price = 1234 where name = %s", MOVED)
		frappe.db.sql(f"update `tab{RATE}` set unit_price = 99 where name = %s", KEPT)
		frappe.get_doc({"doctype": PRICE, "item": KEPT, "unit_price": 55}).insert(ignore_permissions=True)
		patch.execute()
		self.assertFalse(frappe.db.has_column(RATE, "unit_price"))
		self.assertEqual(frappe.db.get_value(PRICE, MOVED, "unit_price"), 1234)
		self.assertEqual(frappe.db.get_value(PRICE, KEPT, "unit_price"), 55)  # a price already there is kept
		self.assertFalse(frappe.db.exists(PRICE, UNPRICED))
		patch.execute()  # again: nothing to do
		self.assertEqual(frappe.db.count(PRICE, {"name": ["in", (KEPT, MOVED, UNPRICED)]}), 2)
