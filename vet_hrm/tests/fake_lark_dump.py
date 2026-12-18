"""A made-up Lark HRM dump for the import tests: three invented employees, no real person or record.

Pure (no frappe): the pure tests under `tests/` and the bench tests both build it with `write_dump`.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

from vet_hrm import lark_fields as F

DUMPED_AT = "2026-12-18T09:00:00+07:00"
LARK_COMPANY = "VET Books"  # a company of the Base: config `company` takes it by default
UNKNOWN_COMPANY = "Lark Co Unknown"
DEPARTMENT = "Phòng Thử"
DESIGNATION = "Chuyên viên thử"
BRANCH = "Chi nhánh thử"


def _ms(day: str) -> int:
	"""Epoch milliseconds of midnight Asia/Bangkok (a Lark datetime cell of the older API)."""
	return int(datetime.fromisoformat(f"{day}T00:00:00+07:00").astimezone(UTC).timestamp() * 1000)


# The personal values of the dump: none of them may appear in an import report.
PEOPLE = (
	"Test Employee A",
	"Test Employee B",
	"Test Employee C",
	"Test Dependant A1",
	"test.a@example.test",
	"test.b@example.test",
	"0000000001",
	"0000000002",
	"TAXFAKE0001",
)

TABLES = {
	F.DEPARTMENTS: [
		{"record_id": "recDeptT1", "fields": {"Phòng ban": DEPARTMENT, "Công ty": LARK_COMPANY}},
		{"record_id": "recDeptT2", "fields": {"Phòng ban": DEPARTMENT, "Công ty": LARK_COMPANY}},
		{"record_id": "recDeptT3", "fields": {"Phòng ban": "Phòng Khác", "Công ty": UNKNOWN_COMPANY}},
	],
	F.EMPLOYEES: [
		{
			"record_id": "recEmpTA",
			"fields": {
				"1M_STT": 1,
				"2M_NV-ID (manual)": "NV-T001",
				"2M_CN-Họ và tên 2 (manual)": "Test Employee A",
				"4M_Danh xưng": "Chị",
				"4M_Ngày sinh": "1990-02-03",
				"4M_CN-Email cá nhân": "Test.A@Example.test ",
				"4M_Số điện thoại 2 (manual)": "0000000001",
				"4M_CN-Tình trạng hôn nhân 2 (manual)": "Đã kết hôn",
				"4M_Ngày gia nhập VET (manual)": _ms("2020-01-06"),
				"4M_Tình trạng LV hiện tại": "Đang làm việc",
				# Outside the allow-list: the import drops it on load.
				"4L_TTL1-Lương cơ bản": "not-for-erp",
			},
		},
		{
			"record_id": "recEmpTB",
			"fields": {
				"1M_STT": 2,
				"2M_NV-ID (manual)": "NV-T002",
				"2M_CN-Họ và tên 2 (manual)": "Test Employee B",
				"4M_Danh xưng": "Bác",
				"4L_CN-Giới tính": "Nam",
				"4M_Ngày sinh": "1985-07-08 00:00:00",
				"4M_CN-Email công ty": "test.b@example.test",
				"4M_Số điện thoại 2 (manual)": "0000000002",
				"4M_Tình trạng LV hiện tại": "Đã nghỉ việc",
				"4M_NV-Ngày nghỉ việc": "2026-06-30",
			},
		},
		{
			"record_id": "recEmpTC",
			"fields": {
				"1M_STT": 3,
				"2M_NV-ID (manual)": "NV-T003",
				"2M_CN-Họ và tên 2 (manual)": "Test Employee C",
				"4M_Danh xưng": "Anh",
				"4M_Tình trạng LV hiện tại": "Điều chuyển",
			},
		},
	],
	F.HISTORY: [
		{
			"record_id": "recHistTA1",
			"fields": {
				"NV-ID": [{"id": "recEmpTA"}],
				"4M_Ngày áp dụng": "2025-01-01",
				"4M_LS-Phòng ban": DEPARTMENT,
				"4M_LS-Chức danh": DESIGNATION,
				"4M_LS-Công ty": LARK_COMPANY,
				"4M_LS-Giai đoạn": "Thử việc",
				"2M_HĐLĐ Ngày ký (manual)": "2025-01-01",
			},
		},
		{
			"record_id": "recHistTA2",
			"fields": {
				"NV-ID": [{"id": "recEmpTA"}],
				"4M_Ngày áp dụng": "2025-03-01",
				"4M_LS-Phòng ban": DEPARTMENT,
				"4M_LS-Chức danh": DESIGNATION,
				"4M_LS-Công ty": LARK_COMPANY,
				"4M_LS Chi nhánh": BRANCH,
				"4M_LS-Giai đoạn": "Chính thức",
				"2M_NPT-Số người 2 (manual))": 1,
			},
		},
		{
			"record_id": "recHistTB1",
			"fields": {
				"NV-ID": ["recEmpTB"],
				"4M_Ngày áp dụng": "2024-05-01",
				"4M_LS-Phòng ban": DEPARTMENT,
				"4M_LS-Chức danh": DESIGNATION,
				"4M_LS-Công ty": LARK_COMPANY,
				"4M_LS-Giai đoạn": "Chính thức",
				"4M_Tình trạng hôn nhân 1 (mới)": "Độc thân",
				"2M_HĐLĐ Ngày ký (manual)": "2024-05-01",
			},
		},
		{
			"record_id": "recHistTC1",
			"fields": {
				"NV-ID": ["recEmpTC"],
				"4M_Ngày áp dụng": "2025-06-01",
				"4M_LS-Công ty": UNKNOWN_COMPANY,
				"2M_HĐLĐ Ngày ký (manual)": "2025-06-01",
			},
		},
	],
	F.DEPENDANTS: [
		{
			"record_id": "recDepTA1",
			"fields": {
				"NV-ID": ["recEmpTA"],
				"4M_Tên NPT": "Test Dependant A1",
				"4M_Vai trò của NPT với NS": "Con trai",
				"4M_BHXH-Năm sinh": "2015-05-05",
				"4M_Mã số thuế TNCN": "TAXFAKE0001",
				"4M_NPT-Ngày báo tăng": "2024-01-01",
			},
		},
		{"record_id": "recDepTX", "fields": {"4M_Tên NPT": "Test Dependant A1"}},
	],
	F.CONTRACTS: [
		{
			"record_id": "recConTA1",
			"fields": {
				"LS-ID": [{"id": "recHistTA1"}],
				"1M_STT": 11,
				"4M_HĐ-Loại HĐ": "Thử việc",
				"2M_ Ngày ban hành": "2024-12-30",
				"4M_VB Ngày bắt đầu": "2025-01-01",
				"4M_VB Ngày kết thúc": "2025-02-28",
			},
		},
		{
			"record_id": "recConTA2",
			"fields": {
				"LS-ID": [{"id": "recHistTA2"}],
				"1M_STT": 12,
				"4M_HĐ-Loại HĐ": "Không thời hạn",
				"4M_VB Ngày bắt đầu": "2025-03-01",
			},
		},
		{
			"record_id": "recConTB1",
			"fields": {
				"LS-ID": ["recHistTB1"],
				"1M_STT": 13,
				"4M_HĐ-Loại HĐ": "Loại không có",
				"4M_VB Ngày bắt đầu": "2024-05-01",
			},
		},
	],
	F.HOLIDAYS: [
		{
			"record_id": "recHolT1",
			"fields": {
				"Ngày Dương lịch bắt đầu": "2026-01-01",
				"Ngày Dương lịch kết thúc": "2026-01-01",
				"Tên ngày lễ": "Tết Dương lịch",
				"Year": "2026",
			},
		},
		{
			"record_id": "recHolT2",
			"fields": {
				"Ngày Dương lịch bắt đầu": "2026-12-25",
				"Ngày Dương lịch kết thúc": "2026-12-26",
				"Tên ngày lễ": "Ngày thử",
				"Ngày Âm lịch": "7/11",
				"Year": "2026",
			},
		},
		{
			"record_id": "recHolT3",
			"fields": {
				"Ngày Dương lịch bắt đầu": "2025-01-01",
				"Tên ngày lễ": "Tết Dương lịch",
				"Year": "2025",
			},
		},
	],
	F.LEAVE: [
		{
			"record_id": "recLeaveTA",
			"fields": {
				"NV-ID": ["recEmpTA"],
				"1F_Thời gian tạo": _ms("2026-01-02"),
				"2M_Nghỉ phép (Cộng thêm)": 2,
				"2M_Ngày phép đã dùng thêm 2 (manual)": 1,
				"1F_Số phép từ đầu năm 3 (final)": 12,
				"1F_2. Thâm niên trên 5 năm": 1,
			},
		},
		{
			"record_id": "recLeaveTB",
			"fields": {
				"NV-ID": ["recEmpTB"],
				"1F_Thời gian tạo": "2026-01-02 08:00:00",
				"1F_Số phép từ đầu năm 3 (final)": 6,
			},
		},
		{
			"record_id": "recLeaveTA25",
			"fields": {
				"NV-ID": ["recEmpTA"],
				"1F_Thời gian tạo": _ms("2025-01-02"),
				"2M_Nghỉ phép (Cộng thêm)": 3,
			},
		},
	],
	F.REQUESTS: [],  # requests carry-over: its rows are built in fake_requests
}


def write_dump(
	folder: Path, tables: dict | None = None, dumped_at: str = DUMPED_AT, ignored_fields: dict | None = None
) -> Path:
	"""Write the dump (or `tables`) as `scripts/dump_lark_hrm.py` does and return the folder."""
	folder.mkdir(parents=True, exist_ok=True)
	written = tables or TABLES
	for table_id, records in written.items():
		(folder / f"{table_id}.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
	meta = {
		"dumped_at": dumped_at,
		"allow_list_version": F.VERSION,
		"tables": list(F.ALLOW),
		"records": {table_id: len(records) for table_id, records in written.items()},
		"ignored_fields": ignored_fields or {},
	}
	(folder / "_meta.json").write_text(json.dumps(meta), encoding="utf-8")
	return folder
