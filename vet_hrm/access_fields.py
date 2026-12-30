"""Who reads pay and personal data: the roles, the field levels and the settings that `vet_hrm.access` writes and its
tests check. Pure data, no Frappe: one source for the Property Setters, the permission rules and the tests.

Field levels are an explicit list, not a fieldtype rule: a test walks every field of the pay DocTypes (child tables
included) and fails on a Currency or `*in_words*` field below `PAY`, or on a listed field that does not exist.
"""

PII, PAY, BANK = 7, 8, 9

# Both are given to nobody until the owner decides who reads pay and who pays.
VIEWER = "VET HR Viewer"  # read-only pay (level 8), no personal data or bank
PAYER = "VET Payroll Payer"  # bank fields (level 9) for the payment file
HR = ("HR Manager", "HR User")

# The roles that read (HR roles also write) each level, on a DocType where they read level 0.
LEVEL_ROLES = {PII: HR, PAY: (*HR, VIEWER), BANK: ("HR Manager", PAYER)}

PAY_DOCTYPES = (
	"Salary Slip",
	"Salary Structure Assignment",
	"Additional Salary",
	"Payroll Entry",
	"Employee Advance",
	"Leave Encashment",
	"Employee Incentive",
	"Retention Bonus",
	"Arrear",
	"Payroll Correction",
	"Salary Withholding",
)
GRIEVANCE = "Employee Grievance"
# The appraisees table lists employees with department, designation and branch, and the stock rule lets the role Employee
# read every cycle: HR roles only.
APPRAISAL_CYCLE = "Appraisal Cycle"
# DocTypes whose permission rules vet_hrm writes in full: Custom DocPerm replaces every standard rule of a DocType, so
# the role Employee (and Employee Self Service, which hrms re-adds on migrate) loses its read here.
EXTRA_PAY_DOCTYPES = (
	"Employee Promotion",
	"Employee Benefit Application",
	"Employee Benefit Claim",
	"Employee Benefit Ledger",
	"Employee Other Income",
	# Per-person pay figures that the role Employee or System Manager would still read after the rules above.
	"Job Offer",
	"Full and Final Statement",
	"Gratuity",
	"Employee Tax Exemption Declaration",
	"Employee Tax Exemption Proof Submission",
)
BANK_REQUEST = "Bank Details Change Request"
# vet_hrm's own DocTypes of imported pay: a closed month of the Base as it was paid (a viewer reads it, nobody edits it),
# and the bank account of an employee, off Employee (only HR Manager and the payer read it, at level 9).
PAYSLIP, PAYSLIP_LINE, EMPLOYEE_BANK = "VET Lark Payslip", "VET Lark Payslip Line", "VET Employee Bank"
# The payroll rehearsal of 2026 (`payroll.rehearsal`): ERP's figures beside a closed Lark month, read like the month.
REHEARSAL, REHEARSAL_LINE = "VET Payroll Rehearsal", "VET Payroll Rehearsal Line"
# KPI pay on a transfer of its own (`payroll.kpi`): HR Manager only; the payer and the pay readers through the checked methods.
KPI, KPI_LINE = "VET KPI Payment", "VET KPI Payment Line"
TAG_LINK = "Tag Link"
OWN_ROLES = {
	PAYSLIP: (*HR, VIEWER),
	REHEARSAL: (*HR, VIEWER),
	KPI: ("HR Manager",),
	EMPLOYEE_BANK: ("HR Manager", PAYER),
	# Whose pay is held back, and why.
	"Salary Withholding": ("HR Manager",),
	# hrms adds a row for each withheld slip of the leaver.
	"Full and Final Statement": ("HR Manager",),
	TAG_LINK: ("System Manager", *HR),
}
OWN_PAY_DOCTYPES = (PAYSLIP, EMPLOYEE_BANK, REHEARSAL, KPI)
# A closed Lark month is written by the import only, a rehearsal by its run and a KPI payment by its steps (no permission
# check): nobody creates, edits or deletes one by hand.
READ_ONLY = (PAYSLIP, REHEARSAL, KPI)
# Listed levels that the payroll steps alone write: HR reads them.
READ_LEVELS = ("VET Payroll Month",)
# (DocType outside `RULE_DOCTYPES`, role) the baseline lets read at level 0: the payer opens the pay month, and HR picks
# the bank of an employee's account.
READERS = (("VET Payroll Month", PAYER), ("Bank", "HR Manager"))
# (DocType, role) whose standard rule may write and here only reads: a Company holds the default ledger accounts, which
# are accounting's.
NO_WRITE = (("Company", "HR Manager"),)
# (DocType, role) that keeps no rule at any level, while the rules of every other role stay as the site has them: hrms
# lets System Manager read the attendance (sick leave too), the punches and the leave days of everyone. Their own rows
# reach a person through the role Employee, whose right to create a check-in the portal punch needs.
NO_RULES = tuple(
	(doctype, "System Manager") for doctype in ("Attendance", "Employee Checkin", "Leave Ledger Entry")
)
FULL_RULES = (*PAY_DOCTYPES, *EXTRA_PAY_DOCTYPES, BANK_REQUEST, GRIEVANCE, APPRAISAL_CYCLE, *OWN_PAY_DOCTYPES)
# Frappe's Tag Link is read by the role All, per DocType and not per document: `document_name` is a Dynamic Link, so no
# User Permission narrows it, and each row keeps the title of its document. A staff user would list the ids, names and
# tags of every Employee and of every other DocType they read. The rules are written in full, as for `FULL_RULES`, but
# for System Manager and the HR roles only (a hook of this app on a DocType it does not own is refused by the contract);
# staff then cannot tag a document: `update_tags` reads Tag Link.
RULE_DOCTYPES = (*FULL_RULES, TAG_LINK)

