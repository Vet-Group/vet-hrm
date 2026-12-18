"""Office shift setup and check-in refusal guards for the existing hrms app.

Go-live remains blocked until a versioned contract permits synchronous coordinate
sanitization and trusted provenance. No asynchronous cleanup certifies a punch.
"""

from datetime import date

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import get_datetime, get_url, getdate, now_datetime
from vet_erp.contract.guards import save_guard

SHIFT = "VET Hanh chinh"
LOCATION = "DD01"
RADIUS_M = 200
START = date(2027, 1, 1)

# The Base counts a punch at any time of the day (OUT up to 23:54), so the shift window spans the whole day: a punch
# outside the window has no shift, and hrms checks the geofence only for a punch inside a shift with a location.
SHIFT_TYPE = {
	"start_time": "07:30:00",
	"end_time": "16:30:00",
	"begin_check_in_before_shift_start_time": 450,  # from 00:00
	"allow_check_out_after_shift_end_time": 449,  # to 23:59; hrms refuses a window of a full day
	"enable_auto_attendance": 0,  # công is computed by vet_hrm, never by hrms
}
MOBILE = "allow_employee_checkin_from_mobile_app"
GEOLOCATION = "allow_geolocation_tracking"
HR_ROLES = frozenset({"HR Manager", "HR User"})
CONSENT = "VET Checkin Consent"
CONSENT_PAGE = "/dong-y-cham-cong"  # vet_hrm/www: where an employee agrees to the notice
# Bump the version when the notice changes: everyone is asked again.
NOTICE_VERSION = "2026-12-19"
NOTICE = (
	"Khi chấm công, ứng dụng đọc vị trí điện thoại của bạn và gửi vị trí đó đến VET ERP để kiểm tra bạn đang ở "
	"nơi chấm công. Bản đồ trong ứng dụng do Google hiển thị, nên Google cũng nhận được vị trí của bạn trong lúc "
	"bản đồ tải. Nếu không đồng ý, bạn không chấm công được và không có công."
)
INGRESS_BLOCKED = "Chưa có đường nhận chấm công đáng tin cậy: chưa mở chấm công và chưa tính công tháng được."
VOID_REASON = "vet_checkin_void_reason"  # frappe.flags key `void` sets for the delete guard
# Level 1 of Employee Checkin: the Employee role reads it and only HR writes it, so a person cannot mark a punch valid.
FIELDS = {
	"Employee Checkin": [
		{
			"fieldname": "custom_vet_distance_m",
			"label": "Khoảng cách tới nơi chấm công (m)",
			"fieldtype": "Int",
			"read_only": 1,
			"permlevel": 1,
			"insert_after": "longitude",
		},
		{
			"fieldname": "custom_vet_location_ok",
			"label": "Trong phạm vi chấm công",
			"fieldtype": "Check",
			"read_only": 1,
			"permlevel": 1,
			"insert_after": "custom_vet_distance_m",
		},
		{
			"fieldname": "custom_vet_source",
			"label": "Nguồn chấm công",
			"fieldtype": "Select",
			"options": "\nself\nhr\nimport",
			"read_only": 1,
			"permlevel": 1,
			"insert_after": "custom_vet_location_ok",
		},
	]
}


def install():
	"""Create what is missing, never change what exists (HR may have typed the coordinates or edited the shift)."""
	create_custom_fields(FIELDS, update=True)
	if not frappe.db.exists("Shift Type", SHIFT):
		frappe.get_doc({"doctype": "Shift Type", "name": SHIFT, **SHIFT_TYPE}).insert(ignore_permissions=True)
	if not frappe.db.exists("Shift Location", LOCATION):
		frappe.get_doc(
			{"doctype": "Shift Location", "location_name": LOCATION, "checkin_radius": RADIUS_M}
		).insert(ignore_permissions=True)
	if frappe.flags.in_install == "vet_hrm":
		hold()


def hold():
	"""Check-in stays closed until `go_live`: hrms opens mobile check-in by default."""
	frappe.db.set_single_value("HR Settings", {MOBILE: 0, GEOLOCATION: 0})


