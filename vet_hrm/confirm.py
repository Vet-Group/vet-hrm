"""The staff side of the monthly confirmation: the own payslips of 2027 on, the confirmation of a workday month or of a
payslip, and the complaint that stands beside them (an Employee Grievance of hrms, which only HR reads).

None of these methods takes an Employee: each acts for the Employee whose confirmed identity is the session user
(`identity.employee_of`), so a person never reaches another's record, whatever the roles of the account. A slip is shown
only once its payroll month is published, and its amounts are read for its owner only, with one Access Log row per read.
Confirming writes one field of the record and freezes nothing the Base did not: HR's lock of the month and the submit of
the slips stay HR's steps, and HR's own edits of a confirmed month need a new reason (`VET Monthly Workday`). The rules
are in `confirm_rules`.
"""

import contextlib
import re

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.rate_limiter import rate_limit
from frappe.utils import now_datetime, nowdate

from vet_hrm import access_fields as A
from vet_hrm import confirm_rules as C
from vet_hrm import payslip_why, self_2026
from vet_hrm.attendance import workday
from vet_hrm.errors import safe_error
from vet_hrm.payroll import kpi_rules

WORKDAY, SLIP, PAYROLL_MONTH = workday.DOCTYPE, self_2026.SALARY_SLIP, "VET Payroll Month"
ASSIGNMENT = "Salary Structure Assignment"
GRIEVANCE, GRIEVANCE_TYPE = "Employee Grievance", "Grievance Type"
MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
LABELS = {C.WORKDAY: "Chấm công", C.PAYSLIP: "Phiếu lương"}  # the types of grievance, made on first use
MAX_TEXT = 2000
SLIP_COLUMNS = [
	*self_2026.SLIP_FIELDS,
	"custom_vn_payroll_month",
	"custom_vn_confirmed_on",
	"creation",
	"docstatus",
	*payslip_why.SLIP_FIELDS,
]


def _employee() -> str:
	employee = self_2026._own()
	if not employee:
		frappe.throw(_("Tài khoản chưa gắn với hồ sơ nhân viên đang làm."), frappe.PermissionError)
	return employee


def _month(month: str) -> str:
	if not MONTH.fullmatch(month or ""):
		frappe.throw(_("The month is written YYYY-MM."), frappe.ValidationError)
	return month


def _guarded(compute, *args) -> dict:
	"""`compute(*args)`: a refusal of its own (a validation or permission error) goes through, any other failure is
	reported without its message, which can quote the complaint or a row."""
	try:
		return compute(*args)
	except (frappe.ValidationError, frappe.PermissionError):
		raise
	except Exception as error:
		raise safe_error(error) from None


def _refuse(problem: str) -> None:
	frappe.throw(
		{
			"out_of_scope": _("Tháng này chưa xác nhận trong ERP."),
			"not_finished": _("Tháng chưa kết thúc: chưa xác nhận được."),
			"locked": _("HR đã chốt công tháng này."),
			"blocked": _("Tháng này đang chờ vì còn lần chấm công chưa xác thực. Báo HR."),
			"confirmed": _("Bạn đã xác nhận rồi."),
			"not_published": _("Phiếu lương tháng này chưa công bố."),
			"closed": _("Phiếu lương tháng này đã chốt, không xác nhận được nữa."),
		}[problem],
		frappe.ValidationError,
	)


# ---------------------------------------------------------------- workday month


def workday_state(month: str, totals: dict) -> dict:
	"""What the person may do with the workday record of `month` (`totals`: its row of `self_2026._month_row`)."""
	confirmed = bool(totals["confirmed_on"])
	return {
		"confirmed_on": totals["confirmed_on"],
		"can_confirm": C.workday_problem(month, nowdate()[:7], totals["locked"], totals["blocked"], confirmed)
		is None,
		"can_complain": C.complaint_problem(month, confirmed) is None,
	}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=10, seconds=60, ip_based=False, user_based=True)
