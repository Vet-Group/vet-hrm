"""Pure part of the Lark profile import: read the dump, map its records to ERP values, list what is skipped and why.

No frappe here, so the mapping is tested without a site; `lark_import` writes what `plan` returns. A dump is what
`scripts/dump_lark_hrm.py` writes: `_meta.json` and one `<table_id>.json` (a list of `{"record_id", "fields"}`) per
table of `lark_fields.ALLOW`. Any field outside the allow-list is dropped on load. Dates are days in Asia/Bangkok.

The plan's report holds counts and record ids only: never a person's name, e-mail, phone or number.
"""

import collections
import json
import math
import os
import re
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

from vet_hrm import lark_fields as F

# Asia/Bangkok has had no daylight saving since 1920: a fixed offset needs no tz database (Windows has none).
TZ = timezone(timedelta(hours=7), "Asia/Bangkok")
MAX_DUMP_AGE = timedelta(hours=48)
# ERP becomes the master of HR data: Lark imports stop, unless this site config flag says otherwise.
CUTOVER = date(2027, 1, 1)
# The pay is copied for the last time in the evening of this day; a pay row made later is added in ERP.
LAST_PAY_COPY = date(2026, 12, 30)
CUTOVER_FLAG = "vet_hrm_import_after_cutover"
# The Base closes the payroll of December in January: only that month's attendance and payslips may still be copied.
DECEMBER, DECEMBER_UNTIL = "2026-12", date(2027, 1, 31)
DECEMBER_FLAG = "vet_hrm_december_load_allowed"

# Form of address (table 1.3) or the gender lookup → ERPNext Gender. "Bác" is used for both, so it falls back on the
# gender lookup.
GENDER = {
	"Cô": "Female",
	"Chị": "Female",
	"Dì": "Female",
	"Bà": "Female",
	"Nữ": "Female",
	"Anh": "Male",
	"Chú": "Male",
	"Ông": "Male",
	"Cậu": "Male",
	"Thầy": "Male",
	"Nam": "Male",
}
MARITAL = {"Độc thân": "Single", "Đã kết hôn": "Married"}
TRANSFER = "Điều chuyển"
# Table 2.5; a transfer takes config `transfer_status`. An empty status is an employee at work.
WORK_STATUS = {"": "Active", "Đang làm việc": "Active", "Nghỉ thai sản": "Active", "Đã nghỉ việc": "Left"}
EMPLOYEE_STATUSES = ("Active", "Inactive", "Suspended", "Left")
OFFICIAL = "Chính thức"
# Options of table 23 `4M_Loại tài liệu`, the Select of VET Employment Contract.document_kind.
DOCUMENT_KINDS = ("Quyết định", "Hợp đồng lao động", "Phụ lục hợp đồng")
# Options of table 2.5, the Select of Employee.custom_vn_work_status ("Nghỉ thai sản" keeps the Employee Active).
WORK_STATUSES = ("Đang làm việc", "Điều chuyển", "Đã nghỉ việc", "Nghỉ thai sản")
# Table 1.5: the tax method of a stage that is not official comes from its coefficient (0.1 = 10 % withheld, empty = none).
TAX_PROGRESSIVE, TAX_TEN_PERCENT, TAX_NONE = "Progressive", "10%", "None"
# Options of table 23 `4M_HĐ-Loại HĐ`, the Select of VET Employment Contract.contract_type.
CONTRACT_TYPES = (
	"Có thời hạn",
	"Không thời hạn",
	"Thử việc",
	"Dịch vụ",
	"Điện tử",
	"Lời nói",
	"Thay đổi chức vụ",
	"Thay đổi mức đóng BHXH",
)
# The companies of the Base: all map to config `company` unless config `companies` says otherwise.
LARK_COMPANIES = ("VET GROUP", "VET Books", "VETaz")
CONTRACT_ACTIVE, CONTRACT_EXPIRED = "Còn hiệu lực", "Hết hạn"
# Fields ERPNext requires on an Employee: a row missing one is skipped.
REQUIRED = ("employee_number", "first_name", "gender", "date_of_birth", "date_of_joining", "company")
# A holiday on a Saturday counts half a day from this date (Base rule of table 2.2).
HALF_SATURDAY_FROM = date(2026, 11, 1)
# A dump holding fewer records of a table than this is empty or cut: the Base has staff.
MIN_RECORDS = {F.EMPLOYEES: 1}
# A pay dump without a salary row would cancel every assignment the import made.
PAY_MIN_RECORDS = {F.HISTORY: 1}
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")  # only shapes ERPNext accepts
PHONE = re.compile(r"[0-9 +_\-,.*#()]{1,20}")  # what Frappe accepts in a Phone field
SUNDAY = "Chủ nhật"
# Where the days used come from: one Leave Adjustment of the days Lark counts, or the Leave Applications that carry the
# requests (`requests.lark_carry_over`), which deduct on their own.
LARK_ADJUSTMENT, LEAVE_APPLICATIONS = "lark_adjustment", "leave_applications"
LEAVE_USED = (LARK_ADJUSTMENT, LEAVE_APPLICATIONS)


# ---------------------------------------------------------------- dump and config


