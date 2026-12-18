"""Dump the phase 1 tables of the Lark Base HRM for `vet_hrm.lark_import`, keeping only allow-listed fields.

Runs on an admin machine with lark-cli signed in to an account that can read the Base, never on the ERP host:

    LARK_HRM_BASE_TOKEN=<Base id> python scripts/dump_lark_hrm.py --out <dir> [--profile <lark-cli profile>]

Writes `<dir>/<table_id>.json` (a list of `{"record_id", "fields"}`) for each table of `vet_hrm.lark_fields.ALLOW` and
`<dir>/_meta.json` (`dumped_at`, the table ids, the allow-list version, and the allow-listed fields Lark did not
know). lark-cli is asked for the allow-listed fields only (`--field-id`), and any other field in its answer is dropped
too. Read-only: it only lists records. The dump holds personal data: the folder is 0700 and every file 0600, lark-cli's
raw pages live in a temporary folder removed on any exit, and an --out inside a git work tree is refused. Copy it to the
ERP host only for an import the PO ordered, and delete it afterwards. The Base id comes from LARK_HRM_BASE_TOKEN (or
--base-token) and is never echoed.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vet_hrm import lark_fields as F
from vet_hrm.lark_map import write_private

PAGE = 2000  # the most lark-cli returns per ndjson page
PAGE_FILE = "page.ndjson"
TOKEN_ENV = "LARK_HRM_BASE_TOKEN"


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
	done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False)
	if done.returncode:
		raise SystemExit(f"lark-cli failed ({done.returncode}): {redact(done.stderr.strip()[-500:], args)}")
	return done.stdout


def in_git_tree(path: Path) -> bool:
	return any((folder / ".git").exists() for folder in (path, *path.parents))


def fields_of(record: dict) -> dict:
	"""The cells of an ndjson record: nested under `fields` or, from lark-cli 1.0.93, beside `record_id`."""
	if isinstance(record.get("fields"), dict):
		return record["fields"]
	return {key: value for key, value in record.items() if key not in ("record_id", "id")}


def dump_table(table_id: str, base_args: list[str], work: Path, run) -> tuple[list[dict], list[str]]:
	"""Every record of one table with its allow-listed fields, and the allow-listed fields Lark ignored."""
	allowed = F.ALLOW[table_id]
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
		manifest = json.loads(run(args, work))
		if manifest.get("ok") is False:
			error = manifest.get("error") or {}
			raise SystemExit(
				redact(f"lark-cli refused {table_id}: {error.get('type')} {error.get('message')}", args)
			)
		data = manifest.get("data") if isinstance(manifest.get("data"), dict) else manifest
		for item in data.get("ignored_fields") or ():
			ignored.add(item if isinstance(item, str) else str(item.get("field") or item.get("name")))
		page = work / PAGE_FILE
		lines = page.read_text(encoding="utf-8").splitlines() if page.is_file() else []
		page.unlink(missing_ok=True)
		for line in lines:
			if not line.strip():
				continue
			record = json.loads(line)
			cells = fields_of(record)
			records.append(
				{
					"record_id": record.get("record_id") or record.get("id"),
					"fields": {name: value for name, value in cells.items() if name in allowed},
				}
			)
		if not data.get("has_more"):
			return records, sorted(ignored)
		offset = int(data.get("next_offset") or offset + len(lines))


def dump(out: Path, base_args: list[str], run=run_cli) -> dict:
	out = out.resolve()
	if in_git_tree(out):
		raise SystemExit(f"refused: {out} is inside a git work tree; dump outside any repository")
	out.mkdir(mode=0o700, parents=True, exist_ok=True)
	os.chmod(out, 0o700)
	dumped_at = datetime.now(UTC).isoformat(timespec="seconds")
	meta = {
		"dumped_at": dumped_at,
		"allow_list_version": F.VERSION,
		"tables": list(F.ALLOW),
		"ignored_fields": {},
	}
	with tempfile.TemporaryDirectory(prefix="lark-hrm-pages-") as work:
		for table_id in F.ALLOW:
			records, ignored = dump_table(table_id, base_args, Path(work), run)
			write_private(out / f"{table_id}.json", json.dumps(records, ensure_ascii=False))
			if ignored:
				meta["ignored_fields"][table_id] = ignored
			print(f"{table_id}: {len(records)} records", file=sys.stderr)
	write_private(out / "_meta.json", json.dumps(meta, ensure_ascii=False, indent=1))
	return meta


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
	parser.add_argument("--out", required=True, type=Path)
	# The Base id stays out of this public repository: LARK_HRM_BASE_TOKEN (the part after /base/ in its URL) at run
	# time, or this override.
	parser.add_argument("--base-token", default=os.environ.get(TOKEN_ENV))
	parser.add_argument("--profile")
	parser.add_argument("--lark-cli", dest="cli")
	args = parser.parse_args()
	if not args.base_token:
		raise SystemExit(f"set {TOKEN_ENV} (or pass --base-token)")
	base_args = [args.cli or lark_cli()]
	if args.profile:
		base_args += ["--profile", args.profile]
	base_args += ["base", "+record-list", "--base-token", args.base_token, "--as", "user"]
	meta = dump(args.out, base_args)
	if meta["ignored_fields"]:
		print(f"allow-listed fields Lark did not know: {meta['ignored_fields']}", file=sys.stderr)


if __name__ == "__main__":
	main()
