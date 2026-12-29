"""The Vietnamese catalog of the Desk (`vet_hrm/locale/vi.po`): a translation keeps every placeholder of its English text,
or `_("... {0}").format(...)` raises or drops a value at run time. Read without babel: the pure test job has only pytest."""

import ast
import re
import string
from collections import Counter
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "vet_hrm"
CATALOG = APP / "locale" / "vi.po"
# Markup that must come through unchanged: printf placeholders, HTML tags, code in backticks.
MARKUP = re.compile(r"%(?:\([^)]*\))?[sd%]|<[^>]+>|`[^`]*`")
ENTRY = re.compile(r'^(msgctxt|msgid|msgstr) (".*")$|^(".*")$')


def entries() -> list[tuple[str, str]]:
	"""(msgid, msgstr) of every message, the header left out."""
	pairs, current, key = [], {}, None
	for line in [*CATALOG.read_text(encoding="utf-8").splitlines(), ""]:
		match = ENTRY.match(line)
		if match and match.group(1):
			if match.group(1) != "msgstr" and "msgstr" in current:
				pairs.append((current.get("msgid", ""), current["msgstr"]))
				current = {}
			key = match.group(1)
			current[key] = ast.literal_eval(match.group(2))
		elif match:
			current[key] += ast.literal_eval(match.group(3))
		elif not line.strip() and "msgstr" in current:
			pairs.append((current.get("msgid", ""), current["msgstr"]))
			current = {}
	return [(source, text) for source, text in pairs if source]


def shape(text: str):
	"""What a translation must keep of its source: format fields, braces, markup, outer whitespace."""
	try:
		fields = [
			(name, spec, conv) for _, name, spec, conv in string.Formatter().parse(text) if name is not None
		]
	except ValueError:
		fields = ["unbalanced braces"]
	return (
		Counter(fields),
		text.count("{"),
		text.count("}"),
		Counter(MARKUP.findall(text)),
		text[: len(text) - len(text.lstrip())],
		text[len(text.rstrip()) :],
	)


def test_every_line_belongs_to_the_catalog():
	"""A merge marker left in the file passes every other test: the parser of the build only warns about it."""
	lines = CATALOG.read_text(encoding="utf-8").splitlines()
	assert [
		line for line in lines if line.strip() and not line.startswith("#") and not ENTRY.match(line)
	] == []


def test_no_sentence_is_translated_twice():
	assert [source for source, times in Counter(source for source, _ in entries()).items() if times > 1] == []


def test_translations_keep_the_placeholders():
	assert [source for source, text in entries() if text and shape(source) != shape(text)] == []


def sentences(module: str, *functions: str) -> set[str]:
	"""What the functions of a module say through `_()`."""
	return {
		call.args[0].value
		for function in ast.walk(ast.parse((APP / module).read_text(encoding="utf-8")))
		if isinstance(function, ast.FunctionDef) and function.name in functions
		for call in ast.walk(function)
		if isinstance(call, ast.Call) and getattr(call.func, "id", None) == "_"
	}


def test_every_refusal_of_the_bank_file_is_said_in_vietnamese():
	said = sentences("payroll/stray_slips.py", "refuse") | sentences(
		"payroll/run.py",
		"_refuse_unverified",
		"_payment_month",
		"_refuse_unpayable",
		"_bank_workbook",
		"_throw_undecided",
		"_paying_statements",
		"_check_payable",
		"_refuse_held",
		"_refuse_wider",
		"release_hold",
		"record_statement_payment",
	)
	assert len(said) > 10
	assert said - {source for source, text in entries() if text} == set()


def test_catalog_has_translations_and_no_fuzzy_header():
	assert "#, fuzzy" not in CATALOG.read_text(encoding="utf-8")
	assert len([text for _, text in entries() if text]) > 20