def load_dump(path, pay: bool = False) -> dict:
	"""The records of every allow-listed table by table id, `dumped_at`, the number of dropped fields and the
	allow-listed fields Lark did not know when the dump was made (`ignored_fields`, by table id). A dump whose record
	counts differ from `_meta.json`, or that holds fewer than `MIN_RECORDS`, is refused. `pay`: a pay dump
	(`PAY_FIELDS`); a profile dump is never taken for one, nor the other way round."""
	root = Path(path)
	meta_file = root / "_meta.json"
	if not meta_file.is_file():
		raise ValueError("the dump has no _meta.json")
	meta = json.loads(meta_file.read_text(encoding="utf-8"))
	allow, version = (F.PAY_FIELDS, F.PAY_VERSION) if pay else (F.ALLOW, F.VERSION)
	if bool(meta.get("pay")) != pay:
		raise ValueError(
			"the folder holds a pay dump, not a profile dump"
			if meta.get("pay")
			else "the folder holds a profile dump, not a pay dump"
		)
	if meta.get("allow_list_version") != version:
		raise ValueError(
			f"the dump was made with allow-list version {meta.get('allow_list_version')}, not {version}"
		)
	dumped_at = moment(meta.get("dumped_at"))
	if not dumped_at:
		raise ValueError("_meta.json has no dumped_at")
	counts = meta.get("records")
	if not isinstance(counts, dict):
		raise ValueError("_meta.json has no record counts: dump again")
	tables, dropped = {}, 0
	for table_id, allowed in allow.items():
		file = root / f"{table_id}.json"
		if not file.is_file():
			raise ValueError(f"the dump has no {table_id}.json")
		rows = json.loads(file.read_text(encoding="utf-8"))
		if not isinstance(rows, list):
			raise ValueError(f"{table_id}.json must be a list")
		if counts.get(table_id) != len(rows):
			raise ValueError(
				f"{table_id}.json holds {len(rows)} records, _meta.json says {counts.get(table_id)}"
			)
		records = []
		for record in rows:
			if not isinstance(record, dict):
				raise ValueError(f"{table_id}.json has a record that is not an object")
			record_id, fields = record.get("record_id"), record.get("fields", {})
			if not isinstance(record_id, str) or not record_id:
				raise ValueError(f"{table_id}.json has a record without record_id")
			if not isinstance(fields, dict):
				raise ValueError(f"{table_id}.json has fields that are not an object")
			dropped += sum(1 for name in fields if name not in allowed)
			records.append(
				{
					"record_id": record_id,
					"fields": {name: value for name, value in fields.items() if name in allowed},
				}
			)
		tables[table_id] = records
		minimum = (PAY_MIN_RECORDS if pay else MIN_RECORDS).get(table_id, 0)
		if len(records) < minimum:
			raise ValueError(f"{table_id}.json holds fewer than {minimum} records: the dump is cut")
	ignored = {
		table_id: sorted(names) for table_id, names in (meta.get("ignored_fields") or {}).items() if names
	}
	return {"dumped_at": dumped_at, "tables": tables, "dropped_fields": dropped, "ignored_fields": ignored}


def write_private(path, text: str) -> None:
	"""Write `text` to a file only its owner can read (0600): dumps and reports hold personal data or record ids."""
	fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
	with os.fdopen(fd, "w", encoding="utf-8") as file:
		file.write(text)
	os.chmod(path, 0o600)  # a file that existed keeps its old mode through os.open


def dump_problems(
	dumped_at: datetime, now: datetime, after_cutover_allowed: bool, december_allowed: bool = False
) -> list[str]:
	"""Why an apply must not use this dump now: too old, or past the cutover (`december_allowed` moves that to the end of
	`DECEMBER_UNTIL`, for a run that writes nothing but the month `DECEMBER`)."""
	problems = []
	today = now.astimezone(TZ).date()
	if now - dumped_at > MAX_DUMP_AGE:
		problems.append("the dump is older than 48 hours, dump again")
	if today >= CUTOVER and not after_cutover_allowed and not (december_allowed and today <= DECEMBER_UNTIL):
		problems.append(
			f"Lark imports stopped at the cutover on {CUTOVER}: ERP is the master (site config {CUTOVER_FLAG})"
		)
	return problems


def config(data: dict, as_of: date) -> dict:
	"""The import's config with its defaults; `as_of` (the dump's day) gives the default year."""
	company = data.get("company") or None
	# Owner decision 2026-12-18: every Lark company is the one ERP Company; the Lark name stays on custom_lark_company.
	companies = data.get("companies") or dict.fromkeys(LARK_COMPANIES, company)
	if not isinstance(companies, dict):
		raise ValueError("config.companies must map a Lark company name to an ERP Company")
	transfer = data.get("transfer_status") or "Active"
	if transfer not in EMPLOYEE_STATUSES:
		raise ValueError(f"config.transfer_status must be one of {', '.join(EMPLOYEE_STATUSES)}")
	leave_used = data.get("leave_used") or LARK_ADJUSTMENT
	if leave_used not in LEAVE_USED:
		raise ValueError(f"config.leave_used must be one of {', '.join(LEAVE_USED)}")
	year = int(data.get("year") or as_of.year)
	return {
		"company": company,
		"companies": {name: erp for name, erp in companies.items() if erp},
		"transfer_status": transfer,
		"leave_type": data.get("leave_type") or "Phép năm",
		"leave_used": leave_used,
		"year": year,
		"holiday_list_name": data.get("holiday_list_name") or f"VET {year}",
	}


# ---------------------------------------------------------------- cells


def staff_code(code: str) -> str:
	"""An employee code as ERP keeps it, "VET" and at least three digits: "VET59" and "vet 59" become "VET059". The Base
	pads the codes typed by hand, never the ones it counts itself. A code of another form stays as it is."""
	found = re.fullmatch(r"VET[\s-]*(\d+)", code, re.IGNORECASE | re.ASCII)
	return f"VET{int(found[1]):03d}" if found else code


