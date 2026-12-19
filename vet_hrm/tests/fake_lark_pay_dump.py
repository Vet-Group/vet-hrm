"""A made-up Lark pay dump for the pay import tests, over the people and salary rows of `fake_lark_dump`: no real person,
amount or account. Pure (no frappe): the pure tests under `tests/` and the bench tests both build it with
`write_pay_dump`.

Every amount is invented here (a seeded generator, so a test failure repeats) and listed in `SECRETS` with the account
number and the names: none of them may appear in a report, an Error Log row or an error message.
"""

import json
import random
from pathlib import Path

from vet_hrm import lark_fields as F
from vet_hrm.tests.fake_lark_dump import DUMPED_AT

_rng = random.Random(1219)


def _amount() -> int:
	"""Nine digits starting with 7: no other figure of a test report is likely to hold them."""
	return _rng.randrange(700_000_000, 800_000_000)


BANK_ENGLISH, BANK_CODE = "Fake Bank One", "FKB1"
ACCOUNT_A, ACCOUNT_C = str(_amount()), str(_amount())
HOLDER_A, HOLDER_C = "FAKE HOLDER ONE", "FAKE HOLDER THREE"
SECRETS: list[str] = [ACCOUNT_A, ACCOUNT_C, HOLDER_A, HOLDER_C, BANK_ENGLISH, "Nowhere Bank"]


def _money() -> int:
	amount = _amount()
	SECRETS.append(str(amount))
	return amount


def _salary(*columns: str, **extra) -> dict:
	"""A table 21 pay row: an invented amount in each of `columns` (names of `F.SALARY_COLUMNS`)."""
	return {**{name: _money() for name in columns}, **extra}


def _link(record_id: str) -> list[dict]:
	return [{"id": record_id}]


ALL_SALARY = tuple(name for name, _ in F.SALARY_COLUMNS)

