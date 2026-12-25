"""The readable labels of a Lark payslip (`vet_hrm.payslip_labels`): every column of the Base has one, in a known unit."""

import re
from pathlib import Path

from vet_hrm import lark_fields as F
from vet_hrm import payslip_labels as P


def _columns():
	return [
		(F.PAYSLIP_SOURCE[table], column) for table, columns in F.PAYSLIP_LINES.items() for column in columns
	]


def test_every_column_of_the_base_has_a_label_and_a_known_unit():
	assert [column for _, column in _columns() if column not in P.LINES] == []
	assert {unit for _, unit in P.LINES.values()} <= set(P.UNITS)
	assert [column for column in P.LINES if column not in {c for _, c in _columns()}] == []


def test_a_label_is_written_once_per_table():
	for table in P.SOURCE_TITLES:
		labels = [
			P.LINES[column][0] for source, column in _columns() if source == table and P.LINES[column][0]
		]
		assert len(labels) == len(set(labels)), table


def test_the_labels_are_vietnamese_without_the_prefix_of_the_base():
	for label, _ in (line for line in P.LINES.values() if line[0]):
		assert label == label.strip() and label[0].isupper()
		assert not re.match(r"^\d[A-Z]_", label)


def test_the_screen_knows_the_lines_of_the_older_salary_row_by_their_ending():
	# It drops the ending to add the two parts of a month with a raise, so the rest must be the label of the other part.
	screen = Path(__file__).parents[1] / "frontend/src/routes/hr/pay-why.tsx"
	ending = re.search(r"const OLD_PAY = '(.+)'", screen.read_text(encoding="utf-8"))[1]
	for name in ("Luong theo cong", "Phu cap an trua"):
		assert P.COMPONENTS[f"{name} LS cu"] == P.COMPONENTS[name] + ending


def test_the_take_home_line_is_a_column_of_table_41():
	assert P.PAID in _columns()


def test_sections_follow_the_tables_and_the_order_of_the_columns():
	lines = [
		{"source": "41", "line": "4F_THỰC NHẬN 3 (final)", "value": 3.0},
		{"source": "40", "line": "4F_Công 6-Công tính lương cho NS", "value": 22.0},
		{"source": "41", "line": "4F_TL-Tổng lương 3 (sau Cộng khác)", "value": 5.0},
		{"source": "40", "line": "4F_LTT2-Lương gross (B40)", "value": 9.0},
	]
	out = P.sections(lines)
	assert [section["title"] for section in out] == ["Lương tháng", "Thu nhập, khấu trừ và thực nhận"]
	assert [row["label"] for row in out[0]["lines"]] == ["Lương gross", "Công tính lương"]
	assert [row["label"] for row in out[1]["lines"]] == ["Tổng lương (sau cộng khác)", "Thực nhận"]
	assert out[0]["lines"][1] == {"label": "Công tính lương", "unit": "day", "value": 22.0}
	assert P.paid(lines) == 3.0


def test_the_parts_of_a_split_month_are_two_sections_and_a_foreign_source_is_dropped():
	lines = [
		{"source": "39.5#2", "line": "4F_CTL-Công tính lương cho NS", "value": 10.0},
		{"source": "39.5#1", "line": "4F_CTL-Công tính lương cho NS", "value": 12.0},
		{"source": "99", "line": "4F_CTL-Công tính lương cho NS", "value": 1.0},
		{"source": None, "line": "4F_CTL-Công tính lương cho NS", "value": 1.0},
	]
	out = P.sections(lines)
	assert [section["title"] for section in out] == [
		"Tháng đổi dòng lương (phần 1)",
		"Tháng đổi dòng lương (phần 2)",
	]
	assert [section["lines"][0]["value"] for section in out] == [12.0, 10.0]


def test_a_column_the_base_gained_shows_nothing_until_it_has_a_label():
	lines = [{"source": "40", "line": "4F_Cột mới", "value": 1.0}]
	assert P.sections(lines) == []
	assert P.paid([]) is None


def test_a_single_part_of_table_39_5_is_not_called_a_part():
	lines = [{"source": "39.5#1", "line": "4F_CTL-Công tính lương cho NS", "value": 12.0}]
	assert [section["title"] for section in P.sections(lines)] == ["Tháng đổi dòng lương"]


MARKERS = re.compile(r"nhập tay|tự động|số dán|paste|manual|auto|chốt|\(nhập|\(số", re.IGNORECASE)


def test_staff_never_see_a_helper_marker_of_the_base():
	assert [label for label, _ in P.LINES.values() if label and MARKERS.search(label)] == []
	# The auto, manual and pasted twins and the freezes of HR are internal: a payslip shows none of them.
	hidden = [column for column, (label, _) in P.LINES.items() if label is None]
	assert len(hidden) >= 10
	lines = [{"source": "41", "line": column, "value": 1.0} for column in hidden if "THỰC NHẬN 1" in column]
	assert P.sections(lines) == []


def test_a_value_that_is_a_marker_text_is_not_shown():
	lines = [
		{"source": "41", "line": P.PAID[1], "value": "HR đã chốt"},
		{"source": "41", "line": "4F_CĐ2-Đoàn phí (1%)", "value": True},
		{"source": "41", "line": "4M_Truy thu (nếu có)", "value": 5.0},
	]
	assert [row["label"] for section in P.sections(lines) for row in section["lines"]] == ["Truy thu"]


def test_the_two_overtime_lines_are_told_apart_by_their_tax():
	assert P.COMPONENTS["Tang ca"] == "Tăng ca (miễn thuế)"
	assert P.COMPONENTS["Tang ca vuot gioi han"] == "Tăng ca (chịu thuế)"