def assign_all(apply: int = 0, start: str | None = None) -> dict:
	"""Shift Assignment and default shift for every active employee; a dry-run unless `apply`."""
	first = getdate(start) if start else START
	held = frappe.get_all(
		"Shift Assignment",
		filters={"docstatus": 1, "status": "Active"},
		or_filters=[["end_date", "is", "not set"], ["end_date", ">=", first]],
		fields=["employee", "shift_type"],
	)
	shifts = {}
	for row in held:
		shifts.setdefault(row.employee, set()).add(row.shift_type)
	report = {"apply": int(apply), "start": str(first), "assign": [], "default_shift": [], "other_shift": []}
	unchanged = 0
	for emp in frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "company", "date_of_joining", "default_shift"],
		order_by="name",
	):
		own = shifts.get(emp.name, set())
		if own - {SHIFT}:
			report["other_shift"].append(emp.name)
			continue
		if SHIFT not in own:
			report["assign"].append(emp.name)
			if apply:
				frappe.get_doc(
					{
						"doctype": "Shift Assignment",
						"employee": emp.name,
						"company": emp.company,
						"shift_type": SHIFT,
						"shift_location": LOCATION,
						"start_date": max(first, getdate(emp.date_of_joining or first)),
						"status": "Active",
					}
				).submit()
		if emp.default_shift != SHIFT:
			report["default_shift"].append(emp.name)
			if apply:
				frappe.db.set_value("Employee", emp.name, "default_shift", SHIFT)
		if SHIFT in own and emp.default_shift == SHIFT:
			unchanged += 1
	report["unchanged"] = unchanged
	return report


def go_live(apply: int = 0, geolocation: int = 1) -> dict:
	"""Open mobile check-in (with the geofence unless `geolocation=0`); refuses while the location is not set up."""
	problems = [INGRESS_BLOCKED]
	if not frappe.db.exists("Shift Type", SHIFT):
		problems.append(_("Thiếu Shift Type {0}").format(SHIFT))
	place = frappe.db.get_value(
		"Shift Location", LOCATION, ["latitude", "longitude", "checkin_radius"], as_dict=True
	)
	if not place:
		problems.append(_("Thiếu Shift Location {0}").format(LOCATION))
	elif geolocation and not (place.latitude and place.longitude and place.checkin_radius > 0):
		problems.append(_("Shift Location {0} cần vĩ độ, kinh độ và bán kính").format(LOCATION))
	assigned = set(
		frappe.get_all(
			"Shift Assignment",
			filters={"docstatus": 1, "status": "Active", "shift_type": SHIFT},
			pluck="employee",
		)
	)
	active = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")
	agreed = set(frappe.get_all(CONSENT, filters={"notice_version": NOTICE_VERSION}, pluck="employee"))
	with_account = frappe.get_all(
		"Employee", filters={"status": "Active", "user_id": ["is", "set"]}, pluck="name"
	)
	waiting = sorted(set(with_account) - agreed)
	if waiting:
		problems.append(
			_("{0} nhân viên có tài khoản chưa đồng ý thông báo vị trí: {1}").format(
				len(waiting), ", ".join(waiting)
			)
		)
	unassigned = len(set(active) - assigned)
	if unassigned:
		problems.append(_("{0} nhân viên đang làm việc chưa được xếp ca {1}").format(unassigned, SHIFT))
	report = {
		"apply": int(apply),
		"problems": problems,
		"settings": {MOBILE: 1, GEOLOCATION: int(bool(geolocation))},
		"active_without_assignment": unassigned,
	}
	if apply:
		if problems:
			frappe.throw("; ".join(problems), title=_("Chưa sẵn sàng chấm công"))
		frappe.db.set_single_value("HR Settings", report["settings"])
	return report


def assert_trusted_ingress() -> None:
	"""Fail closed until synchronous sanitization, provenance guards and legacy-row audit exist."""
	frappe.throw(_(INGRESS_BLOCKED))


def _is_hr() -> bool:
	return frappe.session.user == "Administrator" or bool(HR_ROLES & set(frappe.get_roles()))


def _is_hr_manager() -> bool:
	return frappe.session.user == "Administrator" or "HR Manager" in frappe.get_roles()


def own_employee() -> str | None:
	rows = frappe.get_all("Employee", filters={"user_id": frappe.session.user}, pluck="name", limit=2)
	return rows[0] if len(rows) == 1 else None


@frappe.whitelist(methods=["GET"])
def consent_notice() -> dict:
	"""The notice the app shows before its first location read, and whether the session user's employee agreed."""
	employee = own_employee()
	given = bool(employee) and frappe.db.get_value(CONSENT, employee, "notice_version") == NOTICE_VERSION
	return {"version": NOTICE_VERSION, "text": _(NOTICE), "given": bool(given)}


@frappe.whitelist(methods=["POST"])
def give_consent(version: str) -> dict:
	"""Record that the session user's employee agreed to the notice `version` (once per version)."""
	employee = own_employee()
	if not employee:
		frappe.throw(_("Tài khoản chưa gắn với nhân viên nào."), frappe.PermissionError)
	if version != NOTICE_VERSION:
		frappe.throw(_("Thông báo đã đổi, hãy đọc lại trước khi đồng ý."))
	values = {
		"employee": employee,
		"user": frappe.session.user,
		"notice_version": NOTICE_VERSION,
		"consented_on": now_datetime(),
	}
	if not frappe.db.exists(CONSENT, employee):
		frappe.get_doc({"doctype": CONSENT, **values}).insert(ignore_permissions=True)
	elif frappe.db.get_value(CONSENT, employee, "notice_version") != NOTICE_VERSION:
		doc = frappe.get_doc(CONSENT, employee)
		doc.update(values)
		doc.save(ignore_permissions=True)
	return {"version": NOTICE_VERSION, "given": True}