FIELDS = {
	"Employee": {
		PII: (
			"date_of_birth",
			# hrms fills it as date_of_birth + retirement age, so it gives the birth date away.
			"date_of_retirement",
			"cell_number",
			"personal_email",
			"prefered_email",
			"bio",
			"reason_for_leaving",
			"education",
			"permanent_address",
			"current_address",
			"person_to_be_contacted",
			"emergency_phone_number",
			"passport_number",
			"health_details",
			"blood_group",
			"marital_status",
			"family_background",
			"date_of_issue",  # passport
			"valid_upto",
			"place_of_issue",
			"relation",  # of the person to be contacted
			"permanent_accommodation_type",
			"current_accommodation_type",
			"feedback",
			"new_workplace",
			# hrms custom fields of Employee (`hrms/setup.py`), level 0 there.
			"health_insurance_provider",
			"health_insurance_no",
		),
		PAY: ("ctc", "salary_mode"),
		BANK: ("bank_name", "bank_ac_no", "iban"),
	},
	"Employee Education": {
		PII: ("school_univ", "qualification", "level", "year_of_passing", "class_per", "maj_opt_subj")
	},
	# The identity papers of hrms (its `documents` table on Employee): the number, the scan and the remarks.
	"Employee Document": {PII: ("document_number", "attachment", "remarks")},
	# Copied from the Employee by fetch_from, so the copy needs the level of the original.
	"Travel Request": {PII: ("cell_number", "prefered_email", "date_of_birth", "passport_number")},
	"Appointment Letter": {PII: ("address",)},
	"Employee External Work History": {PII: ("address", "contact"), PAY: ("salary",)},
	"Employee Promotion": {
		# A copy of the e-mail of the Employee, which may be the personal one.
		PII: ("employee_email",),
		PAY: ("current_ctc", "revised_ctc", "current_base", "revised_base", "ctc_breakup"),
	},
	"Job Offer": {PAY: ("base", "variable", "ctc", "gross")},
	"Job Offer Component": {PAY: ("per_cycle", "yearly")},
	"Full and Final Statement": {
		PAY: ("total_payable_amount", "total_receivable_amount", "total_asset_recovery_cost")
	},
	"Full and Final Outstanding Statement": {PAY: ("amount",)},
	"Full and Final Asset": {PAY: ("cost", "actual_cost")},
	"Gratuity": {PAY: ("amount", "paid_amount")},
	"Employee Tax Exemption Declaration": {PAY: ("total_declared_amount", "total_exemption_amount")},
	"Employee Tax Exemption Declaration Category": {PAY: ("max_amount", "amount")},
	"Employee Tax Exemption Proof Submission": {PAY: ("total_actual_amount", "exemption_amount")},
	"Employee Tax Exemption Proof Submission Detail": {PAY: ("max_amount", "amount")},
	BANK_REQUEST: {BANK: ("bank_name", "bank_ac_no", "iban")},
	"Employee Benefit Application": {PAY: ("max_benefits", "remaining_benefit", "total_amount")},
	"Employee Benefit Application Detail": {PAY: ("max_benefit_amount", "amount")},
	"Employee Benefit Claim": {PAY: ("max_amount_eligible", "claimed_amount", "yearly_benefit")},
	"Employee Benefit Ledger": {PAY: ("yearly_benefit", "amount")},
	"Employee Other Income": {PAY: ("amount",)},
	GRIEVANCE: {PII: ("description", "cause_of_grievance", "resolution_detail")},
	"Salary Slip": {
		PAY: (
			"hour_rate",
			"base_hour_rate",
			"gross_pay",
			"base_gross_pay",
			"gross_year_to_date",
			"base_gross_year_to_date",
			"total_deduction",
			"base_total_deduction",
			"net_pay",
			"base_net_pay",
			"rounded_total",
			"base_rounded_total",
			"year_to_date",
			"base_year_to_date",
			"month_to_date",
			"base_month_to_date",
			# Data fields that spell out the net pay.
			"total_in_words",
			"base_total_in_words",
			"ctc",
			"income_from_other_sources",
			"total_earnings",
			"non_taxable_earnings",
			"standard_tax_exemption_amount",
			"tax_exemption_declaration",
			"deductions_before_tax_calculation",
			"annual_taxable_amount",
			"income_tax_deducted_till_date",
			"current_month_income_tax",
			"future_income_tax_deductions",
			"total_income_tax",
		),
		BANK: (
			# Copied from the Employee when the slip is made.
			"bank_name",
			"bank_account_no",
			# Whose pay is held back (`status` can be "Withheld"), as `Salary Withholding`.
			"status",
			"salary_withholding",
			"salary_withholding_cycle",
		),
	},
	# The employees of a Payroll Entry: hrms ticks the ones whose pay is held back.
	"Payroll Employee Detail": {BANK: ("is_salary_withheld",)},
	"Salary Detail": {
		PAY: (
			"amount",
			"default_amount",
			"additional_amount",
			"year_to_date",
			"tax_on_flexible_benefit",
			"tax_on_additional_salary",
		)
	},
	"Employee Benefit Detail": {PAY: ("amount",)},
	"Salary Structure Assignment": {
		PAY: (
			"base",
			"variable",
			"annual_gross_earning",
			"ctc",
			"leave_encashment_amount_per_day",
			"taxable_earnings_till_date",
			"tax_deducted_till_date",
			"max_benefits",
			# vet_hrm's own custom fields (`vet_hrm.payroll.fields`): the insured wage and the allowances.
			"custom_vn_si_base",
			"custom_vn_lunch",
			"custom_vn_childcare",
			"custom_vn_housing",
			"custom_vn_other_allowance",
			"custom_vn_responsibility",
		)
	},
	"Additional Salary": {PAY: ("amount",)},
	"Employee Advance": {
		PAY: (
			"advance_amount",
			"paid_amount",
			"base_paid_amount",
			"pending_amount",
			"claimed_amount",
			"return_amount",
		)
	},
	"Leave Encashment": {PAY: ("encashment_amount", "paid_amount")},
	"Employee Incentive": {PAY: ("incentive_amount",)},
	"Retention Bonus": {PAY: ("bonus_amount",)},
	# Salary-derived cost rates: an employee's hourly cost reveals their pay. The billing fields of the same DocTypes are
	# prices charged to customers, not pay, and stay open.
	"Activity Cost": {PAY: ("costing_rate",)},
	"Timesheet": {PAY: ("total_costing_amount", "base_total_costing_amount")},
	"Timesheet Detail": {PAY: ("costing_rate", "costing_amount", "base_costing_rate", "base_costing_amount")},
	# The totals of those costs on a Task and a Project (the margin is derived from the cost).
	"Task": {PAY: ("total_costing_amount",)},
	"Project": {PAY: ("total_costing_amount", "gross_margin", "per_gross_margin")},
	# The amount of an advance on pay (vet_hrm's own DocType: the field is at level 8 in its definition).
	"VET Salary Advance": {PAY: ("amount",)},
	# The unit prices of designer overtime, in a DocType of their own that only HR roles read (no viewer, no employee): the
	# item list (`VET Designer OT Rate`) holds no price, so every employee can pick an item without a way to probe a price.
	"VET Designer OT Price": {PAY: ("unit_price",)},
	# Imported pay (`vet_hrm.lark_pay_import`): every line of a month, and the account of an employee.
	PAYSLIP_LINE: {PAY: ("value",)},
	REHEARSAL_LINE: {PAY: ("lark_value", "erp_value", "difference")},
	EMPLOYEE_BANK: {BANK: ("bank", "bank_account_no", "account_holder")},
	KPI: {PAY: ("note",), BANK: ("file", "file_on", "file_by")},
	KPI_LINE: {PAY: ("regime", "kpi", "tax", "net", "reason"), BANK: ("state", "paid_on", "filed_on")},
	# Who was and was not paid: HR Manager and the payer read it, not the other readers of the month.
	"VET Payroll Month": {BANK: ("payment_record",)},
}

