"""The dump script against a fake lark-cli: nothing here talks to Lark."""

import importlib.util
import json
import os
import stat
from datetime import date
from pathlib import Path

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import lark_map as M

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "dump_lark_hrm.py"
spec = importlib.util.spec_from_file_location("dump_lark_hrm", SCRIPT)
dump_lark_hrm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dump_lark_hrm)

SALARY = "4L_TTL1-Lương cơ bản"


class FakeLarkCli:
	"""Answers `base +record-list` like lark-cli 1.0.101: records in the --output ndjson file, a manifest on stdout.
	The employee table has three made-up records over two pages and sends a salary column it was not asked for."""

	def __init__(self):
		self.calls = []

	def __call__(self, args: list[str], cwd: Path) -> str:
		self.calls.append(args)
		table = args[args.index("--table-id") + 1]
		offset = int(args[args.index("--offset") + 1])
		lines, manifest = [], {"ok": True, "data": {"has_more": False}}
		if table == F.EMPLOYEES:
			records = [
				{"record_id": f"recFake{n}", "2M_NV-ID (manual)": f"NV-T00{n}", SALARY: "not-for-erp"}
				for n in (1, 2, 3)
			]
			page = records[:2] if offset == 0 else records[2:]
			lines = [json.dumps(record, ensure_ascii=False) for record in page]
			manifest["data"] = {"has_more": offset == 0, "next_offset": 2}
		elif table == F.HISTORY:
			# The older nested shape, and an allow-listed field the Base no longer has.
			lines = [
				json.dumps(
					{"record_id": "recHist1", "fields": {"NV-ID": ["recFake1"], "4M_TN1-Lương cơ bản": "x"}}
				)
			]
			manifest["data"]["ignored_fields"] = [{"field": "4M_LS Chi nhánh", "reason": "NOT_FOUND"}]
		(cwd / args[args.index("--output") + 1]).write_text("\n".join(lines), encoding="utf-8")
		return json.dumps(manifest)


def test_dump_keeps_only_allow_listed_fields(tmp_path):
	cli = FakeLarkCli()
	meta = dump_lark_hrm.dump(tmp_path, ["lark-cli", "base", "+record-list", "--base-token", "FAKE"], run=cli)

	assert meta["allow_list_version"] == F.VERSION
	assert meta["tables"] == list(F.ALLOW)
	assert meta["ignored_fields"] == {F.HISTORY: ["4M_LS Chi nhánh"]}
	assert json.loads((tmp_path / "_meta.json").read_text(encoding="utf-8"))["dumped_at"] == meta["dumped_at"]
	# Lark is asked for the allow-listed fields only.
	for args in cli.calls:
		table = args[args.index("--table-id") + 1]
		asked = [args[i + 1] for i, arg in enumerate(args) if arg == "--field-id"]
		assert asked == list(F.ALLOW[table])
	# Paged until has_more is false; the page file is removed.
	employees = json.loads((tmp_path / f"{F.EMPLOYEES}.json").read_text(encoding="utf-8"))
	assert [r["record_id"] for r in employees] == ["recFake1", "recFake2", "recFake3"]
	assert not (tmp_path / dump_lark_hrm.PAGE_FILE).exists()
	for table_id in F.ALLOW:
		for record in json.loads((tmp_path / f"{table_id}.json").read_text(encoding="utf-8")):
			assert set(record["fields"]) <= set(F.ALLOW[table_id])
	text = "".join(path.read_text(encoding="utf-8") for path in tmp_path.glob("*.json"))
	assert "not-for-erp" not in text and "Lương" not in text
	# The import reads what the script writes.
	dump = M.load_dump(tmp_path)
	assert dump["dropped_fields"] == 0 and dump["dumped_at"].date() <= date.today()


def test_dump_refuses_a_folder_inside_a_git_work_tree(tmp_path):
	(tmp_path / ".git").mkdir()
	with pytest.raises(SystemExit, match="git work tree"):
		dump_lark_hrm.dump(tmp_path / "dump", ["lark-cli", "--base-token", "FAKE"], run=FakeLarkCli())
	assert not (tmp_path / "dump").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_dump_files_are_private(tmp_path):
	out = tmp_path / "dump"
	dump_lark_hrm.dump(out, ["lark-cli", "--base-token", "FAKE"], run=FakeLarkCli())
	assert stat.S_IMODE(out.stat().st_mode) == 0o700
	assert {stat.S_IMODE(path.stat().st_mode) for path in out.iterdir()} == {0o600}


def test_the_base_token_is_redacted():
	args = ["lark-cli", "base", "+record-list", "--base-token", "bascnSECRET123", "--as", "user"]
	assert dump_lark_hrm.redact("no access to bascnSECRET123/tbl", args) == "no access to [redacted]/tbl"
