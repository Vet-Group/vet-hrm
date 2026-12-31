import copy
import json
import re
from datetime import date, timedelta

import pytest

from vet_hrm import lark_fields as F
from vet_hrm import lark_map as M
from vet_hrm.tests import fake_lark_dump as fake

CONFIG = {"company": "ERP Test Co"}


@pytest.fixture
def planned(tmp_path):
	dump = M.load_dump(fake.write_dump(tmp_path))
	return M.plan(dump, M.config(CONFIG, date(2026, 12, 18)))


def by_key(rows, key="custom_lark_legacy_key"):
	return {row[key]: row for row in rows}


def test_load_drops_fields_outside_the_allow_list(tmp_path):
	dump = M.load_dump(fake.write_dump(tmp_path))
	assert dump["dropped_fields"] == 1
	for table_id, records in dump["tables"].items():
		for record in records:
			assert set(record["fields"]) <= set(F.ALLOW[table_id])


def test_load_refuses_a_dump_without_meta_another_version_or_a_table(tmp_path):
	folder = fake.write_dump(tmp_path / "a")
	(folder / "_meta.json").unlink()
	with pytest.raises(ValueError, match=r"no _meta\.json"):
		M.load_dump(folder)
	folder = fake.write_dump(tmp_path / "b")
	(folder / "_meta.json").write_text(json.dumps({"dumped_at": fake.DUMPED_AT, "allow_list_version": 0}))
	with pytest.raises(ValueError, match="allow-list version"):
		M.load_dump(folder)
	folder = fake.write_dump(tmp_path / "c")
	(folder / f"{F.LEAVE}.json").unlink()
	with pytest.raises(ValueError, match=F.LEAVE):
		M.load_dump(folder)


def test_load_refuses_an_empty_or_truncated_dump(tmp_path):
	folder = fake.write_dump(tmp_path / "a")
	meta = json.loads((folder / "_meta.json").read_text(encoding="utf-8"))
	meta["records"][F.EMPLOYEES] += 1  # one record lost on the way
	(folder / "_meta.json").write_text(json.dumps(meta), encoding="utf-8")
	with pytest.raises(ValueError, match=r"_meta\.json says"):
		M.load_dump(folder)
	meta.pop("records")
	(folder / "_meta.json").write_text(json.dumps(meta), encoding="utf-8")
	with pytest.raises(ValueError, match="no record counts"):
		M.load_dump(folder)
	emptied = {**fake.TABLES, F.EMPLOYEES: []}
	with pytest.raises(ValueError, match="dump is cut"):
		M.load_dump(fake.write_dump(tmp_path / "b", emptied))


@pytest.mark.parametrize(
	("value", "expected"),
	[
		("2026-01-05", date(2026, 1, 5)),
		("2026/01/05", date(2026, 1, 5)),
		("2026-01-05 23:30:00", date(2026, 1, 5)),
		("2026-01-05T18:00:00Z", date(2026, 1, 6)),  # 01:00 the next day in Asia/Bangkok
		(1767546000000, date(2026, 1, 5)),  # epoch ms of 2026-01-05 00:00 +07:00
		("1767546000000", date(2026, 1, 5)),
		([{"type": "text", "text": "2026-01-05"}], date(2026, 1, 5)),
		("", None),
		(None, None),
		("not a date", None),
	],
)
def test_day(value, expected):
	assert M.day(value) == expected


def test_cells():
	assert M.text([{"type": "text", "text": "Phòng "}, {"type": "text", "text": "A"}]) == "Phòng A"
	assert M.text(["A", "B"]) == "A, B"
	assert M.text({"text": "x"}) == "x"
	assert M.text(3.0) == "3"
	assert M.number("") is None and M.number("x") is None and M.number(2) == 2.0
	assert M.link_ids([{"id": "recA"}, "recB", {"record_id": "recC"}]) == ["recA", "recB", "recC"]
	assert M.link_ids({"link_record_ids": ["recD"]}) == ["recD"]
	assert M.link_ids("NV-T001") == []
	assert M.email(" A@B.test ") == "a@b.test" and M.email("no mail") is None
	# lark-cli's shape for an email cell
	assert M.email("[A@B.test](mailto://A@B.test)") == "a@b.test"
	assert M.email("[no mail](mailto://x)") is None


def test_config_defaults_and_checks():
	conf = M.config({}, date(2026, 12, 18))
	assert conf == {
		"company": None,
		"companies": {},
		"transfer_status": "Active",
		"leave_type": "Phép năm",
		"leave_used": "lark_adjustment",
		"year": 2026,
		"holiday_list_name": "VET 2026",
	}
	assert M.config({"company": "C"}, date(2026, 12, 18))["companies"] == dict.fromkeys(M.LARK_COMPANIES, "C")
	assert M.config({"company": "C", "companies": {"X": "D"}}, date(2026, 12, 18))["companies"] == {"X": "D"}
	with pytest.raises(ValueError, match="transfer_status"):
		M.config({"transfer_status": "Gone"}, date(2026, 12, 18))
	with pytest.raises(ValueError, match="companies"):
		M.config({"companies": ["x"]}, date(2026, 12, 18))
	assert (
		M.config({"leave_used": "leave_applications"}, date(2026, 12, 18))["leave_used"]
		== "leave_applications"
	)
	with pytest.raises(ValueError, match="leave_used"):
		M.config({"leave_used": "both"}, date(2026, 12, 18))


