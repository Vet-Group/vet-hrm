"""The rollback journal of `vet_hrm.access`: configuration rows only (permission rules, Property Setters, report and
print-format roles), never a value of an Employee or a pay record.

`remember` keeps the rows of a scope the first time `apply` changes it; `seal` stores, after each `apply`, a fingerprint
of every scope as `apply` left it; `restore` puts the kept rows back, but only in a scope that still matches its
fingerprint (one changed since, by an administrator, is left alone and listed). The journal
is kept in the app's own Single `VET Access Journal` (System Manager read-only, no history) and signed
(HMAC-SHA256 under the site's encryption key, with a domain prefix) and `restore` checks the signature, then
refuses the whole journal unless each scope is one the baseline manages and each row belongs to its scope.
`remember` and `seal` skip a journal whose signature fails (a changed site key, a database restored elsewhere): the walls
must not wait for the rollback journal, and `signature_ok` lets the inventory report it.
"""

import hashlib
import hmac
import json

import frappe
from frappe.utils.password import get_encryption_key

JOURNAL = "VET Access Journal"
# DocType -> the filter keys of its scopes (one of the two for a Property Setter), with the values some must have.
SCOPES = {
	"Custom DocPerm": {"keys": ({"parent"},), "fixed": {}},
	"Property Setter": {
		"keys": ({"doc_type", "property", "field_name"}, {"doc_type", "property", "doctype_or_field"}),
		"fixed": {},
	},
	"Custom Role": {"keys": ({"report"},), "fixed": {}},
	"Has Role": {"keys": ({"parent", "parenttype"},), "fixed": {"parenttype": "Print Format"}},
}
# DocType -> its child tables a kept row may carry (field name -> child DocType).
CHILDREN = {"Custom Role": {"roles": "Has Role"}}
VOLATILE = {
	"name",
	"creation",
	"modified",
	"modified_by",
	"owner",
	"idx",
	"parent",
	"_user_tags",
	"_comments",
}


# The encryption key also encrypts passwords: the journal's MAC is made under its own prefix.
DOMAIN = b"vet_hrm.access_journal\0"


def _mac(payload: str, domain: bytes = DOMAIN) -> str:
	return hmac.new(get_encryption_key().encode(), domain + payload.encode(), hashlib.sha256).hexdigest()


def signature_ok() -> bool:
	"""False for a journal not written by `_store` on this site. A MAC made before the prefix (empty domain) still
	passes until the next `_store` signs it again; drop that once every site has run `apply` on this version."""
	payload = frappe.db.get_single_value(JOURNAL, "journal") or ""
	mac = (frappe.db.get_single_value(JOURNAL, "mac") or "").encode()
	return not payload or any(
		hmac.compare_digest(_mac(payload, domain).encode(), mac) for domain in (DOMAIN, b"")
	)


def _load() -> list[dict]:
	"""The journal, or a refusal when its signature does not match (a journal not written by `_store`)."""
	if not signature_ok():
		_refuse("the journal's signature does not match")
	return json.loads(frappe.db.get_single_value(JOURNAL, "journal") or "[]")


def _store(entries: list[dict]) -> None:
	payload = frappe.as_json(entries) if entries else ""
	frappe.db.set_single_value(JOURNAL, {"journal": payload, "mac": _mac(payload) if payload else ""})


def _rows(doctype: str, filters: dict) -> list[dict]:
	return [
		frappe.get_doc(doctype, name).as_dict(no_default_fields=False)
		for name in frappe.get_all(doctype, filters, pluck="name")
	]


def _fingerprint(doctype: str, filters: dict) -> str:
	def plain(row: dict) -> dict:
		return {
			key: [plain(child) for child in value] if isinstance(value, list) else value
			for key, value in row.items()
			if key not in VOLATILE
		}

	rows = sorted(json.dumps(plain(row), sort_keys=True, default=str) for row in _rows(doctype, filters))
	return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def remember(doctype: str, *scopes: dict) -> None:
	"""Keep the rows of each scope (its filters) not kept yet. The journal is read, checked and signed once for all of
	them, so name every scope of a step in one call, before the step writes."""
	if not signature_ok():
		return
	entries = _load()
	kept = [e["filters"] for e in entries if e["doctype"] == doctype]
	added = []
	for filters in scopes:
		if filters not in kept:
			kept.append(filters)
			added.append({"doctype": doctype, "filters": filters, "rows": _rows(doctype, filters)})
	if added:
		_store(entries + added)


