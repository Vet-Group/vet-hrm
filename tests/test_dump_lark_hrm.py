"""The dump script against a fake lark-cli: nothing here talks to Lark."""

import importlib.util
import json
import os
import stat
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import lark_map as M

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "dump_lark_hrm.py"
spec = importlib.util.spec_from_file_location("dump_lark_hrm", SCRIPT)
assert spec is not None and spec.loader is not None
dump_lark_hrm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dump_lark_hrm)

SALARY = "4L_TTL1-Lương cơ bản"


class FakeLarkCli:
	"""Answers `base +record-list` like lark-cli 1.0.101: the rows in `record_file`, `ignored_fields` in the
	`manifest_file` it names, a summary on stdout. The employee table has three made-up records over two pages and sends
	a salary column it was not asked for; `ignore` names allow-listed fields the history table no longer has; `fail_on`
	makes one table fail."""

	def __init__(self, ignore=("4M_LS Chi nhánh",), fail_on=None, empty_page_has_more=False):
		self.calls, self.ignore, self.fail_on, self.empty_page_has_more = (
			[],
			ignore,
			fail_on,
			empty_page_has_more,
		)

	def __call__(self, args: list[str], cwd: Path) -> str:
		self.calls.append(args)
		table = args[args.index("--table-id") + 1]
		offset = int(args[args.index("--offset") + 1])
		if table == self.fail_on:
			raise SystemExit("lark-cli failed (1): fake failure")
		lines, ignored, more = [], [], {"has_more": False}
		if table == F.EMPLOYEES:
			records = [
				{"record_id": f"recFake{n}", "2M_NV-ID (manual)": f"NV-T00{n}", SALARY: "not-for-erp"}
				for n in (1, 2, 3)
			]
			page = records[:2] if offset == 0 else records[2:]
			lines = [json.dumps(record, ensure_ascii=False) for record in page]
			more = {"has_more": offset == 0, "next_offset": 2}
		elif table == F.HISTORY:
			# The older nested shape.
			lines = [
				json.dumps(
					{"record_id": "recHist1", "fields": {"NV-ID": ["recFake1"], "4M_TN1-Lương cơ bản": "x"}}
				)
			]
			ignored = [{"field": name, "reason": "NOT_FOUND"} for name in self.ignore]
		elif table == F.LEAVE and self.empty_page_has_more:
			more = {"has_more": True, "next_offset": offset}
		record_file = args[args.index("--output") + 1]
		manifest_file = record_file.removesuffix(".ndjson") + ".manifest.json"
		(cwd / record_file).write_text("\n".join(lines), encoding="utf-8")
		(cwd / manifest_file).write_text(
			json.dumps({"ignored_fields": ignored, "columns": []}), encoding="utf-8"
		)
		summary = {
			"record_file": record_file,
			"manifest_file": manifest_file,
			"counts": {"records": len(lines)},
		}
		return json.dumps({"ok": True, "data": {**summary, **more}})


BASE = ["lark-cli", "base", "+record-list", "--base-token", "FAKE"]