@pytest.mark.parametrize(
	("typed", "kept"),
	[
		("VET59", "VET059"),
		("vet 7", "VET007"),
		("VET-60", "VET060"),
		("VET007", "VET007"),
		("VET0053", "VET053"),
		("VET1000", "VET1000"),
		("NV-T001", "NV-T001"),
		("", ""),
	],
)
def test_staff_code(typed, kept):
	assert M.staff_code(typed) == kept


def test_employees(planned):
	employees = by_key(planned["employees"])
	a = employees[f"{F.EMPLOYEES}:recEmpTA"]
	assert a["employee_number"] == "NV-T001"
	assert (a["gender"], a["date_of_birth"], a["date_of_joining"]) == ("Female", "1990-02-03", "2020-01-06")
	assert (a["company"], a["custom_lark_company"], a["status"], a["relieving_date"]) == (
		"ERP Test Co",
		fake.LARK_COMPANY,
		"Active",
		None,
	)
	# Position from the latest table 21 row.
	assert (a["department_name"], a["designation"], a["branch"], a["employment_type"]) == (
		fake.DEPARTMENT,
		fake.DESIGNATION,
		fake.BRANCH,
		"Chính thức",
	)
	assert (a["marital_status"], a["personal_email"], a["custom_vn_dependants"]) == (
		"Married",
		"test.a@example.test",
		1,
	)
	b = employees[f"{F.EMPLOYEES}:recEmpTB"]
	# "Bác" falls back on the gender lookup; the joining date on the first signing date of table 21.
	assert (b["gender"], b["date_of_joining"], b["status"], b["relieving_date"]) == (
		"Male",
		"2024-05-01",
		"Left",
		"2026-06-30",
	)
	assert b["marital_status"] == "Single"
	assert planned["report"]["skipped"]["employees"] == [
		{"record": f"{F.EMPLOYEES}:recEmpTC", "reasons": ["date_of_birth", "company"]}
	]
	assert planned["report"]["unmapped_companies"] == [fake.UNKNOWN_COMPANY]


def test_a_left_employee_without_relieving_date_and_a_transfer():
	conf = M.config({**CONFIG, "transfer_status": "Left"}, date(2026, 12, 18))
	record = copy.deepcopy(fake.TABLES[F.EMPLOYEES][2])
	record["fields"].update({"4M_Ngày sinh": "1990-01-01"})
	rows = [{"company": fake.LARK_COMPANY, "signed": date(2025, 6, 1)}]
	values, reasons = M.employee(record, rows, conf)
	assert values["status"] == "Left" and reasons == ["relieving_date"]
	record["fields"]["4M_Tình trạng LV hiện tại"] = "Không rõ"
	assert M.employee(record, rows, conf)[1] == ["status"]


def test_masters(planned):
	assert planned["departments"] == [(fake.DEPARTMENT, "ERP Test Co")]
	assert planned["designations"] == [fake.DESIGNATION]
	assert planned["branches"] == [fake.BRANCH]
	assert planned["employment_types"] == ["Chính thức"]


def test_dependants_and_contracts(planned):
	assert planned["dependants"] == {
		f"{F.EMPLOYEES}:recEmpTA": [
			{
				"lark_legacy_key": f"{F.DEPENDANTS}:recDepTA1",
				"full_name": "Test Dependant A1",
				"relation": "Con trai",
				"birth_date": "2015-05-05",
				"tax_id": "TAXFAKE0001",
				"registered_from": "2024-01-01",
			}
		]
	}
	contracts = by_key(planned["contracts"], "lark_legacy_key")
	first = contracts[f"{F.CONTRACTS}:recConTA1"]
	assert first["employee_key"] == f"{F.EMPLOYEES}:recEmpTA"
	assert (first["contract_number"], first["contract_type"], first["status"]) == (
		"VB11",
		"Thử việc",
		M.CONTRACT_EXPIRED,
	)
	assert contracts[f"{F.CONTRACTS}:recConTA2"]["status"] == M.CONTRACT_ACTIVE
	skipped = planned["report"]["skipped"]
	assert skipped["contracts"] == [{"record": f"{F.CONTRACTS}:recConTB1", "reasons": ["contract_type"]}]
	assert skipped["dependants"] == [{"record": f"{F.DEPENDANTS}:recDepTX", "reasons": ["employee"]}]