def seal() -> None:
	"""After `apply`: the fingerprint of each scope as it is now."""
	if signature_ok() and (entries := _load()):
		for entry in entries:
			entry["after"] = _fingerprint(entry["doctype"], entry["filters"])
		_store(entries)


def _refuse(why: str) -> None:
	frappe.throw(f"Access rollback refused: {why}")


def _scope_key(doctype: str, filters: dict):
	"""How `allowed` names a scope: the parent, the report, or (DocType, field or None, property)."""
	if doctype == "Property Setter":
		if filters.get("doctype_or_field", "DocType") != "DocType":
			_refuse("filters of a Property Setter scope")
		return (filters["doc_type"], filters.get("field_name"), filters["property"])
	return filters["report"] if doctype == "Custom Role" else filters["parent"]


def check(entries: list[dict], allowed: dict[str, set]) -> None:
	"""Refuse the whole journal when a scope is not one the baseline manages (`allowed`: DocType -> scope keys) or a row
	is not a configuration row of its own scope."""
	for entry in entries:
		doctype, filters = entry.get("doctype"), entry.get("filters")
		scope = SCOPES.get(doctype)
		if scope is None or not isinstance(filters, dict):
			_refuse(f"scope of {doctype!r}")
		if set(filters) not in scope["keys"] or any(filters.get(k) != v for k, v in scope["fixed"].items()):
			_refuse(f"filters of a {doctype} scope")
		if _scope_key(doctype, filters) not in allowed.get(doctype, ()):
			_refuse(f"a {doctype} scope the baseline does not manage")
		for row in entry.get("rows", []):
			if row.get("doctype") != doctype or any(row.get(k) != v for k, v in filters.items()):
				_refuse(f"a row outside its {doctype} scope")
			tables = CHILDREN.get(doctype, {})
			for field, value in row.items():
				if not isinstance(value, list):
					continue
				if field not in tables:
					_refuse(f"a child table {field!r} of {doctype}")
				for child in value:
					if (child.get("doctype"), child.get("parenttype"), child.get("parent")) != (
						tables[field],
						doctype,
						row.get("name"),
					):
						_refuse(f"a child row of {doctype}")


def restore(allowed: dict[str, set]) -> list[str]:
	"""Put the kept rows back in each scope `apply` left as it was; return the scopes skipped as changed since. Nothing
	is written unless the signature and every scope and row pass."""
	entries = _load()
	if not entries:
		_refuse("nothing was kept")
	check(entries, allowed)
	drifted, kept = [], []
	for entry in reversed(entries):
		doctype, filters = entry["doctype"], entry["filters"]
		if entry.get("after") != _fingerprint(doctype, filters):
			drifted.append(f"{doctype} {json.dumps(filters, sort_keys=True)}")
			kept.append(entry)
			continue
		# Configuration rows, written as they were (names and flags included).
		for name in frappe.get_all(doctype, filters, pluck="name"):
			for child in CHILDREN.get(doctype, {}).values():
				frappe.db.delete(child, {"parent": name, "parenttype": doctype})
		frappe.db.delete(doctype, filters)
		for values in entry["rows"]:
			doc = frappe.get_doc(values)
			doc.db_insert()
			for child in doc.get_all_children():
				child.db_insert()
	_store(list(reversed(kept)))
	return drifted


def forget(doctype: str, filters: dict) -> str:
	"""Drop one scope the baseline no longer manages from the journal, so a later rollback does not refuse it; nothing is
	written back. Returns "unchanged" (it still holds what `apply` wrote), "changed since" or "not kept" (no trusted
	journal entry)."""
	if not signature_ok():
		return "not kept"
	entries = _load()
	entry = next((e for e in entries if e["doctype"] == doctype and e["filters"] == filters), None)
	if entry is None:
		return "not kept"
	check([entry], {doctype: {_scope_key(doctype, filters)}})
	_store([e for e in entries if e is not entry])
	return "unchanged" if entry.get("after") == _fingerprint(doctype, filters) else "changed since"
