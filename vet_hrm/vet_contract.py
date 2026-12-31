"""What this app registers with vet_erp through the child-app contract (`vet_erp.contract`).

Pure data, read by vet_erp and by erp's `scripts/child_app_contract.py` without Frappe: import nothing here.
`CONTRACT` is the lowest version of the contract this app needs.
"""

CONTRACT = "1.43"

# Save guards on records of other apps (hooked in `doc_events` of hooks.py): they only check and raise.
SAVE_GUARDS = {
	"Data Import": {
		"before_insert": ("vet_hrm.guards.refuse_pay_import",),
		"before_validate": ("vet_hrm.guards.refuse_personal_employee_import",),
	},
	"Employee": {
		"before_insert": ("vet_hrm.guards.refuse_unlike_employee_code",),
		"validate": (
			"vet_hrm.guards.refuse_money_on_employee",
			"vet_hrm.guards.refuse_personal_values_from_import",
		),
	},
	"Leave Allocation": {"validate": ("vet_hrm.requests.guards.no_annual_allocation",)},
	"Leave Ledger Entry": {"validate": ("vet_hrm.requests.guards.no_annual_days_added",)},
	"Leave Application": {
		"validate": (
			"vet_hrm.requests.guards.saturday_half_day",
			"vet_hrm.requests.guards.leave_privacy",
			"vet_hrm.requests.guards.annual_leave_held",
		),
		"before_submit": ("vet_hrm.requests.guards.approved_leave",),
	},
	"Salary Slip": {
		"validate": (
			"vet_hrm.patches.payroll_structure.refuse_unverified_payroll",
			"vet_hrm.payroll.dependants_run.refuse_wrong_dependants",
			"vet_hrm.guards.refuse_confirmed_slip_change",
		),
		"before_submit": ("vet_hrm.guards.refuse_dong_posted_as_company_currency",),
		"on_trash": ("vet_hrm.guards.refuse_deleting_the_only_slip",),
	},
	# The rows of a promotion or transfer keep the old and new value of an Employee field at level 0.
	"Employee Promotion": {
		"validate": (
			"vet_hrm.guards.refuse_restricted_property",
			"vet_hrm.guards.refuse_position_change_that_cannot_be_undone",
		),
		"before_cancel": ("vet_hrm.guards.refuse_cancel_of_position_change",),
	},
	"Employee Transfer": {
		"validate": (
			"vet_hrm.guards.refuse_restricted_property",
			"vet_hrm.guards.refuse_position_change_that_cannot_be_undone",
		),
		"before_cancel": ("vet_hrm.guards.refuse_cancel_of_position_change",),
	},
	# vet_erp skips `validate` and `before_save` of a stored check-in and forbids them here: a stored punch is guarded in
	# `before_validate`.
	"Employee Checkin": {
		"before_insert": ("vet_hrm.checkin.refuse_punch_for_others",),
		"before_validate": ("vet_hrm.checkin.refuse_punch_change",),
		"on_trash": ("vet_hrm.checkin.refuse_punch_delete",),
	},  # check-in
	"Shift Location": {"validate": ("vet_hrm.checkin.refuse_moving_the_office",)},
}

# Where a check-in may be made: vet_erp measures the position of a new check-in against these offices in the save,
# writes the three fields (created by `checkin.FIELDS`) and never stores the position. DD01 is the office position of
# the Lark Base HRM (table 2.6, the point staff punch at today). `checkin.install` copies it into an empty Shift Location
# DD01; while the two differ, `checkin.ingress_problems` keeps check-in closed.
CHECKIN_LOCATION = {
	"geofences": ({"name": "DD01", "lat": 12.2984222, "lng": 109.2118042, "radius_m": 200},),
	"fields": {
		"distance": "custom_vet_distance_m",
		"ok": "custom_vet_location_ok",
		"source": "custom_vet_source",
	},
}