def my_confirm_workday(month: str) -> dict:
	"""The session user confirms the workday total of `month` (a finished month, not yet locked by HR). The write is the
	one field `employee_confirmed_on`, set past the save on purpose: a save of the record is HR's. It moves `modified`, so
	a form HR opened before it is refused on save (a stale save never wipes the confirmation)."""
	return _guarded(_confirm_workday, month)


def _confirm_workday(month: str) -> dict:
	employee, month = _employee(), _month(month)
	workday.serialize_month_write()
	# Locking reads: they see what the HR lock committed while this request waited for the month's write lock.
	row = frappe.db.get_value(
		WORKDAY,
		{"employee": employee, "month": month},
		["name", "locked", "blocked", "employee_confirmed_on"],
		as_dict=True,
		for_update=True,
	)
	if not row:
		frappe.throw(_("ERP chưa có công của tháng {0}.").format(month), frappe.ValidationError)
	if problem := C.workday_problem(
		month, nowdate()[:7], bool(row.locked), bool(row.blocked), bool(row.employee_confirmed_on)
	):
		_refuse(problem)
	now = now_datetime()
	frappe.db.set_value(WORKDAY, row.name, "employee_confirmed_on", now)
	frappe.get_doc(WORKDAY, row.name).add_comment("Info", _("Confirmed by the employee."))
	return {"month": month, "confirmed_on": str(now)}


# ---------------------------------------------------------------- payslips


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=30, seconds=60, ip_based=False, user_based=True)
def my_payslips() -> dict:
	"""The session user's own payslips of 2027 on whose payroll month is published, newest first, with every group of
	lines, how each figure was reached (`why`, None when that is not known), and what the person may do with each. Writes an
	Access Log row for the read."""
	employee = self_2026._own()
	if not employee:
		return {"employee": False, "slips": [], "kpi": []}
	return self_2026._safe(_payslips, employee)


def shown_slips(employee: str, fields: list[str] | None = None) -> tuple[list, dict]:
	"""The slips of 2027 on their owner is shown (those of a published month), newest first, and the status of each
	month. Without `fields` only the month is read, so no amount."""
	slips = frappe.get_all(
		SLIP,
		filters={
			"employee": employee,
			"docstatus": ["<", 2],
			"start_date": [">=", f"{C.FIRST_MONTH}-01"],
			"custom_vn_payroll_month": ["is", "set"],
		},
		fields=fields or ["custom_vn_payroll_month"],
		order_by="start_date desc",
		limit_page_length=self_2026.MAX_ROWS,
	)
	statuses = (
		dict(
			frappe.get_all(
				PAYROLL_MONTH,
				filters={
					"name": ["in", sorted({s.custom_vn_payroll_month for s in slips})],
					"status": ["in", list(C.VISIBLE)],
				},
				fields=["name", "status"],
				as_list=True,
			)
		)
		if slips
		else {}
	)
	return [slip for slip in slips if slip.custom_vn_payroll_month in statuses], statuses


def _payslips(employee: str) -> dict:
	shown, statuses = shown_slips(employee, SLIP_COLUMNS)
	if shown:
		make_access_log(doctype=SLIP, document=employee, file_type="json", method="Own payslips read")
	rows, why = self_2026._slip_rows(shown), _why(employee, shown)
	for row, slip in zip(rows, shown, strict=True):
		month = slip.custom_vn_payroll_month
		confirmed = C.confirmed(slip.custom_vn_confirmed_on, slip.creation)
		row["month"] = month
		row["confirmed_on"] = str(slip.custom_vn_confirmed_on) if confirmed else None
		row["can_confirm"] = C.payslip_problem(month, statuses[month], slip.docstatus == 1, confirmed) is None
		row["can_complain"] = C.complaint_problem(month, confirmed) is None
		row["why"] = why.get(slip.name)
	return {"employee": True, "slips": rows, "kpi": _kpi(employee)}


