from vet_hrm import access_fields as A


def test_a_field_has_one_level_and_levels_are_the_three_walls():
	for doctype, levels in A.FIELDS.items():
		assert set(levels) <= {A.PII, A.PAY, A.BANK}, doctype
		fields = [field for fields in levels.values() for field in fields]
		assert len(fields) == len(set(fields)), doctype


def test_the_viewer_reads_pay_only_and_the_payer_bank_only():
	assert A.VIEWER in A.LEVEL_ROLES[A.PAY]
	assert A.VIEWER not in A.LEVEL_ROLES[A.PII] + A.LEVEL_ROLES[A.BANK]
	assert [level for level, roles in A.LEVEL_ROLES.items() if A.PAYER in roles] == [A.BANK]
	assert A.VIEWER not in A.REPORT_ROLES["Bank Remittance"] + A.REPORT_ROLES["Salary Payments via ECS"]


def test_no_employee_role_reads_a_pay_report():
	for report, roles in A.REPORT_ROLES.items():
		assert not {"Employee", "Employee Self Service"} & set(roles), report


def test_employee_keeps_no_pay_or_bank_value():
	assert set(A.EMPLOYEE_NO_VALUE) == {"ctc", *A.FIELDS["Employee"][A.BANK]}
	assert set(A.FULL_RULES) == {
		*A.PAY_DOCTYPES,
		*A.EXTRA_PAY_DOCTYPES,
		A.BANK_REQUEST,
		A.GRIEVANCE,
		A.APPRAISAL_CYCLE,
		*A.OWN_PAY_DOCTYPES,
	}


def test_the_org_chart_is_not_shown_to_every_employee():
	assert A.SETTINGS[("HR Settings", "show_org_chart_to_all_employees")] == 0


def test_the_save_guards_stay_hooked_and_declared():
	from vet_hrm import hooks, vet_contract

	guards = {
		("Data Import", "before_insert"): ("vet_hrm.guards.refuse_pay_import",),
		("Data Import", "before_validate"): ("vet_hrm.guards.refuse_personal_employee_import",),
		("Employee", "before_insert"): ("vet_hrm.guards.refuse_unlike_employee_code",),
		("Employee", "validate"): (
			"vet_hrm.guards.refuse_money_on_employee",
			"vet_hrm.guards.refuse_personal_values_from_import",
		),
		("Employee Promotion", "validate"): (
			"vet_hrm.guards.refuse_restricted_property",
			"vet_hrm.guards.refuse_position_change_that_cannot_be_undone",
		),
		("Employee Promotion", "before_cancel"): ("vet_hrm.guards.refuse_cancel_of_position_change",),
		("Employee Transfer", "validate"): (
			"vet_hrm.guards.refuse_restricted_property",
			"vet_hrm.guards.refuse_position_change_that_cannot_be_undone",
		),
		("Employee Transfer", "before_cancel"): ("vet_hrm.guards.refuse_cancel_of_position_change",),
	}
	for (doctype, event), paths in guards.items():
		hooked = hooks.doc_events[doctype][event]
		assert tuple([hooked] if isinstance(hooked, str) else hooked) == paths, (doctype, event)
		assert vet_contract.SAVE_GUARDS[doctype][event] == paths, (doctype, event)


def test_tag_link_is_for_system_manager_and_hr_only():
	# The role All reads Tag Link by default: its rows hold the id, name and tags of every document, per DocType.
	assert A.OWN_ROLES[A.TAG_LINK] == ("System Manager", *A.HR)
	assert A.RULE_DOCTYPES == (*A.FULL_RULES, A.TAG_LINK)
	assert (
		A.TAG_LINK not in A.FULL_RULES
	)  # not a pay DocType: no import refusal, field levels or print formats


def test_system_manager_keeps_no_rule_on_attendance_check_ins_and_the_leave_ledger():
	closed = {doctype for doctype, _role in A.NO_RULES}
	assert closed == {"Attendance", "Employee Checkin", "Leave Ledger Entry"}
	assert {role for _doctype, role in A.NO_RULES} == {"System Manager"}
	assert not closed & set(A.RULE_DOCTYPES)  # the rules of the other roles stay the site's own
	for report in (
		"Employees working on a holiday",
		"Leave Ledger",
		"Monthly Attendance Sheet",
		"Shift Attendance",
	):
		assert A.REPORT_ROLES[report] == A.HR, report


