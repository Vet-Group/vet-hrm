"""Office shift setup and check-in refusal guards for the existing hrms app.

Go-live remains blocked until a versioned contract permits synchronous coordinate
sanitization and trusted provenance. No asynchronous cleanup certifies a punch.
"""

from datetime import date

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import get_datetime, getdate, now_datetime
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
INGRESS_BLOCKED = (
	"Trusted synchronous check-in ingress is not installed; go-live and workday recompute are blocked."
)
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
		problems.append(f"Shift Type {SHIFT} is missing")
	place = frappe.db.get_value(
		"Shift Location", LOCATION, ["latitude", "longitude", "checkin_radius"], as_dict=True
	)
	if not place:
		problems.append(f"Shift Location {LOCATION} is missing")
	elif geolocation and not (place.latitude and place.longitude and place.checkin_radius > 0):
		problems.append(f"Shift Location {LOCATION} needs its latitude, longitude and radius")
	assigned = set(
		frappe.get_all(
			"Shift Assignment",
			filters={"docstatus": 1, "status": "Active", "shift_type": SHIFT},
			pluck="employee",
		)
	)
	active = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")
	report = {
		"apply": int(apply),
		"problems": problems,
		"settings": {MOBILE: 1, GEOLOCATION: int(bool(geolocation))},
		"active_without_assignment": len(set(active) - assigned),
	}
	if apply:
		if problems:
			frappe.throw("; ".join(problems), title="Check-in not ready")
		frappe.db.set_single_value("HR Settings", report["settings"])
	return report


def assert_trusted_ingress() -> None:
	"""Fail closed until synchronous sanitization, provenance guards and legacy-row audit exist."""
	frappe.throw(INGRESS_BLOCKED)


def _is_hr() -> bool:
	return frappe.session.user == "Administrator" or bool(HR_ROLES & set(frappe.get_roles()))


@save_guard
def refuse_punch_for_others(doc, method=None):
	"""Before the insert: without an HR role, a person punches only for the Employee bound to their user."""
	_refuse_certification(doc)
	if _is_hr():
		return
	if doc.time and abs((get_datetime(doc.time) - now_datetime()).total_seconds()) > 120:
		frappe.throw("A self check-in must use the current server time.", frappe.PermissionError)
	# shortcut: the user_id lookup of identity.employee_of, inlined until that module is on main; call it then.
	own = frappe.get_all(
		"Employee",
		filters={"user_id": frappe.session.user},
		fields=["name", "status", "date_of_joining", "relieving_date"],
		limit=2,
	)
	if len(own) != 1 or doc.employee != own[0].name:
		frappe.throw(_("Chỉ được chấm công cho chính mình."), frappe.PermissionError)
	employee = own[0]
	today = now_datetime().date()
	if (
		employee.status != "Active"
		or not employee.date_of_joining
		or getdate(employee.date_of_joining) > today
		or (employee.relieving_date and getdate(employee.relieving_date) < today)
	):
		frappe.throw("Only currently employed staff may check in.", frappe.PermissionError)


@save_guard
def refuse_punch_change(doc, method=None):
	"""Only HR may change uncertified punches; nobody may forge or invalidate certification."""
	_refuse_certification(doc)
	if doc.is_new() or _is_hr():
		return
	frappe.throw(_("Không được sửa hay xoá lần chấm công đã lưu."), frappe.PermissionError)


@save_guard
def refuse_coordinates(doc, method=None):
	"""Until synchronous sanitization is available, never persist a phone's position."""
	if doc.latitude or doc.longitude or doc.geolocation:
		frappe.throw("Coordinate-bearing check-ins are blocked until synchronous sanitization is installed.")


def _refuse_certification(doc):
	fields = ("custom_vet_source", "custom_vet_location_ok", "custom_vet_distance_m")
	if doc.is_new():
		if any(doc.get(field) not in (None, "", 0) for field in fields):
			frappe.throw(
				"Direct check-in writes cannot certify provenance or location.", frappe.PermissionError
			)
		return
	previous = frappe.db.get_value("Employee Checkin", doc.name, list(fields), as_dict=True)
	if not previous:
		frappe.throw("Check-in certification could not be verified.", frappe.PermissionError)
	if any((doc.get(field) or 0) != (previous.get(field) or 0) for field in fields):
		frappe.throw("Stored check-in certification cannot be changed directly.", frappe.PermissionError)
	if any(previous.get(field) for field in fields):
		frappe.throw(
			"Certified legacy check-ins are immutable pending the ingress audit.", frappe.PermissionError
		)
