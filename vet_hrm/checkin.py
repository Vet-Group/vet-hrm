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
- The position of a check-in is needed only for the geofence check: once the check-in is saved, a job sets its
  latitude, longitude and geolocation back to empty, so no position of a person is kept.
"""

from datetime import date

import frappe
from frappe.utils import getdate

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


def install():
	"""Create what is missing, never change what exists (HR may have typed the coordinates or edited the shift)."""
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


def clear_coordinates(checkin: str):
	frappe.db.set_value(
		"Employee Checkin",
		checkin,
		{"latitude": 0, "longitude": 0, "geolocation": None},
		update_modified=False,
	)
