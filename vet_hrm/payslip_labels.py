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

# Column id of the Base -> (label, unit). A column id is unique across the three tables.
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
	# The hand-set cells and freezes of the month.
	"4M_TTL-Lương gross hiện tại 1 (manual)": ("Lương gross (nhập tay)", VND),
	"4M_LTT2-PC Ăn trưa 2 (manual)": ("Phụ cấp ăn trưa (nhập tay)", VND),
	"4M_LTT3-Nuôi con nhỏ 2 (manual)": ("Phụ cấp nuôi con nhỏ (nhập tay)", VND),
	"4M_LTT4-Trách nhiệm 2 (manual)": ("Phụ cấp trách nhiệm (nhập tay)", VND),
	"4M_LTT7-Lương OT 2 (manual)": ("Lương tăng ca (nhập tay)", VND),
	"2M_BHXH (manual)": ("BHXH (nhập tay)", NUMBER),
	"2M_BHTN": ("BHTN", NUMBER),
	"2M_TL 2.4 -Tổng lương (sau hoàn phép) (manual)": ("Tổng lương sau hoàn phép (nhập tay)", VND),
	"2M_Công 6-Công tính lương cho NS (paste)": ("Công tính lương (số dán)", DAYS),
	"2F_HR Chốt": ("HR đã chốt", FLAG),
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
	"4F_TL-Tổng lương 3 (sau Cộng khác) - Paste": ("Tổng lương (sau cộng khác, số dán)", VND),
	"4M_TRỪ-Ứng lương/thưởng": ("Trừ ứng lương, thưởng", VND),
	"4M_Truy thu (nếu có)": ("Truy thu", VND),
	"4F_BH3-Mức đóng BHXH": ("Mức đóng BHXH", VND),
	"4F_NLĐ4-TỔNG (10.5%)": ("Bảo hiểm người lao động (10,5%)", VND),
	"4F_CĐ2-Đoàn phí (1%)": ("Đoàn phí (1%)", VND),
	"4F_Thuế 7-Số tiền chịu thuế": ("Số tiền chịu thuế", VND),
	"4F_ TRỪ-Tổng các khoản trừ": ("Tổng các khoản trừ", VND),
	"1F_THỰC NHẬN 1 (auto)": ("Thực nhận (tự động)", VND),
	"2M_Thực nhận 2 (manual)": ("Thực nhận (nhập tay)", VND),
	PAID[1]: ("Thực nhận", VND),
	"4M_Chuyển khoản lương": ("Chuyển khoản lương", VND),
	"4M_Thực nhận còn lại": ("Thực nhận còn lại", VND),
	"2M_Không tính Thuế": ("Không tính thuế", FLAG),
	"2M_Cam kết 08": ("Cam kết 08", FLAG),
	"4M_Nhân viên Xác nhận": ("Nhân viên đã xác nhận", FLAG),
	"2M_HR Chốt": ("HR đã chốt", FLAG),
	# 39.5 LS-ID Binding Table
	"2M_LS mới": ("Dòng lương mới", FLAG),
	"1F_Tổng chấm công + Đơn từ 1 (auto)": ("Tổng công chấm và đơn từ", DAYS),
	"4F_CTL-Công tính lương cho NS": ("Công tính lương", DAYS),
	"4F_LTT1-Lương gross thực tế": ("Lương gross thực tế", VND),
	"4F_LTT2-Ăn trưa": ("Phụ cấp ăn trưa", VND),
	"4F_TL-Tổng lương 1 (chưa thưởng)": ("Tổng lương chưa thưởng", VND),
}
_ORDER = {column: index for index, column in enumerate(LINES)}
_PART = re.compile(r"^(?P<table>[\d.]+)(?:#(?P<part>\d+))?$")


def sections(lines: list[dict]) -> list[dict]:
	"""A payslip's `{source, line, value}` rows as the sections a person reads, each with `{label, unit, value}` rows.

	Sections follow `SOURCE_TITLES` (the old and new salary row of a split month are "phần 1" and "phần 2"), rows follow
	the order of the Base's columns. A source that is not a known table and a column without a label are skipped, so a
	malformed row or a column the Base gained shows nothing."""
	grouped: dict[tuple[str, int], list[dict]] = {}
	for row in lines:
		match = _PART.match(str(row.get("source") or ""))
		if not match or match["table"] not in SOURCE_TITLES:
			continue
		if row["line"] not in LINES:  # a column the Base gained since: HR adds its label before staff see it
			continue
		label, unit = LINES[row["line"]]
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
