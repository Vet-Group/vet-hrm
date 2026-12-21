from datetime import datetime

from vet_hrm import lark_fields as F
from vet_hrm.attendance import lark_attendance_map as A

# Made-up cells in the shapes lark-cli returns: a link as ids, a user as {id, name}, a time as ISO text or milliseconds.
PUNCH = {
	"record_id": "recPunch1",
	"fields": {
		"Check-ID": 4021,
		"4M_Date - Ngày giờ tạo": "2026-12-03 07:25:40",
		"1F_NV-ID": [{"record_ids": ["recEmpA"]}],
		"1F_User Lark 1 (auto)": [{"id": "ou_a", "name": "Made Up"}],
		"4F_Check - IN - OUT": "IN",
		"1F_Đúng vị trí = 1": 1,
		"1F_VT-Khoảng cách (m)": 37.6,
		"4M_Không tính công": False,
	},
}


def test_a_punch_keeps_the_verdict_of_the_base_and_no_position():
	punch = A.punch(PUNCH)
	assert punch == {
		"record": "recPunch1",
		"key": f"{F.ATTENDANCE}:recPunch1",
		"time": datetime(2026, 12, 3, 7, 25, 40),
		"employee_record": "recEmpA",
		"employee_code": None,
		"lark_users": ["ou_a"],
		"log_type": "IN",
		"location_ok": 1,
		"distance_m": 38,
		"no_credit": 0,
		"seq": 4021,
	}
	assert not {"latitude", "longitude", "location"} & set(punch)


def test_the_time_is_the_asia_bangkok_wall_clock_whatever_the_cell_carries():
	local = A.punch(PUNCH)["time"]
	for cell in ("2026-12-03T07:25:40+07:00", "2026-12-03T00:25:40+00:00", "1796257540000"):
		fields = {**PUNCH["fields"], "4M_Date - Ngày giờ tạo": cell}
		assert A.punch({"record_id": "r", "fields": fields})["time"] == local


def test_a_punch_without_a_time_or_a_single_employee_is_marked_not_guessed():
	bare = {"record_id": "recBare", "fields": {}}
	punch = A.punch(bare)
	assert punch["time"] is None and punch["employee_record"] is None and punch["lark_users"] == []
	assert (punch["location_ok"], punch["distance_m"], punch["no_credit"], punch["log_type"]) == (
		0,
		0,
		0,
		None,
	)
	two = {"record_id": "r", "fields": {"1F_NV-ID": ["recEmpA", "recEmpB"]}}
	assert A.punch(two)["employee_record"] is None
	same = {"record_id": "r", "fields": {"1F_NV-ID": ["recEmpA", {"id": "recEmpA"}]}}
	assert A.punch(same)["employee_record"] == "recEmpA"


def test_only_the_bases_valid_place_credits_and_the_other_types_have_no_log_type():
	def of(**cells):
		return A.punch({"record_id": "r", "fields": cells})

	assert [of(**{"1F_Đúng vị trí = 1": v})["location_ok"] for v in (1, "1", 0, "", None, True)] == [
		1,
		1,
		0,
		0,
		0,
		0,
	]
	assert [of(**{"4F_Check - IN - OUT": v})["log_type"] for v in ("out", "KTC", "", None)] == [
		"OUT",
		None,
		None,
		None,
	]
	assert [of(**{"4M_Không tính công": v})["no_credit"] for v in (True, "true", False, None)] == [1, 1, 0, 0]
	assert of(**{"1F_VT-Khoảng cách (m)": -5})["distance_m"] == 0


def test_a_month_row_has_its_total_its_holiday_credit_and_one_employee():
	row = A.month_row(
		{
			"record_id": "recM1",
			"fields": {
				"NV-ID": [{"record_ids": ["recEmpA"]}],
				"4M_Year-Month": "2026-03",
				"4F_Toàn bộ công được tính": "22,5",
				"4L_Lễ tết 1 (auto)": 1,
			},
		}
	)
	assert row == {
		"record": "recM1",
		"month": "2026-03",
		"employee_record": "recEmpA",
		"total": 22.5,
		"holiday_credit": 1.0,
	}
	empty = A.month_row({"record_id": "recM2", "fields": {"4M_Year-Month": "03/2026"}})
	assert empty["month"] == "2026-03" and empty["total"] is None and empty["holiday_credit"] == 0.0
	assert empty["employee_record"] is None


def test_the_employee_code_of_the_formula_is_normalised_to_letters_and_the_integer_of_its_digits():
	assert [A.employee_key(v) for v in ("TST053", "tst53", " TST0053 ", "TST 53", "Tst053")] == [
		("TST", 53)
	] * 5
	assert A.employee_key("TST054") != A.employee_key("TST053") != A.employee_key("ABC053")
	assert [A.employee_key(v) for v in (None, "", "053", "TST", "TST05A", "a-b", "TST053 TST054", 53)] == [
		None
	] * 8
	assert A.employee_key([{"type": "text", "text": "TST053"}]) == ("TST", 53)  # a formula cell as rich text


def test_the_text_of_the_formula_is_the_code_and_a_link_wins_over_it():
	def of(cell):
		return A.punch({"record_id": "r", "fields": {"1F_NV-ID": cell}})

	assert (of("TST053")["employee_code"], of("TST053")["employee_record"]) == (("TST", 53), None)
	assert (of("tst53")["employee_code"], of("tst53")["employee_record"]) == (("TST", 53), None)
	linked = of([{"record_ids": ["recEmpA"]}])
	assert (linked["employee_code"], linked["employee_record"]) == (None, "recEmpA")
	assert of("")["employee_code"] is None and of("not a code")["employee_code"] is None


def test_the_formulas_of_the_base_may_return_text_numbers():
	cells = {
		"4M_Date - Ngày giờ tạo": "2026-12-03 07:25:40",
		"4F_Check - IN - OUT": [{"type": "text", "text": "OUT"}],
		"1F_Đúng vị trí = 1": "1",
		"1F_VT-Khoảng cách (m)": "37,6",
		"Check-ID": "4021",
	}
	punch = A.punch({"record_id": "r", "fields": cells})
	assert (punch["log_type"], punch["location_ok"], punch["distance_m"], punch["seq"]) == (
		"OUT",
		1,
		38,
		4021,
	)
	punch = A.punch(
		{"record_id": "r", "fields": {**cells, "1F_Đúng vị trí = 1": "0", "1F_VT-Khoảng cách (m)": "1.250,4"}}
	)
	assert (punch["location_ok"], punch["distance_m"]) == (0, 1250)