# Fields of `FIELDS` that hrms adds after the oldest release this app runs on: (DocType, field) -> that release (major,
# minor). Listed ahead, so the first migrate on it closes them. Below it they may be missing; no other listed field may.
ADDED_BY_HRMS = {
	("Employee Promotion", field): (16, 62)
	for field in ("employee_email", "current_base", "revised_base", "ctc_breakup")
}


def may_be_absent(doctype: str, field: str, hrms_version: str) -> bool:
	"""Whether the installed hrms, of `hrms_version`, is too old to have the listed field."""
	since = ADDED_BY_HRMS.get((doctype, field))
	return since is not None and tuple(int(part) for part in hrms_version.split(".")[:2]) < since


# (DocType, role, level) the inventory does not report: the role reads and writes the level on its own record only,
# which the DocType's `has_permission` hook enforces. The requester of a salary advance enters and reads their own amount.
OWN_RECORD_GRANTS = {("VET Salary Advance", "Employee", PAY)}

# Employee keeps no pay or bank value: any reader of an Employee record reads its Version rows, which have no field
# levels (`desk/form/load.get_versions`).
# DocTypes whose Data Import is refused: the file of an import is kept (R2, then the B2 backups).
IMPORT_REFUSED = FULL_RULES
# An Employee import file may carry personal, pay or bank columns (these levels) only for this role.
EMPLOYEE_IMPORT_ROLE = "HR Manager"
EMPLOYEE_NO_VALUE = ("ctc", *FIELDS["Employee"][BANK])

