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
	assert set(A.FULL_RULES) == {*A.PAY_DOCTYPES, *A.EXTRA_PAY_DOCTYPES, A.BANK_REQUEST, A.GRIEVANCE}


def test_both_save_guards_stay_hooked_and_declared():
	from vet_hrm import hooks, vet_contract

	guards = {
		("Data Import", "before_insert"): ("vet_hrm.guards.refuse_pay_import",),
		("Data Import", "before_validate"): ("vet_hrm.guards.refuse_personal_employee_import",),
		("Employee", "validate"): (
			"vet_hrm.guards.refuse_money_on_employee",
			"vet_hrm.guards.refuse_personal_values_from_import",
		),
	}
	for (doctype, event), paths in guards.items():
		hooked = hooks.doc_events[doctype][event]
		assert tuple([hooked] if isinstance(hooked, str) else hooked) == paths, (doctype, event)
		assert vet_contract.SAVE_GUARDS[doctype][event] == paths, (doctype, event)


def test_every_pay_or_bank_doctype_refuses_a_data_import():
	assert set(A.IMPORT_REFUSED) == {*A.PAY_DOCTYPES, *A.EXTRA_PAY_DOCTYPES, A.BANK_REQUEST, A.GRIEVANCE}


def test_a_field_derived_from_the_birth_date_shares_its_level():
	pii = A.FIELDS["Employee"][A.PII]
	assert {"date_of_birth", "date_of_retirement"} <= set(pii)