def test_holidays(planned):
	assert set(planned["holidays"]) == {2026, 2027}
	this_year = [row for row in planned["holidays"][2026] if not row["weekly_off"]]
	assert this_year == [
		{"holiday_date": "2026-01-01", "description": "Tết Dương lịch", "is_half_day": 0, "weekly_off": 0},
		{"holiday_date": "2026-12-25", "description": "Ngày thử (7/11)", "is_half_day": 0, "weekly_off": 0},
		# A Saturday
		{"holiday_date": "2026-12-26", "description": "Ngày thử (7/11)", "is_half_day": 1, "weekly_off": 0},
	]
	sundays = [row for row in planned["holidays"][2026] if row["weekly_off"]]
	assert (len(sundays), sundays[0]["holiday_date"], sundays[-1]["holiday_date"]) == (
		52,
		"2026-01-04",
		"2026-12-27",
	)
	assert {row["description"] for row in sundays} == {M.SUNDAY}
	next_year = planned["holidays"][2027]
	assert next_year[0] == {
		"holiday_date": "2027-01-01",
		"description": "Tết Dương lịch",
		"is_half_day": 0,
		"weekly_off": 0,
	}
	assert sum(row["weekly_off"] for row in next_year) == 52
	assert [row["holiday_date"] for row in next_year] == sorted(row["holiday_date"] for row in next_year)


def test_a_year_without_lark_holidays_gets_no_list(tmp_path):
	dump = M.load_dump(fake.write_dump(tmp_path))
	assert M.holidays(dump, 2028) == []


def test_a_public_holiday_on_a_sunday_is_not_a_weekly_off():
	dump = {
		"tables": {
			F.HOLIDAYS: [
				{
					"record_id": "recH",
					"fields": {"Ngày Dương lịch bắt đầu": "2027-01-03", "Tên ngày lễ": "Lễ thử"},
				}
			]
		}
	}
	rows = {row["holiday_date"]: row for row in M.holidays(dump, 2027)}
	assert (rows["2027-01-03"]["description"], rows["2027-01-03"]["weekly_off"]) == ("Lễ thử", 0)


def test_profile_fields_of_allow_list_v2(planned):
	employees = by_key(planned["employees"])
	a = employees[f"{F.EMPLOYEES}:recEmpTA"]
	assert a["company_email"] == fake.WORK_EMAIL_A
	assert (a["custom_vn_work_status"], a["custom_vn_position"], a["custom_lark_user_id"]) == (
		"Đang làm việc",
		"Nhân viên",
		fake.LARK_USER_A,
	)
	assert (a["final_confirmation_date"], a["custom_probation_start"], a["scheduled_confirmation_date"]) == (
		"2025-03-01",
		"2025-01-01",
		"2025-02-28",
	)
	assert (a["custom_vn_citizen_id"], a["custom_vn_citizen_id_date"], a["custom_vn_citizen_id_place"]) == (
		"CCCDFAKE0001",
		"2021-04-05",
		"Bộ Công An",
	)
	assert (a["emergency_phone_number"], a["permanent_address"], a["current_address"]) == (
		"0000000003",
		"Fake Street 1",
		"Fake Street 2",
	)
	assert (a["custom_vn_hometown_province"], a["custom_vn_hometown_ward"], a["bio"]) == (
		"Fake Town",
		"Fake Ward",
		"Fake prior job",
	)
	assert (a["custom_vn_social_insurance_no"], a["custom_vn_health_insurance_place"]) == (
		"BHXHFAKE0001",
		"Fake Clinic",
	)
	assert (a["custom_vn_si_registered"], a["handover_key"]) == (1, None)
	assert a["education"] == [
		{"school_univ": "Fake University", "qualification": "Đại học", "maj_opt_subj": "Fake Major"},
		{
			"school_univ": None,
			"qualification": "Bằng cấp - chứng chỉ khác",
			"maj_opt_subj": "Fake Certificate",
		},
	]
	assert a["internal_work_history"] == [
		{
			"from_date": "2025-01-01",
			"to_date": "2025-02-28",
			"department_name": fake.DEPARTMENT,
			"company": "ERP Test Co",
			"designation": fake.DESIGNATION,
			"branch": None,
		},
		{
			"from_date": "2025-03-01",
			"to_date": None,
			"department_name": fake.DEPARTMENT,
			"company": "ERP Test Co",
			"designation": fake.DESIGNATION,
			"branch": fake.BRANCH,
		},
	]
	b = employees[f"{F.EMPLOYEES}:recEmpTB"]
	assert b["handover_key"] == f"{F.EMPLOYEES}:recEmpTA"
	assert (b["resignation_letter_date"], b["reason_for_leaving"], b["custom_vn_work_status"]) == (
		"2026-05-30",
		"Xin nghỉ việc",
		"Đã nghỉ việc",
	)
	assert (b["custom_vn_si_registered"], b["custom_vn_si_deregistered_on"], b["custom_lark_user_id"]) == (
		0,
		"2026-07-01",
		fake.LARK_USER_B,
	)
	assert (b["education"], b["emergency_phone_number"], b["custom_vn_position"]) == ([], None, None)
	# Only the dump's e-mail of a Lark user is an identity e-mail.
	assert planned["lark_emails"] == {f"{F.EMPLOYEES}:recEmpTA": fake.WORK_EMAIL_A}
	assert planned["keys"]["employees"] == {
		f"{F.EMPLOYEES}:{r}" for r in ("recEmpTA", "recEmpTB", "recEmpTC")
	}
	assert len(planned["keys"]["contracts"]) == 3