def test_every_pay_or_bank_doctype_refuses_a_data_import():
	assert set(A.IMPORT_REFUSED) == set(A.FULL_RULES)


def test_a_field_derived_from_the_birth_date_shares_its_level():
	pii = A.FIELDS["Employee"][A.PII]
	assert {"date_of_birth", "date_of_retirement"} <= set(pii)


def test_imported_pay_sits_at_the_pay_and_bank_levels_for_its_own_readers():
	# The account of an employee: HR Manager and the payer, no HR User and no viewer, every field at the bank level.
	assert A.OWN_ROLES[A.EMPLOYEE_BANK] == ("HR Manager", A.PAYER)
	assert set(A.OWN_ROLES[A.EMPLOYEE_BANK]) == set(A.LEVEL_ROLES[A.BANK])
	assert A.FIELDS[A.EMPLOYEE_BANK] == {A.BANK: ("bank", "bank_account_no", "account_holder")}
	# A closed month: HR and the viewer read it, every value of a line at the pay level, read views logged.
	assert A.OWN_ROLES[A.PAYSLIP] == (*A.HR, A.VIEWER)
	assert A.FIELDS[A.PAYSLIP_LINE] == {A.PAY: ("value",)}
	assert A.PAYSLIP in A.TRACK_VIEWS
	assert A.PAYSLIP in A.FULL_RULES and A.PAYSLIP_LINE not in A.FULL_RULES  # a child has no rules of its own


def test_the_payroll_rehearsal_is_read_like_a_closed_month():
	assert A.OWN_ROLES[A.REHEARSAL] == A.OWN_ROLES[A.PAYSLIP]
	assert A.FIELDS[A.REHEARSAL_LINE] == {A.PAY: ("lark_value", "erp_value", "difference")}
	assert A.REHEARSAL in A.READ_ONLY and A.REHEARSAL in A.TRACK_VIEWS and A.REHEARSAL in A.IMPORT_REFUSED
	assert A.REHEARSAL in A.FULL_RULES and A.REHEARSAL_LINE not in A.FULL_RULES
	assert A.REPORT_ROLES["VET Payroll Rehearsal Summary"] == (*A.HR, A.VIEWER)


def test_the_reports_of_vet_erp_get_no_custom_role():
	# A Custom Role overrides the roles vet_erp sets on these reports.
	assert A.REPORTS_OF_VET_ERP == ("Employee Birthday",)
	assert not set(A.REPORTS_OF_VET_ERP) & set(A.REPORT_ROLES)


def test_the_pay_of_a_promotion_in_hrms_16_62_sits_at_the_pay_level():
	promotion = A.FIELDS["Employee Promotion"]
	assert {"current_base", "revised_base", "ctc_breakup"} <= set(promotion[A.PAY])
	assert "employee_email" in promotion[A.PII]
	# Its letters print the pay: the full rules are what give their print formats the roles.
	assert "Employee Promotion" in A.FULL_RULES


def test_only_a_field_of_a_later_hrms_may_be_missing():
	for doctype, field in A.ADDED_BY_HRMS:
		assert any(field in fields for fields in A.FIELDS[doctype].values()), (doctype, field)
		assert A.may_be_absent(doctype, field, "16.61.0"), (doctype, field)
		assert not A.may_be_absent(doctype, field, "16.62.0"), (doctype, field)
		assert not A.may_be_absent(doctype, field, "17.0.0-dev"), (doctype, field)
	assert not A.may_be_absent("Employee Promotion", "current_ctc", "16.61.0")
	assert not A.may_be_absent("Employee Promotion", "revised_bse", "16.61.0")


def test_the_hrms_identity_papers_and_health_insurance_are_personal_data():
	assert {"health_insurance_provider", "health_insurance_no"} <= set(A.FIELDS["Employee"][A.PII])
	assert A.FIELDS["Employee Document"] == {A.PII: ("document_number", "attachment", "remarks")}
