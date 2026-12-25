"""Frappe 16.68 sanitizes a text value that holds an HTML tag even when it is JSON, which can break the JSON. A text field
that keeps JSON must turn the filter off. What keeps a user from writing it: `RUN_FIELDS` of `VET Payroll Month`, and no
write permission plus the signature on `VET Access Journal`. A print shows such a text unescaped, so the report is hidden."""

import json
from pathlib import Path

DOCTYPES = Path(__file__).resolve().parents[1] / "vet_hrm/vet_hrm/doctype"


def test_text_fields_that_keep_json_are_not_sanitized():
	for doctype, name, hidden in (
		("vet_payroll_month", "report", 1),
		("vet_access_journal", "journal", None),
	):
		meta = json.loads((DOCTYPES / doctype / f"{doctype}.json").read_text(encoding="utf-8"))
		field = next(field for field in meta["fields"] if field["fieldname"] == name)
		assert (field.get("ignore_xss_filter"), field.get("print_hide")) == (1, hidden), doctype