def test_an_emergency_phone_erp_refuses_is_left_out_not_skipped(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	tables[F.EMPLOYEES][0]["fields"]["4M_Số điện thoại liên hệ khẩn cấp"] = "0000000003 (mẹ)"
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), M.config(CONFIG, date(2026, 12, 18)))
	a = by_key(planned["employees"])[f"{F.EMPLOYEES}:recEmpTA"]
	assert "emergency_phone_number" not in a
	assert planned["report"]["employee_values_not_imported"] == {
		"emergency_phone_number_invalid": [f"{F.EMPLOYEES}:recEmpTA"]
	}


def test_lark_users(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	tables[F.USERS] += [
		# B gets a second Lark user; C shares A's.
		{
			"record_id": "recUserTB2",
			"fields": {"NV-ID": ["recEmpTB"], "2M_User Lark": [{"id": "ou_fake_b2"}]},
		},
		{
			"record_id": "recUserTC",
			"fields": {"NV-ID": ["recEmpTC"], "2M_User Lark": {"id": fake.LARK_USER_A}},
		},
		{"record_id": "recUserTD", "fields": {"NV-ID": ["recEmpTD"]}},
	]
	users, problems = M.lark_users(M.load_dump(fake.write_dump(tmp_path, tables)))
	assert users == {}
	assert problems == {
		"no_employee": [f"{F.USERS}:recUserTX"],
		"no_user": [f"{F.USERS}:recUserTD"],
		"employee_with_two_lark_users": [f"{F.EMPLOYEES}:recEmpTB"],
		"lark_user_on_two_employees": [f"{F.EMPLOYEES}:recEmpTA", f"{F.EMPLOYEES}:recEmpTC"],
	}
	assert M.users([{"id": "ou_x", "name": "n", "email": "[X@Y.test](mailto://X@Y.test)"}]) == [
		{"id": "ou_x", "email": "x@y.test"}
	]


def test_stages(planned):
	stages = {row["employee_type_name"]: row for row in planned["stages"]}
	assert stages["Chính thức"] == {
		"employee_type_name": "Chính thức",
		"custom_vn_stage_code": "CT",
		"custom_vn_is_official": 1,
		"custom_vn_tax_method": M.TAX_PROGRESSIVE,
		"custom_vn_standard_day_reduction": 0,
	}
	assert (stages["Thử việc"]["custom_vn_tax_method"], stages["Học việc"]["custom_vn_tax_method"]) == (
		M.TAX_TEN_PERCENT,
		M.TAX_NONE,
	)
	assert (
		stages["Part-time"]["custom_vn_tax_method"],
		stages["Part-time"]["custom_vn_standard_day_reduction"],
	) == (
		M.TAX_TEN_PERCENT,
		4,
	)
	assert planned["report"]["skipped"]["stages"] == [
		{"record": f"{F.STAGES}:recStageXX", "reasons": ["custom_vn_tax_method"]}
	]


def test_approvers(tmp_path):
	dump = M.load_dump(fake.write_dump(tmp_path))
	assert M.approvers(dump) == {(fake.DEPARTMENT, fake.DESIGNATION): ["ou_fake_approver"]}


def test_a_document_kind_outside_table_23_is_a_skip_reason(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	tables[F.CONTRACTS][1]["fields"]["4M_Loại tài liệu"] = "Không rõ"
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), M.config(CONFIG, date(2026, 12, 18)))
	assert {"record": f"{F.CONTRACTS}:recConTA2", "reasons": ["document_kind"]} in planned["report"][
		"skipped"
	]["contracts"]
	first = by_key(planned["contracts"], "lark_legacy_key")[f"{F.CONTRACTS}:recConTA1"]
	assert first["document_kind"] == "Hợp đồng lao động"


def test_leave(planned):
	leave = by_key(planned["leave"])
	a = leave[f"{F.LEAVE}:recLeaveTA"]
	# 12 months since the official contract of 2025-03-01, one for more than five years, two extra days.
	assert (a["new_leaves_allocated"], a["used"], a["from_date"], a["to_date"]) == (
		15,
		1,
		"2026-01-01",
		"2026-12-31",
	)
	# B left on 2026-06-30: January to June only, as Lark counts.
	assert leave[f"{F.LEAVE}:recLeaveTB"]["new_leaves_allocated"] == 6
	assert planned["report"]["leave_other_years"] == 1
	assert planned["report"]["leave_accrual_differs_from_lark"] == 0