TABLES = {
	F.EMPLOYEES: [
		{
			"record_id": "recEmpTA",
			"fields": {F.BANK_NAME: BANK_ENGLISH, F.BANK_ACCOUNT: ACCOUNT_A, F.BANK_HOLDER: HOLDER_A},
		},
		{"record_id": "recEmpTB", "fields": {}},
		{
			"record_id": "recEmpTC",
			"fields": {F.BANK_NAME: "Nowhere Bank", F.BANK_ACCOUNT: ACCOUNT_C, F.BANK_HOLDER: HOLDER_C},
		},
	],
	F.HISTORY: [
		# A probation row: only the gross salary and the insured wage, a full-công mark and the union fee waived.
		{
			"record_id": "recHistTA1",
			"fields": _salary(
				ALL_SALARY[0], ALL_SALARY[1], **{F.FULL_CONG: "Full công", F.UNION_EXEMPT: "Miễn"}
			),
		},
		{"record_id": "recHistTA2", "fields": _salary(*ALL_SALARY, **{F.UNION_EXEMPT: "Miễn"})},
		{"record_id": "recHistTB1", "fields": _salary(ALL_SALARY[0], ALL_SALARY[1], ALL_SALARY[2])},
		{"record_id": "recHistTC1", "fields": _salary(ALL_SALARY[0])},
	],
	F.BANKS: [
		{
			"record_id": "recBankVN1",
			"fields": {
				F.BANK_CODE: BANK_CODE,
				"Bank Name": "Ngân hàng thử",
				F.BANK_ENGLISH_NAME: BANK_ENGLISH,
				F.BANK_KIND: F.VN_BANK,
			},
		},
		{
			"record_id": "recBankVN2",
			"fields": {F.BANK_CODE: "FKB2", F.BANK_ENGLISH_NAME: BANK_ENGLISH, F.BANK_KIND: F.VN_BANK},
		},
		{
			"record_id": "recBankPG1",
			"fields": {F.BANK_CODE: "PG", F.BANK_ENGLISH_NAME: "Fake Paygate", F.BANK_KIND: "Paygate"},
		},
	],
	F.PAY_MONTH: [
		{
			"record_id": "recMonthTA1026",
			"fields": {
				"NV-ID": _link("recEmpTA"),
				"4M_Year-Month": "2026-10",
				F.PAY_LS_LINK[F.PAY_MONTH]: _link("recHistTA2"),
				"4F_LTT2-Lương gross (B40)": _money(),
				"4F_Công 6-Công tính lương cho NS": 22.5,
				"2F_BH2-Phân nhóm đóng BHXH": "✅ Cần đóng BHXH",
				"2F_HR Chốt": True,
				# A cell that holds text where a number belongs is counted, never imported.
				"4L_LTT8-Lương công tác (Chủ nhật)": "n/a",
			},
		},
		{
			"record_id": "recMonthTA1126",
			"fields": {
				"NV-ID": _link("recEmpTA"),
				"4M_Year-Month": "11/2026",
				F.PAY_LS_LINK[F.PAY_MONTH]: _link("recHistTA2"),
				"4F_LTT2-Lương gross (B40)": _money(),
				"4M_LTT7-Lương OT 2 (manual)": _money(),
			},
		},
		{
			"record_id": "recMonthTA1226",
			"fields": {
				"NV-ID": _link("recEmpTA"),
				"4M_Year-Month": "2026-12",
				"4F_LTT2-Lương gross (B40)": _money(),
			},
		},
		{
			"record_id": "recMonthTA0625",
			"fields": {
				"NV-ID": _link("recEmpTA"),
				"4M_Year-Month": "2025-06",
				"4F_LTT2-Lương gross (B40)": _money(),
			},
		},
		{
			"record_id": "recMonthTB0526",
			"fields": {
				"NV-ID": _link("recEmpTB"),
				"4M_Year-Month": "2026-05",
				"4F_LTT2-Lương gross (B40)": _money(),
				"2F_BH2-Phân nhóm đóng BHXH": "",
			},
		},
	],
	F.PAY_EXTRAS: [
		{
			"record_id": "recExtraTA1026",
			"fields": {
				"NV-ID": _link("recEmpTA"),
				"4M_Year-Month": "2026-10",
				"4M_CK1.1-Thưởng doanh thu tháng": _money(),
				"4F_THỰC NHẬN 3 (final)": _money(),
				"4M_Nhân viên Xác nhận": True,
			},
		},
		{
			"record_id": "recExtraTB0526",
			"fields": {
				"NV-ID": _link("recEmpTB"),
				"4M_Year-Month": "2026-05",
				"4F_THỰC NHẬN 3 (final)": _money(),
			},
		},
	],
	F.PAY_SPLIT: [
		{
			"record_id": "recSplitTA1126b",
			"fields": {
				"NV-ID": _link("recEmpTA"),
				"4M_Year-Month": "2026-11",
				F.PAY_LS_LINK[F.PAY_SPLIT]: _link("recHistTA2"),
				"2M_LS mới": True,
				"4F_TL-Tổng lương 1 (chưa thưởng)": _money(),
			},
		},
		{
			"record_id": "recSplitTA1126a",
			"fields": {
				"NV-ID": _link("recEmpTA"),
				"4M_Year-Month": "2026-11",
				F.PAY_LS_LINK[F.PAY_SPLIT]: _link("recHistTA1"),
				"4F_TL-Tổng lương 1 (chưa thưởng)": _money(),
			},
		},
	],
}


def write_pay_dump(
	folder: Path, tables: dict | None = None, dumped_at: str = DUMPED_AT, ignored_fields: dict | None = None
) -> Path:
	"""Write the pay dump (or `tables`) as `scripts/dump_lark_hrm.py --pay` does and return the folder."""
	folder.mkdir(parents=True, exist_ok=True)
	written = tables or TABLES
	for table_id, records in written.items():
		(folder / f"{table_id}.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
	meta = {
		"dumped_at": dumped_at,
		"allow_list_version": F.PAY_VERSION,
		"pay": True,
		"tables": list(F.PAY_FIELDS),
		"records": {table_id: len(records) for table_id, records in written.items()},
		"ignored_fields": ignored_fields or {},
	}
	(folder / "_meta.json").write_text(json.dumps(meta), encoding="utf-8")
	return folder