def _kpi(employee: str) -> list[dict]:
	"""The person's own KPI that was paid apart from the salary (`payroll.kpi`), newest first: the month it is for, the day it
	was paid, the KPI before tax, the tax and the net."""
	parent, line = frappe.qb.DocType(A.KPI), frappe.qb.DocType(A.KPI_LINE)
	rows = (
		frappe.qb.from_(line)
		.join(parent)
		.on(line.parent == parent.name)
		.select(parent.month, line.paid_on, line.kpi, line.tax, line.net)
		.where(line.employee == employee)
		.where(line.state == kpi_rules.SENT)
		.orderby(parent.month, line.paid_on, order=frappe.qb.desc)
		.limit(self_2026.MAX_ROWS)
		.run(as_dict=True)
	)
	return [{**row, "paid_on": str(row.paid_on)} for row in rows]


def _why(employee: str, slips: list) -> dict:
	"""slip -> its steps (`payslip_why.facts`), None or no key where they cannot be built. The payslips are shown whatever
	happens to their explanation: the failures of one read go to the Error Log as one row, without their messages."""
	problems = []

	def safely(name: str | None, work, *known):
		try:
			return work(*known)
		except Exception as error:
			problems.append(str(safe_error(error, SLIP, name)))

	why = {}
	if records := slips and safely(None, _behind, employee, slips):
		lines, rows, joined = records
		for slip in slips:
			why[slip.name] = safely(
				slip.name, payslip_why.facts, slip, lines.get(slip.name, []), rows, joined
			)
	if problems:  # deferred: a read ends with a rollback
		frappe.log_error("Payslip not explained", "\n".join(problems), defer_insert=True)
	return why


def _behind(employee: str, slips: list) -> tuple:
	"""(slip -> its lines, the salary rows, the joining date): what the explanation of `slips` needs, read once for all of
	them. The caller has filtered them on this Employee."""
	lines = {}
	for line in frappe.get_all(
		self_2026.SALARY_DETAIL,
		filters={"parent": ["in", [slip.name for slip in slips]], "parenttype": SLIP},
		fields=["parent", *payslip_why.LINE_FIELDS],
		order_by="idx asc",
		limit_page_length=0,
	):
		lines.setdefault(line.parent, []).append(line)
	rows = frappe.get_all(
		ASSIGNMENT,
		filters={"employee": employee, "docstatus": 1},
		fields=list(payslip_why.ROW_FIELDS),
		order_by="from_date desc",
		limit_page_length=0,
	)
	return lines, rows, frappe.db.get_value("Employee", employee, "date_of_joining")


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=10, seconds=60, ip_based=False, user_based=True)
def my_confirm_payslip(month: str) -> dict:
	"""The session user confirms their slip(s) of payroll `month`: published, not submitted, not confirmed yet. The write
	is the one field `custom_vn_confirmed_on`, past the save of the slip. Once the last slip of the month is confirmed,
	the people who pay are told (`notices`, behind its switch)."""
	return _guarded(_confirm_payslip, month)


def _confirm_payslip(month: str) -> dict:
	employee, month = _employee(), _month(month)
	# Locking reads, taken in the order of HR's steps (the month, then its slips): a publish, a return to the inputs or a
	# submit that committed while this request waited is seen, never the snapshot from before.
	status = frappe.db.get_value(PAYROLL_MONTH, month, "status", for_update=True)
	slips = frappe.db.get_values(
		SLIP,
		{"employee": employee, "custom_vn_payroll_month": month, "docstatus": ["<", 2]},
		["name", "docstatus", "custom_vn_confirmed_on", "creation"],
		as_dict=True,
		for_update=True,
	)
	if not slips:
		_refuse("not_published")
	waiting = [slip for slip in slips if not C.confirmed(slip.custom_vn_confirmed_on, slip.creation)]
	if problem := C.payslip_problem(month, status, any(slip.docstatus == 1 for slip in waiting), not waiting):
		_refuse(problem)
	now = now_datetime()
	for slip in waiting:
		frappe.db.set_value(SLIP, slip.name, "custom_vn_confirmed_on", now)
	# Queued whatever the others did: the job reads the month again with a fresh snapshot, which this request cannot.
	frappe.enqueue(
		"vet_hrm.notices.send_all_confirmed",
		queue="notify",
		job_id=f"vet_hrm:payslip:{month}:all",
		deduplicate=True,
		month=month,
		enqueue_after_commit=True,
	)
	return {"month": month, "confirmed_on": str(now)}