def test_accrued_days():
	as_of = date(2026, 6, 15)
	assert M.accrued_days(2026, None, date(2025, 1, 1), as_of) == 0
	assert M.accrued_days(2026, date(2026, 4, 20), date(2026, 3, 1), as_of) == 3  # April to June
	assert (
		M.accrued_days(2026, date(2019, 1, 1), date(2021, 6, 15), as_of) == 6
	)  # exactly five years: no bonus
	assert M.accrued_days(2026, date(2019, 1, 1), date(2021, 6, 14), as_of) == 7


def test_the_report_holds_no_personal_value(planned):
	text = json.dumps(planned["report"], ensure_ascii=False, default=str)
	assert not [value for value in fake.PEOPLE if value.casefold() in text.casefold()]
	assert "@" not in text
	assert not re.search(r"\d{9,}", text)
	assert "NV-T00" not in text


def test_without_a_company_every_employee_is_skipped(tmp_path):
	dump = M.load_dump(fake.write_dump(tmp_path))
	planned = M.plan(dump, M.config({}, date(2026, 12, 18)))
	assert planned["employees"] == []
	assert all("company" in row["reasons"] for row in planned["report"]["skipped"]["employees"])


@pytest.mark.parametrize(
	("raw", "expected"),
	[
		("0,5", 0.5),
		("1,5", 1.5),
		("12,25", 12.25),
		("0.5", 0.5),
		("1,234", 1234.0),
		("1.234", 1234.0),
		("1.234.567", 1234567.0),
		("1,234,567", 1234567.0),
		("1.234,5", 1234.5),
		("1,234.5", 1234.5),
		("-2,5", -2.5),
		("1,23", 1.23),
		("1,2345", 1.2345),
		("0.500", 0.5),
		("0,500", 0.5),
		("-0,250", -0.25),
		("2.000", 2000.0),
	],
)
def test_number_reads_decimal_commas_and_thousands_separators(raw, expected):
	assert M.number(raw) == expected


def test_load_dump_returns_the_ignored_fields(tmp_path):
	fake.write_dump(tmp_path, ignored_fields={F.HISTORY: ["4M_LS Chi nhánh"]})
	assert M.load_dump(tmp_path)["ignored_fields"] == {F.HISTORY: ["4M_LS Chi nhánh"]}
	plan = M.plan(M.load_dump(tmp_path), M.config(CONFIG, date(2026, 12, 18)))
	assert plan["report"]["ignored_fields"] == {F.HISTORY: ["4M_LS Chi nhánh"]}


def test_used_days_beyond_the_allocation_are_capped_and_reported(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	leave_b = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTB")
	leave_b["fields"]["2M_Ngày phép đã dùng thêm 2 (manual)"] = 9  # 6 days allocated
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), M.config(CONFIG, date(2026, 12, 18)))
	b = by_key(planned["leave"])[f"{F.LEAVE}:recLeaveTB"]
	assert (b["new_leaves_allocated"], b["used"]) == (6, 6)
	assert planned["report"]["leave_used_exceeds_allocation"] == [
		{"record": f"{F.LEAVE}:recLeaveTB", "reasons": ["used_exceeds_allocation"], "shortfall": 3}
	]


def test_leave_applications_deduct_so_the_plan_reduces_nothing(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	leave_b = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTB")
	leave_b["fields"]["2M_Ngày phép đã dùng thêm 2 (manual)"] = 9  # more than the 6 days allocated
	conf = M.config(CONFIG | {"leave_used": "leave_applications"}, date(2026, 12, 18))
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), conf)
	leave = by_key(planned["leave"])
	assert [leave[f"{F.LEAVE}:recLeave{x}"]["used"] for x in ("TA", "TB")] == [0, 0]
	assert leave[f"{F.LEAVE}:recLeaveTB"]["new_leaves_allocated"] == 6
	# HR's own days are no request: they stay out of the adjustment and become a ledger line of their own.
	assert [leave[f"{F.LEAVE}:recLeave{x}"]["manual_used"] for x in ("TA", "TB")] == [1, 9]
	# Not capped (a ledger line hrms does not refuse), only reported: 9 manual days against 6 allocated.
	assert planned["report"]["leave_used_exceeds_allocation"] == [
		{"record": f"{F.LEAVE}:recLeaveTB", "reasons": ["used_exceeds_allocation"], "shortfall": 3}
	]


@pytest.mark.parametrize(
	("cells", "reason"),
	[
		(
			{"4M_Ngày sinh": "2021-01-01", "4M_Ngày gia nhập VET (manual)": "2020-01-06"},
			"date_of_birth_after_joining",
		),
		(
			{"4M_Tình trạng LV hiện tại": "Đã nghỉ việc", "4M_NV-Ngày nghỉ việc": "2019-12-31"},
			"relieving_before_joining",
		),
		({"4M_CN-Email cá nhân": "not an address"}, "personal_email_invalid"),
		({"4M_CN-Email công ty": "a@@example.test"}, "company_email_invalid"),
	],
)
def test_erpnext_employee_rules_are_named_skip_reasons(cells, reason):
	conf = M.config(CONFIG, date(2026, 12, 18))
	record = copy.deepcopy(fake.TABLES[F.EMPLOYEES][0])
	record["fields"].update(cells)
	rows = [{"company": fake.LARK_COMPANY, "signed": None}]
	assert M.employee(record, rows, conf)[1] == [reason]


