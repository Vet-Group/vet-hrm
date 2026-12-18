"""Check-in from the hrms mobile app (`/hrms`): one office shift, one office location with a 200 m geofence, and the
switch that opens check-in to staff.

    bench --site <site> execute vet_hrm.checkin.assign_all                          # dry-run: what would change
    bench --site <site> execute vet_hrm.checkin.assign_all --kwargs '{"apply": 1}'
    bench --site <site> execute vet_hrm.checkin.go_live                             # dry-run: problems, if any
    bench --site <site> execute vet_hrm.checkin.go_live --kwargs '{"apply": 1}'

- `install()` (at install and by the patch) creates the Shift Type and the Shift Location when missing. The location's
  latitude and longitude are typed by HR in the Shift Location form: `go_live` refuses until they are set.
- `assign_all` gives every active employee a submitted Shift Assignment of the office shift at the office location
  from `start` (or the joining date, if later) and sets it as the employee's default shift. An employee who already
  holds an active assignment of another shift is listed and left alone. A second run changes nothing.
- `go_live` turns on check-in from the mobile app and, unless `geolocation=0`, the geofence (hrms then refuses a
  check-in without a position or more than the location's radius away). Run it only after the employee notice.
- The position of a check-in is needed only for the geofence check. hrms validates it in `validate` and writes the row
  with the position; this app may not change a record of hrms inside its save (child-app contract: only an enqueue or a
  check-and-raise guard). So right after the commit a job keeps the distance to the shift location and whether it was
  inside the radius (`custom_vet_distance_m`, `custom_vet_location_ok`) and empties latitude, longitude and
  geolocation. `clear_coordinates()` with no argument sweeps every check-in still holding a position.
- `place_check` is the distance rule on its own, for a check-in page of VET that would never store the position.
"""

from datetime import date

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import flt, getdate
from hrms.hr.utils import get_distance_between_coordinates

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
CLEAR_JOB = "vet_hrm.checkin.clear_coordinates"
POSITION = {"latitude": 0, "longitude": 0, "geolocation": None}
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
	problems = []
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


def clear_coordinates_later(doc, method=None):
	"""After the insert of an Employee Checkin (hrms has checked the geofence): drop its position in a job."""
	frappe.enqueue(CLEAR_JOB, queue="short", checkin=doc.name, enqueue_after_commit=True)


def place_check(employee: str, time, latitude, longitude) -> tuple[int | None, int]:
	"""Metres from the location of the employee's shift on that day, and 1 when inside its radius; (None, 0) without a
	position or without a located shift."""
	if not (flt(latitude) or flt(longitude)):
		return None, 0
	day = getdate(time)
	located = frappe.get_all(
		"Shift Assignment",
		filters={
			"employee": employee,
			"docstatus": 1,
			"status": "Active",
			"start_date": ["<=", day],
			"shift_location": ["is", "set"],
		},
		or_filters=[["end_date", "is", "not set"], ["end_date", ">=", day]],
		pluck="shift_location",
		limit=1,
	)
	if not located:
		return None, 0
	place = frappe.db.get_value(
		"Shift Location", located[0], ["latitude", "longitude", "checkin_radius"], as_dict=True
	)
	metres = round(
		get_distance_between_coordinates(place.latitude, place.longitude, flt(latitude), flt(longitude))
	)
	return metres, int(metres <= place.checkin_radius)


def clear_coordinates(checkin: str | None = None):
	"""Keep the distance and the in-radius flag of a check-in and drop its position; every check-in still holding a
	position when `checkin` is not given."""
	names = [checkin] if checkin else _with_position()
	for name in names:
		row = frappe.db.get_value(
			"Employee Checkin", name, ["employee", "time", "latitude", "longitude"], as_dict=True
		)
		if not row:
			continue
		metres, inside = place_check(row.employee, row.time, row.latitude, row.longitude)
		values = dict(POSITION)
		if metres is not None:  # a second run finds no position and keeps the first result
			values.update(custom_vet_distance_m=metres, custom_vet_location_ok=inside)
		frappe.db.set_value("Employee Checkin", name, values, update_modified=False)


def _with_position() -> list:
	table = frappe.qb.DocType("Employee Checkin")
	return (
		frappe.qb.from_(table)
		.select(table.name)
		.where((table.latitude != 0) | (table.longitude != 0) | table.geolocation.isnotnull())
		.run(pluck=True)
	)
