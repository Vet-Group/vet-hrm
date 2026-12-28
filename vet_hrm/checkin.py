"""Office shift setup and check-in guards for the existing hrms app.

vet_erp certifies where a check-in is made (child-app contract 1.21, `CHECKIN_LOCATION` of `vet_contract.py`): in the
save, it measures the position against the registered office, writes the three fields of `FIELDS`, clears the position
and keeps a stored row fixed. This module keeps what vet_erp does not do: a person punches only for their own employee
and only after agreeing to the location notice (`before_insert`), nobody retypes who, when or which way of a stored
punch and only HR saves one (`before_validate`, which vet_erp leaves running for a stored row), and a punch is deleted
only through `void`, with a reason (`on_trash`). No asynchronous cleanup certifies a punch.

Until `ingress_problems()` is empty (vet_erp's ingress installed with this app's registration, and the registered office
equal to Shift Location DD01, which `install` fills when empty) `go_live` and `assert_trusted_ingress` refuse. Until
`go_live` has opened mobile check-in in HR Settings, every insert stays as closed as before the ingress: HR Manager only,
no position, no certificate (hrms itself does not check that setting on insert).
"""

from datetime import date

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.utils import cint, get_datetime, get_url, getdate, now_datetime
from vet_erp.contract.checkin import IngressMissing, assert_location_ingress
from vet_erp.contract.guards import save_guard

from vet_hrm import office_network, vet_contract

SHIFT = "VET Hanh chinh"
LOCATION = "DD01"
RADIUS_M = 200
# A latitude that marks DD01 as not registered (the North Pole, where nobody punches): `ingress_problems` reports it,
# so check-in stays closed.
UNSET_LAT = 90.0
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
PUNCH_PAGE = "/workspace/hr/my/home"  # hooks.py repeats it as a literal; /hr/... is the hrms Roster app
# Bump the version when the notice changes: everyone is asked again.
NOTICE_VERSION = "2026-12-24"
NOTICE = (
	"Chấm công trên VET ERP cần vị trí để xác nhận bạn đang ở nơi làm việc. Thiết bị chỉ đọc vị trí khi "
	"trang chấm công đang mở, và chỉ gửi đi khi bạn chấm công. Về vị trí, VET ERP chỉ lưu "
	"khoảng cách và kết quả kiểm tra, không lưu tọa độ. Khi thiết bị đang dùng mạng của văn phòng, VET ERP đối "
	"chiếu địa chỉ mạng (IP) của thiết bị với địa chỉ của văn phòng và không đọc vị trí: lần chấm được ghi là trong phạm "
	"vi, khoảng cách 0 m, kèm dấu qua mạng văn phòng; bản ghi chấm công không lưu địa chỉ IP. Nếu bạn không dùng vị "
	"trí, hãy nộp đơn Giải trình công để quản lý và HR duyệt công cho ngày đó."
)
# Site config: a list of the offices' public addresses, never in this repository.
NETWORKS = "vet_hrm_office_networks"
BY_NETWORK = "custom_vet_office_network"
INGRESS_BLOCKED = "Chưa có đường nhận chấm công đáng tin cậy: chưa mở chấm công và chưa tính công tháng được."
POSITION = ("latitude", "longitude", "geolocation")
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
			"options": "\nself\nhr\nimport\nlark",
			"read_only": 1,
			"permlevel": 1,
			"insert_after": "custom_vet_location_ok",
		},
		# Written only by the attendance import of the Lark Base (`vet_hrm.attendance.lark_2026`), straight to the table.
		{
			"fieldname": "custom_vet_no_credit",
			"label": "Lark không tính công",
			"fieldtype": "Check",
			"read_only": 1,
			"permlevel": 1,
			"insert_after": "custom_vet_source",
		},
		{
			"fieldname": "custom_lark_legacy_key",
			"label": "Lark legacy key",
			"fieldtype": "Data",
			"read_only": 1,
			"hidden": 1,
			"no_copy": 1,
			"search_index": 1,
			"permlevel": 1,
			"insert_after": "custom_vet_no_credit",
		},
		# Written only by `portal.my_punch`: the office network certified the punch and no position was read.
		{
			"fieldname": BY_NETWORK,
			"label": "Qua mạng văn phòng",
			"fieldtype": "Check",
			"read_only": 1,
			"no_copy": 1,
			"permlevel": 1,
			"insert_after": "custom_lark_legacy_key",
		},
	]
}


