"""The Lark Base HRM fields the profile import may read: an allow-list per table, never a block-list.

Pure data, no frappe: `scripts/dump_lark_hrm.py` keeps only these fields when it dumps the Base, and the import drops
any other field it finds in a dump. So a salary column added to the Base later never reaches ERP. The mapping and the
reasons are in `plans/261218-1307-hrm-lark-to-erp/phase-1-field-map.md` of the erp repository.

Raise `VERSION` whenever `ALLOW` changes: the import refuses a dump made with another version.
"""

VERSION = 5

DEPARTMENTS = "tbldkNcY0J8nSI5K"  # 53. Trung tâm - Phòng ban
EMPLOYEES = "tblgNBVSQCa3vGnv"  # 20. Danh sách nhân sự
HISTORY = "tbluzjGsMqjqIsyw"  # 21. Lịch sử thay đổi TT NS (non-money columns only)
DEPENDANTS = "tblAnykvWCk2aop4"  # 22. Người phụ thuộc của NS
CONTRACTS = "tblkFDZA6Zmgdk6d"  # 23. Văn bản - HĐLĐ
HOLIDAYS = "tblCLEpR7LGK94Ny"  # 2.2 Lễ Tết
LEAVE = "tblg9Ri1ccgvqsrv"  # 26. Phép năm nhân sự
USERS = "tbl3sAQeONUtWV2Y"  # 19. User Lark-MSNV (1-n)
STAGES = "tblpONxYGDQKKYSw"  # 1.5 Giai đoạn