def text(value) -> str:
	"""The text a cell shows: text segments joined, a select or link by its text, a number as text."""
	if value is None or isinstance(value, bool):
		return ""
	if isinstance(value, int | float):
		return str(int(value)) if float(value).is_integer() else str(value)
	if isinstance(value, str):
		return value.strip()
	if isinstance(value, dict):
		for key in ("text", "name", "value"):
			if value.get(key) not in (None, ""):
				return text(value[key])
		return ""
	if isinstance(value, list):
		if value and all(isinstance(item, dict) and "type" in item for item in value):
			return "".join(str(item.get("text") or "") for item in value).strip()  # rich-text segments
		return ", ".join(part for part in (text(item) for item in value) if part)
	return ""


DAY_PRECISION = 3  # Frappe's default float precision (System Settings)
# A first group starting 1-9: "0.500" and "0,500" are half a day, never five hundred.
THOUSANDS = re.compile(r"-?[1-9]\d{0,2}([.,])\d{3}(\1\d{3})*")


def number(value) -> float | None:
	"""A Lark number cell (a number, or text from a formula). In text, a separator followed by groups of exactly three
	digits, after a first group starting 1-9, is a thousands separator ("1,234", "1.234.567"); with both "," and "."
	the last one is the decimal mark; otherwise a comma is a decimal comma ("0,5", "0,500")."""
	if isinstance(value, int | float) and not isinstance(value, bool):
		return float(value)
	raw = text(value).replace(" ", "")
	if not raw:
		return None
	if "," in raw and "." in raw:
		decimal = max(",", ".", key=raw.rindex)
		raw = raw.replace("." if decimal == "," else ",", "").replace(",", ".")
	elif THOUSANDS.fullmatch(raw):
		raw = raw.replace(",", "").replace(".", "")
	else:
		raw = raw.replace(",", ".")
	try:
		return float(raw)
	except ValueError:
		return None


def link_ids(value) -> list[str]:
	"""The Lark record ids a link cell points at, whatever its shape (ids, `{"id"}` objects, `link_record_ids`)."""
	if isinstance(value, str):
		return [value] if value.startswith("rec") else []
	if isinstance(value, list):
		return [rid for item in value for rid in link_ids(item)]
	if isinstance(value, dict):
		for key in ("link_record_ids", "record_ids"):
			if key in value:
				return link_ids(value[key])
		return link_ids(value.get("record_id") or value.get("id"))
	return []


def moment(value) -> datetime | None:
	"""A Lark time as an aware datetime: epoch milliseconds, or ISO text (Asia/Bangkok when it has no offset)."""
	if isinstance(value, int | float) and not isinstance(value, bool):
		return datetime.fromtimestamp(value / 1000, UTC)
	raw = text(value).replace("/", "-")
	if not raw:
		return None
	if raw.isdigit():
		return datetime.fromtimestamp(int(raw) / 1000, UTC)
	try:
		parsed = datetime.fromisoformat(raw)
	except ValueError:
		return None
	return parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)


def day(value) -> date | None:
	"""The Asia/Bangkok day of a Lark date or time."""
	parsed = moment(value)
	return parsed.astimezone(TZ).date() if parsed else None


def iso(value: date | None) -> str | None:
	return value.isoformat() if value else None


MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def email(value) -> str | None:
	# lark-cli renders an email cell as a markdown link, "[a@b.c](mailto://a@b.c)": keep the link text.
	cell = text(value)
	link = MARKDOWN_LINK.fullmatch(cell)
	address = (link.group(1) if link else cell).lower()
	return address if EMAIL.fullmatch(address) else None


def phone(value) -> str | None:
	cell = text(value)
	return cell if PHONE.fullmatch(cell) else None


def checked(value) -> int:
	"""A Lark checkbox cell as 0 or 1."""
	return int(value is True or text(value).lower() in ("true", "1"))


def users(value) -> list[dict]:
	"""The Lark users of a user cell (`[{"id", "name"}]` from lark-cli); an e-mail rides along only when the dump
	added one (`enterprise_email`, the address the Lark login of ERP links by, or `email`)."""
	cells = value if isinstance(value, list) else [value]
	return [
		{"id": str(cell["id"]), "email": email(cell.get("enterprise_email") or cell.get("email"))}
		for cell in cells
		if isinstance(cell, dict) and cell.get("id")
	]


def legacy_key(table_id: str, record_id: str) -> str:
	return f"{table_id}:{record_id}"


# ---------------------------------------------------------------- rows


def history(dump: dict) -> tuple[dict[str, list[dict]], dict[str, str]]:
	"""Table 21 rows by employee record id (oldest first), and the employee record id of each table 21 record."""
	by_employee: dict[str, list[dict]] = {}
	employee_of: dict[str, str] = {}
	for record in dump["tables"][F.HISTORY]:
		f = record["fields"]
		ids = link_ids(f.get("NV-ID"))
		if not ids:
			continue
		employee_of[record["record_id"]] = ids[0]
		by_employee.setdefault(ids[0], []).append(
			{
				"date": day(f.get("4M_Ngày áp dụng")),
				"department": text(f.get("4M_LS-Phòng ban")),
				"designation": text(f.get("4M_LS-Chức danh")),
				"position": text(f.get("4M_LS-Chức vụ")),
				"company": text(f.get("4M_LS-Công ty")),
				"branch": text(f.get("4M_LS Chi nhánh")),
				"stage": text(f.get("4M_LS-Giai đoạn")),
				"marital": text(f.get("4M_Tình trạng hôn nhân 1 (mới)")),
				"dependants": number(f.get("2M_NPT-Số người 2 (manual))")),
				"signed": day(f.get("2M_HĐLĐ Ngày ký (manual)")),
			}
		)
	for rows in by_employee.values():
		rows.sort(key=lambda row: row["date"] or date.min)
	return by_employee, employee_of