def install():
	"""Create what is missing, never change what exists (HR may have typed the coordinates or edited the shift). An
	office without coordinates gets the registered ones."""
	create_custom_fields(FIELDS, update=True)
	if not frappe.db.exists("Shift Type", SHIFT):
		frappe.get_doc({"doctype": "Shift Type", "name": SHIFT, **SHIFT_TYPE}).insert(ignore_permissions=True)
	if not frappe.db.exists("Shift Location", LOCATION):
		frappe.get_doc(
			{"doctype": "Shift Location", "location_name": LOCATION, "checkin_radius": RADIUS_M}
		).insert(ignore_permissions=True)
	[fence] = vet_contract.CHECKIN_LOCATION["geofences"]
	place = frappe.db.get_value("Shift Location", LOCATION, ["latitude", "longitude"], as_dict=True)
	if fence["lat"] != UNSET_LAT and not (place.latitude or place.longitude):
		frappe.db.set_value("Shift Location", LOCATION, {"latitude": fence["lat"], "longitude": fence["lng"]})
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
	problems = []
	if missing := ingress_problems():
		problems.append(_blocked(missing))
	if not geolocation:
		problems.append(_("vet_erp cần bật allow_geolocation_tracking để nhận vị trí chấm công"))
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
		"Employee", filters={"status": "Active", "user_id": ["is", "set"]}, fields=["name", "user_id"]
	)
	from vet_hrm import identity  # here: see `own_employee`

	confirmed = {row.name for row in with_account if identity.employee_of(row.user_id) == row.name}
	# Not a problem: `refuse_punch_for_others` refuses each of them, and only them, until they agree (or until HR
	# confirms the account, which must come first), and no page reads a position before that: the portal card waits for
	# the consent, hooks.py redirects the /hrms app, and the Desk form shows its position fields to HR only.
	waiting = sorted(confirmed - agreed)
	unassigned = len(set(active) - assigned)
	if unassigned:
		problems.append(_("{0} nhân viên đang làm việc chưa được xếp ca {1}").format(unassigned, SHIFT))
	report = {
		"apply": int(apply),
		"problems": problems,
		"settings": {MOBILE: 1, GEOLOCATION: int(bool(geolocation))},
		"active_without_assignment": unassigned,
		"waiting_for_consent": waiting,
		"account_not_confirmed": sorted({row.name for row in with_account} - confirmed),
	}
	if apply:
		if problems:
			frappe.throw("; ".join(problems), title=_("Chưa sẵn sàng chấm công"))
		_desk_position_for_hr_only()
		frappe.db.set_single_value("HR Settings", report["settings"])
	return report


def _desk_position_for_hr_only():
	"""The Desk form reads the device's position from its button and from its map, without asking for the consent."""
	shown = "eval:" + " || ".join(f"frappe.user.has_role('{role}')" for role in sorted(HR_ROLES))
	for field in ("fetch_geolocation", "geolocation"):
		make_property_setter(
			"Employee Checkin", field, "depends_on", shown, "Data", validate_fields_for_doctype=False
		)


def ingress_problems() -> list[str]:
	"""Why check-ins are not yet certified by vet_erp with this app's registration, one line each; empty when they are.
	The registration is this app's when vet_erp's ingress passes: it then has exactly one, and this app has one."""
	problems = []
	if "vet_hrm" not in frappe.get_installed_apps():
		problems.append("vet_hrm is not installed on this site")
	try:
		assert_location_ingress()
	except IngressMissing as error:
		problems.append(str(error))
	[fence] = vet_contract.CHECKIN_LOCATION["geofences"]
	if fence["lat"] == UNSET_LAT:
		problems.append(f"the coordinates of {LOCATION} are not registered in vet_hrm.vet_contract yet")
	place = frappe.db.get_value(
		"Shift Location", LOCATION, ["latitude", "longitude", "checkin_radius"], as_dict=True
	)
	if not _is_the_office(place, fence):
		problems.append(f"Shift Location {LOCATION} differs from the registered geofence {fence['name']}")
	return problems


def _is_the_office(place, fence: dict) -> bool:
	return bool(
		place
		and place.latitude
		and place.longitude
		and abs(place.latitude - fence["lat"]) < 1e-6
		and abs(place.longitude - fence["lng"]) < 1e-6
		and place.checkin_radius == fence["radius_m"]
	)


@save_guard
def refuse_moving_the_office(doc, method=None) -> None:
	"""Shift Location: the office keeps the registered position and radius. Any other value there closes check-in for
	everybody (`ingress_problems`), and nothing on that form says so."""
	[fence] = vet_contract.CHECKIN_LOCATION["geofences"]
	if doc.name == LOCATION and not doc.is_new() and not _is_the_office(doc, fence):
		frappe.throw(
			_(
				"Vị trí và bán kính của {0} phải giữ đúng {1}, {2} và {3} m. Lưu giá trị khác sẽ đóng chấm công của cả công ty. Cần đổi thì báo quản trị viên."
			).format(LOCATION, fence["lat"], fence["lng"], fence["radius_m"])
		)


