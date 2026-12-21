"""The Lark Base's attendance of 2026 as plain values: a punch of table 35 and a month row of table 39.3. Pure: no Frappe.

`vet_hrm.attendance.lark_2026` writes them. Nothing here reads a position: the Base's own verdict (a valid place, the
distance in metres) is what a punch keeps.
"""

import re
from datetime import datetime

from vet_hrm import lark_fields as F
from vet_hrm import lark_map as M
from vet_hrm.lark_pay_map import month_of

YEAR = "2026"
# The Base keeps punches from this month on; the months before it hold the totals of table 39.3 only.
PUNCH_FROM = "2026-09"
LOG_TYPES = ("IN", "OUT")  # Lark's third type, "KTC", is a punch that earns nothing: the log type stays empty


CODE = re.compile(r"([A-Za-z]+)\s*0*(\d+)")


def employee_key(value) -> tuple[str, int] | None:
	"""An employee code normalised to (upper-case letters, integer of the digits): "VET053", "vet53" and "VET0053" are
	one key. None for anything else."""
	found = CODE.fullmatch(M.text(value))
	return (found.group(1).upper(), int(found.group(2))) if found else None


def _local(moment: datetime | None) -> datetime | None:
	"""A Lark time as the naive Asia/Bangkok datetime Frappe stores, to the second."""
	return moment.astimezone(M.TZ).replace(tzinfo=None, microsecond=0) if moment else None


def punch(record: dict) -> dict:
	"""The values of one table 35 record. `time` is None for a record without one. The Base's own attribution of the
	employee, `1F_NV-ID`, is a formula that returns the employee code as text: `employee_code` is its `employee_key`
	(None when it is no code), and `employee_record` the Lark record id when the cell is a link instead (None when it
	names none or several). `lark_users` are the Lark users of the punch, whichever the Base filled."""
	cells = record["fields"]
	ids = set(M.link_ids(cells.get("1F_NV-ID")))
	log_type = M.text(cells.get("4F_Check - IN - OUT")).upper()
	distance = M.number(cells.get("1F_VT-Khoảng cách (m)"))
	return {
		"record": record["record_id"],
		"key": M.legacy_key(F.ATTENDANCE, record["record_id"]),
		"time": _local(M.moment(cells.get("4M_Date - Ngày giờ tạo"))),
		"employee_record": next(iter(ids)) if len(ids) == 1 else None,
		"employee_code": None if ids else employee_key(cells.get("1F_NV-ID")),
		"lark_users": [user["id"] for user in M.users(cells.get("1F_User Lark 1 (auto)"))],
		"log_type": log_type if log_type in LOG_TYPES else None,
		"location_ok": int(M.number(cells.get("1F_Đúng vị trí = 1")) == 1),
		"distance_m": round(distance) if distance is not None and distance >= 0 else 0,
		"no_credit": M.checked(cells.get("4M_Không tính công")),
		# The Base ranks two punches of one second by this number: kept as the tie-break of the engine.
		"seq": int(M.number(cells.get("Check-ID")) or 0),
	}


def month_row(record: dict) -> dict:
	"""The values of one table 39.3 record: its month (`YYYY-MM` or None), the Lark record id of its employee (None
	when the row names none or several) and the Base's total and holiday credit (None when the total is empty)."""
	cells = record["fields"]
	ids = set(M.link_ids(cells.get("NV-ID")))
	total = M.number(cells.get("4F_Toàn bộ công được tính"))
	holiday = M.number(cells.get("4L_Lễ tết 1 (auto)"))
	return {
		"record": record["record_id"],
		"month": month_of(cells.get("4M_Year-Month")),
		"employee_record": next(iter(ids)) if len(ids) == 1 else None,
		"total": total,
		"holiday_credit": holiday or 0.0,
	}