def _kept(rows: list[dict], column: str) -> str | None:
	"""`column` of the latest of `rows` (oldest first). HR leaves the title and the branch empty on a row that only changes
	the pay: the last one written still holds then, unless a later row names another department."""
	value = department = None
	for row in rows:
		named = row.get("department")
		if named and department and named != department:
			value = None
		department = named or department
		value = row.get(column) or value
	return value


def employee(record: dict, rows: list[dict], conf: dict, as_of: date | None = None) -> tuple[dict, list[str]]:
	"""Employee values of a table 20 record, its current position from the latest table 21 row (`_kept` for the title,
	the branch and the position it leaves empty), and its problems: `plan` skips the record on any but `NOT_BLOCKING`."""
	f = record["fields"]
	effective = [row for row in rows if not as_of or (row.get("date") and row["date"] <= as_of)]
	last = effective[-1] if effective else {}
	stt = number(f.get("1M_STT"))
	status_text = text(f.get("4M_Tình trạng LV hiện tại"))
	status = conf["transfer_status"] if status_text == TRANSFER else WORK_STATUS.get(status_text)
	signed = [row["signed"] for row in rows if row["signed"]]
	joined = day(f.get("4M_Ngày gia nhập VET (manual)")) or (min(signed) if signed else None)
	relieved = day(f.get("4M_NV-Ngày nghỉ việc"))
	official = min(
		(row["date"] for row in effective if row.get("stage") == OFFICIAL and row.get("date")), default=None
	)
	handover = link_ids(f.get("NV-ID Người nhận bàn giao"))
	values = {
		"custom_lark_legacy_key": legacy_key(F.EMPLOYEES, record["record_id"]),
		"employee_number": staff_code(text(f.get("2M_NV-ID (manual)")) or (f"VET{int(stt)}" if stt else "")),
		"first_name": text(f.get("2M_CN-Họ và tên 2 (manual)")),
		"gender": GENDER.get(text(f.get("4M_Danh xưng"))) or GENDER.get(text(f.get("4L_CN-Giới tính"))),
		"date_of_birth": iso(day(f.get("4M_Ngày sinh"))),
		"date_of_joining": iso(joined),
		# No company in Lark (no history row, or an empty cell): config `company`; an unknown one: skipped.
		"company": conf["companies"].get(last["company"]) if last.get("company") else conf["company"],
		"custom_lark_company": last.get("company") or None,
		"status": status,
		"relieving_date": iso(relieved),
		"department_name": last.get("department") or text(f.get("4M_Phòng ban (NS nhập)")),
		"designation": _kept(effective, "designation"),
		"branch": _kept(effective, "branch"),
		"employment_type": last.get("stage") or None,
		"marital_status": MARITAL.get(
			text(f.get("4M_CN-Tình trạng hôn nhân 2 (manual)")) or last.get("marital", "")
		),
		"personal_email": email(f.get("4M_CN-Email cá nhân")),
		"company_email": email(f.get("4M_CN-Email công ty")),
		"cell_number": text(f.get("4M_Số điện thoại 2 (manual)")) or None,
		"custom_vn_dependants": int(last.get("dependants") or 0),
		"custom_vn_work_status": status_text or None,
		"custom_vn_position": _kept(effective, "position"),
		# Formula fields of the Base are recomputed from their inputs, never copied.
		"final_confirmation_date": iso(official),
		"custom_probation_start": iso(day(f.get("2M_TV-Bắt đầu thử việc (manual)"))),
		"scheduled_confirmation_date": iso(day(f.get("2M_TV-Kết thúc thử việc (manual)"))),
		"resignation_letter_date": iso(day(f.get("4M_NV-Ngày nộp đơn xin nghỉ"))),
		"reason_for_leaving": text(f.get("4M_NV-Lý do nghỉ việc")) or None,
		"bio": text(f.get("Công việc đã làm và vị trí đảm nhận trước khi vào VET")) or None,
		"education": education(f),
		"internal_work_history": work_history(rows, conf),
		"handover_key": legacy_key(F.EMPLOYEES, handover[0]) if handover else None,
		# Personal data (permlevel 7: HR only).
		"emergency_phone_number": phone(f.get("4M_Số điện thoại liên hệ khẩn cấp")),
		"permanent_address": text(f.get("4M_CN-Địa chỉ thường trú")) or None,
		"current_address": text(f.get("4M_CN-Địa chỉ tạm trú")) or None,
		"custom_vn_citizen_id": text(f.get("4M_CN-Số CCCD/Mã định danh")) or None,
		"custom_vn_citizen_id_date": iso(day(f.get("4M_CN-Ngày cấp"))),
		"custom_vn_citizen_id_place": text(f.get("4M_CN-Nơi cấp")) or None,
		"custom_vn_hometown_province": text(f.get("4M_CN-Tỉnh Thành Nơi sinh/ Quê quán")) or None,
		"custom_vn_hometown_ward": text(f.get("4M_CN-Phường Xã Quê quán")) or None,
		"custom_vn_social_insurance_no": text(f.get("4M_BHXH-Số sổ BHXH")) or None,
		"custom_vn_health_insurance_place": text(f.get("4M_BHXH-Nơi đăng ký khám chữa bệnh")) or None,
		"custom_vn_si_registered": checked(f.get("2M_BHXH-Đã báo tăng")),
		"custom_vn_si_deregistered_on": iso(day(f.get("2M_BHXH-Ngày báo giảm"))),
		"custom_vn_si_deregister_reason": text(f.get("2M_BHXH-Lý do báo giảm")) or None,
	}
	reasons = [field for field in REQUIRED if not values[field]]
	dates = [row["date"] for row in rows if row.get("date")]
	if len(dates) != len(set(dates)):
		values["internal_work_history"] = []
		reasons.append("history_same_day_conflict")
	if not status:
		reasons.append("status")
	elif status == "Left" and not relieved:
		reasons.append("relieving_date")
	# ERPNext's own Employee checks, named here instead of a bare error type at insert.
	born = day(f.get("4M_Ngày sinh"))
	if born and as_of and born > as_of:
		reasons.append("date_of_birth_in_future")
	if born and joined and born > joined:
		reasons.append("date_of_birth_after_joining")
	if relieved and joined and relieved < joined:
		reasons.append("relieving_before_joining")
	for field, cell in (
		("personal_email", "4M_CN-Email cá nhân"),
		("company_email", "4M_CN-Email công ty"),
		("emergency_phone_number", "4M_Số điện thoại liên hệ khẩn cấp"),
	):
		if text(f.get(cell)) and not values[field]:
			reasons.append(f"{field}_invalid")
	return values, reasons