# ---------------------------------------------------------------- complaint


def _target(employee: str, kind: str, month: str) -> tuple[str, str, bool]:
	"""(DocType, name, confirmed) of what the complaint is about; refuses a month the person cannot see."""
	if kind == C.WORKDAY:
		row = frappe.db.get_value(
			WORKDAY, {"employee": employee, "month": month}, ["name", "employee_confirmed_on"], as_dict=True
		)
		if not row:
			frappe.throw(_("ERP chưa có công của tháng {0}.").format(month), frappe.ValidationError)
		return WORKDAY, row.name, bool(row.employee_confirmed_on)
	slips = frappe.get_all(
		SLIP,
		filters={"employee": employee, "custom_vn_payroll_month": month, "docstatus": ["<", 2]},
		fields=["name", "custom_vn_confirmed_on", "creation"],
		order_by="name asc",
	)
	if not slips or not C.visible(month, frappe.db.get_value(PAYROLL_MONTH, month, "status")):
		_refuse("not_published")
	confirmed = all(C.confirmed(slip.custom_vn_confirmed_on, slip.creation) for slip in slips)
	return SLIP, slips[0].name, confirmed


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=10, seconds=3600, ip_based=False, user_based=True)
def my_file_complaint(kind: str, month: str, text: str) -> dict:
	"""The session user complains of their workday month (`kind` "workday") or of their payslip ("payslip") before
	confirming it: an Employee Grievance that names the record, which only HR reads. One open complaint per record."""
	return _guarded(_file_complaint, kind, month, text)


def _file_complaint(kind: str, month: str, text: str) -> dict:
	employee, month = _employee(), _month(month)
	if kind not in LABELS:
		frappe.throw(_("Complaint of workday or payslip only."), frappe.ValidationError)
	text = (text or "").strip()
	if not text or len(text) > MAX_TEXT:
		frappe.throw(
			_("Write the complaint in at most {0} characters.").format(MAX_TEXT), frappe.ValidationError
		)
	label = LABELS[kind]
	doctype, name, confirmed = _target(employee, kind, month)
	if problem := C.complaint_problem(month, confirmed):
		_refuse(problem)
	if frappe.db.exists(
		GRIEVANCE,
		{
			"raised_by": employee,
			"associated_document_type": doctype,
			"associated_document": name,
			"status": ["in", ["Open", "Investigated"]],
		},
	):
		frappe.throw(_("Bạn đã gửi khiếu nại cho tháng này, HR đang xử lý."), frappe.ValidationError)
	if not frappe.db.exists(GRIEVANCE_TYPE, label):
		with contextlib.suppress(frappe.DuplicateEntryError):  # a second first complaint made it
			frappe.get_doc({"doctype": GRIEVANCE_TYPE, "__newname": label}).insert(ignore_permissions=True)
	grievance = frappe.get_doc(
		{
			"doctype": GRIEVANCE,
			"raised_by": employee,
			"grievance_type": label,
			"date": nowdate(),
			"subject": f"{label} {month}",
			"description": text,
			"grievance_against_party": "Company",
			"grievance_against": frappe.db.get_value("Employee", employee, "company"),
			"associated_document_type": doctype,
			"associated_document": name,
		}
	).insert(ignore_permissions=True)
	return {"name": grievance.name}