@save_guard
def refuse_punch_for_others(doc, method=None):
	"""Before the insert: until the trusted ingress exists, only HR Manager inserts a punch, never a certified one."""
	_refuse_certification(doc)
	if not _is_hr_manager():
		frappe.throw(_("Chưa mở chấm công: chỉ HR Manager được thêm lần chấm công."), frappe.PermissionError)


@save_guard
def refuse_punch_change(doc, method=None):
	"""A punch of the session user's own employee uses the current server time; nobody retypes who, when or which way."""
	_refuse_certification(doc)
	if doc.is_new():
		own = frappe.db.get_value("Employee", doc.employee, "user_id") == frappe.session.user
		if own and doc.time and abs((get_datetime(doc.time) - now_datetime()).total_seconds()) > 120:
			frappe.throw(
				_("Chấm công của chính mình phải dùng giờ hiện tại của máy chủ."), frappe.PermissionError
			)
		if own and frappe.db.get_value(CONSENT, doc.employee, "notice_version") != NOTICE_VERSION:
			frappe.throw(
				_(
					"Chưa đồng ý thông báo về vị trí và Google: không chấm công được. Hãy đồng ý tại {0}."
				).format(get_url(CONSENT_PAGE)),
				frappe.PermissionError,
			)
		return
	previous = frappe.db.get_value(
		"Employee Checkin", doc.name, ["employee", "time", "log_type"], as_dict=True
	)
	if previous and (
		doc.employee != previous.employee
		or get_datetime(doc.time) != get_datetime(previous.time)
		or doc.log_type != previous.log_type
	):
		frappe.throw(
			_("Không được đổi nhân viên, giờ hay chiều của lần chấm công; sửa công qua yêu cầu đã duyệt."),
			frappe.PermissionError,
		)
	if not _is_hr():
		frappe.throw(_("Không được sửa lần chấm công đã lưu."), frappe.PermissionError)


@save_guard
def refuse_punch_delete(doc, method=None):
	"""Only HR Manager deletes a punch, through `void`, which brings the reason."""
	if not _is_hr_manager() or not frappe.flags.get(VOID_REASON):
		frappe.throw(
			_("Chỉ HR Manager được xoá lần chấm công, bằng vet_hrm.checkin.void kèm lý do."),
			frappe.PermissionError,
		)


def void(name: str, reason: str) -> None:
	"""Delete a punch; the reason stays as a Comment on its Employee. Plain Python, not whitelisted."""
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Cần ghi lý do xoá lần chấm công."))
	if not _is_hr_manager():
		frappe.throw(_("Chỉ HR Manager được xoá lần chấm công."), frappe.PermissionError)
	punch = frappe.db.get_value("Employee Checkin", name, ["employee", "log_type", "time"], as_dict=True)
	if not punch:
		frappe.throw(_("Không có lần chấm công {0}").format(name))
	frappe.flags[VOID_REASON] = reason
	try:
		frappe.delete_doc("Employee Checkin", name)
	finally:
		frappe.flags.pop(VOID_REASON, None)
	frappe.get_doc("Employee", punch.employee).add_comment(
		"Comment",
		_("Đã xoá lần chấm công {0} ({1}, {2}): {3}").format(name, punch.log_type, punch.time, reason),
	)


@save_guard
def refuse_coordinates(doc, method=None):
	"""Until synchronous sanitization is available, never persist a phone's position."""
	if doc.latitude or doc.longitude or doc.geolocation:
		frappe.throw(
			_("Chưa lưu được tọa độ: chấm công có tọa độ bị chặn cho tới khi có bước làm sạch đồng bộ.")
		)


def _refuse_certification(doc):
	fields = ("custom_vet_source", "custom_vet_location_ok", "custom_vet_distance_m")
	if doc.is_new():
		if any(doc.get(field) not in (None, "", 0) for field in fields):
			frappe.throw(
				_("Ghi trực tiếp không được xác nhận nguồn hay vị trí chấm công."), frappe.PermissionError
			)
		return
	previous = frappe.db.get_value("Employee Checkin", doc.name, list(fields), as_dict=True)
	if not previous:
		frappe.throw(_("Không kiểm tra được xác nhận của lần chấm công."), frappe.PermissionError)
	if any((doc.get(field) or 0) != (previous.get(field) or 0) for field in fields):
		frappe.throw(_("Không được đổi xác nhận đã lưu của lần chấm công."), frappe.PermissionError)