# Report -> the roles that may run it (a Custom Role, which wins over the report's own roles that hrms re-syncs). Every
# report over a DocType of FIELDS, FULL_RULES or NO_RULES is listed here or in REPORTS_OF_VET_ERP (a test checks it).
_PAY_READERS = (*HR, VIEWER)
_BANK_READERS = ("HR Manager", PAYER)
REPORT_ROLES = {
	# Over Employee: they show personal data (birthdays, contacts) or every profile.
	"Employee Analytics": HR,
	"Employee Information": HR,
	"Employee Leave Balance": HR,
	"Employee Leave Balance Summary": HR,
	"Employee Advance Summary": _PAY_READERS,
	# Joins Salary Slip despite declaring Timesheet as its reference DocType.
	"Project Profitability": HR,
	# Over Timesheet, which now holds cost fields at level 8: these two show hours and billing, never the cost, so they
	# keep the roles they come with, less the employee roles (no report listed here is open to them).
	"Daily Timesheet Summary": ("Projects User", "HR User", "Manufacturing User", "Accounts User"),
	"Timesheet Billing Summary": ("Projects User", "Accounts User", "Manufacturing User", "HR User"),
	"Employee Hours Utilization Based On Timesheet": HR,
	# Over Task and Project, which now hold cost totals at level 8: they keep the roles they come with.
	"Delayed Tasks Summary": ("Projects User", "Projects Manager"),
	"Project wise Stock Tracking": ("Projects User", "Projects Manager"),
	"Project Summary": ("Projects User", "Projects Manager"),
	"Salary Register": _PAY_READERS,
	"Salary Payments Based On Payment Mode": _PAY_READERS,
	"Income Tax Computation": _PAY_READERS,
	"Income Tax Deductions": _PAY_READERS,
	"Employee CTC Break-up": _PAY_READERS,
	# Over Employee Benefit Ledger, which the viewer does not read.
	"Accrued Earnings Report": HR,
	# Over the payroll rehearsal: counts per month and line, read like the rehearsal itself.
	"VET Payroll Rehearsal Summary": _PAY_READERS,
	# Over Leave Allocation: days of old leave to pay out per employee, for HR only.
	"VET Leave Payout": HR,
	# Over the attendance, punches and leave ledger of everyone (`NO_RULES`), with queries that check no permission rule.
	"Employees working on a holiday": HR,
	"Leave Ledger": HR,
	"Monthly Attendance Sheet": HR,
	"Shift Attendance": HR,
	# These two list bank accounts.
	"Bank Remittance": _BANK_READERS,
	"Salary Payments via ECS": _BANK_READERS,
}

# Reports whose roles vet_erp sets: a Custom Role here would override them. "Employee Birthday" runs for the roles that
# read the level of the date of birth (vet_erp's `hr_read_path.restrict_birthday_report`, after each migrate and each
# permission change), which here are HR's.
REPORTS_OF_VET_ERP = ("Employee Birthday",)

# (Single DocType, field) -> value, written again on every migrate.
SETTINGS = {
	("Payroll Settings", "email_salary_slip_to_employee"): 0,
	("Payroll Settings", "process_payroll_accounting_entry_based_on_employee"): 0,
	("HR Settings", "send_leave_notification"): 0,
	# hrms ships it on and only a patch of existing sites turns it off: with it on, every Employee reads the company
	# directory (name, manager, department, e-mail, leave status) through the org chart and the profile page.
	("HR Settings", "show_org_chart_to_all_employees"): 0,
	# With it on, a desk e-mail carries a Document Share Key link that opens the print view without a login.
	("System Settings", "attach_view_link"): 0,
}

TRACK_VIEWS = ("Salary Slip", "Salary Structure Assignment", PAYSLIP, REHEARSAL, KPI)
