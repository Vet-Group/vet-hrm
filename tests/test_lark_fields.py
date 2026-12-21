import unicodedata

from vet_hrm import lark_fields as F

# What the dump may read, frozen: a change to the allow-list must change this snapshot in the same commit, so a
# reviewer sees every field added.
SNAPSHOT = {
	"tbldkNcY0J8nSI5K": (
		"Phòng ban",
		"Công ty",
		"Chức danh",
		"Chức vụ",
		"Người duyệt",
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
		"4M_CN-Số CCCD/Mã định danh",
		"4M_CN-Ngày cấp",
		"4M_CN-Nơi cấp",
		"4M_Số điện thoại liên hệ khẩn cấp",
		"4M_CN-Địa chỉ thường trú",
		"4M_CN-Địa chỉ tạm trú",
		"4M_CN-Tỉnh Thành Nơi sinh/ Quê quán",
		"4M_CN-Phường Xã Quê quán",
		"4M_CN-Trình độ",
		"4M_CN-Trường Đại học",
		"4M_CN-Chuyên ngành",
		"4M_CN-Bằng cấp - chứng chỉ khác (nếu có)",
		"Công việc đã làm và vị trí đảm nhận trước khi vào VET",
		"2M_TV-Bắt đầu thử việc (manual)",
		"2M_TV-Kết thúc thử việc (manual)",
		"4M_NV-Ngày nộp đơn xin nghỉ",
		"4M_NV-Lý do nghỉ việc",
		"NV-ID Người nhận bàn giao",
		"4M_BHXH-Số sổ BHXH",
		"4M_BHXH-Nơi đăng ký khám chữa bệnh",
		"2M_BHXH-Đã báo tăng",
		"2M_BHXH-Ngày báo giảm",
		"2M_BHXH-Lý do báo giảm",
	),
	"tbluzjGsMqjqIsyw": (
		"NV-ID",
		"4M_Ngày áp dụng",
		"4M_LS-Phòng ban",
		"4M_LS-Chức danh",
		"4M_LS-Chức vụ",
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
		"4M_Loại tài liệu",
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
		"4F_Ngày phép đã dùng 1 (auto)",
		"4F_Ngày phép đã dùng 3 (final)",
		"1F_Số phép từ đầu năm 3 (final)",
		"1F_2. Thâm niên trên 5 năm",
		"1M_Phép tồn cũ 1 (Lưu trữ)",
		"4F_Phép4 Số phép tồn",
	),
	"tbl3sAQeONUtWV2Y": (
		"NV-ID",
		"2M_User Lark",
	),
	"tblpONxYGDQKKYSw": (
		"21. Giai đoạn",
		"21. Mã giai đoạn",
		"Chính thức =1",
		"Tính điểm giai đoạn",
		"21. NGT-Ngày giảm trừ Công chuẩn",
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
	# --- attendance 2026 (begin) ---
	"tbltibnVoxnSPTQR": (
		"Check-ID",
		"4M_Date - Ngày giờ tạo",
		"1F_NV-ID",
		"1F_User Lark 1 (auto)",
		"4F_Check - IN - OUT",
		"1F_Đúng vị trí = 1",
		"1F_VT-Khoảng cách (m)",
		"4M_Không tính công",
	),
	"tbls4r6jwuIDZnei": (
		"NV-ID",
		"4M_Year-Month",
		"4F_Toàn bộ công được tính",
		"4L_Lễ tết 1 (auto)",
	),
	# --- attendance 2026 (end) ---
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


def test_the_pay_allow_list_and_the_profile_allow_list_share_no_field_of_a_table():
	for table_id, names in F.PAY_FIELDS.items():
		assert not set(names) & set(F.ALLOW.get(table_id, ())), table_id


def test_a_pay_field_of_a_table_both_dumps_read_was_excluded_from_the_profile_dump():
	for table_id in set(F.PAY_FIELDS) & set(F.ALLOW):
		assert set(F.PAY_FIELDS[table_id]) <= set(F.EXCLUDED[table_id]), table_id


def test_the_pay_allow_list_is_well_formed():
	assert all(table_id.startswith("tbl") and len(table_id) == 16 for table_id in F.PAY_FIELDS)
	for table_id, names in F.PAY_FIELDS.items():
		assert len(names) == len(set(names)), table_id
	# Every month table is keyed by employee and month, and every line is listed once.
	for table_id, lines in F.PAYSLIP_LINES.items():
		assert set(F.PAY_KEYS) <= set(F.PAY_FIELDS[table_id]), table_id
		assert set(lines) <= set(F.PAY_FIELDS[table_id]), table_id
		assert not set(lines) & set(F.PAY_KEYS), table_id
	assert set(F.PAYSLIP_SOURCE) == set(F.PAYSLIP_LINES)
	assert set(F.PAY_MARKERS) <= {name for lines in F.PAYSLIP_LINES.values() for name in lines}
