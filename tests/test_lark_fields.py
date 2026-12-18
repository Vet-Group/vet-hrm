import unicodedata

from vet_hrm import lark_fields as F

# What the dump may read, frozen: a change to the allow-list must change this snapshot in the same commit, so a
# reviewer sees every field added.
SNAPSHOT = {
	"tbldkNcY0J8nSI5K": (
		"Phòng ban",
		"Công ty",
	),
	"tblgNBVSQCa3vGnv": (
		"1M_STT",
		"2M_NV-ID (manual)",
		"2M_CN-Họ và tên 2 (manual)",
		"4M_Danh xưng",
		"4L_CN-Giới tính",
		"4M_Ngày sinh",
		"4M_CN-Email cá nhân",
		"4M_CN-Email công ty",
		"4M_Số điện thoại 2 (manual)",
		"4M_CN-Tình trạng hôn nhân 2 (manual)",
		"4M_Phòng ban (NS nhập)",
		"4M_Ngày gia nhập VET (manual)",
		"4M_Tình trạng LV hiện tại",
		"4M_NV-Ngày nghỉ việc",
	),
	"tbluzjGsMqjqIsyw": (
		"NV-ID",
		"4M_Ngày áp dụng",
		"4M_LS-Phòng ban",
		"4M_LS-Chức danh",
		"4M_LS-Công ty",
		"4M_LS Chi nhánh",
		"4M_LS-Giai đoạn",
		"4M_Tình trạng hôn nhân 1 (mới)",
		"2M_NPT-Số người 2 (manual))",
		"2M_HĐLĐ Ngày ký (manual)",
	),
	"tblAnykvWCk2aop4": (
		"NV-ID",
		"4M_Tên NPT",
		"4M_Vai trò của NPT với NS",
		"4M_BHXH-Năm sinh",
		"4M_Mã số thuế TNCN",
		"4M_NPT-Ngày báo tăng",
	),
	"tblkFDZA6Zmgdk6d": (
		"LS-ID",
		"1M_STT",
		"4M_HĐ-Loại HĐ",
		"2M_ Ngày ban hành",
		"4M_VB Ngày bắt đầu",
		"4M_VB Ngày kết thúc",
	),
	"tblCLEpR7LGK94Ny": (
		"Ngày Dương lịch bắt đầu",
		"Ngày Dương lịch kết thúc",
		"Tên ngày lễ",
		"Ngày Âm lịch",
		"Year",
	),
	"tblg9Ri1ccgvqsrv": (
		"NV-ID",
		"1F_Thời gian tạo",
		"2M_Nghỉ phép (Cộng thêm)",
		"2M_Ngày phép đã dùng thêm 2 (manual)",
		"1F_Số phép từ đầu năm 3 (final)",
		"1F_2. Thâm niên trên 5 năm",
	),
	# --- requests carry-over (begin) ---
	"tblUTFSk5wyqm8AJ": (
		"4M_Request No",
		"4L_NV-ID",
		"4M_Loại đơn từ",
		"4M_Ca làm việc",
		"4M_Ngày bắt đầu",
		"4M_Ngày kết thúc",
		"4M_Sử dụng phép năm",
		"2M_Status",
		"2M_Công được tính 2 (manual)",
		"4F_Công công tác CN (manual)",
	),
	# --- requests carry-over (end) ---
}


def test_no_excluded_field_is_allow_listed():
	for table_id, excluded in F.EXCLUDED.items():
		assert not set(excluded) & set(F.ALLOW.get(table_id, ())), table_id


def test_no_money_salary_or_bank_field_in_any_table():
	for table_id, names in F.ALLOW.items():
		for name in set(names) - set(F.MONEY_WORD_EXCEPTIONS.get(table_id, ())):
			folded = unicodedata.normalize("NFC", name).casefold()
			assert not [word for word in F.MONEY_WORDS if word in folded], name


def test_every_money_word_exception_is_allow_listed():
	for table_id, names in F.MONEY_WORD_EXCEPTIONS.items():
		assert set(names) <= set(F.ALLOW[table_id]), table_id


def test_the_allow_list_matches_its_snapshot():
	assert F.ALLOW == SNAPSHOT


def test_every_table_is_a_lark_table_id():
	assert all(table_id.startswith("tbl") and len(table_id) == 16 for table_id in F.ALLOW)
	assert set(F.EXCLUDED) <= set(F.ALLOW)