def test_an_empty_lark_company_falls_back_to_the_config_company(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	tables[F.DEPARTMENTS] += [
		{"record_id": "recDeptT4", "fields": {"Phòng ban": "Phòng Không Công Ty"}},
		{"record_id": "recDeptT5", "fields": {"Công ty": fake.LARK_COMPANY}},
	]
	for row in tables[F.HISTORY]:
		if M.link_ids(row["fields"].get("NV-ID")) == ["recEmpTA"]:
			row["fields"].pop("4M_LS-Công ty", None)
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), M.config(CONFIG, date(2026, 12, 18)))
	assert ("Phòng Không Công Ty", "ERP Test Co") in planned["departments"]
	assert planned["report"]["dropped_departments"] == [
		f"{F.DEPARTMENTS}:recDeptT3",
		f"{F.DEPARTMENTS}:recDeptT5",
	]
	a = by_key(planned["employees"])[f"{F.EMPLOYEES}:recEmpTA"]
	assert (a["company"], a["custom_lark_company"]) == ("ERP Test Co", None)
	# A company Lark names but the config does not map is still skipped.
	assert f"{F.EMPLOYEES}:recEmpTC" in {r["record"] for r in planned["report"]["skipped"]["employees"]}


@pytest.mark.parametrize(
	"cell",
	["1F_Số phép từ đầu năm 3 (final)", "2M_Nghỉ phép (Cộng thêm)", "2M_Ngày phép đã dùng thêm 2 (manual)"],
)
def test_leave_days_beyond_a_year_skip_the_row(tmp_path, cell):
	tables = copy.deepcopy(fake.TABLES)
	leave_a = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTA")
	leave_a["fields"][cell] = "1.500"  # a misread 1,5: 1500 days
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), M.config(CONFIG, date(2026, 12, 18)))
	assert f"{F.LEAVE}:recLeaveTA" not in by_key(planned["leave"])
	assert {"record": f"{F.LEAVE}:recLeaveTA", "reasons": ["leave_days_out_of_range"]} in planned["report"][
		"skipped"
	]["leave"]


def test_a_leave_row_of_an_employee_missing_from_the_dump_is_skipped(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	tables[F.EMPLOYEES] = [r for r in tables[F.EMPLOYEES] if r["record_id"] != "recEmpTA"]
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), M.config(CONFIG, date(2026, 12, 18)))
	assert f"{F.LEAVE}:recLeaveTA" not in by_key(planned["leave"])
	assert {"record": f"{F.LEAVE}:recLeaveTA", "reasons": ["employee_not_in_dump"]} in planned["report"][
		"skipped"
	]["leave"]


def test_leave_days_are_rounded_to_the_float_precision(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	leave_a = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTA")
	leave_a["fields"].update(
		{"2M_Nghỉ phép (Cộng thêm)": 0.3333, "2M_Ngày phép đã dùng thêm 2 (manual)": "0,3333"}
	)
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), M.config(CONFIG, date(2026, 12, 18)))
	a = by_key(planned["leave"])[f"{F.LEAVE}:recLeaveTA"]
	assert (a["new_leaves_allocated"], a["used"]) == (13.333, 0.333)


def test_a_birth_date_after_the_dump_is_a_named_skip_reason():
	conf = M.config(CONFIG, date(2026, 12, 18))
	record = copy.deepcopy(fake.TABLES[F.EMPLOYEES][0])
	record["fields"].update({"4M_Ngày sinh": "2026-12-19", "4M_Ngày gia nhập VET (manual)": "2026-12-20"})
	rows = [{"company": fake.LARK_COMPANY, "signed": None}]
	assert M.employee(record, rows, conf, date(2026, 12, 18))[1] == ["date_of_birth_in_future"]


def test_an_invalid_email_is_left_empty_and_counted_not_skipped(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	record = next(r for r in tables[F.EMPLOYEES] if r["record_id"] == "recEmpTA")
	record["fields"]["4M_CN-Email cá nhân"] = "[a@example](mailto://a@example)"  # no top-level domain
	conf = M.config(CONFIG, date(2026, 12, 18))
	planned = M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), conf)
	a = by_key(planned["employees"])[f"{F.EMPLOYEES}:recEmpTA"]
	assert "personal_email" not in a and "company_email" in a
	assert planned["report"]["employee_values_not_imported"] == {
		"personal_email_invalid": [f"{F.EMPLOYEES}:recEmpTA"]
	}
	# A link around a non-address, or a bracket left over, is not an address either.
	assert M.email("[[a@b.test](mailto:a@b.test)]") is None and M.email("[a@b.test]") is None
	assert all(not row["record"].endswith(":recEmpTA") for row in planned["report"]["skipped"]["employees"])


