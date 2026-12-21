from datetime import date

import frappe
from frappe.utils import flt, getdate

from vet_hrm.attendance import base_rules, engine, workday

# The version the old seed added on 2026-11-25 for a morning check-out window opening at 09:30.
OLD_SEED_VERSION = date(2026, 11, 25)
OLD_SEED_GRACE = 10.0
FIELDS = (
	"session",
	"check_type",
	"on_time_hour",
	"work_start_hour",
	"work_end_hour",
	"grace_hour",
	"out_max_hour",
	"saturday_out_max_hour",
	"session_cong",
	"saturday_factor",
)


def execute():
	"""Owner decision D1 (2026-12-22): the Base matrix is the way công is counted, and the morning check-out window
	opens at 09:30 from 2026-11-01 as in the Base (the old seed had 10:00, then a second version from 2026-11-25).

	Safe to run again: the 10:00 grace is replaced only while it is the old seed's, and the 2026-11-25 version is
	removed only while it equals the 2026-11-01 one, so a version HR edited stays.
	"""
	doc = frappe.get_single(workday.SETTINGS)
	changed = doc.missed_time_rule != engine.BASE_MATRIX
	doc.missed_time_rule = engine.BASE_MATRIX
	current = [r for r in doc.schedule_rules if getdate(r.effective_from) == base_rules.V2]
	for row in current:
		if (row.session, row.check_type) == (engine.MORNING, engine.OUT) and flt(
			row.grace_hour
		) == OLD_SEED_GRACE:
			row.grace_hour = base_rules.MORNING_CHECKOUT_FROM
			changed = True
	old = [r for r in doc.schedule_rules if getdate(r.effective_from) == OLD_SEED_VERSION]
	if old and _values(old) == _values(current):
		for row in old:
			doc.remove(row)
		changed = True
	if changed:
		doc.save(ignore_permissions=True)


def _values(rows) -> set[tuple]:
	return {tuple(row.get(field) for field in FIELDS) for row in rows}
