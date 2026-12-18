"""The Lark Base HRM fields the profile import may read: an allow-list per table, never a block-list.

Pure data, no frappe: `scripts/dump_lark_hrm.py` keeps only these fields when it dumps the Base, and the import drops
any other field it finds in a dump. So a salary column added to the Base later never reaches ERP. The mapping and the
reasons are in `plans/261218-1307-hrm-lark-to-erp/phase-1-field-map.md` of the erp repository.

Raise `VERSION` whenever `ALLOW` changes: the import refuses a dump made with another version.
"""

VERSION = 2

DEPARTMENTS = "tbldkNcY0J8nSI5K"  # 53. Trung tâm - Phòng ban
EMPLOYEES = "tblgNBVSQCa3vGnv"  # 20. Danh sách nhân sự
HISTORY = "tbluzjGsMqjqIsyw"  # 21. Lịch sử thay đổi TT NS (non-money columns only)
DEPENDANTS = "tblAnykvWCk2aop4"  # 22. Người phụ thuộc của NS
CONTRACTS = "tblkFDZA6Zmgdk6d"  # 23. Văn bản - HĐLĐ
HOLIDAYS = "tblCLEpR7LGK94Ny"  # 2.2 Lễ Tết
LEAVE = "tblg9Ri1ccgvqsrv"  # 26. Phép năm nhân sự

ALLOW: dict[str, tuple[str, ...]] = {
	DEPARTMENTS: ("Phòng ban", "Công ty"),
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
	),
	HISTORY: (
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
		# Lark's own accrual, read only to count where the import's recompute differs.
		"1F_Số phép từ đầu năm 3 (final)",
		"1F_2. Thâm niên trên 5 năm",
	),
}

# Salary, allowance, bank and payout fields of the field map's "Excluded" section: never in ALLOW (a test checks it).
EXCLUDED: dict[str, tuple[str, ...]] = {
	EMPLOYEES: (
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
