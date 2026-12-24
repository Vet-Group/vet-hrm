"""Frappe 16.68 sanitizes a text value that holds an HTML tag even when it is JSON, which can break the JSON. A text field
that keeps JSON must turn the filter off, and only the server may write it."""

import json
from pathlib import Path

DOCTYPES = Path(__file__).resolve().parents[1] / "vet_hrm/vet_hrm/doctype"


def test_text_fields_that_keep_json_are_not_sanitized_and_no_form_writes_them():
	for doctype, name in (("vet_payroll_month", "report"), ("vet_access_journal", "journal")):
		meta = json.loads((DOCTYPES / doctype / f"{doctype}.json").read_text(encoding="utf-8"))
		field = next(field for field in meta["fields"] if field["fieldname"] == name)
		assert (field.get("ignore_xss_filter"), field.get("read_only")) == (1, 1), doctype