def education(f: dict) -> list[dict]:
	"""`Employee.education` rows of a table 20 record: the degree, then the other certificates, if any."""
	school, level, major = (
		text(f.get("4M_CN-Trường Đại học")),
		text(f.get("4M_CN-Trình độ")),
		text(f.get("4M_CN-Chuyên ngành")),
	)
	rows = []
	if school or level or major:
		rows.append(
			{"school_univ": school or None, "qualification": level or None, "maj_opt_subj": major or None}
		)
	if other := text(f.get("4M_CN-Bằng cấp - chứng chỉ khác (nếu có)")):
		rows.append(
			{"school_univ": None, "qualification": "Bằng cấp - chứng chỉ khác", "maj_opt_subj": other}
		)
	return rows


def work_history(rows: list[dict], conf: dict) -> list[dict]:
	"""`Employee.internal_work_history`: one row per dated table 21 row, each ending the day before the next starts.
	The department is a name and a company here; the import turns it into the Department."""
	dated = [row for row in rows if row.get("date")]
	return [
		{
			"from_date": iso(row["date"]),
			"to_date": iso(dated[i + 1]["date"] - timedelta(days=1)) if i + 1 < len(dated) else None,
			"department_name": row.get("department") or None,
			"company": conf["companies"].get(row["company"]) if row.get("company") else conf["company"],
			"designation": row.get("designation") or None,
			"branch": row.get("branch") or None,
		}
		for i, row in enumerate(dated)
	]


def dependant(record: dict) -> tuple[str | None, dict, list[str]]:
	"""The employee record id, the `VET Employee Dependant` row and the skip reasons of a table 22 record."""
	f = record["fields"]
	ids = link_ids(f.get("NV-ID"))
	row = {
		"lark_legacy_key": legacy_key(F.DEPENDANTS, record["record_id"]),
		"full_name": text(f.get("4M_Tên NPT")),
		"relation": text(f.get("4M_Vai trò của NPT với NS")) or None,
		"birth_date": iso(day(f.get("4M_BHXH-Năm sinh"))),
		"tax_id": text(f.get("4M_Mã số thuế TNCN")) or None,
		"registered_from": iso(day(f.get("4M_NPT-Ngày báo tăng"))),
	}
	reasons = ([] if ids else ["employee"]) + ([] if row["full_name"] else ["full_name"])
	return (ids[0] if ids else None), row, reasons


def contract(record: dict, employee_of: dict[str, str], as_of: date) -> tuple[str | None, dict, list[str]]:
	"""The employee record id (through the linked table 21 row), the `VET Employment Contract` values and the skip
	reasons of a table 23 record. The status is as of the dump's day."""
	f = record["fields"]
	history_ids = link_ids(f.get("LS-ID"))
	employee_id = employee_of.get(history_ids[0]) if history_ids else None
	stt = number(f.get("1M_STT"))
	kind = text(f.get("4M_HĐ-Loại HĐ"))
	document = text(f.get("4M_Loại tài liệu"))
	end = day(f.get("4M_VB Ngày kết thúc"))
	values = {
		"lark_legacy_key": legacy_key(F.CONTRACTS, record["record_id"]),
		"contract_type": kind or None,
		"document_kind": document or None,
		"contract_number": f"VB{int(stt)}" if stt else None,
		"sign_date": iso(day(f.get("2M_ Ngày ban hành"))),
		"start_date": iso(day(f.get("4M_VB Ngày bắt đầu"))),
		"end_date": iso(end),
		"status": CONTRACT_EXPIRED if end and end < as_of else CONTRACT_ACTIVE,
	}
	reasons = []
	if not employee_id:
		reasons.append("employee")
	if not values["start_date"]:
		reasons.append("start_date")
	if kind and kind not in CONTRACT_TYPES:
		reasons.append("contract_type")
	if document and document not in DOCUMENT_KINDS:
		reasons.append("document_kind")
	return employee_id, values, reasons