# Fields whose old and new values the Version history must never show (vet_erp also treats every field above level 0 as
# restricted; these are named so a level that drifts or a field at level 0 stays covered). A child DocType is named by
# its own name and covers its rows in the Version of every parent. `tests/test_restricted_history.py` checks each name
# exists and that every field of `access_fields.FIELDS` is listed.
RESTRICTED_HISTORY = {
	# Employee: personal data, pay and bank fields, and the Lark profile fields (identity papers, insurance, dependants).
	"Employee": (
		"date_of_birth",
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
		"date_of_issue",
		"valid_upto",
		"place_of_issue",
		"relation",
		"permanent_accommodation_type",
		"current_accommodation_type",
		"feedback",
		"new_workplace",
		"health_insurance_provider",
		"health_insurance_no",
		"ctc",
		"salary_mode",
		"bank_name",
		"bank_ac_no",
		"iban",
		"custom_vn_work_status",
		"custom_vn_citizen_id",
		"custom_vn_citizen_id_date",
		"custom_vn_citizen_id_place",
		"custom_vn_hometown_province",
		"custom_vn_hometown_ward",
		"custom_vn_social_insurance_no",
		"custom_vn_health_insurance_place",
		"custom_vn_si_registered",
		"custom_vn_si_deregistered_on",
		"custom_vn_si_deregister_reason",
		"custom_vn_dependant_details",
		"custom_vn_dependants",  # level 0: the number of dependants
		"custom_vn_pit_commitment",  # level 0: the personal income tax commitment
	),
	# Rows of Employee tables and personal copies of Employee fields.
	"Employee Education": (
		"school_univ",
		"qualification",
		"level",
		"year_of_passing",
		"class_per",
		"maj_opt_subj",
	),
	"Employee Document": ("document_number", "attachment", "remarks"),
	"Employee External Work History": ("address", "contact", "salary"),
	"VET Employee Dependant": (
		"full_name",
		"relation",
		"birth_date",
		"tax_id",
		"registered_from",
		"registered_to",
	),
	"Travel Request": ("cell_number", "prefered_email", "date_of_birth", "passport_number"),
	"Appointment Letter": ("address",),
	"Employee Grievance": ("description", "cause_of_grievance", "resolution_detail"),
	"VET HR Request Health Note": ("note",),  # level 0, HR-only DocType
	# Bank accounts.
	"Bank Details Change Request": ("bank_name", "bank_ac_no", "iban"),
	"VET Employee Bank": ("bank", "bank_account_no", "account_holder"),
	"Payroll Employee Detail": ("is_salary_withheld",),
	# Salary Slip and its earning and deduction rows.
	"Salary Slip": (
		"custom_vn_dependants",  # level 0, a personal count like the Employee's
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
		"bank_name",
		"bank_account_no",
		"status",
		"salary_withholding",
		"salary_withholding_cycle",
	),
	"Salary Detail": (
		"amount",
		"default_amount",
		"additional_amount",
		"year_to_date",
		"tax_on_flexible_benefit",
		"tax_on_additional_salary",
	),
	"Employee Benefit Detail": ("amount",),
	# Salary Structure Assignment: base, variable and the vet_hrm insured wage and allowances.
	"Salary Structure Assignment": (
		"base",
		"variable",
		"annual_gross_earning",
		"ctc",
		"leave_encashment_amount_per_day",
		"taxable_earnings_till_date",
		"tax_deducted_till_date",
		"max_benefits",
		"custom_vn_si_base",
		"custom_vn_lunch",
		"custom_vn_childcare",
		"custom_vn_housing",
		"custom_vn_other_allowance",
		"custom_vn_responsibility",
	),
	# Other pay records.
	"Additional Salary": ("amount",),
	"Employee Advance": (
		"advance_amount",
		"paid_amount",
		"base_paid_amount",
		"pending_amount",
		"claimed_amount",
		"return_amount",
	),
	"Leave Encashment": ("encashment_amount", "paid_amount"),
	"Employee Incentive": ("incentive_amount",),
	"Retention Bonus": ("bonus_amount",),
	# Some of these come with a later hrms (`access_fields.ADDED_BY_HRMS`); a name no Version holds costs nothing.
	"Employee Promotion": (
		"employee_email",
		"current_ctc",
		"revised_ctc",
		"current_base",
		"revised_base",
		"ctc_breakup",
	),
	"Job Offer": ("base", "variable", "ctc", "gross"),
	"Job Offer Component": ("per_cycle", "yearly"),
	"Full and Final Statement": (
		"total_payable_amount",
		"total_receivable_amount",
		"total_asset_recovery_cost",
	),
	"Full and Final Outstanding Statement": ("amount",),
	"Full and Final Asset": ("cost", "actual_cost"),
	"Gratuity": ("amount", "paid_amount"),
	"Employee Tax Exemption Declaration": ("total_declared_amount", "total_exemption_amount"),
	"Employee Tax Exemption Declaration Category": ("max_amount", "amount"),
	"Employee Tax Exemption Proof Submission": ("total_actual_amount", "exemption_amount"),
	"Employee Tax Exemption Proof Submission Detail": ("max_amount", "amount"),
	"Employee Benefit Application": ("max_benefits", "remaining_benefit", "total_amount"),
	"Employee Benefit Application Detail": ("max_benefit_amount", "amount"),
	"Employee Benefit Claim": ("max_amount_eligible", "claimed_amount", "yearly_benefit"),
	"Employee Benefit Ledger": ("yearly_benefit", "amount"),
	"Employee Other Income": ("amount",),
	# Not listed: the costing fields of erpnext's Activity Cost, Timesheet, Task and Project. vet_erp lets an app restrict
	# only its own DocTypes, those of hrms and erpnext's Employee records; those four do not track changes, and
	# `access.version_history_open` reports any of them that starts to.
	# vet_hrm's own pay records: advances, imported Lark payslip lines, the lines of the payroll rehearsal, and the payroll
	# month report, which lists the employees whose net pay is negative or whose bank account is missing.
	"VET Salary Advance": ("amount",),
	"VET Designer OT Price": ("unit_price",),
	# The price column of the item list, retired: its older Version rows still hold a price (`patches.designer_ot_prices_split`).
	"VET Designer OT Rate": ("unit_price",),
	"VET Lark Payslip Line": ("value",),
	"VET Payroll Rehearsal Line": ("lark_value", "erp_value", "difference"),
	"VET Payroll Month": ("report", "payment_record"),
	"VET KPI Payment": ("note", "file", "file_on", "file_by"),
	"VET KPI Payment Line": ("regime", "kpi", "tax", "net", "reason", "state", "paid_on", "filed_on"),
	# The free-text reason HR gives for forcing a month's insurance on or off (a child table of VET Payroll Month).
	"VET Insurance Override": ("reason",),
}

# The Workspace bell (`notices.notify_record` from `requests.approval.bell`): the feature that hears of a request or an
# advance (every role that files or decides one), and the route of its page in the HR space.
NOTICE_SUBJECTS = {
	"VET HR Request": ("hr.self", "vet_hrm.requests.self_service.request_route"),
	"VET Salary Advance": ("hr.self", "vet_hrm.requests.self_service.advance_route"),
}
# A ToDo on a request (`requests.my_work`, one per person its current step waits on) is this kind in My Work.
MY_WORK_KINDS = {"VET HR Request": "hr_request", "VET Salary Advance": "hr_request"}