def _blocked(problems: list[str]) -> str:
	return f"{_(INGRESS_BLOCKED)} ({'; '.join(problems)})"


def assert_trusted_ingress() -> None:
	"""Fail closed unless vet_erp certifies check-ins with this app's registration and office (`ingress_problems`)."""
	if problems := ingress_problems():
		frappe.throw(_blocked(problems))


def _is_hr() -> bool:
	return frappe.session.user == "Administrator" or bool(HR_ROLES & set(frappe.get_roles()))


def _is_hr_manager() -> bool:
	return frappe.session.user == "Administrator" or "HR Manager" in frappe.get_roles()


def own_employee() -> str | None:
	"""The Employee of the session user through the confirmed binding (never a raw `user_id`), None for a left one."""
	from vet_hrm import (
		identity,
	)  # here: identity reaches lark_import, which reaches setup, which imports this module

	return identity.employee_of(frappe.session.user)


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
		doc.save(ignore_permissions=True, ignore_version=False)  # the Version keeps the earlier agreement
	return {"version": NOTICE_VERSION, "given": True}


def refuse_past_last_day() -> None:
	frappe.throw(_("Đã qua ngày làm việc cuối, không chấm công được nữa."), frappe.PermissionError)


def on_office_network() -> bool:
	"""Whether this request comes from an office network the site lists. The address is the one the site's proxy saw, so
	a client cannot choose it. A desk computer has no GPS: its browser guesses a place kilometres away."""
	return office_network.is_listed(getattr(frappe.local, "request_ip", None), frappe.conf.get(NETWORKS))


def _refuse_position(doc):
	if any(doc.get(field) for field in POSITION):
		frappe.throw(
			_("Chưa lưu được tọa độ: chấm công có tọa độ bị chặn cho tới khi có bước làm sạch đồng bộ.")
		)


@save_guard
def refuse_punch_for_others(doc, method=None):
	"""Before the insert: a person punches only for their own employee (HR for anyone), and for their own only after
	agreeing to the current location notice and up to their last working day. Until the trusted ingress is in place only HR
	Manager inserts, never with a position or a certificate."""
	if cint(doc.get(BY_NETWORK)):  # `portal.my_punch` alone sets it, once the punch is stored
		frappe.throw(
			_("Ghi trực tiếp không được xác nhận nguồn hay vị trí chấm công."), frappe.PermissionError
		)
	own = bool(doc.employee) and doc.employee == own_employee()
	# Own means the confirmed binding. An account that sees everyone's data is never bound (identity.PRIVILEGED): it
	# punches as HR, not as an employee, and a hand-set user_id of any other account is no identity at all.
	if own and frappe.db.get_value(CONSENT, doc.employee, "notice_version") != NOTICE_VERSION:
		frappe.throw(
			_("Bạn cần đồng ý thông báo về vị trí trước khi chấm công. Hãy đồng ý tại {0}.").format(
				get_url(CONSENT_PAGE)
			),
			frappe.PermissionError,
		)
	last_day = frappe.db.get_value("Employee", doc.employee, "relieving_date") if own else None
	if last_day and getdate(last_day) < getdate(
		now_datetime()
	):  # HR may set the date before anyone changes the status
		refuse_past_last_day()
	if ingress_problems() or not frappe.db.get_single_value("HR Settings", MOBILE):
		_refuse_certification(doc)
		_refuse_position(doc)
		if not _is_hr_manager():
			frappe.throw(
				_("Chưa mở chấm công: chỉ HR Manager được thêm lần chấm công."), frappe.PermissionError
			)
		return
	# vet_erp credits a punch as the person's own by the bare user_id, so an HR account whose link nobody confirmed (it
	# cannot agree) must not punch for that employee.
	linked = frappe.db.get_value("Employee", doc.employee, "user_id") == frappe.session.user
	if not own and (linked or not _is_hr()):
		frappe.throw(
			_("Chỉ được chấm công cho chính mình, bằng tài khoản HR đã xác nhận."),
			frappe.PermissionError,
		)


@save_guard
def refuse_punch_change(doc, method=None):
	"""Before validating a stored punch (vet_erp skips `validate` and `before_save` of one): nobody retypes who, when
	or which way, nobody sets a position or a certificate, and only HR saves it."""
	if doc.is_new():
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
	_refuse_certification(doc)
	_refuse_position(doc)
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


def _refuse_certification(doc):
	fields = (
		"custom_vet_source",
		"custom_vet_location_ok",
		"custom_vet_distance_m",
		"custom_vet_no_credit",
		"custom_lark_legacy_key",
		BY_NETWORK,
	)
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
