"""How a person reads a Lark payslip line: the readable Vietnamese label and the unit of each column of the Base.

Pure data and functions, no Frappe. The lines of a `VET Lark Payslip` carry the Base's own column ids (`lark_fields.PAYSLIP_LINES`);
`tests/test_payslip_labels.py` fails when a column has no label here.
"""

import re
from collections import Counter

VND, DAYS, FLAG, NUMBER = "vnd", "day", "flag", "number"
UNITS = (VND, DAYS, FLAG, NUMBER)

# The title of each source table of a payslip line (`lark_fields.PAYSLIP_SOURCE`), in the order a person reads them.
SOURCE_TITLES = {
	"40": "Lương tháng",
	"41": "Thu nhập, khấu trừ và thực nhận",
	"39.5": "Tháng đổi dòng lương",
}

# The line that is the take-home pay of the month: (source, column).
PAID = ("41", "4F_THỰC NHẬN 3 (final)")

# Column id of the Base -> (label or None, unit). A column id is unique across the three tables.
LINES = {
	# 40. Tiền Lương Tháng
	"4F_LTT2-Lương gross (B40)": ("Lương gross", VND),
	"4F_LTT1-Lương cơ bản thực tế": ("Lương cơ bản thực tế", VND),
	"1F_LTT5-Lương hiệu suất (B40)": ("Lương hiệu suất", VND),
	"4F_LTT2-PC Ăn trưa 3 (Final)": ("Phụ cấp ăn trưa", VND),
	"4F_LTT3-Nuôi con nhỏ 3 (Final)": ("Phụ cấp nuôi con nhỏ", VND),
	"4F_LTT4-Trách nhiệm 3 (Final)": ("Phụ cấp trách nhiệm", VND),
	"4F_LTT6-Nhà ở": ("Phụ cấp nhà ở", VND),
	"4F_MT2-Phụ cấp khác": ("Phụ cấp khác", VND),
	"4F_LTT7-Lương OT 3 (Final)": ("Lương tăng ca", VND),
	"4L_LTT8-Lương công tác (Chủ nhật)": ("Lương công tác Chủ nhật", VND),
	"4F_MT1-Ăn giữa ca": ("Ăn giữa ca", VND),
	"4L_TL-Tổng lương 1 (chưa thưởng)(Final)": ("Tổng lương chưa thưởng", VND),
	"1L_ TL 1.1-Tổng lương (chưa thưởng)(B39.5)": ("Tổng lương chưa thưởng (bảng đổi dòng lương)", VND),
	"4M_CK2-Hoàn phép năm/thanh toán lương phát sinh/trợ cấp điều chuyển": (
		"Hoàn phép năm, lương phát sinh, trợ cấp điều chuyển",
		VND,
	),
	"4L_TL-Tổng lương 2.5 (sau hoàn phép) (Final)": ("Tổng lương sau hoàn phép", VND),
	"4F_Công 6-Công tính lương cho NS": ("Công tính lương", DAYS),
	"2F_BH2-Phân nhóm đóng BHXH": ("Thuộc nhóm đóng BHXH", FLAG),
	# The hand-set cells and freezes of the month. A label of None is a working cell of HR (a manual, pasted or
	# automatic twin of a line that is shown once, a freeze): staff never see it.
	"4M_TTL-Lương gross hiện tại 1 (manual)": (None, VND),
	"4M_LTT2-PC Ăn trưa 2 (manual)": (None, VND),
	"4M_LTT3-Nuôi con nhỏ 2 (manual)": (None, VND),
	"4M_LTT4-Trách nhiệm 2 (manual)": (None, VND),
	"4M_LTT7-Lương OT 2 (manual)": (None, VND),
	"2M_BHXH (manual)": ("BHXH", NUMBER),
	"2M_BHTN": ("BHTN", NUMBER),
	"2M_TL 2.4 -Tổng lương (sau hoàn phép) (manual)": (None, VND),
	"2M_Công 6-Công tính lương cho NS (paste)": (None, DAYS),
	"2F_HR Chốt": (None, FLAG),
	# 41. Tổng Thu nhập + Thuế
	"4M_CK1.1-Thưởng doanh thu tháng": ("Thưởng doanh thu tháng", VND),
	"4M_CK1.2-Thưởng doanh thu mốc": ("Thưởng doanh thu theo mốc", VND),
	"4F_CK1.3 - Công tác chủ nhật": ("Công tác Chủ nhật", VND),
	"4M_CK1.4 - Truy lĩnh": ("Truy lĩnh", VND),
	"4M_CK1.5 - Thưởng khác": ("Thưởng khác", VND),
	"4M_CK1.6 - Thưởng KPI": ("Thưởng KPI", VND),
	"4M_CK1.7 - Thưởng 7": ("Thưởng 7", VND),
	"4M_CK3-Thưởng hiệu suất": ("Thưởng hiệu suất", VND),
	"4F_CK1.10-Tổng thưởng tháng": ("Tổng thưởng tháng", VND),
	"4F_TL-Tổng lương 3 (sau Cộng khác)": ("Tổng lương (sau cộng khác)", VND),
	"4F_TL-Tổng lương 3 (sau Cộng khác) - Paste": (None, VND),
	"4M_TRỪ-Ứng lương/thưởng": ("Trừ ứng lương, thưởng", VND),
	"4M_Truy thu (nếu có)": ("Truy thu", VND),
	"4F_BH3-Mức đóng BHXH": ("Mức đóng BHXH", VND),
	"4F_NLĐ4-TỔNG (10.5%)": ("Bảo hiểm người lao động (10,5%)", VND),
	"4F_CĐ2-Đoàn phí (1%)": ("Đoàn phí (1%)", VND),
	"4F_Thuế 7-Số tiền chịu thuế": ("Số tiền chịu thuế", VND),
	"4F_ TRỪ-Tổng các khoản trừ": ("Tổng các khoản trừ", VND),
	"1F_THỰC NHẬN 1 (auto)": (None, VND),
	"2M_Thực nhận 2 (manual)": (None, VND),
	PAID[1]: ("Thực nhận", VND),
	"4M_Chuyển khoản lương": ("Chuyển khoản lương", VND),
	"4M_Thực nhận còn lại": ("Thực nhận còn lại", VND),
	"2M_Không tính Thuế": ("Không tính thuế", FLAG),
	"2M_Cam kết 08": ("Cam kết 08", FLAG),
	"4M_Nhân viên Xác nhận": ("Nhân viên đã xác nhận", FLAG),
	"2M_HR Chốt": (None, FLAG),
	# 39.5 LS-ID Binding Table
	"2M_LS mới": (None, FLAG),
	"1F_Tổng chấm công + Đơn từ 1 (auto)": ("Tổng công chấm và đơn từ", DAYS),
	"4F_CTL-Công tính lương cho NS": ("Công tính lương", DAYS),
	"4F_LTT1-Lương gross thực tế": ("Lương gross thực tế", VND),
	"4F_LTT2-Ăn trưa": ("Phụ cấp ăn trưa", VND),
	"4F_TL-Tổng lương 1 (chưa thưởng)": ("Tổng lương chưa thưởng", VND),
}
# The salary components of ERP's slip (`setup.SALARY_COMPONENTS`, named without accents) -> the label a person reads.
# `vet_hrm/tests/test_self_2026.py` fails when a component has no label here.
COMPONENTS = {
	"Luong theo cong": "Lương theo công",
	"Phu cap an trua": "Phụ cấp ăn trưa",
	"Phu cap nuoi con nho": "Phụ cấp nuôi con nhỏ",
	"Phu cap trach nhiem": "Phụ cấp trách nhiệm",
	"Phu cap nha o": "Phụ cấp nhà ở",
	"Phu cap khac": "Phụ cấp khác",
	"Tang ca": "Tăng ca (miễn thuế)",
	"Tang ca vuot gioi han": "Tăng ca (chịu thuế)",
	"Tang ca thiet ke": "Tăng ca thiết kế",
	"Cong tac chu nhat": "Công tác Chủ nhật",
	# `netChange` of the screen drops this ending: the two parts of a month with a raise are one line there.
	"Luong theo cong LS cu": "Lương theo công (mức lương cũ)",
	"Phu cap an trua LS cu": "Phụ cấp ăn trưa (mức lương cũ)",
	"Hoan phep va phat sinh": "Hoàn phép năm và phát sinh",
	"Thuong doanh thu thang": "Thưởng doanh thu tháng",
	"Thuong doanh thu moc": "Thưởng doanh thu theo mốc",
	"Truy linh": "Truy lĩnh",
	"Thuong khac": "Thưởng khác",
	"Thuong KPI": "Thưởng KPI",
	"Thuong 7": "Thưởng 7",
	"Thuong hieu suat": "Thưởng hiệu suất",
	"BHXH NLD": "BHXH người lao động",
	"BHYT NLD": "BHYT người lao động",
	"BHTN NLD": "BHTN người lao động",
	"Thu nhap tinh thue": "Thu nhập tính thuế",
	"Thue TNCN": "Thuế TNCN",
	"Thue TNCN 10%": "Thuế TNCN 10%",
	"Tam ung luong": "Tạm ứng lương",
	"Tam ung thuong": "Tạm ứng thưởng",
	"Truy thu": "Truy thu",
	"BHXH DN": "BHXH công ty đóng",
	"BHTNLD DN": "Bảo hiểm tai nạn lao động công ty đóng",
	"BHYT DN": "BHYT công ty đóng",
	"BHTN DN": "BHTN công ty đóng",
	"KPCD DN": "Kinh phí công đoàn công ty đóng",
}
_ORDER = {column: index for index, column in enumerate(LINES)}
_PART = re.compile(r"^(?P<table>[\d.]+)(?:#(?P<part>\d+))?$")