def test_dump_keeps_only_allow_listed_fields(tmp_path):
	cli = FakeLarkCli()
	out = tmp_path / "dump"
	meta = dump_lark_hrm.dump(out, BASE, run=cli, allow_missing_fields=True)

	assert meta["allow_list_version"] == F.VERSION
	assert meta["tables"] == list(F.ALLOW)
	assert meta["ignored_fields"] == {F.HISTORY: ["4M_LS Chi nhánh"]}
	assert meta["records"][F.EMPLOYEES] == 3 and set(meta["records"]) == set(F.ALLOW)
	assert json.loads((out / "_meta.json").read_text(encoding="utf-8"))["dumped_at"] == meta["dumped_at"]
	# Lark is asked for the allow-listed fields only.
	for args in cli.calls:
		table = args[args.index("--table-id") + 1]
		asked = [args[i + 1] for i, arg in enumerate(args) if arg == "--field-id"]
		assert asked == list(F.ALLOW[table])
	# Paged until has_more is false; the page file is removed.
	employees = json.loads((out / f"{F.EMPLOYEES}.json").read_text(encoding="utf-8"))
	assert [r["record_id"] for r in employees] == ["recFake1", "recFake2", "recFake3"]
	assert not (out / dump_lark_hrm.PAGE_FILE).exists()
	assert [path.name for path in tmp_path.iterdir()] == ["dump"]  # no staging folder left
	for table_id in F.ALLOW:
		for record in json.loads((out / f"{table_id}.json").read_text(encoding="utf-8")):
			assert set(record["fields"]) <= set(F.ALLOW[table_id])
	text = "".join(path.read_text(encoding="utf-8") for path in out.glob("*.json"))
	assert "not-for-erp" not in text and "Lương" not in text
	# The import reads what the script writes.
	dump = M.load_dump(out)
	assert dump["dropped_fields"] == 0 and dump["dumped_at"].date() <= date.today()


def test_dump_refuses_a_folder_inside_a_git_work_tree(tmp_path):
	(tmp_path / ".git").mkdir()
	with pytest.raises(SystemExit, match="git work tree"):
		dump_lark_hrm.dump(tmp_path / "dump", BASE, run=FakeLarkCli())
	assert not (tmp_path / "dump").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_dump_files_are_private(tmp_path):
	out = tmp_path / "dump"
	dump_lark_hrm.dump(out, BASE, run=FakeLarkCli(ignore=()))
	assert stat.S_IMODE(out.stat().st_mode) == 0o700
	assert {stat.S_IMODE(path.stat().st_mode) for path in out.iterdir()} == {0o600}


def test_the_base_token_is_redacted():
	args = ["lark-cli", "base", "+record-list", "--base-token", "bascnSECRET123", "--as", "user"]
	assert dump_lark_hrm.redact("no access to bascnSECRET123/tbl", args) == "no access to [redacted]/tbl"


def _cli_answers(monkeypatch, *codes: int) -> tuple[list, list]:
	"""lark-cli that exits with `codes` in turn; the calls made and the seconds waited."""
	calls, waits, left = [], [], list(codes)

	def run(args, **_):
		calls.append(args)
		code = left.pop(0)
		return subprocess.CompletedProcess(args, code, stdout="rows", stderr="made-up-token" + "x" * 495)

	monkeypatch.setattr(dump_lark_hrm.subprocess, "run", run)
	monkeypatch.setattr(dump_lark_hrm.time, "sleep", waits.append)
	return calls, waits


def test_a_read_that_fails_once_is_tried_again(monkeypatch, tmp_path):
	calls, waits = _cli_answers(monkeypatch, 4, 0)
	assert dump_lark_hrm.run_cli(["lark-cli"], tmp_path) == "rows"
	assert (len(calls), waits) == (2, [5])


def test_a_read_that_keeps_failing_ends_the_dump_without_the_token(monkeypatch, tmp_path):
	calls, waits = _cli_answers(monkeypatch, 4, 4, 4)
	with pytest.raises(SystemExit, match=r"failed \(4\): ") as error:
		dump_lark_hrm.run_cli(["lark-cli", "--base-token", "made-up-token"], tmp_path)
	assert (len(calls), waits) == (3, [5, 20])
	assert "token" not in str(error.value)  # redacted before the text is cut


def test_a_field_lark_does_not_know_fails_the_dump(tmp_path):
	out = tmp_path / "dump"
	with pytest.raises(SystemExit, match="4M_LS Chi nhánh"):
		dump_lark_hrm.dump(out, BASE, run=FakeLarkCli())
	assert not out.exists()
	assert list(tmp_path.iterdir()) == []


def test_a_failure_mid_run_leaves_no_dump(tmp_path):
	out = tmp_path / "dump"
	with pytest.raises(SystemExit, match="fake failure"):
		dump_lark_hrm.dump(out, BASE, run=FakeLarkCli(ignore=(), fail_on=F.CONTRACTS))
	assert not (out / "_meta.json").exists()
	assert list(tmp_path.iterdir()) == []