def holidays(dump: dict, year: int) -> list[dict]:
	"""One Holiday row per day of each table 2.2 range in `year`, and every other Sunday of the year as the weekly day
	off (hrms counts a leave day only outside the list), by date; [] when Lark has no holiday in `year`."""
	out: dict[date, dict] = {}
	for record in dump["tables"][F.HOLIDAYS]:
		f = record["fields"]
		start = day(f.get("Ngày Dương lịch bắt đầu"))
		label = text(f.get("Year"))
		if not start or (label and label != str(year)):
			continue
		end = day(f.get("Ngày Dương lịch kết thúc")) or start
		name, lunar = text(f.get("Tên ngày lễ")), text(f.get("Ngày Âm lịch"))
		description = f"{name} ({lunar})" if lunar else name
		for ordinal in range(start.toordinal(), end.toordinal() + 1):
			current = date.fromordinal(ordinal)
			if current.year == year:
				out[current] = {
					"holiday_date": current.isoformat(),
					"description": description,
					"is_half_day": int(current.weekday() == 5 and current >= HALF_SATURDAY_FROM),
					"weekly_off": 0,
				}
	if not out:
		return []
	sunday = date(year, 1, 1) + timedelta(days=(6 - date(year, 1, 1).weekday()) % 7)
	while sunday.year == year:
		out.setdefault(
			sunday,
			{"holiday_date": sunday.isoformat(), "description": SUNDAY, "is_half_day": 0, "weekly_off": 1},
		)
		sunday += timedelta(days=7)
	return [out[key] for key in sorted(out)]


def lark_users(dump: dict) -> tuple[dict[str, dict], dict[str, list[str]]]:
	"""The one Lark user (`{"id", "email"}`) of each employee record id from table 19, and what is left out by reason:
	an employee with two Lark users or a Lark user on two employees gets none (one Lark user per employee)."""
	found: dict[str, dict[str, dict]] = {}
	problems = collections.defaultdict(list)
	for record in dump["tables"][F.USERS]:
		f = record["fields"]
		ids, cells = link_ids(f.get("NV-ID")), users(f.get("2M_User Lark"))
		if not ids or not cells:
			problems["no_user" if ids else "no_employee"].append(legacy_key(F.USERS, record["record_id"]))
			continue
		for employee_id in set(ids):
			for cell in cells:
				found.setdefault(employee_id, {})[cell["id"]] = cell
	employees_per_user = collections.Counter(user_id for cells in found.values() for user_id in cells)
	out = {}
	for record_id, cells in found.items():
		if len(cells) > 1:
			problems["employee_with_two_lark_users"].append(legacy_key(F.EMPLOYEES, record_id))
		elif employees_per_user[next(iter(cells))] > 1:
			problems["lark_user_on_two_employees"].append(legacy_key(F.EMPLOYEES, record_id))
		else:
			out[record_id] = next(iter(cells.values()))
	return out, dict(problems)


def stage(record: dict) -> tuple[dict, list[str]]:
	"""The Employment Type values of a table 1.5 record and its skip reasons."""
	f = record["fields"]
	problems = []
	parsed = {}
	for field, column in (
		("custom_vn_is_official", "Chính thức =1"),
		("custom_vn_tax_method", "Tính điểm giai đoạn"),
		("custom_vn_standard_day_reduction", "21. NGT-Ngày giảm trừ Công chuẩn"),
	):
		raw = f.get(column)
		value = number(raw)
		if text(raw) and (value is None or not math.isfinite(value)):
			problems.append(field)
			value = None
		parsed[field] = value
	flag = parsed["custom_vn_is_official"]
	if flag not in (None, 0, 1):
		problems.append("custom_vn_is_official")
	official = flag == 1
	coefficient = parsed["custom_vn_tax_method"]
	if official:
		tax = TAX_PROGRESSIVE
	elif not coefficient:
		tax = TAX_NONE
	else:
		tax = TAX_TEN_PERCENT if abs(coefficient - 0.1) < 1e-9 else None
	values = {
		"employee_type_name": text(f.get("21. Giai đoạn")),
		"custom_vn_stage_code": text(f.get("21. Mã giai đoạn")) or None,
		"custom_vn_is_official": int(official),
		"custom_vn_tax_method": tax,
		"custom_vn_standard_day_reduction": parsed["custom_vn_standard_day_reduction"] or 0,
	}
	return values, sorted(
		set(
			problems
			+ [field for field in ("employee_type_name", "custom_vn_tax_method") if not values[field]]
		)
	)


def approvers(dump: dict) -> dict[tuple[str, str], list[str]]:
	"""Table 53: the Lark user ids approving the requests of a (department, title), for ERP's leave approvers."""
	out: dict[tuple[str, str], list[str]] = {}
	for record in dump["tables"][F.DEPARTMENTS]:
		f = record["fields"]
		ids = out.setdefault((text(f.get("Phòng ban")), text(f.get("Chức danh"))), [])
		ids += [cell["id"] for cell in users(f.get("Người duyệt")) if cell["id"] not in ids]
	return {pair: ids for pair, ids in out.items() if ids}


def accrued_days(
	year: int, official: date | None, joined: date | None, as_of: date, created: date | None = None
) -> int:
	"""Leave days earned this year by `as_of`: one a month from the month of the official contract, or, for one official
	before the year, from the month the Base row was created (January unless it was made later), plus one when the
	employee joined more than five years before. The Base's "14 workdays" test needs attendance (phase 3)."""
	months = 0
	if official and official.year <= year:
		row_start = created if created and created.year == year else date(year, 1, 1)
		start = official if official.year == year else row_start
		end = min(as_of, date(year, 12, 31))
		months = max(0, (end.year - start.year) * 12 + end.month - start.month + 1)
	senior = bool(joined) and (as_of.year - 5, as_of.month, as_of.day) > (
		joined.year,
		joined.month,
		joined.day,
	)
	return months + int(senior)


