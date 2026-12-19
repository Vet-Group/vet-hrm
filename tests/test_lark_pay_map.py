import copy
import json

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import lark_map as M
from vet_hrm import lark_pay_map as P
from vet_hrm.tests import fake_lark_dump as fake
from vet_hrm.tests import fake_lark_pay_dump as fake_pay

KEY = "custom_lark_legacy_key"


def dumps(tmp_path, profile=None, pay=None):
	return (
		M.load_dump(fake.write_dump(tmp_path / "profile", profile)),
		M.load_dump(fake_pay.write_pay_dump(tmp_path / "pay", pay), pay=True),
	)


@pytest.fixture
def both(tmp_path):
	return dumps(tmp_path)


def amounts_of(table_id, record_id):
	cells = next(r for r in fake_pay.TABLES[table_id] if r["record_id"] == record_id)["fields"]
	return {field: cells.get(name) for name, field in F.SALARY_COLUMNS}


def test_one_assignment_per_salary_row_with_the_regime_of_its_stage(both):
	found = P.assignments(*both)
	rows = {row[KEY]: row for row in found["rows"]}
	assert sorted(rows) == [M.legacy_key(F.HISTORY, r) for r in ("recHistTA1", "recHistTA2", "recHistTB1")]
	probation, official = rows[f"{F.HISTORY}:recHistTA1"], rows[f"{F.HISTORY}:recHistTA2"]
	assert (probation["regime"], official["regime"]) == ("flat10", "progressive")
	assert probation["employee_key"] == f"{F.EMPLOYEES}:recEmpTA"
	assert official["from_date"] == "2025-03-01"
	expected = amounts_of(F.HISTORY, "recHistTA2")
	assert {field: official[field] for field in expected} == {k: float(v) for k, v in expected.items()}
	# What the row leaves empty is 0; the full-công mark and the union waiver are ticks.
	assert probation["custom_vn_housing"] == 0
	assert (probation["custom_vn_full_cong"], probation["custom_vn_union_exempt"]) == (1, 1)
	assert (official["custom_vn_full_cong"], official["custom_vn_union_exempt"]) == (0, 1)
	assert found["skipped"] == [{"record": f"{F.HISTORY}:recHistTC1", "reasons": ["stage"]}]


def test_a_row_without_a_salary_or_with_a_negative_one_is_skipped(tmp_path):
	pay = copy.deepcopy(fake_pay.TABLES)
	del pay[F.HISTORY][2]["fields"][F.SALARY_COLUMNS[0][0]]
	pay[F.HISTORY][1]["fields"][F.SALARY_COLUMNS[2][0]] = -1
	found = P.assignments(*dumps(tmp_path, pay=pay))
	reasons = {s["record"]: s["reasons"] for s in found["skipped"]}
	assert reasons[f"{F.HISTORY}:recHistTB1"] == ["base_missing"]
	assert reasons[f"{F.HISTORY}:recHistTA2"] == ["amount_negative"]


def test_two_rows_of_one_employee_and_day_are_reported_and_neither_is_written(tmp_path):
	profile = copy.deepcopy(fake.TABLES)
	twin = copy.deepcopy(profile[F.HISTORY][1])
	twin["record_id"] = "recHistTA3"
	profile[F.HISTORY].append(twin)
	pay = copy.deepcopy(fake_pay.TABLES)
	pay[F.HISTORY].append({"record_id": "recHistTA3", "fields": dict(pay[F.HISTORY][1]["fields"])})
	found = P.assignments(*dumps(tmp_path, profile, pay))
	twins = [f"{F.HISTORY}:recHistTA2", f"{F.HISTORY}:recHistTA3"]
	assert found["duplicates"] == [twins]
	assert {row[KEY] for row in found["rows"]}.isdisjoint(twins)
	assert [s["reasons"] for s in found["skipped"] if s["record"] in twins] == [["same_date_duplicate"]] * 2
	assert set(twins) <= found["present"]  # still in the Base: an assignment made earlier is not cancelled


def test_a_row_in_neither_dump_is_absent_and_a_row_in_one_is_not_written(tmp_path):
	profile = copy.deepcopy(fake.TABLES)
	profile[F.HISTORY] = [r for r in profile[F.HISTORY] if r["record_id"] != "recHistTB1"]
	pay = copy.deepcopy(fake_pay.TABLES)
	pay[F.HISTORY] = [r for r in pay[F.HISTORY] if r["record_id"] != "recHistTB1"]
	found = P.assignments(*dumps(tmp_path / "a", profile, pay))
	assert f"{F.HISTORY}:recHistTB1" not in found["present"]
	assert found["unmatched"] == []
	profile = copy.deepcopy(fake.TABLES)
	pay = copy.deepcopy(fake_pay.TABLES)
	pay[F.HISTORY] = [r for r in pay[F.HISTORY] if r["record_id"] != "recHistTB1"]
	found = P.assignments(*dumps(tmp_path / "b", profile, pay))
	assert found["unmatched"] == [f"{F.HISTORY}:recHistTB1"]
	assert f"{F.HISTORY}:recHistTB1" in found["present"]
	assert f"{F.HISTORY}:recHistTB1" not in {row[KEY] for row in found["rows"]}


def test_only_vietnamese_banks_with_a_code_are_kept_once(both):
	found = P.banks(both[1])
	assert found["rows"] == [
		{
			"key": f"{F.BANKS}:recBankVN1",
			"bank_name": fake_pay.BANK_ENGLISH,
			"custom_vietqr_code": fake_pay.BANK_CODE,
		}
	]
	assert {s["record"]: s["reasons"] for s in found["skipped"]} == {
		f"{F.BANKS}:recBankVN2": ["name_repeated"],
		f"{F.BANKS}:recBankPG1": ["not_a_vn_bank"],
	}


