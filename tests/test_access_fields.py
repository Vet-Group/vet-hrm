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


def test_full_rules_cover_the_pay_and_bank_doctypes_and_grievances():
	assert set(A.FULL_RULES) == {*A.PAY_DOCTYPES, *A.EXTRA_PAY_DOCTYPES, A.BANK_REQUEST, A.GRIEVANCE}