def leave(
	record: dict,
	rows_of: dict[str, list[dict]],
	joined_of: dict[str, date | None],
	conf: dict,
	as_of: date,
	relieved_of: dict[str, date | None] | None = None,
) -> tuple[str | None, dict | None, list[str]]:
	"""The employee record id, the allocation values and the skip reasons of a table 26 record of `conf["year"]`;
	(None, None, []) for a row of another year. Extra days ("Cộng thêm": last year's leftover and manual extras) go
	into the allocation, because hrms allows one Leave Adjustment per allocation: that one reduces by the days used.
	The days earned are the Base's own accrual cell plus its seniority day; ERP's month count (nothing accrues after
	the relieving date) is used only for a row without it."""
	f = record["fields"]
	created = day(f.get("1F_Thời gian tạo"))
	year = conf["year"]
	if not created or created.year != year:
		return None, None, []
	ids = link_ids(f.get("NV-ID"))
	if not ids:
		return None, None, ["employee"]
	if ids[0] not in joined_of:
		# Days earned need the employee's dates: without its record the allocation in ERP stays as it is.
		return ids[0], None, ["employee_not_in_dump"]
	rows = rows_of.get(ids[0], [])
	official = min((row["date"] for row in rows if row["stage"] == OFFICIAL and row["date"]), default=None)
	joined = joined_of.get(ids[0])
	relieved = (relieved_of or {}).get(ids[0])
	accrued = accrued_days(year, official, joined, min(as_of, relieved) if relieved else as_of, created)
	lark = number(f.get("1F_Số phép từ đầu năm 3 (final)"))
	extra, manual = (
		number(f.get("2M_Nghỉ phép (Cộng thêm)")),
		number(f.get("2M_Ngày phép đã dùng thêm 2 (manual)")),
	)
	senior = number(f.get("1F_2. Thâm niên trên 5 năm"))
	final, auto = (
		number(f.get("4F_Ngày phép đã dùng 3 (final)")),
		number(f.get("4F_Ngày phép đã dùng 1 (auto)")),
	)
	if any(abs(v) > 366 for v in (lark, extra, manual, senior, final, auto) if v is not None):
		return ids[0], None, ["leave_days_out_of_range"]  # a misread number, not a year of leave
	# What Lark counts as used: its final cell, else HR's manual days plus the automatic ones.
	used = final if final is not None else (manual or 0) + (auto or 0)
	# The Base's own accrual (14 days in the contract month, 14 workdays in the month) is the rule until the cutover:
	# ERP's month count is the fallback for a row without it.
	earned = lark + (senior or 0) if lark is not None else accrued
	values = {
		"custom_lark_legacy_key": legacy_key(F.LEAVE, record["record_id"]),
		"from_date": max(date(year, 1, 1), joined or date(year, 1, 1)).isoformat(),
		"to_date": date(year, 12, 31).isoformat(),
		# Frappe saves a Float at the system precision (3 by default): round first, so a re-run compares equal.
		"new_leaves_allocated": round(earned + (extra or 0), DAY_PRECISION),
		"used": round(used, DAY_PRECISION) if conf["leave_used"] == LARK_ADJUSTMENT else 0,
		# HR's own used days are not requests, so Leave Applications cannot carry them: a ledger line of their own.
		"manual_used": 0 if conf["leave_used"] == LARK_ADJUSTMENT else round(manual or 0, DAY_PRECISION),
		"shortfall": 0,
		"differs_from_lark": lark is not None and lark + (senior or 0) != accrued,
	}
	# hrms refuses a Reduce adjustment beyond the balance (allow_negative aside): the allocation stays, the adjustment
	# stops at the days allocated and the report counts the days short.
	if values["used"] > values["new_leaves_allocated"] > 0:
		values["shortfall"] = round(values["used"] - values["new_leaves_allocated"], DAY_PRECISION)
		values["used"] = values["new_leaves_allocated"]
	# HR's own days are a ledger line, which hrms does not refuse: counted as the Base does, only reported.
	if not values["shortfall"] and values["manual_used"] > values["new_leaves_allocated"] > 0:
		values["shortfall"] = round(values["manual_used"] - values["new_leaves_allocated"], DAY_PRECISION)
	return ids[0], values, ([] if values["new_leaves_allocated"] > 0 else ["no_days"])


# ---------------------------------------------------------------- plan


NOT_BLOCKING = {"personal_email_invalid", "company_email_invalid", "emergency_phone_number_invalid"}