def test_bank_fields_of_an_employee_who_has_none_are_counted(both):
	found = P.employee_banks(*both)
	assert [row["employee_key"] for row in found["rows"]] == [
		f"{F.EMPLOYEES}:recEmpTA",
		f"{F.EMPLOYEES}:recEmpTC",
	]
	assert found["rows"][0] == {
		"employee_key": f"{F.EMPLOYEES}:recEmpTA",
		"bank_name": fake_pay.BANK_ENGLISH,
		"bank_account_no": fake_pay.ACCOUNT_A,
		"account_holder": fake_pay.HOLDER_A,
	}
	assert found["empty"] == 1


def test_closed_months_become_one_payslip_each_with_every_line(both):
	found = P.payslips(both[1], "2026-11")
	rows = {row["key"]: row for row in found["rows"]}
	assert sorted(rows) == [f"payslip:recEmpTA/{month}" for month in ("2026-10", "2026-11")] + [
		"payslip:recEmpTB/2026-05"
	]
	october = rows["payslip:recEmpTA/2026-10"]
	assert october["month"] == "2026-10-01"
	assert october["ls_key"] == f"{F.HISTORY}:recHistTA2"
	lines = {(line["source"], line["line"]): line["value"] for line in october["lines"]}
	assert lines["40", "4F_Công 6-Công tính lương cho NS"] == 22.5
	assert lines["40", "2F_BH2-Phân nhóm đóng BHXH"] == 1.0  # a marker with text
	assert lines["40", "2F_HR Chốt"] == 1.0  # a tick
	assert lines["41", "4M_Nhân viên Xác nhận"] == 1.0
	assert ("40", "4L_LTT8-Lương công tác (Chủ nhật)") not in lines  # text where a number belongs
	assert found["report"]["text_cells"] == {"4L_LTT8-Lương công tác (Chủ nhật)": 1}
	# An empty marker is no line; the months out of range are counted, not read.
	assert not [
		line for line in rows["payslip:recEmpTB/2026-05"]["lines"] if line["line"].startswith("2F_BH2")
	]
	assert found["report"]["out_of_range"] == 2  # 2025-06 and 2026-12
	assert found["report"]["months"] == {"2026-10": 1, "2026-11": 1, "2026-05": 1}


def test_a_month_split_between_two_salary_rows_keeps_both_parts_old_row_first(both):
	november = next(r for r in P.payslips(both[1], "2026-11")["rows"] if r["month"] == "2026-11-01")
	parts = [
		(line["source"], line["value"]) for line in november["lines"] if line["source"].startswith("39.5")
	]
	assert len(parts) == 3  # the amount of the old row; the amount and the new-row tick of the new one
	by_source = {}
	for line in november["lines"]:
		by_source.setdefault(line["source"], {})[line["line"]] = line["value"]
	old, new = by_source["39.5#1"], by_source["39.5#2"]
	assert old["4F_TL-Tổng lương 1 (chưa thưởng)"] != new["4F_TL-Tổng lương 1 (chưa thưởng)"]
	assert "2M_LS mới" not in old and new["2M_LS mới"] == 1.0


def test_without_a_closed_month_no_payslip_is_made(both):
	found = P.payslips(both[1], None)
	assert found["rows"] == [] and found["report"]["no_closed_month"] is True


def test_a_month_row_that_repeats_skips_the_month(tmp_path):
	pay = copy.deepcopy(fake_pay.TABLES)
	pay[F.PAY_MONTH].append(copy.deepcopy(pay[F.PAY_MONTH][0]) | {"record_id": "recMonthTA1026x"})
	found = P.payslips(dumps(tmp_path, pay=pay)[1], "2026-11")
	assert {"record": "payslip:recEmpTA/2026-10", "reasons": ["month_row_repeated"]} in found["skipped"]
	assert "payslip:recEmpTA/2026-10" not in {r["key"] for r in found["rows"]}


@pytest.mark.parametrize(
	("cell", "month"),
	[
		("2026-07", "2026-07"),
		("07/2026", "2026-07"),
		("7-2026", "2026-07"),
		("2026-07-15", "2026-07"),
		({"text": "2026-08"}, "2026-08"),
		("2026-13", None),
		("July", None),
		(None, None),
	],
)
def test_month_cells(cell, month):
	assert P.month_of(cell) == month


def test_the_report_of_a_plan_holds_no_amount_name_or_account(both):
	plan = P.plan(*both, "2026-11")
	text = json.dumps(plan["report"], ensure_ascii=False)
	assert [secret for secret in fake_pay.SECRETS if secret in text] == []
	assert plan["report"]["skipped"]["assignments"] == [
		{"record": f"{F.HISTORY}:recHistTC1", "reasons": ["stage"]}
	]


def test_a_profile_dump_is_not_a_pay_dump_and_the_other_way_round(tmp_path):
	profile = fake.write_dump(tmp_path / "profile")
	pay = fake_pay.write_pay_dump(tmp_path / "pay")
	with pytest.raises(ValueError, match="profile dump, not a pay dump"):
		M.load_dump(profile, pay=True)
	with pytest.raises(ValueError, match="pay dump, not a profile dump"):
		M.load_dump(pay)


def test_a_pay_dump_without_a_salary_row_is_refused(tmp_path):
	with pytest.raises(ValueError, match="dump is cut"):
		M.load_dump(fake_pay.write_pay_dump(tmp_path, {**fake_pay.TABLES, F.HISTORY: []}), pay=True)