ALLOW: dict[str, tuple[str, ...]] = {
	# Rows are (department, title) pairs; `Người duyệt` is the Lark user who approves that title's leave.
	DEPARTMENTS: ("Phòng ban", "Công ty", "Chức danh", "Chức vụ", "Người duyệt"),
	EMPLOYEES: (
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
	HISTORY: (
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
	DEPENDANTS: (
		"NV-ID",
		"4M_Tên NPT",
		"4M_Vai trò của NPT với NS",
		"4M_BHXH-Năm sinh",
		"4M_Mã số thuế TNCN",
		"4M_NPT-Ngày báo tăng",
	),
	CONTRACTS: (
		"LS-ID",
		"1M_STT",
		"4M_HĐ-Loại HĐ",
		"2M_ Ngày ban hành",
		"4M_VB Ngày bắt đầu",
		"4M_VB Ngày kết thúc",
		"4M_Loại tài liệu",
	),
	HOLIDAYS: (
		"Ngày Dương lịch bắt đầu",
		"Ngày Dương lịch kết thúc",
		"Tên ngày lễ",
		"Ngày Âm lịch",
		"Year",
	),
	LEAVE: (
		"NV-ID",
		"1F_Thời gian tạo",
		"2M_Nghỉ phép (Cộng thêm)",
		"2M_Ngày phép đã dùng thêm 2 (manual)",
		# The days used: HR's own entries (above) and the automatic ones (approved leave and quarter days), whose sum is
		# the final cell.
		"4F_Ngày phép đã dùng 1 (auto)",
		"4F_Ngày phép đã dùng 3 (final)",
		# Lark's own accrual (the 14-day and 14-workday rules), which the allocation takes.
		"1F_Số phép từ đầu năm 3 (final)",
		"1F_2. Thâm niên trên 5 năm",
		# The closing balance the next year opens with (`leave_opening`): the 26.W1 archive, else the live balance.
		"1M_Phép tồn cũ 1 (Lưu trữ)",
		"4F_Phép4 Số phép tồn",
	),
	USERS: ("NV-ID", "2M_User Lark"),
	STAGES: (
		"21. Giai đoạn",
		"21. Mã giai đoạn",
		"Chính thức =1",
		"Tính điểm giai đoạn",
		"21. NGT-Ngày giảm trừ Công chuẩn",
	),
}

# Salary, allowance, bank and payout fields of the field map's "Excluded" section, and the personal fields the owner left
# in Lark (ethnicity; the ID-card image and the photo, which would land in foreign file storage): never in ALLOW (a test
# checks it).
EXCLUDED: dict[str, tuple[str, ...]] = {
	EMPLOYEES: (
		"4M_CN-Dân tộc",
		"4M_CN-Hình CCCD",
		"4M_CN-Hình cá nhân file",
		"2M_Mức lương thử việc",
		"2M_Mức lương thử việc (1)",
		"4L_TTL0-Lương gross hiện tại",
		"4L_TTL1-Lương cơ bản",
		"4L_TTL2-Phụ cấp nuôi con nhỏ",
		"4L_TTL3-Phụ cấp khác",
		"4L_TTL3-Phụ cấp ăn trưa",
		"4L_TTL4-Phụ cấp trách nhiệm",
		"4L_TTL5-Lương hiệu suất",
		"4L_PCK-Phụ cấp nhà ở",
		"2L_TL-ID (SL)",
		"4M_CN-Số tài khoản",
		"4A_Link QR Số tài khoản",
		"4M_Ảnh QR CK",
		"1L_Bank Code",
		"4F_Tên chủ tài khoản (VIETQR Link)",
		"4M_CN-Ngân hàng",
	),
	HISTORY: (
		"4M_TN0-Lương gross hiện tại",
		"4M_TN1-Lương cơ bản",
		"4M_TN2-Phụ cấp ăn trưa",
		"4M_TN3-Phụ cấp nuôi con nhỏ",
		"4M_TN5-Lương hiệu suất",
		"4M_TN6-Phụ cấp nhà ở",
		"4M_PCK-Phụ cấp khác",
		"4F_PC4-Phụ cấp trách nhiệm 1 (auto)",
		"4F_TN5-Lương hiệu suất 1 (chưa dùng)",
		"4M_Miễn đoàn phí",
		"4M_Full công",
		"4M_Lý do thay đổi",
	),
	LEAVE: ("Đơn giá", "4F_Tính tiền hoàn phép"),
	CONTRACTS: ("4M_Tập tin đính kèm",),
}

# --- requests carry-over: table 37, no money column and no reason (begin) ---
REQUESTS = "tblUTFSk5wyqm8AJ"  # 37. Approval ALL - Tổng hợp ĐƠN TỪ
ALLOW[REQUESTS] = (
	"4M_Request No",
	"4L_NV-ID",
	"4M_Loại đơn từ",
	"4M_Ca làm việc",
	"4M_Ngày bắt đầu",
	"4M_Ngày kết thúc",
	"4M_Sử dụng phép năm",
	"2M_Status",
	# HR's own workday credits of the Base: the whole request, and the Sundays of a business trip.
	"2M_Công được tính 2 (manual)",
	"4F_Công công tác CN (manual)",
)
EXCLUDED[REQUESTS] = (
	"4F_Lương tăng ca",
	"4F_Lương công tác CN",
	"4L_TTL-Lương gross (LS cũ)",
	"4L_TTL-Lương gross (LS mới)",
)
# --- requests carry-over (end) ---

# --- attendance 2026 (begin) ---
ATTENDANCE = "tbltibnVoxnSPTQR"  # 35. Chấm công chi tiết (the punches; the Base keeps 2026-09 on)
WORKDAYS = "tbls4r6jwuIDZnei"  # 39.3 TH Công Được Tính (one row per employee and month)
# No position, photo or note: the Base's own verdict (valid place, distance, no-credit tick) is what ERP keeps. The
# employee is the Base's own attribution (`1F_NV-ID`), the Lark user only a fallback when that cell is empty.
ALLOW[ATTENDANCE] = (
	"Check-ID",
	"4M_Date - Ngày giờ tạo",
	"1F_NV-ID",
	"1F_User Lark 1 (auto)",
	"4F_Check - IN - OUT",
	"1F_Đúng vị trí = 1",
	"1F_VT-Khoảng cách (m)",
	"4M_Không tính công",
)
ALLOW[WORKDAYS] = (
	"NV-ID",
	"4M_Year-Month",
	"4F_Toàn bộ công được tính",
	"4L_Lễ tết 1 (auto)",
)
# --- attendance 2026 (end) ---

# Words of a money, salary or bank field name: no allow-listed field of any table may hold one, the names of
# MONEY_WORD_EXCEPTIONS aside.
MONEY_WORDS = (
	"lương",
	"thưởng",
	"phụ cấp",
	"tiền",
	"ngân hàng",
	"stk",
	"tài khoản",
	"qr",
	"mức",
	"đơn giá",
	"thu nhập",
	"trợ cấp",
	"gross",
	"net",
	"phí",
	"thuế",
)
# Allow-listed names a money word hits that are not money: the dependant's personal tax id (a person's number, not an
# amount).
MONEY_WORD_EXCEPTIONS = {DEPENDANTS: ("4M_Mã số thuế TNCN",)}

# --- pay import: the pay allow-list, read only by `scripts/dump_lark_hrm.py --pay` (begin) ---
# What the pay dump may read, per table, beside `ALLOW` and never inside it: a table of both lists (20 and 21) is read in
# two dumps and joined by record id at import, so no field belongs to both (a test checks it). Names come from the Base
# audit and design of the pay import; a name Lark does not know is reported by the dump (`ignored_fields`) and fails it.
# Left out on purpose: the performance salary of table 21 (unused), the OT piece rates, the exchange rates and the
# amounts of tables 37, 37.5 and 38.
PAY_VERSION = 1

BANKS = (
	"tbldXIblVHzESIyr"  # 3.1 Bank Code VietQR (not secret, read with the pay dump for its own import step)
)
PAY_MONTH = "tblOkRuzECAF45bi"  # 40. Tiền Lương Tháng
PAY_EXTRAS = "tblSgGEkbo3g8Pu7"  # 41. Tổng Thu nhập + Thuế
PAY_SPLIT = "tbl50zamYl9NEGYR"  # 39.5 LS-ID Binding Table (a month split between an old and a new salary row)

PAY_KEYS = ("NV-ID", "4M_Year-Month")
# The salary row (table 21) a month was paid by: a link cell, kept as the Lark key of that row.
PAY_LS_LINK = {PAY_MONTH: "LS-ID 2 (manual)", PAY_SPLIT: "LS-ID"}
# Table 21 columns of one Salary Structure Assignment: (field name, SSA field).
SALARY_COLUMNS = (
	("4M_TN0-Lương gross hiện tại", "base"),
	("4M_TN1-Lương cơ bản", "custom_vn_si_base"),
	("4M_TN2-Phụ cấp ăn trưa", "custom_vn_lunch"),
	("4M_TN3-Phụ cấp nuôi con nhỏ", "custom_vn_childcare"),
	("4M_TN6-Phụ cấp nhà ở", "custom_vn_housing"),
	("4M_PCK-Phụ cấp khác", "custom_vn_other_allowance"),
	("4F_PC4-Phụ cấp trách nhiệm 1 (auto)", "custom_vn_responsibility"),
)
FULL_CONG, UNION_EXEMPT = "4M_Full công", "4M_Miễn đoàn phí"
BANK_ACCOUNT, BANK_NAME, BANK_HOLDER = (
	"4M_CN-Số tài khoản",
	"4M_CN-Ngân hàng",
	"4F_Tên chủ tài khoản (VIETQR Link)",
)
BANK_CODE, BANK_ENGLISH_NAME, BANK_KIND = "Bank Code (VietQR)", "English Bank Name", "Bank/Paygate"
VN_BANK = "VN Bank"
# The lines of a month's pay (every Base column kept as a final value), by table. A cell that is a number or a tick
# becomes a line; a cell of MARKERS that holds any text is a tick.
PAYSLIP_LINES: dict[str, tuple[str, ...]] = {
	PAY_MONTH: (
		"4F_LTT2-Lương gross (B40)",
		"4F_LTT1-Lương cơ bản thực tế",
		"1F_LTT5-Lương hiệu suất (B40)",
		"4F_LTT2-PC Ăn trưa 3 (Final)",
		"4F_LTT3-Nuôi con nhỏ 3 (Final)",
		"4F_LTT4-Trách nhiệm 3 (Final)",
		"4F_LTT6-Nhà ở",
		"4F_MT2-Phụ cấp khác",
		"4F_LTT7-Lương OT 3 (Final)",
		"4L_LTT8-Lương công tác (Chủ nhật)",
		"4F_MT1-Ăn giữa ca",
		"4L_TL-Tổng lương 1 (chưa thưởng)(Final)",
		"1L_ TL 1.1-Tổng lương (chưa thưởng)(B39.5)",
		"4M_CK2-Hoàn phép năm/thanh toán lương phát sinh/trợ cấp điều chuyển",
		"4L_TL-Tổng lương 2.5 (sau hoàn phép) (Final)",
		"4F_Công 6-Công tính lương cho NS",
		"2F_BH2-Phân nhóm đóng BHXH",
		# The hand-set cells and freezes of the month.
		"4M_TTL-Lương gross hiện tại 1 (manual)",
		"4M_LTT2-PC Ăn trưa 2 (manual)",
		"4M_LTT3-Nuôi con nhỏ 2 (manual)",
		"4M_LTT4-Trách nhiệm 2 (manual)",
		"4M_LTT7-Lương OT 2 (manual)",
		"2M_BHXH (manual)",
		"2M_BHTN",
		"2M_TL 2.4 -Tổng lương (sau hoàn phép) (manual)",
		"2M_Công 6-Công tính lương cho NS (paste)",
		"2F_HR Chốt",
	),
	PAY_EXTRAS: (
		"4M_CK1.1-Thưởng doanh thu tháng",
		"4M_CK1.2-Thưởng doanh thu mốc",
		"4F_CK1.3 - Công tác chủ nhật",
		"4M_CK1.4 - Truy lĩnh",
		"4M_CK1.5 - Thưởng khác",
		"4M_CK1.6 - Thưởng KPI",
		"4M_CK1.7 - Thưởng 7",
		"4M_CK3-Thưởng hiệu suất",
		"4F_CK1.10-Tổng thưởng tháng",
		"4F_TL-Tổng lương 3 (sau Cộng khác)",
		"4F_TL-Tổng lương 3 (sau Cộng khác) - Paste",
		"4M_TRỪ-Ứng lương/thưởng",
		"4M_Truy thu (nếu có)",
		"4F_BH3-Mức đóng BHXH",
		"4F_NLĐ4-TỔNG (10.5%)",
		"4F_CĐ2-Đoàn phí (1%)",
		"4F_Thuế 7-Số tiền chịu thuế",
		"4F_ TRỪ-Tổng các khoản trừ",
		"1F_THỰC NHẬN 1 (auto)",
		"2M_Thực nhận 2 (manual)",
		"4F_THỰC NHẬN 3 (final)",
		"4M_Chuyển khoản lương",
		"4M_Thực nhận còn lại",
		"2M_Không tính Thuế",
		"2M_Cam kết 08",
		"4M_Nhân viên Xác nhận",
		"2M_HR Chốt",
	),
	PAY_SPLIT: (
		"2M_LS mới",
		"1F_Tổng chấm công + Đơn từ 1 (auto)",
		"4F_CTL-Công tính lương cho NS",
		"4F_LTT1-Lương gross thực tế",
		"4F_LTT2-Ăn trưa",
		"4F_TL-Tổng lương 1 (chưa thưởng)",
	),
}
PAY_MARKERS = ("2F_BH2-Phân nhóm đóng BHXH",)
# The label of each table on a payslip line.
PAYSLIP_SOURCE = {PAY_MONTH: "40", PAY_EXTRAS: "41", PAY_SPLIT: "39.5"}

PAY_FIELDS: dict[str, tuple[str, ...]] = {
	EMPLOYEES: (BANK_NAME, BANK_ACCOUNT, BANK_HOLDER),
	HISTORY: (*(name for name, _ in SALARY_COLUMNS), FULL_CONG, UNION_EXEMPT),
	BANKS: (BANK_CODE, "Bank Name", BANK_ENGLISH_NAME, BANK_KIND),
	**{
		table_id: (*PAY_KEYS, *([PAY_LS_LINK[table_id]] if table_id in PAY_LS_LINK else []), *lines)
		for table_id, lines in PAYSLIP_LINES.items()
	},
}
# --- pay import (end) ---