def sections(lines: list[dict]) -> list[dict]:
	"""A payslip's `{source, line, value}` rows as the sections a person reads, each with `{label, unit, value}` rows.

	Sections follow `SOURCE_TITLES` (the old and new salary row of a split month are "phần 1" and "phần 2"), rows follow
	the order of the Base's columns. A source that is not a known table, a column without a label, an internal cell and a
	value that is not a number are skipped, so a malformed row or a column the Base gained shows nothing."""
	grouped: dict[tuple[str, int], list[dict]] = {}
	for row in lines:
		match = _PART.match(str(row.get("source") or ""))
		if not match or match["table"] not in SOURCE_TITLES:
			continue
		label, unit = LINES.get(
			row["line"], (None, None)
		)  # a column the Base gained since: HR labels it first
		if label is None or isinstance(row["value"], bool) or not isinstance(row["value"], (int, float)):
			continue  # internal, unlabelled, or a cell that holds a marker text, not an amount
		key = (match["table"], int(match["part"] or 0))
		grouped.setdefault(key, []).append(
			{
				"label": label,
				"unit": unit,
				"value": row["value"],
				"_order": _ORDER.get(row["line"], len(_ORDER)),
			}
		)
	order = list(SOURCE_TITLES)
	parts = Counter(table for table, part in grouped if part)
	out = []
	for (table, part), rows in sorted(
		grouped.items(), key=lambda item: (order.index(item[0][0]), item[0][1])
	):
		title = SOURCE_TITLES[table] + (f" (phần {part})" if part and parts[table] > 1 else "")
		rows.sort(key=lambda row: row["_order"])
		out.append(
			{"title": title, "lines": [{k: v for k, v in row.items() if k != "_order"} for row in rows]}
		)
	return out


def paid(lines: list[dict]) -> float | None:
	"""The take-home pay of the month, or None when the payslip has no such line."""
	for row in lines:
		if (str(row.get("source") or ""), row.get("line")) == PAID:
			return row["value"]
	return None
