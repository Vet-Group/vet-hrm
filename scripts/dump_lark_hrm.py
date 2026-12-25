"""Dump the HR tables of the Lark Base HRM for `vet_hrm.lark_import`, keeping only allow-listed fields.

Runs where lark-cli can read the Base: an admin machine signed in as a user, or the nightly job of the ERP host with the
HRM Lark app's tenant token (`--as bot`):

    LARK_HRM_BASE_TOKEN=<Base id> python scripts/dump_lark_hrm.py --out <dir> [--profile <lark-cli profile>] [--as bot]

Writes `<dir>/<table_id>.json` (a list of `{"record_id", "fields"}`) for each table of `vet_hrm.lark_fields.ALLOW` and
`<dir>/_meta.json` (`dumped_at`, the table ids, the record count of each table, the allow-list version, and the
allow-listed fields Lark did not know). lark-cli is asked for the allow-listed fields only (`--field-id`), and any
other field in its answer is dropped too. Read-only: it only lists records. The dump holds personal data: the folder is 0700 and every file 0600, lark-cli's
raw pages live in a temporary folder removed on any exit, and an --out inside a git work tree is refused. Copy it to the
ERP host only for an import the PO ordered (the nightly job dumps to a tmpfs there), and delete it afterwards. The Base
id comes from LARK_HRM_BASE_TOKEN (or --base-token) and is never echoed.

With `--pay` it dumps instead the pay columns of `vet_hrm.lark_fields.PAY_FIELDS` (salary rows, bank fields, the pay of
closed months) for `vet_hrm.lark_pay_import`: the same folder rules, a `_meta.json` marked `"pay": true`, and no field
of the profile allow-list. The profile dump and the pay dump are two runs into two folders; run the pay dump only for an
import the PO ordered, on the host's tmpfs, and delete it afterwards.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vet_hrm import lark_fields as F
from vet_hrm.lark_map import write_private

PAGE = 2000  # the most lark-cli returns per ndjson page
PAGE_FILE = "page.ndjson"
TOKEN_ENV = "LARK_HRM_BASE_TOKEN"
RETRY_WAITS = (5, 20)  # seconds before the second and the third try of one read


def lark_cli() -> str:
	# On Windows the bare `lark-cli` is a bash shim that subprocess cannot start; its npm `.cmd` shim works.
	found = (os.name == "nt" and shutil.which("lark-cli.cmd")) or shutil.which("lark-cli")
	if not found:
		raise SystemExit("lark-cli not found on PATH; pass --lark-cli")
	return found


def redact(text: str, args: list[str]) -> str:
	"""`text` without the Base id of `args`."""
	if "--base-token" in args and (token := args[args.index("--base-token") + 1]):
		text = text.replace(token, "[redacted]")
	return text


def run_cli(args: list[str], cwd: Path) -> str:
	"""The output of one read. A read that fails is tried again: one network timeout must not end a whole copy."""
	for wait in (*RETRY_WAITS, None):
		done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False)
		if not done.returncode:
			return done.stdout
		if wait is not None:
			print(f"lark-cli failed ({done.returncode}), trying again in {wait} s", file=sys.stderr)
			time.sleep(wait)
	raise SystemExit(f"lark-cli failed ({done.returncode}): {redact(done.stderr.strip(), args)[-500:]}")


def in_git_tree(path: Path) -> bool:
	return any((folder / ".git").exists() for folder in (path, *path.parents))


def fields_of(record: dict) -> dict:
	"""The cells of an ndjson record: nested under `fields` or, from lark-cli 1.0.93, beside `record_id`."""
	if isinstance(record.get("fields"), dict):
		return record["fields"]
	return {key: value for key, value in record.items() if key not in ("record_id", "id")}


def _ignored(source: dict) -> set[str]:
	if not isinstance(source, dict):
		raise ValueError("invalid Lark metadata object")
	data = source.get("data")
	if not isinstance(data, dict):
		data = source
	items = data.get("ignored_fields")
	if items is None:
		return set()
	if not isinstance(items, list):
		raise ValueError("invalid Lark ignored_fields list")
	ignored = set()
	for item in items:
		name = item.get("field") or item.get("name") if isinstance(item, dict) else item
		if not isinstance(name, str) or not name:
			raise ValueError("invalid Lark ignored field name")
		ignored.add(name)
	return ignored


def dump_table(
	table_id: str, base_args: list[str], work: Path, run, allow: dict[str, tuple[str, ...]] = F.ALLOW
) -> tuple[list[dict], list[str]]:
	"""Every record of one table with its allow-listed fields, and the allow-listed fields Lark ignored.

	lark-cli (1.0.101) prints a summary (`record_file`, `manifest_file`, `has_more`, `next_offset`) and writes the rows
	to `record_file` and `ignored_fields` to `manifest_file`, both relative to `work`."""
	allowed = allow[table_id]
	projection = [arg for name in allowed for arg in ("--field-id", name)]
	records, ignored, offset = [], set(), 0
	while True:
		args = [
			*base_args,
			"--table-id",
			table_id,
			*projection,
			"--format",
			"ndjson",
			"--output",
			PAGE_FILE,
			"--overwrite",
			"--limit",
			str(PAGE),
			"--offset",
			str(offset),
		]
		summary = json.loads(run(args, work))
		if summary.get("ok") is False:
			error = summary.get("error") or {}
			raise SystemExit(
				redact(f"lark-cli refused {table_id}: {error.get('type')} {error.get('message')}", args)
			)
		data = summary.get("data") if isinstance(summary.get("data"), dict) else summary
		ignored |= _ignored(data)
		if manifest := data.get("manifest_file"):
			path = work / manifest
			ignored |= _ignored(json.loads(path.read_text(encoding="utf-8")))
			path.unlink()
		page = work / (data.get("record_file") or PAGE_FILE)
		lines = [line for line in page.read_text(encoding="utf-8").splitlines() if line.strip()]
		page.unlink()
		for line in lines:
			record = json.loads(line)
			cells = fields_of(record)
			records.append(
				{
					"record_id": record.get("record_id") or record.get("id"),
					"fields": {name: value for name, value in cells.items() if name in allowed},
				}
			)
		# An empty page ends the table even when has_more says otherwise: no endless loop on a Lark quirk.
		if not data.get("has_more") or not lines:
			return records, sorted(ignored)
		offset = int(data.get("next_offset") or offset + len(lines))


def dump(
	out: Path, base_args: list[str], run=run_cli, allow_missing_fields: bool = False, pay: bool = False
) -> dict:
	"""Dump every table into a new folder beside `out`, renamed to `out` only once every table and `_meta.json` are
	written: a failed run leaves no dump that looks complete, and never mixes two runs. `pay`: the tables and fields of
	`PAY_FIELDS` instead of `ALLOW`."""
	allow = F.PAY_FIELDS if pay else F.ALLOW
	out = out.resolve()
	if in_git_tree(out):
		raise SystemExit(f"refused: {out} is inside a git work tree; dump outside any repository")
	if out.exists() and (not out.is_dir() or any(out.iterdir())):
		raise SystemExit(f"refused: {out} exists and is not empty; give a new folder")
	out.parent.mkdir(parents=True, exist_ok=True)
	staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.partial-", dir=out.parent))  # 0700
	try:
		meta = {
			"dumped_at": datetime.now(UTC).isoformat(timespec="seconds"),
			"allow_list_version": F.PAY_VERSION if pay else F.VERSION,
			"pay": pay,
			"tables": list(allow),
			"records": {},
			"ignored_fields": {},
		}
		with tempfile.TemporaryDirectory(prefix="lark-hrm-pages-") as work:
			for table_id in allow:
				records, ignored = dump_table(table_id, base_args, Path(work), run, allow)
				write_private(staging / f"{table_id}.json", json.dumps(records, ensure_ascii=False))
				meta["records"][table_id] = len(records)
				if ignored:
					meta["ignored_fields"][table_id] = ignored
				print(f"{table_id}: {len(records)} records", file=sys.stderr)
		if meta["ignored_fields"] and not allow_missing_fields:
			raise SystemExit(
				f"Lark does not know allow-listed fields {meta['ignored_fields']}: fix lark_fields.py, or pass"
				" --allow-missing-fields to dump without them"
			)
		write_private(staging / "_meta.json", json.dumps(meta, ensure_ascii=False, indent=1))
		if out.exists():
			out.rmdir()  # empty, checked above
		staging.rename(out)
	except BaseException:
		shutil.rmtree(staging, ignore_errors=True)
		raise
	return meta


def main() -> None:
	parser = argparse.ArgumentParser(
		description=(__doc__ or "Dump allow-listed Lark HR records.").split("\n\n")[0]
	)
	parser.add_argument("--out", required=True, type=Path)
	# The Base id stays out of this public repository: LARK_HRM_BASE_TOKEN (the part after /base/ in its URL) at run
	# time, or this override.
	parser.add_argument("--base-token", default=os.environ.get(TOKEN_ENV))
	parser.add_argument("--profile")
	parser.add_argument("--lark-cli", dest="cli")
	parser.add_argument("--as", dest="identity", choices=("user", "bot"), default="user")
	parser.add_argument(
		"--pay",
		action="store_true",
		help="dump the pay columns (PAY_FIELDS) instead of the profile fields: only for an import the PO ordered",
	)
	parser.add_argument(
		"--allow-missing-fields",
		action="store_true",
		help="write the dump even when Lark does not know an allow-listed field (listed in _meta.json)",
	)
	args = parser.parse_args()
	if not args.base_token:
		raise SystemExit(f"set {TOKEN_ENV} (or pass --base-token)")
	base_args = [args.cli or lark_cli()]
	if args.profile:
		base_args += ["--profile", args.profile]
	base_args += ["base", "+record-list", "--base-token", args.base_token, "--as", args.identity]
	meta = dump(args.out, base_args, allow_missing_fields=args.allow_missing_fields, pay=args.pay)
	if meta["ignored_fields"]:
		print(f"allow-listed fields Lark did not know: {meta['ignored_fields']}", file=sys.stderr)


if __name__ == "__main__":
	main()