def test_one_user_row_linked_to_two_employees_is_ambiguous():
	tables = copy.deepcopy(fake.TABLES)
	tables[F.USERS] = [tables[F.USERS][0]]
	tables[F.USERS][0]["fields"]["NV-ID"] = [{"id": "recEmpTA"}, {"id": "recEmpTB"}]
	users, problems = M.lark_users({"tables": tables})
	assert users == {}
	assert set(problems["lark_user_on_two_employees"]) == {
		f"{F.EMPLOYEES}:recEmpTA",
		f"{F.EMPLOYEES}:recEmpTB",
	}


@pytest.mark.parametrize(
	"column,field,value",
	[
		("Tính điểm giai đoạn", "custom_vn_tax_method", "not numeric"),
		("21. NGT-Ngày giảm trừ Công chuẩn", "custom_vn_standard_day_reduction", float("nan")),
		("21. NGT-Ngày giảm trừ Công chuẩn", "custom_vn_standard_day_reduction", float("inf")),
		("Chính thức =1", "custom_vn_is_official", 2),
	],
)
def test_invalid_stage_numbers_are_rejected(column, field, value):
	record = copy.deepcopy(fake.TABLES[F.STAGES][0])
	record["fields"][column] = value
	assert field in M.stage(record)[1]


def test_future_history_does_not_set_current_position_or_confirmation():
	record = copy.deepcopy(fake.TABLES[F.EMPLOYEES][0])
	rows = [
		{"date": date(2026, 1, 1), "signed": None, "stage": "Thử việc", "position": "Current"},
		{"date": date(2027, 1, 1), "signed": None, "stage": M.OFFICIAL, "position": "Future"},
	]
	values, reasons = M.employee(record, rows, M.config(CONFIG, date(2026, 12, 18)), date(2026, 12, 18))
	assert not reasons
	assert values["custom_vn_position"] == "Current"
	assert values["final_confirmation_date"] is None
	assert len(values["internal_work_history"]) == 2


def test_a_pay_row_without_a_title_keeps_the_last_one_until_the_department_changes():
	def row(on: str, **cells) -> dict:
		return {"date": date.fromisoformat(on), "signed": None, **cells}

	def current(*rows) -> tuple:
		record = {"record_id": "recMadeUp", "fields": {}}
		values, _ = M.employee(record, list(rows), M.config({}, date(2026, 12, 18)), date(2026, 12, 18))
		return values["designation"], values["branch"], values["custom_vn_position"]

	hired = row("2025-01-01", department="A", designation="Tester", branch="B1", position="Staff")
	assert current(hired, row("2026-10-01")) == ("Tester", "B1", "Staff")
	assert current(hired, row("2026-10-01", department="A", designation="")) == ("Tester", "B1", "Staff")
	assert current(hired, row("2026-10-01", department="A", designation="Lead")) == ("Lead", "B1", "Staff")
	assert current(hired, row("2026-10-01", department="C")) == (None, None, None)
	assert current(hired, row("2026-07-01", department="C"), row("2026-10-01")) == (None, None, None)
	back = row("2026-08-01", department="A")
	assert current(hired, row("2026-07-01", department="C"), back) == (None, None, None)
	untitled, titled = row("2025-01-01", department="A"), row("2026-01-01", designation="Tester")
	assert current(untitled, titled, row("2026-10-01", department="C")) == (None, None, None)
	assert current(hired, row("2027-01-01", department="C")) == ("Tester", "B1", "Staff")  # not in force yet


def test_same_day_history_conflict_does_not_emit_reversed_intervals():
	record = copy.deepcopy(fake.TABLES[F.EMPLOYEES][0])
	rows = [{"date": date(2026, 1, 1), "signed": None}, {"date": date(2026, 1, 1), "signed": None}]
	values, reasons = M.employee(record, rows, M.config(CONFIG, date(2026, 12, 18)), date(2026, 12, 18))
	assert "history_same_day_conflict" in reasons
	assert values["internal_work_history"] == []


@pytest.mark.parametrize("record", [{}, {"record_id": None}, {"record_id": ""}, {"record_id": 7}])
def test_dump_records_need_record_ids(tmp_path, record):
	tables = copy.deepcopy(fake.TABLES)
	tables[F.EMPLOYEES] = [record]
	with pytest.raises(ValueError, match="without record_id"):
		M.load_dump(fake.write_dump(tmp_path, tables))


def test_dump_record_fields_must_be_objects(tmp_path):
	tables = copy.deepcopy(fake.TABLES)
	tables[F.EMPLOYEES] = [{"record_id": "recBad", "fields": []}]
	with pytest.raises(ValueError, match="fields that are not an object"):
		M.load_dump(fake.write_dump(tmp_path, tables))


def test_holiday_without_start_date_is_ignored():
	dump = {"tables": {F.HOLIDAYS: [{"record_id": "recNoDate", "fields": {"Tên ngày lễ": "Fake"}}]}}
	assert M.holidays(dump, 2026) == []