def test_dump_refuses_a_folder_that_is_not_empty(tmp_path):
	(tmp_path / "dump").mkdir()
	(tmp_path / "dump" / "_meta.json").write_text("{}", encoding="utf-8")
	with pytest.raises(SystemExit, match="not empty"):
		dump_lark_hrm.dump(tmp_path / "dump", BASE, run=FakeLarkCli(ignore=()))


@pytest.mark.parametrize(
	"value", [None, {"ignored_fields": [None]}, {"ignored_fields": [{}]}, {"ignored_fields": "field"}]
)
def test_malformed_ignored_field_metadata_is_refused(value):
	with pytest.raises(ValueError, match="invalid Lark"):
		dump_lark_hrm._ignored(value)


def test_missing_ignored_fields_are_empty():
	assert dump_lark_hrm._ignored({"data": None}) == set()
	assert dump_lark_hrm._ignored({"data": {"ignored_fields": None}}) == set()


def test_cli_help_without_a_docstring(monkeypatch, capsys):
	monkeypatch.setattr(dump_lark_hrm, "__doc__", None)
	monkeypatch.setattr("sys.argv", [str(SCRIPT), "--help"])
	with pytest.raises(SystemExit) as exit_info:
		dump_lark_hrm.main()
	assert exit_info.value.code == 0
	assert "Dump allow-listed Lark HR records." in capsys.readouterr().out


def test_an_empty_page_ends_the_table_even_with_has_more(tmp_path):
	cli = FakeLarkCli(ignore=(), empty_page_has_more=True)
	dump_lark_hrm.dump(tmp_path / "dump", BASE, run=cli)
	assert sum(args[args.index("--table-id") + 1] == F.LEAVE for args in cli.calls) == 1


def test_a_pay_dump_asks_for_the_pay_fields_only_and_is_marked_as_one(tmp_path):
	cli = FakeLarkCli(ignore=())
	out = tmp_path / "pay"
	meta = dump_lark_hrm.dump(out, BASE, run=cli, pay=True)

	assert (meta["pay"], meta["allow_list_version"], meta["tables"]) == (
		True,
		F.PAY_VERSION,
		list(F.PAY_FIELDS),
	)
	for args in cli.calls:
		table = args[args.index("--table-id") + 1]
		asked = [args[i + 1] for i, arg in enumerate(args) if arg == "--field-id"]
		assert asked == list(F.PAY_FIELDS[table])
		assert not set(asked) & set(F.ALLOW.get(table, ()))  # the profile fields are the other dump's
	assert "not-for-erp" not in "".join(path.read_text(encoding="utf-8") for path in out.glob("*.json"))
	assert M.load_dump(out, pay=True)["dropped_fields"] == 0
	with pytest.raises(ValueError, match="pay dump, not a profile dump"):
		M.load_dump(out)


def test_a_profile_dump_is_not_a_pay_dump(tmp_path):
	out = tmp_path / "dump"
	meta = dump_lark_hrm.dump(out, BASE, run=FakeLarkCli(ignore=()))
	assert meta["pay"] is False
	with pytest.raises(ValueError, match="profile dump, not a pay dump"):
		M.load_dump(out, pay=True)


def test_the_pay_switch_is_off_unless_given(monkeypatch, tmp_path):
	seen = []
	monkeypatch.setattr(dump_lark_hrm, "lark_cli", lambda: "lark-cli")
	monkeypatch.setattr(
		dump_lark_hrm,
		"dump",
		lambda out, base_args, **kwargs: seen.append(kwargs["pay"]) or {"ignored_fields": {}},
	)
	for extra in ([], ["--pay"]):
		monkeypatch.setattr(
			sys, "argv", ["dump", "--base-token", "FAKE", "--out", str(tmp_path / "x"), *extra]
		)
		dump_lark_hrm.main()
	assert seen == [False, True]