def plan(dump: dict, conf: dict) -> dict:
	"""Everything the import writes, as plain values, with the skipped records and their reasons."""
	as_of = dump["dumped_at"].astimezone(TZ).date()
	tables = dump["tables"]
	skipped: dict[str, list[dict]] = {}
	unmapped: set[str] = set()

	def skip(step: str, table_id: str, record_id: str, reasons: list[str]) -> None:
		skipped.setdefault(step, []).append({"record": legacy_key(table_id, record_id), "reasons": reasons})

	departments, dropped_departments = set(), []
	for record in tables[F.DEPARTMENTS]:
		name, lark_company = text(record["fields"].get("Phòng ban")), text(record["fields"].get("Công ty"))
		company = conf["companies"].get(lark_company) if lark_company else conf["company"]
		if name and company:
			departments.add((name, company))
		else:
			dropped_departments.append(legacy_key(F.DEPARTMENTS, record["record_id"]))
			if lark_company and not company:
				unmapped.add(lark_company)

	stages = []
	for record in tables[F.STAGES]:
		values, reasons = stage(record)
		if reasons:
			skip("stages", F.STAGES, record["record_id"], reasons)
		else:
			stages.append(values)

	rows_of, employee_of = history(dump)
	users_of, user_problems = lark_users(dump)
	employees, joined_of, relieved_of, emptied = [], {}, {}, collections.defaultdict(list)
	lark_emails = {}
	for record in tables[F.EMPLOYEES]:
		rows = rows_of.get(record["record_id"], [])
		values, reasons = employee(record, rows, conf, as_of)
		user = users_of.get(record["record_id"])
		values["custom_lark_user_id"] = user["id"] if user else None
		if user and user["email"]:
			lark_emails[values["custom_lark_legacy_key"]] = user["email"]
		if rows and rows[-1]["company"] and not values["company"]:
			unmapped.add(rows[-1]["company"])
		joined_of[record["record_id"]] = (
			date.fromisoformat(values["date_of_joining"]) if values["date_of_joining"] else None
		)
		relieved_of[record["record_id"]] = (
			date.fromisoformat(values["relieving_date"]) if values["relieving_date"] else None
		)
		# A bad e-mail address is left empty (and counted), it does not keep the employee out.
		for reason in reasons:
			if reason in NOT_BLOCKING:
				# Left out, not emptied: a new Employee gets no value, a known one keeps the value it has.
				values.pop(reason.removesuffix("_invalid"))
				emptied[reason].append(legacy_key(F.EMPLOYEES, record["record_id"]))
		if blocking := [r for r in reasons if r not in NOT_BLOCKING]:
			skip("employees", F.EMPLOYEES, record["record_id"], blocking)
		else:
			employees.append(values)

	dependants: dict[str, list[dict]] = {}
	for record in tables[F.DEPENDANTS]:
		employee_id, row, reasons = dependant(record)
		if reasons:
			skip("dependants", F.DEPENDANTS, record["record_id"], reasons)
		elif employee_id is not None:
			dependants.setdefault(legacy_key(F.EMPLOYEES, employee_id), []).append(row)
		else:
			skip("dependants", F.DEPENDANTS, record["record_id"], ["employee"])

	contracts = []
	for record in tables[F.CONTRACTS]:
		employee_id, values, reasons = contract(record, employee_of, as_of)
		if reasons:
			skip("contracts", F.CONTRACTS, record["record_id"], reasons)
		elif employee_id is not None:
			contracts.append({**values, "employee_key": legacy_key(F.EMPLOYEES, employee_id)})
		else:
			skip("contracts", F.CONTRACTS, record["record_id"], ["employee"])

	allocations, other_years, differs, capped = [], 0, 0, []
	for record in tables[F.LEAVE]:
		employee_id, values, reasons = leave(record, rows_of, joined_of, conf, as_of, relieved_of)
		if reasons:
			skip("leave", F.LEAVE, record["record_id"], reasons)
		elif values is None:
			other_years += 1
		elif employee_id is None:
			skip("leave", F.LEAVE, record["record_id"], ["employee"])
		else:
			differs += values.pop("differs_from_lark")
			if shortfall := values.pop("shortfall"):
				capped.append(
					{
						"record": values["custom_lark_legacy_key"],
						"reasons": ["used_exceeds_allocation"],
						"shortfall": shortfall,
					}
				)
			allocations.append({**values, "employee_key": legacy_key(F.EMPLOYEES, employee_id)})

	return {
		"as_of": as_of,
		"departments": sorted(departments),
		"designations": sorted(
			{row["designation"] for rows in rows_of.values() for row in rows if row["designation"]}
		),
		"branches": sorted({row["branch"] for rows in rows_of.values() for row in rows if row["branch"]}),
		"employment_types": sorted({v["employment_type"] for v in employees if v["employment_type"]}),
		"stages": stages,
		"employees": employees,
		"dependants": dependants,
		"contracts": contracts,
		# This year's list and next year's, once Lark has its holidays.
		"holidays": {
			year: rows for year in (conf["year"], conf["year"] + 1) if (rows := holidays(dump, year))
		},
		"leave": allocations,
		# The identity e-mail of table 19 (when the dump carries one), by employee key: read by vet_hrm.identity.
		"lark_emails": lark_emails,
		# Every record id of the dump, to list what ERP holds and the dump no longer does.
		"keys": {
			"employees": {legacy_key(F.EMPLOYEES, r["record_id"]) for r in tables[F.EMPLOYEES]},
			"contracts": {legacy_key(F.CONTRACTS, r["record_id"]) for r in tables[F.CONTRACTS]},
		},
		"report": {
			"dumped_at": dump["dumped_at"].isoformat(),
			"year": conf["year"],
			"dropped_fields": dump["dropped_fields"],
			"ignored_fields": dump["ignored_fields"],  # field names of the allow-list, no values
			"read": {table_id: len(records) for table_id, records in tables.items()},
			"unmapped_companies": sorted(unmapped),  # Lark company names: organisations, not people
			"dropped_departments": dropped_departments,  # no name, or a company not mapped
			"employee_values_not_imported": dict(emptied),  # a value ERP refuses; the employee is imported
			"leave_other_years": other_years,
			"leave_accrual_differs_from_lark": differs,
			"leave_used_exceeds_allocation": capped,  # record ids and day counts only
			"lark_users": {"matched": len(users_of), **user_problems},  # record ids only
			"skipped": skipped,
		},
	}