def test_a_dump_is_refused_when_stale_or_past_the_cutover():
	dumped = M.moment("2026-12-18T09:00:00+07:00")
	assert M.dump_problems(dumped, dumped + timedelta(hours=48), False) == []
	assert "older than 48 hours" in M.dump_problems(dumped, dumped + timedelta(hours=49), False)[0]
	fresh = M.moment("2026-12-31T20:00:00+07:00")
	assert M.dump_problems(fresh, M.moment("2026-12-31T23:59:00+07:00"), False) == []
	after = M.moment("2027-01-01T00:30:00+07:00")
	assert "cutover" in M.dump_problems(fresh, after, False)[0]
	assert M.dump_problems(fresh, after, True) == []


def test_the_december_load_ends_with_january_and_still_needs_a_fresh_dump():
	last = M.moment("2027-01-31T23:59:00+07:00")
	dumped = last - timedelta(hours=1)
	assert M.dump_problems(dumped, last, False, True) == []
	assert "cutover" in M.dump_problems(dumped, last, False)[0]
	assert "cutover" in M.dump_problems(dumped, M.moment("2027-02-01T00:00:00+07:00"), False, True)[0]
	assert "older than 48 hours" in M.dump_problems(last - timedelta(hours=49), last, False, True)[0]


def _plan_with(tmp_path, fields: dict, mode: str = "lark_adjustment", drop: tuple = ()) -> dict:
	tables = copy.deepcopy(fake.TABLES)
	leave_a = next(r for r in tables[F.LEAVE] if r["record_id"] == "recLeaveTA")
	leave_a["fields"].update(fields)
	for cell in drop:
		del leave_a["fields"][cell]
	conf = M.config(CONFIG | {"leave_used": mode}, date(2026, 12, 18))
	return M.plan(M.load_dump(fake.write_dump(tmp_path, tables)), conf)


def _leave_of(tmp_path, fields: dict, mode: str = "lark_adjustment") -> dict:
	return by_key(_plan_with(tmp_path, fields, mode)["leave"])[f"{F.LEAVE}:recLeaveTA"]


def test_the_used_days_are_the_final_cell_of_the_base_not_only_the_manual_ones(tmp_path):
	# Manual 1 day; the automatic cell (approved leave and quarter days) holds 7.25 and the final cell their sum.
	a = _leave_of(tmp_path, {"4F_Ngày phép đã dùng 1 (auto)": 7.25, "4F_Ngày phép đã dùng 3 (final)": 8.25})
	assert a["used"] == 8.25
	# Without the final cell, HR's manual days plus the automatic ones.
	a = _leave_of(tmp_path, {"4F_Ngày phép đã dùng 1 (auto)": "2,25"})
	assert a["used"] == 3.25
	# Neither cell: HR's manual day alone, as before.
	assert _leave_of(tmp_path, {})["used"] == 1


def test_leave_applications_mode_reduces_nothing_whatever_the_used_cells_hold(tmp_path):
	a = _leave_of(
		tmp_path,
		{"4F_Ngày phép đã dùng 1 (auto)": 7.25, "4F_Ngày phép đã dùng 3 (final)": 8.25},
		mode="leave_applications",
	)
	assert a["used"] == 0
	assert a["manual_used"] == 1  # the cell HR typed, not the final one
	assert _leave_of(tmp_path, {})["manual_used"] == 0  # lark_adjustment: the days are in `used`


def test_the_allocation_takes_the_accrual_cell_of_the_base_with_its_14_day_and_14_workday_rules(tmp_path):
	# ERP's month count says 12 + 1 + 2 = 15; the Base held one month back (a month under 14 workdays).
	planned = _plan_with(tmp_path, {"1F_Số phép từ đầu năm 3 (final)": 11})
	assert by_key(planned["leave"])[f"{F.LEAVE}:recLeaveTA"]["new_leaves_allocated"] == 14
	assert planned["report"]["leave_accrual_differs_from_lark"] == 1
	# A row without the cell falls back to ERP's own count.
	planned = _plan_with(tmp_path, {}, drop=("1F_Số phép từ đầu năm 3 (final)",))
	assert by_key(planned["leave"])[f"{F.LEAVE}:recLeaveTA"]["new_leaves_allocated"] == 15


def test_a_row_made_after_the_first_month_counts_from_its_creation_month_as_the_base_does():
	official, as_of = date(2025, 3, 1), date(2026, 9, 20)
	assert M.accrued_days(2026, official, None, as_of) == 9  # row made in January: January to September
	assert (
		M.accrued_days(2026, official, None, as_of, date(2026, 7, 10)) == 3
	)  # row made in July: July to September
	# A row of another year, or an official contract of the year itself, ignores the creation month.
	assert M.accrued_days(2026, official, None, as_of, date(2025, 7, 10)) == 9
	assert M.accrued_days(2026, date(2026, 5, 4), None, as_of, date(2026, 2, 1)) == 5
