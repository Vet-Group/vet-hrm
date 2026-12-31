# VET HRM

HRM and payroll of VET Group, a Frappe app on top of [frappe/hrms](https://github.com/frappe/hrms), ERPNext and
`vet_erp` (the VET ERP app). It adds what Vietnamese payroll needs and hrms does not ship:

- `vet_hrm/vn_pit.py`: personal income tax on salary from tax period 2026 (Law 109/2025/QH15, Decree 253/2026/ND-CP),
  monthly withholding on the 5-bracket schedule, family deductions and the 10% withholding for short contracts. Rules
  carry an effective date, so a later change is a new entry, not an edit.
- `vet_hrm/setup.py`: at install, the Employee fields for dependants and the withholding commitment, and the salary
  components for insurance, taxable income (a memo line kept out of totals and the ledger), PIT (withheld) and overtime; and the
  fields the Lark profile import matches and fills (below).

hrms' own Income Tax Slab projects annual income and spreads the tax over the year; Vietnam withholds on each month's
income, so this app computes PIT with a salary component formula instead. The approach, its checks on hrms v16.61.0 and
the hrms settings it needs are recorded in `plans/261218-1140-hrms-vn-pit-spike/` of the erp repository.

## HR reminders

hrms can e-mail every employee about colleagues' birthdays and work anniversaries, and about holidays. The app turns
these three reminders off once (at install, and by a patch on a site that had the app before), because a birthday is
personal data. HR can turn them back on in HR Settings; a later migrate leaves them as HR set them.

## Who reads pay and personal data

`vet_hrm/access.py` writes the walls listed in `vet_hrm/access_fields.py`, by a patch, at install and after every
migrate (hrms re-syncs its standard records on migrate, its Employee Self Service rules among them):

- Roles `VET HR Viewer` (reads pay amounts, level 8) and `VET Payroll Payer` (bank fields, level 9), given to nobody
  by this app. Accounting pays all salaries: only `VET Payroll Payer` makes a bank file and records that pay went out;
  the role also reads the pay screens and `VET Payroll Month`.
- The full permission rules of the pay DocTypes (Salary Slip, Salary Structure Assignment, Additional Salary, Payroll
  Entry, Employee Advance, Leave Encashment, Employee Incentive, Retention Bonus, Arrear, Payroll Correction, Salary
  Withholding) and Employee Grievance: HR Manager and HR User, plus `VET HR Viewer` read-only on pay. Salary Withholding
  and Full and Final Statement (it has a row for each withheld slip of a leaver) are for HR Manager only, and so are the
  fields of a slip (`status` too) and of a Payroll Entry row that tell whose pay
  is held back (level 9). The same HR-only
  rules cover the other DocTypes that hold pay or bank values: Employee Promotion, Employee Benefit Application, Claim
  and Ledger, Employee Other Income, Job Offer, Gratuity, the tax exemption declaration and proof
  submission, and Bank Details Change Request. Appraisal Cycle has the same HR-only rules (its appraisees table lists
  employees with department, designation and branch). Tag Link is System Manager and HR only: Frappe lets the role All
  read its rows per DocType, with the id, name and tags of every tagged document, and no User Permission narrows them
  (staff therefore cannot tag a document; `inventory` reports the rules if they differ). Travel Request, Appointment Letter and the external work history keep
  the personal and pay values they copy or hold at levels 7 and 8. A test fails closed when an Employee field or a money
  field of a DocType with an Employee link is neither listed nor declared public. The role Employee and Employee Self Service read
  none of them (not even their own slip, benefit claim or bank change request until the self-service pages: employees
  can no longer raise those requests in the desk), and no rule has the e-mail, share or import right. A later migrate puts back what HR changed in Role Permissions Manager.
- Attendance (sick leave too), Employee Checkin and Leave Ledger Entry have no rule for System Manager; the rules of
  HR Manager, HR User, Employee and Employee Self Service stay as hrms ships them, and `inventory` reports the rule if
  it comes back (`foreign_readers`). A System Manager reads their own rows, and punches, through the role Employee,
  which needs its User Permission: without one that role reads the attendance and punches of everyone.
- Field levels: 7 personal data (HR roles), 8 pay amounts and the `*_in_words` fields (HR roles and the viewer), 9 bank
  (HR Manager; on Salary Slip too, whose bank fields are copied from the Employee). Level 7 also covers the preferred
  e-mail (it copies the personal one), bio, reason for leaving, the education table, the health insurance fields and the
  identity papers table (`documents`: number, scan, remarks) of hrms, on the desk form and in the form history (the
  hrms profile page and the File of a scan are outside this app: Vet-Group/erp#1554). Amount fields leave list views
  and standard filters; Employee phone and personal e-mail leave global search (rebuilt for Employee when that changes).
- Form history stays on (the audit trail), and Frappe returns raw Version data without field levels. `RESTRICTED_HISTORY`
  of `vet_contract.py` (contract 1.20, Vet-Group/erp#1421) lists the pay, bank and personal fields: vet_erp moves their
  old and new values, and those of every field above level 0 of a registered DocType, out of the Version in the save
  that makes it. A holder DocType that is not registered keeps its raw history and the inventory reports it.
- Outside this app: Employee copies the date of birth, phone and bio to `User.birth_date`, `User.phone` and `User.bio`
  (level 0, User keeps its history); vet_erp clears the birth date copy since v0.7.11, the phone and bio copies stay
  but their old values stay out of the User history from the vet_erp release with Vet-Group/erp#1551 (`COPIES` of its
  `restricted_history`). ERPNext `get_contact_details` returns the phone and e-mails of any Employee its caller may read at level 0, so
  the User Permission on Employee is part of the boundary. vet_erp closes the hrms birthday, profile and heatmap read
  paths since v0.7.11.
- Every report over these DocTypes or Employee runs only for its roles (a Custom Role per report: HR roles, on
  attendance and the leave ledger too, plus the viewer on pay, except Accrued Earnings Report, over a ledger the viewer does not read, and Project Profitability, which
  reads Salary Slip although it is filed under Timesheet); a print format of these DocTypes, Employee or Salary Structure only for the roles that read every
  level (Employee: HR Manager), so a share-key link or any other user gets the standard layout, which hides the levels
  they do not read. Global search drops the rows of a DocType whose personal field leaves it.
- Settings: no payslip e-mail, payroll accounting entries not split per employee, no leave notification, no
  org chart or profile page of other employees for the role Employee (`show_org_chart_to_all_employees`), no
  share-key link in desk e-mails (`attach_view_link`); views of Salary Slip and Salary Structure Assignment are logged.
- Guards: a Data Import is refused for the pay and bank DocTypes and Employee Grievance (its file would be kept in R2
  and B2). An Employee Data Import is HR Manager only when it can carry a personal, pay or bank column (level 7 to 9,
  child tables included): a Google Sheets URL always, a file when it has such a column, and again row by row while the
  import runs (the file could be swapped after the check); a file with a `ctc` or bank column is refused for HR Manager
  too, as every row would be. Employee keeps no pay or
  bank value (`ctc`, bank fields): pay lives on the Salary Structure Assignment, and Employee is read by many roles, by
  any code that loads it whole and through Version rows with no field levels.
  hrms' Employee Promotion with a revised CTC and its Bank Details Change Request are refused for that reason.
  For the same reason a promotion or transfer refuses a personal, pay or bank field as a property of its rows (they keep
  the old and new value at level 0); `inventory` reports `restricted_property_rows`, a count of such rows saved before
  the guard.
- Level 0 on purpose (#26): the template amounts of a Salary Structure, the formula and condition of a Salary Detail and
  the party and type of an Employee Grievance. Their DocTypes are read only by roles that also read the level of the
  fields around them (HR roles; the viewer on Salary Slip), so a level would hide nothing from anyone. A test pins it for
  Salary Structure and Employee Grievance.

Check a site (read-only; prints counts, flags and role names, never a user):
`bench --site <site> execute vet_hrm.access.inventory`. When nothing is wrong it records the day as the clean marker
(`vet_hrm.access.clean_on`), which the salary import will require; otherwise it clears it. System Manager can give itself
any right in Frappe (a rule taken away is back until the next migrate): review that list by hand. It also lists, and never deletes, any rule on a holder DocType that reads or writes
level 7, 8 or 9 beyond the roles listed for that level, and `version_history_open` for each holder DocType whose form
history shows a level-0 reader values it cannot read (a holder with `track_changes` that `RESTRICTED_HISTORY` does not
cover: none while every holder is registered). It also reports `developer_mode_on` (an unexpected error then stores request bodies and local variables in Error Log)
and `journal_signature_invalid` (the rollback journal fails its signature, e.g. after a restore with another site key:
`apply` carries on and `revert` is refused), both as problems.

Projects costing is unused at VET: the cost rates of Activity Cost and Timesheet Detail and the cost totals of Timesheet,
Task and Project are listed at level 8 as defense in depth, but ERPNext's whitelisted `get_activity_cost` returns
`costing_rate` to any user who may read an Activity Cost row. If Projects is ever used, override that method first:
`inventory` reports `projects_costing_in_use` (a count of filled cost rates, never a value) and is not clean, so the
clean marker and the salary import are blocked, while any cost rate is filled.

Rollback: `bench --site <site> execute vet_hrm.access.revert` before pinning a release without this code (roles and
settings stay). Before `apply` first changes a permission rule set, Property Setter, report role or print-format role,
it keeps the previous rows (configuration only, no record values) in the app's Single
`VET Access Journal` (System Manager read-only), signed with the site's encryption key. `revert` puts exactly those back, only in scopes the baseline manages and only
where nobody changed the configuration since the last `apply` (it lists the ones it skips), and refuses the whole
journal when its signature, a scope or a row does not check; it refuses when nothing was kept.

Errors raised by the app are `vet_hrm.errors.VetHrmError`, whose message names DocTypes, record ids and field names
only; `safe_error` turns any exception into one without its message.

## hrms settings the payroll needs

Found on a throwaway site with hrms v16.61.0; set them on each site before the first payroll:

- Payroll Settings: turn off "Include holidays in Total no. of Working Days", so the hourly rate for overtime divides by
  working days (Decree 145/2020 Article 55).
- From 2027 a public holiday inside an approved mother's maternity leave earns no workday (social insurance pays the leave). While the profile
  says maternity leave and no leave is filed, no holiday is paid either, and the pay run lists the person before the workdays are locked.
- Holiday List: Sundays as weekly offs (`weekly_off`), public holidays without it, and a Holiday List Assignment for the
  company; the overtime multiplier depends on that flag. A weekly off on another day than a Sunday is a day the company
  closes without pay, such as the days it adds to Tết (`attendance/days_off.py`): nobody is reminded to punch, no leave
  is taken and it shows as a day off, but it earns no công and overtime on it is that of a working day. A leave
  granted before the row was added still counts the day, as it was taken off the balance; only the half of a closed
  Saturday that the ledger gave back is lost, so look at a longer annual leave over one before you add the row. The
  workdays of a month are not locked while the list in force for somebody, their own or their company's, does not cover
  the days they are employed in it.
- The pay run makes no Payroll Entry and posts nothing to the ledger: accounting posts one total journal entry a month.
  Leave the company's default payroll payable account and the component accounts empty. A slip of a company in payroll
  scope is not submitted through a Payroll Entry (a submit guard).
- Who has been paid is kept, who has not is computed. The month's `payment_record` holds the bank file that is not yet
  decided (`file`) and every recorded transfer (`transfers`). It is at the bank level (9): HR Manager and the
  payroll payer read it. Only the payer makes a file and records a payment (`run.PAYMENT_ROLES`); HR Manager reads the
  check of the file and who is still to be paid (`run.BANK_ROLES`). Everybody with a slip of the month who is in no transfer is listed
  as still to be paid, unless their submitted net pay is zero or less. A download keeps its file; `mark_paid` asks whether
  that file was sent to the bank and records its people only if it was. Another file is refused until this one is
  recorded, or the payer confirms it was not sent. Pay that HR withholds (`Salary Withholding`) is left out of the file of the
  month. In a paid or closed month the payroll screen makes a file for chosen people who are still to be paid, and
  `record_transfer` of the payroll payer records the transfer (day, user), releases their cycles of the month and takes their
  slips off "Withheld". Both refuse a live cycle that also covers another month. A slip that a draft or submitted Full and
  Final Statement holds is in no file and in no transfer, and `mark_paid` refuses a sent file with one: the person stays
  listed as on a leaver's statement, also when hrms calls the statement "Paid", as any journal entry that names it does
  that and the entry hrms drafts leaves salary slips out. `record_statement_payment` of the payer records that the one
  submitted statement that holds the slip paid it (day, user, statement), and releases the hold as `record_transfer`
  does. The slip must be one row of the payables, at its net pay. The record counts only while that statement is
  submitted: once it is cancelled the person is listed again, marked as somebody who may have the money. The payer
  then names them in `not_paid` to confirm that they were not paid before paying them.
  `file_not_sent` of the payer drops the undecided file of a paid
  or closed month. A slip submitted after its person was paid (amended, or a second one) leaves a difference that no screen records:
  the month page names them (`slip_after_transfer`), comparing the slip with the time of the recorded transfer (the end of its
  day of payment when recorded later), or of the bank file it came from (`as_of`). When an Employee is renamed or merged, a job puts the new id into every payment record. Until it has
  run, a month that names the old id refuses every file, `mark_paid`, `record_transfer` and `record_statement_payment`. If the refusal stays, the job
  failed: run it again with
  `bench --site <site> execute vet_hrm.payroll.run.rename_in_payments --kwargs "{'old': '<old id>', 'new': '<new id>', 'merge': 0}"`
  (`'merge': 1` after a merge). A merge of two employees who both have a slip in a month, only one of them paid, leaves a
  comment on that month: the record is by person, so HR checks the other slip by hand. From `Confirmed` on the only draft slip
  of an employee in the month cannot be deleted. A cancelled one can: cancelling and then deleting a slip says there is
  no pay for that month, and the person is no longer listed. Unless the payment record holds them: who was recorded as
  paid, or is in the file not yet decided, keeps their only slip, to be amended (a file that was not sent is first
  replaced, or the payer says that it was not sent). Only HR Manager lifts a salary hold: a payer who is not also
  HR Manager can neither make a file that pays somebody whose pay is withheld now nor record it as paid (a transfer, a
  statement, a sent file of `mark_paid`) until HR Manager has released it with `release_hold` ("Bỏ lệnh giữ lương" on the
  pay month screen). That releases the month's cycle in a confirmed, paid or closed month and records no transfer; a
  hold made before the slip was submitted is linked by it and cannot be cancelled instead. A hold that also covers another
  month is not released. `mark_paid` leaves a hold that also covers another month as it is and names
  the people: HR cancels it and makes one for the other month. A raise made by amending a slip after the transfer is not
  named, as the person is recorded as paid. When the bank rejects one person
  of a file that was recorded, the record keeps them as paid: the payer sends that transfer again outside ERP and notes it on the
  month. A month marked as paid before this record lists nobody. No ledger entry is made: the amount stays in payroll
  payable (334) until accounting books the bank transfer.
- HR keeps the bank accounts and accounting pays, so the check before the salary file, the people still to be paid and an
  approved KPI payment name whose account changed since ERP last recorded paying them, with who changed it and when, never
  the account (`payroll/account_changes.py`). It blocks nothing. It stays while a file is not decided, unless a later pay
  of the person is recorded, and says when the change came after the file, which then holds the old account. The changes
  come from the restricted history of vet_erp: a value written straight to the database is not in it. For who was never
  paid on ERP, every change on record counts.
- A slip in the month that the run did not make (duplicated in Desk, or made by a Payroll Entry) has no payroll month. It
  stops drafting, submitting, the bank file, the MISA file and `mark_paid`, with its name. Correct a cancelled slip with
  Amend, which keeps the month, not with Duplicate. The `base_*` amounts of a slip are the VND figures: do not read them
  as the company's currency.
- Pay is VND from 2027 whatever the company's currency: structures, assignments, Additional Salary and slips. The patch
  `payroll_vnd_currency` changes the currency of structures made before it, and of their assignments; the run drafts no
  slip on a structure in another currency. A month of 2026 keeps the company's currency.
- In a structure, TNTT comes before TNCN, and its row keeps `do_not_include_in_accounts` (the component sets it).
- TNCN and TNCN10 are real deductions of the slip.
- Deductions computed from `base` turn off "Depends on Payment Days", or the structure does not save.
- One structure per rule period: a component formula is only the default a structure copies when a component is
  picked. When `vn_pit.RULES` gets a new entry, ship a patch that updates the components and make a new structure and
  assignment from that date.

## Payroll structure

**Not production-ready.** Candidate statutory figures are not authorization to calculate pay. No reviewed payroll
policy ships yet: `vn_payroll.VERIFIED_POLICIES` is empty. Structure creation and VET Salary Slip validation fail
closed for an unverified period or a cleared/unverified region, including slips using previously stored formulas.
The server-owned `vet_hrm_payroll_companies` site-config list defines covered companies; every slip in that scope
is checked even if all structure/component labels change. Structure creation requires enrollment. Unrelated-company
slips without VET components are unaffected. There is no test-mode bypass or user-settable approval flag. The tests
explicitly inject bounded synthetic policies; green arithmetic tests do not verify law.

- `vet_hrm/vn_payroll.py` separates reference candidates (with source/TODO comments) from reviewed, date-bounded
  policies. `formulas`, `caps`, `contribution` and `evaluate` require a reviewed period and explicit region.
- Region: `vn_payroll.PAYROLL_REGION` is the one setting: provisional region II, accounting to confirm (owner
  decision 2026-12-18; the only workplace is in Nha Trang, region II under Decree 293/2025 Annex item 24, and the
  owner wants the lowest lawful contribution; unchanged from 2027-01-01 under Decree 399/2026/ND-CP, whose Article 3.1
  minimum wages are in `RULES`). It is the default of the slip field `custom_vn_payroll_region`, so queued Payroll Entry
  slips get it, and of `make_structures`. The field default is written by the one-time patch: changing the region
  later needs a patch that updates the field and new structures for the new region.
- `vet_hrm/payroll/fields.py` defines `SLIP_FIELDS`, including `custom_vn_payroll_region`, and SSA amount fields at
  level 8 without list/search exposure. `custom_vn_stage_code` supports attendance and insurance, not proof of the
  legal tax regime: contract duration and residency must determine that regime before production use.
- `payroll_structure` runs once as a patch and at install, not on every migrate. Repeating it preserves existing
  component formulas and flags. It creates missing components without unverified insurance formulas and does not
  create structures automatically. Submitted structures are left untouched.
- After statutory and business-policy review, `payroll_structure.make_structures(company, day, region)` creates the
  two date-and-region-specific structures. Existing structure formulas must match that period and region, and
  incompatible component flags cause refusal rather than silently changing HR configuration. It works for the verified policies only: January 2027, and February-March 2027 (`VERIFIED_POLICIES`), region II. Component accounts remain accounting's.
- A slip made without the run (hrms's own tools) has no workday fields, but **an explicit reviewed
  region must also reach every draft before validation**. The field default `PAYROLL_REGION` supplies it.
- `vn_payroll.insured(...)`: official staff only, uninsured when 14 or more standard days are unpaid. The days of a
  salary row that starts in the month count only with `joiner=True` (a new joiner); a later row, such as a raise, never
  shortens the month. HR's flag wins either way.
- Employer contributions and TNTT are memo lines, excluded from both totals and accounts. PIT (TNCN, TNCN10) is
  withheld on the slip from January 2027 (accounting decision): a real deduction in the total deduction and the
  ledger, so net pay is reduced by it; MISA AMIS only files the declarations. The monthly amount is the progressive
  5-bracket table for a contract of 3 months or more, after the family deductions of 15,500,000 VND for the employee
  and 6,200,000 VND per dependant (`custom_vn_dependants` of the slip, counted for its month from the dated
  `VET Employee Dependant` rows, see "Dependants of a month"), or a flat 10 % for the others. The exempt parts already in the formulas (the cash lunch cap, the overtime within the legal limit) stay.
  Accounting approves the formulas against the worked examples before 2027-12-28. On a site where PIT was a memo line,
  the setup turns it into a real deduction only while its formula is still the shipped one: a formula HR edited is left
  as it is, logged, and payroll refuses it. The validation recomputes and checks its amount.
- One validation boundary runs on every covered slip save and submit (`refuse_unverified_payroll`): reviewed policy
  for the period and region; structure company, exact earning and deduction order, component identity, empty
  conditions, period formulas and flags; live Salary Component metadata; then the saved lines. Statutory deductions
  (insurance, TNTT, TNCN, TNCN10, employer memo) are recomputed from the final earnings with the same context hrms
  uses, so an Additional Salary that replaces one is refused. Approved earning, advance and clawback Additional
  Salary stays allowed. A covered slip takes only VET components, one row each: hrms evaluates formulas against only
  the last row of a repeated component.

### Dependants of a month

A slip is taxed on the dependants of its own month: `payroll.dependants.count` counts the `VET Employee Dependant` rows
(table `custom_vn_dependant_details` of the Employee) from the month of `registered_from` to the month of `registered_to`
(no end: still counted; no start: counted in no month), and the run writes it to the slip's `custom_vn_dependants`
(read before the Employee's value by the formulas). A draft slip of an employee who has dated rows must carry that
number (a save guard of `dependants_run` refuses a slip made by hand, or one being submitted, with another, naming the number it needs: 0 for an employee without rows; the number cannot change in the call that submits); the 2026
parallel run and the rehearsal read the rows too. `Employee.custom_vn_dependants` is read only: the Base's count, kept
for `payroll.dependants_run.convert`, which gives each employee employed since the start month (2026-01 unless
`month` is passed, written YYYY-MM) a row per counted dependant registered from that month (HR types the name and the
tax number later); it is run by hand after a backup and again changes nothing. Run it after the last Lark import (that
import adds rows by their Lark key, which a placeholder would double), and read `employees_over_base` and `rows_without_start` in its answer first: a dependant the Base never ended counts from
its start for good, and a row without a start counts in no month. Its answer holds counts only:

    bench --site <site> execute vet_hrm.payroll.dependants_run.convert                      # dry run
    bench --site <site> execute vet_hrm.payroll.dependants_run.convert --kwargs "{'apply': 1}"
    bench --site <site> execute vet_hrm.payroll.dependants_run.convert --kwargs "{'apply': 1, 'month': '2027-01'}"

### Outstanding payroll requirements (release blockers, not dropped scope)

- Insurance rates, caps, base salary and the regional minimum wages are read in primary sources for January 2027 and
  for February-March 2027, region II, and those two policies are verified (`vn_payroll.VERIFIED_POLICIES`). From
  2027-02-01 the occupational accident fund is 0.3 % (Decree 424/2026/ND-CP Article 3 clause 1, until 2027-12-31, then
  0.5 % again); that period has its own `RULES` row, so January and February-March are two policies. Laws 52/2026/QH16
  and 53/2026/QH16 take effect on 2027-03-01 and change no rate, cap, wage or tax figure, so March shares the February
  policy; Law 53 lets an employer agree to insure an employee unpaid for 14 or more working days of a month (Article 34
  clause 3 of the Law on Social Insurance), which the slip has no input for. April 2027 onward is not verified. The 2028
  base salary and minimum wages are unknown. Map the actual work location to a region.
- A February or March slip is computed on a structure of its own rule period (`VET Chinh thuc 2027-02 R2 - <company
  abbr>` and its `VET Khong HD 10%` twin). Before that run, roll the company to the period with
  `vet_hrm.period_rollover.run` (structures and one assignment per employee from 2027-02-01, see "Rolling payroll to a
  later verified period"); a slip on January's structure is refused.
- Union member fee is not deducted until VET sets up a union in 2027. Then it is 0.5 % of the social insurance
  salary, at most 10 % of the base salary (Decision 61/QD-TLD, from 2025-07-01, trade-union members of private companies).
- Design 5.6 requires resident status and contract-duration routing. The existing stage helper is provisional and
  insufficient; non-resident withholding must not silently use resident rules.
- Qualified cash-uniform exemption with the annual cap/pro-rata allowance is still missing. PCK must not be presumed
  all uniform, but taxing the whole allowance is not an accepted replacement either; explicit qualifying inputs and
  tracking are needed.
- The access baseline integration and production queued-run orchestration are pending.

Closed by owner decision (2026-12-18, accounting to reconfirm): no employee union fee is collected, so the app has no
union-fee deduction. The employer union levy memo line (`KPCD_DN`) is separate and its rate stays TODO-verify.

Historical parallel-run overrides, filing and payment orchestration are outside this structure patch under the cutover
plan; the requirements above are not. Automatic mid-month splitting is below.

## Months with a salary change, forced insurance, designer overtime (2027 run)

- A month with a second salary row (a raise, probation to official) is paid in parts, with nothing typed by HR
  (`payroll/split.py`). The slip is the newest row's, dated from that row's start; the days paid on each older row
  become two earnings made by the run, `LTC_LSC` (base over the position's standard days) and `PCAN_LSC` (lunch over the
  month's standard days), rounded per row. The paid days of the month (HR's extra credit included, at most the standard
  days, the whole standard for a full-cong row) are shared between the parts by the days of the workday record from the
  newest row's start. A salary change with no day rows to split by, with no paid days on the newest row, or with an
  Additional Salary of HR dated before the newest row starts gives no slip and is listed (`mid_month_without_day_rows`,
  `new_salary_row_without_paid_days`, `additional_salary_before_new_row`); the slips step refuses when the inputs of the
  older rows no longer match the salary rows. Overtime is paid on the row in force on each overtime day. A raise does not drop the
  insurance of the month (the 14-day rule counts the whole month). The 2026 parallel run is unchanged: one row per slip,
  `mid_month_salary_row` and `mid_month_structure_change`.
- The Sunday credit HR types on an approved business trip (`sunday_cong`) is paid in money, not counted as a workday, as
  in the Base: the `CTCN` earning is the base of the salary row in force on the trip's start day over the month's
  standard days, times the credit, summed over the trips starting in the month and rounded once (taxable, outside the
  insurance). A trip of someone with no slip is listed (`sunday_trip_without_slip`). Not made in the 2026 parallel run.
  Approved overtime of someone with no slip is listed too (`overtime_without_slip`), not in the 2026 parallel run.
  Overtime, designer overtime and Sunday trips of someone with a slip, dated before the joining day or after the
  relieving day, are listed (`request_outside_employment`) and not paid until HR corrects the date or the request and
  runs the step again. Such overtime of an earlier month does not count toward the yearly overtime limit either
  (the 2026 parallel run counts all of it); a month before a rehire that has a submitted slip does count.
  A corrected employment date changes the workdays too: unlock, recompute and lock them first.
  From 2027 the problems of the inputs stay listed after the slips are drafted. A relieving date changed after the inputs stops the
  drafting when a row of the run carries the old date.
- Designer overtime requests are filed and decided in the portal or the Desk: the requester picks items (names only)
  and whole quantities for one day; the screens never show or receive a unit price. Every employee may file one.
- HR forces the insurance on or off per employee per month on the payroll month (`insurance_overrides`: mode, reason
  required, stamped with the user and time, one row per employee, changed only before the slips are drafted). It wins
  over the 14-day rule in both directions; Version history keeps the changes.
- Designer overtime is a request type of its own (leader, then HR, the common approval engine;
  not overtime by the hour). The requester lists items and quantities (`VET Designer OT Item`). The unit prices live in
  `VET Designer OT Price` (one row per item), a DocType that HR roles alone read (HR Manager writes; field level 8, kept
  out of history; nobody deletes a row, and no copy goes to Deleted Document). The item list `VET Designer OT Rate` holds no
  price and every employee can pick an item; an item is disabled there, never deleted. A request lists at most 1000 of one
  item. At `prepare_inputs` the run pays each approved request as items times the current unit price times 1, 2 or 3
  (a weekday, a weekly rest day, a public holiday by the day the request starts), summed over the month and rounded
  once, into the taxable `TCTK` earning, which never enters the insurance salary. An item with no unit price is
  listed (`design_overtime_without_price`) and paid nothing until HR fills the price and runs the step again. HR
  enters the unit prices; no price is seeded.

## Lark profile import

HR profiles come from the Lark Base HRM until the cutover: departments, designations, employees with their current
position, employment contracts (`VET Employment Contract`), dependants (`VET Employee Dependant` rows on the Employee,
permlevel 7, a level of its own: HR Manager and HR User only), the holiday list of the year and annual leave. The field mapping and its
reasons are in `plans/261218-1307-hrm-lark-to-erp/phase-1-field-map.md` of the erp repository.

The level 7 rules come from Frappe's `add_permission`, which first copies every standard Employee permission rule of
ERPNext and hrms into Custom DocPerm: from then on the site reads Employee permissions from Custom DocPerm only, and a
rule an ERPNext or hrms upgrade adds or changes on Employee does not reach it. After such an upgrade compare the
Employee rules in Role Permissions Manager with the new standard ones and carry over what changed.

1. Dump, on an admin machine with lark-cli signed in (read-only; never on the ERP host), into a folder outside any git
   work tree (the script refuses one inside):
   `LARK_HRM_BASE_TOKEN=<Base id from its URL> python scripts/dump_lark_hrm.py --out <dir> [--profile <lark-cli profile>]`
   (`--base-token` overrides the variable; the id is never echoed). It asks Lark only for the fields of the allow-list
   in `vet_hrm/lark_fields.py` and drops any other field: no salary, allowance or bank field is ever in a dump. The
   folder is 0700 and every file 0600. `--out` must be a new or empty folder: the dump is written beside it and
   renamed into place only when every table is in, so a failed run leaves nothing that looks complete. When Lark
   no longer knows an allow-listed field the dump fails and names it (a renamed field would silently empty a
   column); `--allow-missing-fields` dumps without it and lists it in `_meta.json`. The dump holds personal data: copy it to the ERP host only for an import the PO
   ordered, with `scp` into a 0700 folder outside the bench's `sites/` tree (`install -d -m 0700 <dir>` first), and
   after the import delete it with `shred -u <dir>/*.json && rmdir <dir>`, on the host and on the admin machine. The
   report is written 0600; delete it the same way once read.
2. Dry-run (the default; everything rolled back), then read the report:
   `bench --site <site> execute vet_hrm.lark_import.run --kwargs '{"dump_dir": "<dir>", "config": "<config.json>", "report_path": "<report.json>"}'`
3. Apply: add `"apply": 1, "confirm": "<site>"`. Refused unless config `company` names a Company of the site, HR
   Settings "Employee Naming By" is "Employee Number" (the Employee id is the Lark staff code, `NV-ID`) and site config
   `vet_hrm_import_allowed` is set (every site, `vet_env` "test" too: a restore drill holds production data;
   only the test runner goes without it). A dump of the real Base goes
   to production only, on a PO order: a test bench gets made-up people only. A second run on the same
   dump changes nothing; a later dump updates what changed in Lark and never deletes. An apply also refuses a dump
   older than 48 hours, and any dump from 2027-01-01 (the cutover: ERP becomes the master) unless site config
   `vet_hrm_import_after_cutover` is set. An Employee update writes a Version row; an empty education cell in Lark
   never clears the education rows of ERP, and an empty or invalid company e-mail cell never clears the ERP one.

### Attendance of 2026 from the Lark Base

Lark stays the source until the cutover and ERP copies the year, so 2026 runs on ERP as if it always had. Dump with
`scripts/dump_lark_hrm.py` (tables 35 and 39.3 are in the allow-list: the Base's own verdict of each punch, never a
position, photo or note), then:

`bench --site <site> execute vet_hrm.attendance.lark_2026.run --kwargs '{"dump_dir": "<dir>", "months": ["2026-09", "2026-10"], "report_path": "<report.json>"}'`

Dry-run by default; apply with `"apply": 1, "confirm": "<site>"` (same site config and 48-hour rules as the profile
import). From `2026-09` (the Base keeps punches from there) each punch of the asked months becomes an `Employee Checkin`
found again by its Lark record id, source "lark": it counts like the employee's own punch, with the Base's 200 m verdict,
its distance and its "no credit" tick; no position is stored. It is written straight to the table, never through a
save, so no guard is weakened. A punch the Base deleted is deleted from a month that is asked for (the dump holds the
month) and listed otherwise. The workdays of those months are recomputed by the engine, with the Base's total beside
them (`lark` = "compare"); `bench --site <site> execute vet_hrm.attendance.lark_2026.difference --kwargs '{"months": ["2026-09"]}'`
lists the employees whose total differs (counts and employee ids only). Earlier months have no punches: their record is
the Base's total (table 39.3), locked, with no day rows (`lark` = "copy"), and the engine never recomputes it. The import
sends no notification, ToDo, share or e-mail. Run it after the nightly dump, before the nightly recompute.

### Pay import (salary history, bank accounts, closed payslip months)

`vet_hrm/lark_pay_import.py` reads a second dump, the pay dump, and writes: one submitted Salary Structure Assignment
per Lark salary-history row (key `custom_lark_legacy_key`, structure of the stage's regime for the verified rule
period of the row's date (January 2027 for earlier dates), `from_date` of the row), the VietQR code of each Vietnamese bank (`Bank.custom_vietqr_code`), the account
of each employee on the HR-only `VET Employee Bank` (Employee `bank_ac_no` and `iban` stay empty), and one
`VET Lark Payslip` per employee and closed month from 2025-07 to config `payslips_through` (`YYYY-MM`; none when it is
absent). A payslip is a frozen record of the Lark month, not a Salary Slip: no GL, never edited.

1. Dump with `--pay` (same variables as above, a different `--out`): `python scripts/dump_lark_hrm.py --pay --out <dir>`.
   The pay allow-list `PAY_FIELDS` and the profile allow-list `ALLOW` share no field (a test checks it), so the import
   takes both dumps and joins the salary rows by record id. A pay dump is not read as a profile dump or the reverse.
2. Dry-run (the default, rolled back), then apply with `"apply": 1, "confirm": "<site>"`:
   `bench --site <site> execute vet_hrm.lark_pay_import.run --kwargs '{"dump_dir": "<profile dump>", "pay_dir": "<pay dump>", "config": "<config.json>", "report_path": "<report.json>"}'`
   The config is the profile import's plus `payslips_through`. An apply needs everything the profile import needs, site
   config `vet_hrm_pay_import_allowed`, an access inventory of the same day (`vet_hrm.access.inventory` clean), the
   structures of the company for the first verified period, and two dumps less than 6 hours apart.
   After the cutover these two imports still take December, until 2027-01-31 and with site config
   `vet_hrm_december_load_allowed` (`set-config -p`, removed after the run): `lark_2026.run` with
   `"months": ["2026-12"]`, then this import with `"payslips_through": "2026-12", "december_only": true`, which writes
   the Lark payslips of that month and leaves banks, employee banks and salary assignments alone.
   Run it only once HR has closed December in the Base: a payslip that exists is never rewritten. Do not run the
   attendance copy if HR voided a December punch from Lark on ERP: the copy makes it again. The summary counts the
   skipped payslips; `employee_not_imported` names someone whose ERP record lacks the Lark key.
3. Re-runs change nothing; a changed row amends its assignment (cancel and make again); a row deleted in Lark cancels
   it, unless a Salary Slip exists since its date. A corrected row is not written when a slip starts on or after its old
   date, nor a row on the day of a carried-over assignment when a slip starts on or after that day. Any other new or
   corrected row that an existing slip should have paid days of is written and listed under `backdated` (record ids in
   the report, a count in the summary), only by the run that writes it, so keep each apply report: the slips keep their
   figures, HR checks every slip from that date. Two rows of one employee and day are reported and none is written (hrms allows one assignment per day). A closed month that differs in a later dump is counted as drift, never
   rewritten. The report and every message hold counts, record keys and field names only, never an amount, a name or an
   account number. Left out: the OT piece rates (37.6) and the exchange rates.

### Rolling payroll to a later verified period (`vet_hrm.period_rollover`)

A slip is refused unless its salary structure carries its own rule period's formulas, so each verified period after
the first (January 2027) needs its structures and, per employee, an assignment from the period's first day. The pay
import points rows dated in a verified period at that period's structure (a date after the last verified period waits:
`structure_missing`), and this command makes everything else:

- the two structures of the period (`payroll_structure.make_structures`, only what is missing);
- per active employee of the company with no assignment starting on the period's first day, one assignment from that
  day, copying the pay values and the cost-center split of the assignment in force the day before (nothing is typed)
  onto the same regime's structure of the period. Its Lark key is `rollover:<date>:<employee>`; when its source row is
  amended later (a pay import), run the command again and it makes the assignment again from the source, unless a
  Salary Slip exists since its start (`slip_since_start`). A real Lark row of that same day replaces it on the next pay
  import;
- an assignment starting inside the period on another period's structure (a Lark row the import made earlier) is
  cancelled and made again on the period's structure, its Lark key moving with it; with a Salary Slip since its
  start it stays and is listed (`slip_since_start`).

It refuses a start that is not the first day of a verified period after the first, an employee whose structure is not
a VET one (listed as `other_structure`), and any apply without `apply` equal to the whole number 1 (anything but 0 or 1
is refused), `confirm` equal to the site name, site config `vet_hrm_pay_import_allowed` set to 1, the company in
`vet_hrm_payroll_companies` and an access inventory of the same day. A dry run (the default) writes nothing; the report
holds counts and employee ids, never an amount. An apply is one transaction: a failed write rolls all of it back and is
reported by its class and employee only. A cancelled assignment that gave its Lark key away carries a comment saying so.
A second apply changes nothing.

The site config flag must be the number 1 (`bench --site <site> set-config -p vet_hrm_pay_import_allowed 1`; without `-p`
it is the string "1" and the rollover refuses it).

```
bench --site <site> execute vet_hrm.period_rollover.run --kwargs '{"company": "<company>", "period_start": "2027-02-01"}'
bench --site <site> execute vet_hrm.period_rollover.run --kwargs '{"company": "<company>", "period_start": "2027-02-01", "apply": 1, "confirm": "<site>"}'
```

### Payroll rehearsal of 2026 (ERP beside the closed Lark months)

`vet_hrm/payroll/rehearsal.py` recomputes each imported `VET Lark Payslip` of 2026 with ERP's own rules and stores one
`VET Payroll Rehearsal` per employee and month: per line the Lark value, ERP's value and the difference (pay level,
read like a closed month: HR Manager, HR User, VET HR Viewer). The report "VET Payroll Rehearsal Summary" counts per
month the employees compared, skipped and differing, and per line the employees that differ.

    bench --site <site> execute vet_hrm.payroll.rehearsal.run --kwargs '{"months": ["2026-01"], "apply": 0, "confirm": "<site>"}'
    bench --site <site> execute vet_hrm.payroll.rehearsal.clear --kwargs '{"confirm": "<site>"}'

- Dry-run by default (rolled back, lists `apply_problems`); `apply: 1` and `clear` need site config
  `vet_hrm_payroll_rehearsal_allowed`, an apply also a clean access inventory of the same day. A month run again
  replaces its records; `clear` deletes them all; one run at a time (a file lock). Output: counts, months and line
  names only.
- Inputs: the Base's workdays for pay and the Salary Structure Assignment in force (the month's stage from its
  structure's regime; structure earnings with the formula
  strings of real slips; insurance from the 2026 rows of `vn_payroll.RULES`, region II). Overtime (the Base keeps its
  pay, not its hours), bonuses, advances and other Base-only items are carried from the Base, so gross and net before tax
  differ only where ERP's own lines do. Compared: the six structure earnings, gross, employee insurance (the Base has
  only its total), net before tax. Reference only, never a difference: overtime, each insurance fund, the employer lines
  (not in the Base), the union member fee (ERP deducts none) and the income tax.
- Skipped (counted, kept as a record without lines): no VET salary row, a month with two salary rows, no workdays.
- Writes nothing of real payroll: no Salary Slip, Additional Salary, Payroll Entry, ledger entry, payroll month status,
  bank file or MISA export; `VERIFIED_POLICIES` and the slip guards are untouched, so 2026 stays refused for real pay.

### Payroll of 2026 beside the Lark payslips (parallel run)

For each month of 2026 ERP holds submitted Salary Slips made by its own rules from its own data (the month's locked
workdays, approved requests and overtime, the salary row in force, dependants, salary advances). The Base (Lark) pays
the staff; the slips are a trial computation to reconcile in 2027. `vet_hrm/payroll/parallel.py` runs the steps of
`payroll.run` for a month of 2026 with the 2026 policies of `vn_payroll.PAST_POLICIES` turned on (only inside
`vn_payroll.past_policies()`, so a form or a request never makes a slip of 2026):

    bench --site <site> execute vet_hrm.payroll.parallel.run --kwargs '{"months": ["2026-01"], "apply": 0, "confirm": "<site>"}'
    bench --site <site> execute vet_hrm.payroll.parallel.clear_rehearsal --kwargs '{"confirm": "<site>"}'

- Dry-run by default (rolled back). `apply: 1` needs site config `vet_hrm_payroll_parallel_allowed`, a clean
  `vet_hrm.access.inventory` of the same day and `confirm` = the site name. A month run again has its slips cancelled
  and made again (only slips of this run: flagged, no Payroll Entry). A rerun keeps the locked workdays of the month and
  refreshes the inputs and the slips; the cancelled slips of earlier runs stay as history. One run at a time (a file lock).
- Slips are submitted at once with no Payroll Entry: no accrual Journal Entry, GL Entry or Payment Entry, no
  notification, ToDo or e-mail, no publish or confirm step, no bank file, no MISA export. The month (`VET Payroll Month`,
  `parallel` = 1) ends as `Closed by Lark`. This does not depend on when the books open.
- Marker for readers of the slips: Salary Slip field `custom_vn_paid_via_lark` = 1 (and `custom_vn_payroll_month` =
  `YYYY-MM`). Access is unchanged: the stock Salary Slip read stays with HR and the pay viewer.
- Each slip is computed on the structure of its own rule period (`VET Chinh thuc 2026-01 R2`, `... 2026-07 R2`, made by
  the run), not the one the salary rows point at; the run replaces two hrms slip methods for that (pinned to hrms
  16.61.0, a bench test checks they exist). An employee with a second salary row inside the month (the Base pays two parts) gets no slip and is
  listed (`mid_month_salary_row`; `split_month` in the comparison), as is a joiner of a month copied from the Base
  without day rows (`joiner_without_day_rows`): no part is ever counted as 0 days.
- The report (printed, and kept in the month's `report`) holds counts, line names and employee ids: per month the slips,
  the problems and `lark`: the slips against the `VET Lark Payslip` of the month (compared, skipped by reason, employees
  per differing line, `erp_only`). Compared: the six earnings, overtime, gross, employee insurance, advance, net before
  tax. Tax lines are not compared (the Base keeps an older method).
- `clear_rehearsal` deletes the old rehearsal records once every month they cover is `Closed by Lark`.
- Not sourced: the cash lunch exemption cap of January to June 2026 (`vn_pit.RULES`, `None`): no lunch is exempt in
  those months.

### KPI paid apart from the salary (`payroll.kpi`, screen `/hr/kpi`)

KPI pay can go out on a day of its own after the salary, as a `VET KPI Payment`: off until HR switches on
`kpi_payment_enabled` in VET HR Settings, from the pay month 2027-01.

- Steps: `save_payment` (the KPI before tax, one line per employee) -> `send_payment` -> `approve_payment` ->
  `download_file` -> `decide_file`. Nobody approves a payment they typed or one with their own KPI on it
  (`Employee.user_id`), nor does a login without a confirmed employee (a shared account), and an approval counts only for the content that was on the
  screen (`version`). HR Manager, `VET Payroll Payer` and
  `VET Payroll Reader` type, approve and may send a payment back; only `VET Payroll Payer` makes and decides the bank
  file, and only HR Manager and the payer take the unpaid off an approved payment (`can_correct`; the screen offers them
  alone to send an approved one back). The screen is listed under erp's
  key `hr.kpi`, which holds the same three roles.
- Tax (`payroll/kpi_rules.py`): the tax of everything paid to the person in the calendar month of the pay date, less what was
  withheld in it (Decree 253/2026/ND-CP Article 46 clause 3 and Article 50 clause 1), so the salary and the KPI of one
  payment month share one family deduction. Hence the salary paid in that month must be recorded as paid first, the
  figures are worked out again at the approval, and the file is made and recorded within that calendar month. Staff on
  the 10% rule are withheld per payment from 5 million dong. A leaver with no salary in the month is on that rule too. A line
  whose tax takes the whole KPI is refused.
- KPI is not part of the insurance salary here. A `Thuong KPI` line on the payslip of the month, or another KPI payment for
  it, needs a reason on the line.
- Each line keeps its own state (in an undecided file, paid, dropped). People without a complete bank account stay on the
  payment; `drop_lines` takes them off, so that a new payment can pay them.
- Nobody has a right to write the DocTypes, and the controller refuses a save outside the steps. Amounts are at level 8, who was
  paid and the file at level 9, which `payment` leaves out for `VET Payroll Reader`. An employee sees their own paid KPI with the payslips (`confirm.my_payslips`).
- `payroll.ledger_totals.kpi_totals(month)` (GET, the roles of `monthly_totals`) gives the totals of each finished payment
  per department (`bonus`, `pit_base`, `net_pay`) for a journal of its own, without names.
- `mark_paid` records a salary on the day the payer presses it, and that day decides the month of its tax: mark the salary paid in the
  month it was sent.
- Not covered: a salary recorded as paid after the KPI in the same calendar month is not taxed again with it (the yearly return
  settles that; pay the KPI last), the KPI is not in the MISA AMIS payroll export of the salary (a paid KPI payment has a sheet of its own, `kpi.download_misa`: MISA
  code, name, KPI, tax and net of everybody it paid, for the three roles that read the payment; not the layout of a MISA import template), and no notice is sent when a payment waits for approval.

### Monthly payroll totals for the ledger

`vet_hrm.payroll.ledger_totals.monthly_totals(month, through=None)` (GET, `YYYY-MM` from 2026 on, `through` inclusive and
in the same year) adds up the payslips per month, department and line group for vet-accounting, which books one aggregate
payroll journal per month. Rows: `month, department, line_group, amount` (whole VND), `rows` (payslips that count),
`computed`, `provisional`; beside them `missing`. No name, no id, no per-person amount; a department with one payslip is
that person's figure, so the caller decides what to book for it. The pay of 2026 is already in the books through the Lark
expense lines: book only months from 2027 on.

- Only `VET Payroll Ledger` and `VET Payroll Reader` (and the Administrator) read it, not System Manager, checked before
  any pay is read; each answer writes one Access Log row.

A month of 2026, from the closed Lark months (`VET Lark Payslip`):

- Groups: `gross_salary` (total pay of table 41, the Base's frozen "Paste" copy when written, else the live line, less
  the bonuses), `bonus`, `employee_insurance` (the Base's total line),
  `employer_insurance` (`computed`: the month's rule row rates x the insurance salary of the slip, the union levy left
  out), `pit_base` (the tax the Base withholds, 0 while its "not taxed" tick is set; `provisional`: MISA is the truth), `advance_deduction`, `other_deduction` (clawbacks, union fee),
  `net_pay`. The column map is `LINE_GROUPS` of `payroll/ledger_totals_rules.py`; the 39.5 parts of a split month are
  never read, table 40 and 41 hold the month total.
- A payslip with employee insurance but no insurance salary gets no employer insurance and is counted in `missing`. The
  employer insurance is capped at the funds' caps and rounded per fund, unlike the Base's own lines; a payslip without
  the total pay line, or a net pay the Base set by hand, is not flagged: the caller balances its journal.
- The department is the employee's current one.

A month from 2027 on, from the submitted Salary Slips of the payroll month:

- Refused, with no partial answer: a draft slip of the month remains, there is no submitted slip, a person's slip was
  cancelled and has no replacement (amend it, or delete it when the person gets no pay), the payroll month is not `Confirmed`, `Paid` or `Closed`, a slip the payroll steps did not make lies in the month, a slip is not in VND, a
  component with an amount has no group, an amount is not whole dong, or a slip does not add up: `gross_salary + bonus -
  employee_insurance - pit_base - advance_deduction - other_deduction = net_pay`. No message names a slip.
- The groups are `SLIP_GROUPS` of `payroll/ledger_totals_rules.py`, by the abbreviations of the salary components; the
  taxable income (`TNTT`) is a memo line and is left out. `employer_insurance` and `union_levy` (`computed`) are the
  employer's own costs, outside that sum; `union_levy` has no rows before 2027. `pit_base` is the tax withheld on the
  slip, not `provisional`. The two insurance rows also have `components`, their amount by fund (`BHXH`, `BHYT`, `BHTN`;
  `BHXH_DN`, `BHTNLD_DN`, `BHYT_DN`, `BHTN_DN`); no other group is split.
- The department is the one stored on the slip, so a later transfer does not move a booked month.
- A change after the journal was posted is not flagged: compare the totals with the posted journal before correcting.

Who reads profiles: ERPNext lets the role Employee (and hrms's Employee Self Service) read every Employee record. An
apply is refused with `employee_read_unrestricted: <count> user(s)` while any enabled user outside HR Manager, HR User
and System Manager holds a role that reads Employee at permlevel 0 without a User Permission on Employee (for all
DocTypes or for Employee) that limits them to their own record; a dry-run reports it. Phase 3 (self-service, where
every employee signs in) needs an exception in the erp child-app contract so vet_hrm may own `has_permission` and
`permission_query_conditions` hooks on Employee: `child_app_hooks.py` refuses them today on a DocType the app does
not own.

Until the cutover the Lark Base is the master: a re-import overwrites any ERP edit of an imported field with the Lark
value. HR keeps editing profiles in Lark, not in the ERP, until the cutover.

The report holds counts, Lark record ids and Lark company names, never a person's name, e-mail, phone or number.
Every imported record carries `custom_lark_legacy_key` (`lark_legacy_key` on contracts and dependants), the
`<table_id>:<record_id>` the next import matches on.

Config (a JSON file or a dict):

| key | default | meaning |
|---|---|---|
| `company` | none, required to apply | the ERP Company of every employee (owner decision 2026-12-18) |
| `companies` | VET GROUP, VET Books and VETaz → `company` | Lark company name → ERP Company; an employee or department of another Lark company is skipped (departments are listed in `dropped_departments`); one with no Lark company gets `company` |
| `transfer_status` | `Active` | Employee status for the Lark status "transfer" |
| `leave_type` | `Phép năm` | Leave Type of the allocations (created when missing) |
| `leave_used` | `lark_adjustment` | `lark_adjustment`: one Leave Adjustment reduces by the days used in Lark. `leave_applications`: the leave days deduct through the carried requests of `lark_carry_over` (Leave Applications), so the adjustment holds only 0.25 day per approved late-arrival or early-leave request on annual leave of the allocation's year (`late_early_leave`; none when there are none; the import's own used-days adjustment is cancelled). A run whose config names none reads the site config `vet_hrm_leave_used` (`bench --site <site> set-config vet_hrm_leave_used leave_applications`), so a nightly run follows the site; unset it stays `lark_adjustment` |
| `year` | the dump's year | year of the leave allocations and the holiday list |
| `holiday_list_name` | `VET <year>` | Holiday List the holidays go to; assigned to `company` from 1 January (a Holiday List Assignment, which hrms reads) unless an assignment HR made already covers the year: then it is left alone and the report counts `holiday_assignment_conflict` |

Defaults decided for phase 1:

- One ERP Company; the Lark company name stays on the Employee in `custom_lark_company` (read-only).
- Grades (table 2.3) are not imported.
- An employee missing a field ERPNext requires (name, birth date, gender, joining date, company) or a staff code is
  skipped and reported by record id; HR fills the Base and the next run imports it.
- An e-mail address ERP refuses (lark-cli gives email cells as markdown links; the link text is read) does not
  keep the employee out: the address is left out, so a new Employee has none and a known one keeps the one it has,
  and its record id is listed under `employee_values_not_imported` for HR to fix in the Base.
- Position, department, company, branch, stage, marital status and the dependant count come from the employee's latest
  row of the history table (21); `custom_vn_dependants` is that count. Dependant rows come from table 22 when HR fills it.
- Contracts: type, number, dates and a status as of the dump's day; no contract files.
- Leave: only this year's row of table 26. One allocation per employee: days earned since the official contract (one a
  month, plus one after five years) plus the extra days of Lark (last year's leftover and manual extras), and one Leave
  Adjustment that reduces by the days used in Lark (hrms allows one adjustment per allocation). Never `carry_forward`.
  The report counts where the earned days differ from Lark's own figure. Leave taken through Lark approvals comes with
  attendance (phase 3), so the balance is not final before that.
- Household-head fields are dropped.

Open for HR: the status of a transfer (`transfer_status`), whether contract files show salary (they stay out until
then), and Lark companies beyond the three.

## Lark import v2 and employee identity

Allow-list version 3 (`vet_hrm/lark_fields.py`; the requests carry-over table 37 is in it too) adds the Lark user of each employee (table 19), the stage rules
(table 1.5: official flag, tax method, standard-day reduction on the Employment Type), identity papers, addresses,
hometown and social insurance (permlevel 7 like the dependants: HR Manager and HR User only), education, the work
history (`internal_work_history`, one row per table 21 row), probation and confirmation dates, the resignation and the
colleague who took over (`custom_handover_to`), the document kind of a contract, and every Sunday as the weekly day off
in the holiday lists of the year and the next. The patch `lark_profile_v2` makes the fields; an import refuses to run
without them. ERPNext's own fields stay ERPNext's: the import never writes `user_id`.

- A run reports the fields it changed per record (`changed`, never a value) and what ERP holds but the dump no longer
  has (`missing_from_dump`: listed, never deleted).
- One run at a time per site: the import and `provision` share a lock, and a run that finds it taken fails at once.
- An apply is refused (`personal_fields_open`) while a personal Employee field it writes (`PERSONAL_FIELDS` of
  `lark_import`) is at a permlevel below 7: the standard ones get level 7 from the access baseline.
- The nightly job on the ERP host dumps with the HRM Lark app: `--as bot` (lark-cli's tenant token).

Identity: `vet_hrm.identity.employee_of(user)` is the Employee whose confirmed `user_id` is `user`, or None. Bind the
active Employees once, after an import:

    bench --site <site> execute vet_hrm.identity.provision --kwargs '{"dump_dir": "<dir>", "report_path": "<report.json>"}'

then the same with `"apply": 1, "confirm": "<site>"` (site config `vet_hrm_import_allowed` as for the import). The
dry-run lists in `planned` the employee ids it would bind, give a new User, permit and confirm: read it before the
apply. The identity e-mail is the Lark user's e-mail when the dump carries one, else `company_email` (no domain list:
staff use personal mailboxes); staff log in with the Lark button, which links by that e-mail. A new User gets no
welcome mail and ERPNext may add the Employee role on bind; `user_id` comes with one User Permission on the Employee
for every DocType and with `hide_descendants` (Employee is a tree: without it the permission reaches every report below):
that is what `vet_erp` counts as bound before it grants the Employee SSO role. A bound Employee whose permission
differs (scoped to a DocType, without `hide_descendants`, a duplicate) is corrected in place on the next apply.
Refused and listed by employee id: two e-mails that disagree (`email_mismatch`), no e-mail, an e-mail on two
Employees, a disabled User, a User bound to another Employee, a User holding Administrator, System Manager, HR Manager
or HR User (`user_privileged`), a User holding an Employee User Permission on another Employee
(`employee_permission_elsewhere`; never deleted here). A bound `user_id` is never changed: a differing e-mail is listed as `drift` for HR. A
`user_id` set by hand is listed in `needs_confirm` and confirmed only when its employee id is in `"confirm_manual":
[...]`. Before an apply, look at `possible_duplicate`: these employees may already work on another ERP account (same name, or the
same mailbox name). If so, do not apply for that employee yet: HR corrects the company e-mail (and the Lark user's
e-mail) in Lark to the account in use, and after the next import `provision` binds that account itself. Setting only
`user_id` by hand is not enough: while an identity e-mail differs, the employee is listed as `drift`, is never confirmed
and its User Permission is not corrected. See `docs/runbooks/keycloak.md` of erp, "One account per person". The confirmation fields are at permlevel 6, which no role has a rule on (levels 7 to 9 belong to the access baseline). HR binds a joiner with the POST method
`vet_hrm.identity.provision_employee` (HR Manager): a dry-run unless `apply=1` with `confirm` the site name, and the
same site flag as the import.

An account that already exists can also be linked on screen (HR Manager only, with a preview): "Tổng quan" offers it on
the joiners of "Người mới" without an account, and on "Đang làm nhưng chưa có tài khoản" (joined before this month)
(`vet_hrm.identity.link_options`, `link_account`). It confirms the link like `provision` does, needs no site flag, leaves
a comment on the Employee and a VET Sensitive Action Log entry. The only account offered is the one of the employee's
company or personal e-mail (the company one when both have an enabled account; a refused one is not replaced by the
other), and only when no other Employee has that e-mail in either field. A name proves nothing: its owner can edit it. It
never replaces or removes a link and creates no account. An administrator links everything else: another e-mail, accounts
with HR, payroll, accounting or System Manager roles, HR's own, partners and agents.

**Linking alone does not open self-service.** An administrator must add the account to the Keycloak group `employee`
(erp `docs/runbooks/keycloak.md`); without it `vet_erp` takes the `Employee` role back at the next SSO sync.

Side effects of the save: the User gets the employee's name when its first or last name is missing, plus gender and photo;
`vet_erp` clears the copied birth date before the User is saved; User Permissions are added for the Employee and its
Company; the `Employee` role is added. Who is `reports_to` or leave approver of others can then decide their requests.

To undo (administrator): clear `user_id` on the Employee in Desk. That alone unlinks; the confirmation fields
(`custom_vn_user_confirmed_on`, `custom_vn_confirmed_user`) sit at a permission level no role can write, so they may only
be cleared from the bench console. Then delete the User Permissions of that Employee and its Company (the Company one if
nothing else needs it), check that the User no longer holds `Employee` (and remove it from group `employee`), and restore
the gender and photo on the User if the copy overwrote them.
## Requests and approvals

Staff file requests on ERP from 2027-01-01 (the Lark Approval forms close on 2026-12-31).

- Leave on hrms **Leave Application**: Leave Types `Phép năm` and `Việc riêng có lương` (their Leave Types may go
  negative, for the Lark carry-over alone: see "Annual leave never goes below zero") and the leave without pay of the company (`Ốm đau`, `Con ốm`, `Thai sản`, `Không lương`, `Tạm hoãn HĐ`).
  Custom fields `custom_request_type` and `custom_session` (morning or afternoon of a half day).
- Every other request on **VET HR Request**: late, early, explanation, overtime (start/end), go-out, work from home,
  business trip, training, health check, ordered work, resignation. The type rules live in **VET Request Type**,
  seeded from the Base catalogue (table 37.2): group, approval chain, counts as workday, may use annual leave, công of
  a session, voids punches, health type. HR edits a type in Desk; a later install keeps the edit.
- **VET Salary Advance**: the amount sits at level 8; only the requester, HR and `VET HR Viewer` read it. No Version
  rows, never in a list or a notification.
- Who reads (`requests/approval.py`): a requester their own, an approver a request only while it waits on them, HR all;
  an advance its requester, HR and `VET HR Viewer`. User Permissions on Employee do not decide this (the `employee`
  link ignores them). Status and decision fields change only through the approval actions; a requester's text is
  frozen once the request is sent; the công overrides are HR only (level 1); a health type carries no reason. HR may keep a note in **VET HR Request Health Note** (HR roles only, no Version
  rows), so the request keeps its Version history of approver, override and decision changes without health text. A
  named direct manager reads and lists a request only while it waits on their step; the board reads advances but
  never writes them, and only HR files or edits for another employee. The record of a health request names its type, so only HR
  and the requester read it: the manager and the board decide it on the screens and hear of it in the bell, which name no type
  (`requests/private.py`), and get a refusal in the Desk, the REST API and a report. The
  Leave Application of a health type is refused while it names a leave approver (`guards.leave_privacy`): hrms would share it with that person.
- `vet_hrm/identity.py` is a stand-in for the identity module of the Lark identity work (`employee_of`).

Masters are written at install and by the patch `requests_setup` (`requests/leave_types.py`).

Approval actions in `requests.approval` (`send`, `approve`, `reject`, `cancel`) accept POST only. The direct-manager
step uses the Employee's leave approver, else the login of the Employee they report to (`reports_to`), else the
nearest Department's first enabled leave approver, then falls back to HR. When HR saves the Employee with another
approver, the requests that wait on the old one move to the new one, or to HR when none is left
(`move_to_new_approver`), as do those of the people who report to a saved Employee; saving a Department moves the
waiting requests of everyone in it and below it. When HR cancels another person's request, the requester gets a bell notice. The board handles the CEO step (HR Manager if nobody holds the board role). When the same user decides two consecutive steps of a request, one approval completes both: the later step is saved
as approved by them with the note "Same approver as the previous step" (a Version row per step); a later step that is
not next to it still waits. Nobody approves their own request:
a step the requester alone could decide (the only board member, the only HR user) goes to the other HR Managers.
A record that was decided (approved or rejected) is cancelled, never deleted.
The next deciders and the requester receive Frappe bell notices without amounts or reasons. Department approvers
come from table 53 and HR's reviewed list: `set_department_approvers(path, apply=0)` previews a local JSON mapping of
Department names to ordered user lists; `apply=1` saves it. From 2026-11-01 a Saturday is a half workday and
its afternoon is off: a paid leave may span Saturdays but is never a whole Saturday alone, and a Saturday half day is
the morning. hrms deducts a whole day for every Saturday of a range except the one named as the half day, so name one
as the half day (hrms keeps one half day per leave: each further Saturday of a range deducts a whole day).
An annual leave that has one day only before or after 31 March or 31 December names none: hrms posts such a leave in two
parts and counts a part of one day as half a day. `leave_ledger` gives the half of each Saturday back.

A Leave Application gets its approval from `request_leave_approval(name)` (POST): the request type decides the chain,
and a type covers at most its leave days (`rules.MAX_LEAVE_DAYS`: half-day type 0.5, short leave 3, counted as
`leave_ledger.days_taken`, together with the same Leave Type's leave next to it: touching, or only Sundays and holidays
between). A leave filed first keeps its type when another is filed next to it: it can still be approved and submitted as
long as approval of the other was asked under a type that covers them all, and its own type is enough without that other
leave, which may still be taken back. A leave that changes, or comes back after it was rejected or cancelled, is checked
anew, and leave carried over from Lark always counts.
A Saturday half day is the morning. Asking again after an edit cancels every live approval of older details,
so one stays live.
Submitting the leave (the ledger entry) stays HR's step and needs an approval of its current details; it is refused on
a day that carries Lark leave. `leave_awaiting_submit()` (GET, HR only) lists approved leave not yet submitted, by name
and dates.

Internal interfaces (not whitelisted) in `requests.api`, for `month="YYYY-MM"`:

- `month_requests(employee, month)`: dictionaries with `date`, `session`, `type`, `counts_as_workday`, `voids_punch`,
  `uses_annual_leave`, `cong`; approved HR requests and submitted approved Leave Applications, excluding overtime. As
  in the Base (35.W1.1) a row voids the punches it covers only when it pays công: the go-out and assigned-work requests
  pay their half day in place of the punches, while sick, social-insurance, unpaid and suspension leave void nothing.
  The Sunday công HR types on a business trip (`sunday_cong`) is not a workday credit: the Base pays it in money, and
  the payroll line for it is not built yet.
- `month_overtime(employee, month)`: tuples `(date, day_minutes, night_minutes, day_type)`; night is 22:00–06:00,
  day types are `NL` (public holiday), `CN` (Sunday), `NT` (other). The start date owns an overnight span.
- `month_advances(employee, month)`: approved advance names, never amounts.

Until the cutover ERP can also run the year in progress from the Base (the Base stays the source and staff keep filing
there until 31/12): `requests.lark_carry_over.run` with `since="2026-01", all_states=1` carries every table-37 row that
reaches 2026, rejected ones and recalled, deleted, canceled or terminated ones (cancelled in ERP) with that status, a row still open in the Base listed as `undecided`, and each
approved leave becomes a submitted Leave Application against the 2026 allocation. The nightly order is the Lark import
with `leave_used` = `leave_applications` (the allocation, no Leave Adjustment of the used days), then this carry;
the report counts the rows by Base status (`lark_states`), so a status the mapping misses shows up. Keep the same
`since` on every run of a site. A late arrival or early leave on annual leave stays a request only; the Lark import in
`leave_applications` mode deducts its 0.25 day (`late_early_leave`): the allocation's one Leave Adjustment is
recomputed on every run from the approved requests that start in its period, Lark-carried and native alike, so a
withdrawn request gives the day back and a second run changes nothing. An allocation HR adjusted by hand is left alone;
days beyond the balance at the end of the year are not deducted and are listed under `late_early_leave_short` of the
import report (Lark record and days). Preview, read-only, counts and Employee ids only:
`bench --site <site> execute vet_hrm.late_early_leave.report --kwargs '{"year": 2026}'`. A request carried after the
import run is counted by the next night's run. `leave_opening.compare` then shows the balance after the deduction.

At cutover, run `requests.lark_carry_over.run(dump_dir, report_path, apply=0)` against the allow-listed local dump.
It previews approved table-37 requests that reach January 2027 or later, December-to-January spans and Tet leave in
February included; a request that ended before 2027-01-01 stays in the Base. It does not call Lark. `apply=1, confirm="<site>"` saves, using the table/record legacy key for idempotency. A second run counts
unchanged records; a carried record recalled, deleted, canceled, terminated or rejected in Lark (the same record, still in the dump) becomes
Cancelled, while one missing from the dump is left as it is and listed as `missing_from_dump`. A dump is refused when a
table holds another number of records than `_meta.json` says (a short copy) or no employee at all. A row ERP refuses
is listed with its Lark record id under `skipped` (`request_refused`, `missing_dates`) and the rest is carried, in a
dry-run too. The report holds only counts and record IDs.
Run the confirmed carry-over on January 1 and reconcile it again on January 3, with HR checking unknown types and
unmapped employee codes before payroll. The dump must use the current allow-list version and include table 37.
ERP opens with the closing 2026 leave balance, so ERP deducts the carried January leave: a carried request of a leave
type gets a Leave Application from January 1 (same Leave Type, end and half day), linked to it as its approval and
submitted to the leave ledger. A rerun leaves it as it is; a date or type change in Lark cancels it (the ledger entry
reverses) and submits a new one; a recalled, deleted, rejected or otherwise cancelled Lark row cancels it and the carried request. A
record whose Leave Application hrms refuses is skipped whole and listed: `insufficient_balance` (a Leave Type that may
not go negative) or `leave_refused` (for example an afternoon half day on a Saturday, a half day that falls before January 1, or an
overlap; HR files it in ERP). A Lark half-day, short or long leave whose "use annual leave" cell is No is leave without pay: it is carried as the
unpaid leave type and Leave Type, never deducted from annual leave. A full-day leave takes the first Saturday of its range from 2026-11-01 on as its morning half day; a leave longer than its type covers is carried as Lark approved it. Late arrival and
early leave using annual leave are carried as requests; the Lark import deducts 0.25 day for each (see
`late_early_leave`), carried ones included. `overlaps_native_leave` lists carried records that overlap another Leave
Application. An apply that fails with an unexpected error part way writes nothing.

A request type may have a longer chain for a request that takes annual leave (`chain_with_annual_leave` of **VET
Request Type**): a late arrival or an early leave on annual leave goes manager, then HR, as in the Base (the patch
`late_early_chain_with_leave` sets it on existing sites; a chain HR set is kept). The three annual leave types
(half day, short, over 3 days) carry the switch "Dùng phép năm" on the form: off, the leave is filed as leave without
pay (`rules.filing_leave_type`) under the same type, chain and day limit, so the type "Nghỉ việc riêng không hưởng
lương" is no longer on the form (it stays for carried Lark requests). A late arrival or an early leave names one day and
a morning or an afternoon, an explanation of the punches ("Giải trình công") one day (its session may be the whole day); the end is the start. One day of a type that counts
less than a day per request (`cong_per_shift`) must name its session when filed from the screens (the whole day only by
choosing it); Desk, carried Lark and existing records are not checked. No request is sent or approved over a pending or
approved one of the same person that asks the same (`approval._refuse_overlap`): overtime over the same hours, designer
overtime with the same items on the same day, a leave of any type over the same time and half of the
day, any other of the same type over the same time and half of the day. A leave HR cancelled does not count. The Lark import itself is not checked; a new request is, against carried ones too.
The refusal names the type and the day of the other request; over a health request only its requester and HR are told them. 

Annual leave never goes below zero (owner, 2026-12-30). A leave that asks for more days than nobody asked for yet is filed
in parts (`leave_split`): the days left are used from its first day on, by the half day, and the others are a leave
without pay (0.5 day left, two days asked: the first morning on annual leave, the rest unpaid). Each part is a request
of its own with the type, and so the chain, of the whole leave; the form shows the parts before they are sent
(`parts` of `my_request_preview`) and `file_request` answers all of them (`names`). While the balance is not known (a year
not opened) nothing is cut and nothing refused: the leave is approved and posted, and the opening takes its days. A balance
that comes out below zero then is put right by HR: the leave is cancelled and filed again. An approval, and the
posting by HR, of a leave beyond what is left at that moment is refused (`leave_split.refuse_over_balance`): it is
rejected or cancelled and filed again. The Lark carry-over is outside the rule, and so is a negative balance carried from the year
before. A late arrival or an early leave is not cut: its quarter day is taken only while days are left
(`leave_ledger`). In a year that is opened, a day before the official contract has no annual leave, so it is filed without pay
(`self_service.before_official`). Of two leaves approved before the opening, the one asked for first is posted first; the
other is refused when the days do not cover both.

A request that takes more annual leave than is left is flagged to who decides it
("Vượt phép: còn X, xin Y"). What is left (`self_service._balance_for_decider`) is the
balance the portal shows (`self_service.annual_left`, one figure for the home and "Phép năm"), of the year the request starts in, less the
annual leave approved already that HR has not posted yet. A leave over the end of the year is split there, as hrms posts it
(`leave_ledger.days_taken`): each part is compared with the balance of its own year, the request is over when either is short, and
`annual_leave` also carries `years`. A year that takes days and is not opened yet leaves the balance null. Once days of a
year are carried on (the opening of the next year marked the person, whatever the balance was, or a submitted allocation that carries forward starts after it), hrms still gives its old balance for its
last days, so a request that takes days of it, also a late or early one, is not compared: `years` marks it `closed`, the page warns, and neither an approval (one by one or from the list) nor
the posting by HR goes through (`self_service.refuse_closed_year`; what to do then is below). The Lark carry-over is not refused: the Base took its days. When it fits, who decides it and HR read the days asked and left in one line
(`annual_leave` of `request_detail`); nobody else does, and never for a private request.

A request refused because its year is closed is rejected or cancelled, and its days in the open year are filed again. When the
days off of the closed year stand, the administrator takes them off the annual leave of the next year, before the March payroll
pays the carried days out:

    bench --site <site> execute vet_hrm.leave_ledger.set_manual \
        --kwargs '{"employee": "<Employee id>", "source": "closed-year:<request id>", "days": 1, "start": "2027-01-01"}'

- `days`: only those of the closed year (the page of the request names them before it is rejected). `start`: the first day of
  the person's allocation of the new year, read from the allocation: 1 January, or later when the monthly accrual made it from the
  day of the official contract. The command refuses a day on which no submitted allocation of the person starts: with no allocation
  yet, run it again once there is one.
  Each request is a `source` of its own, so a second request of the same person adds to the first,
  the same command again takes nothing more, and `"days": 0` removes the row. hrms counts it as leave taken, from the carried
  days first (from the new days when the year ended at zero), so the "VET Leave Payout" report leaves it out and the new days stay. A correction of the allocation itself comes off the
  new days instead, and the carried day is still paid out.
- Not for days that HR had posted before the opening and then cancelled (a leave over the year end that is shortened and filed
  again): the opening carried the balance without them, so they are off already.
- The paid day in the attendance: HR's extra công, only in a month that is still open. A month that is locked refuses it, as
  does one copied from the Base (`lark` = "copy"): for December 2026 the Base is corrected before that month is loaded.
- A year is closed by the opening of the next one, also when it ended at zero or below, and never by the monthly accrual, which
  may make the allocation of the new year before the opening. Who the opening left for HR to settle is not marked, so
  their old year still takes requests until an apply settles them or HR makes an allocation that carries days forward.

Whoever decides a health request without being HR is not told its type, nor what gives it away (`self_service._without_type`):
no steps, no earlier approval, whole days in place of hours, and the same sentence after the decision whether it is done or goes on.

`self_service.approve_many(names)` (POST) approves up to `rules.BULK_LIMIT` requests from the list in one call, each through
`approval.approve` with its own checks, Version rows and notices. Only the everyday kinds of `rules.BULK_KINDS` (half-day and short leave on
annual leave, late arrival, early leave, explanation of the punches), and never beyond the annual leave left, read again for each
request. Anything else is refused with a reason that does not tell what the request is; one refusal undoes nothing but itself, one
unexpected error undoes the whole call. The rows are locked in the order of their names, so a second click or another decider finds
them decided; who approved a request last is told that they did, and nobody else is. When no answer comes back, the page reads the
list again and says that the outcome is not known.
There is no rejecting of several.

## Staff notices

Three notices replace Base workflows (30.A1-A4, 37.W2, 26.A1). They go out as Web Push through
`vet_erp.contract.notices.push` to the people who subscribed in the Workspace; nothing goes to Lark. Each has a switch
in **VET HR Settings**, **off by default on every site**, to turn on when the Base workflow it replaces is off (the
runbook of the cutover lists them): `punch_reminders` (see **Punch reminders** below), `decision_notices` (the person
who filed a request hears it was approved or rejected, kind of request only, never a reason or an amount) and
`leave_payout_reminder` (25 March 09:35: the HR Managers are told how many employees have old leave to pay out). Both
timed ones are cron lines of `hooks.py` that queue one job on the `notify` queue and look at the switch again in the job. The report **VET Leave Payout** (Desk, HR only) lists the days
left of the carry-forward that expires on 31 March per employee, as hrms works the expiry out; it stays right after 31
March. Days only: HR types the days and the unit price in the payroll.

### Punch reminders

`vet_hrm/reminders.py` looks every five minutes, Monday to Saturday, at who still owes a punch, and
`vet_hrm/attendance/day_plan.py` (pure, `tests/test_day_plan.py`) says what the day asks for and when to ask again:

| Punch | First reminder | Again | Last |
|---|---|---|---|
| Check-in | 15 minutes before the session starts | every 10 minutes | 35 minutes after the start, with links to an explanation or a leave request |
| Check-out | at the end of the session | every 10 minutes for an hour, then every 30 | 2.5 hours after the end; in the morning, before the afternoon check-in is due |
| Punches missing on the last working day | 10:00 the next working day | never | the same one |

- Nobody is reminded of a punch that is made, on whatever device: every device of the person shows one notification at a
  time (tag `hr-punch`), and a punch replaces a shown reminder by a silent receipt.
- Silent: a request of that part of the day that is approved **or still waiting** (leave, business trip, explanation),
  Sundays, holidays of the person, maternity leave, employees paid the full month, an account HR has not confirmed, a
  closed check-in, days before 2027-01-01 and after the last working day. Overtime that follows the shift moves the
  check-out reminders to its end. Without any punch that day the check-out is asked for twice only.
- The person can stop them for today on the check-in card (`vet_hrm.portal.my_reminders`), and turns notifications of a
  device on there too (`?push_setup=1` opens the sheet of the Workspace).

A fourth switch, `monthly_confirm_notices`, carries the cards of the confirmation below (41.W1, 41.W2, 41.W8): on the
1st the workday card of the month that ended (to those whose record is open, not confirmed and not on a
full-days assignment), tried at 07:30 and then each hour: it goes once the nightly recompute of that month has run that
day, or at 12:00 anyway, with a note to HR Manager that the recompute was not done; when HR publishes a payroll month and on the 5th at 09:00 the payslip card, on the 6th at 09:30
a reminder to those who have not confirmed and the count of them to the payer and HR Manager roles, and once, when the
last slip of a month is confirmed, a note to the same roles (both notes open the pay month screen). Each goes once a month (the payslip card and reminders again after a return to the inputs), names the kind of thing and the
month only (no workday total, no amount), and opens the portal page of the record.

A fifth switch, `approver_notices`, tells a person that a request waits for their decision: one push when
`requests.my_work.sync` opens a new ToDo for them, after commit, with the same neutral text for every request (no type,
person, reason or amount) and the page the bell opens. A person gets at most one push in five minutes: what arrives in
between is one more push once they are over (`notices.remind_waiting`, a cron line of every minute), if something still
waits on them then. A request settled before its push is not told, nor is the person whose own action made it wait.

## Confirmation of the workdays and the payslip

From 2027-01 (the months before are the Base's) a person confirms their own workday month and payslip in the employee
portal (`vet_hrm/confirm.py`; rules in `confirm_rules.py`, no method takes an Employee). The tab **Thu nhập** lists the
own slips of published payroll months with every group of lines (an Access Log row per read; a month that is not
published shows nothing). `my_confirm_workday` is allowed for a finished month that HR has not locked and that is not
blocked; `my_confirm_payslip` while the month is Published or Confirmed and the slip is not submitted. Each sets one
field (`employee_confirmed_on`, `custom_vn_confirmed_on`) and nothing else is frozen: HR still locks the month and
submits the slips. HR's edit of a confirmed workday month that changes its total needs a new reason and voids the
confirmation; a recompute that changes the total voids it too. A payslip confirmation counts only for the slip it was
made on: Desk's Amend copies the time onto the new slip, so a time older than the slip does not count
(`confirm_rules.confirmed`). `my_file_complaint` files an hrms Employee Grievance
(types "Chấm công" and "Phiếu lương", made on first use) that names the record, only before confirming and once per
record; Employee Grievance is HR's alone. A draft slip the employee confirmed is not edited (a save guard of Salary Slip: go back to the inputs, which discards the drafts; from a published month it removes the published slips and their
confirmations, and the payslip card and reminders of the month go out again when it is published again). A complaint
whose slip was deleted or cancelled cannot be saved, as Frappe checks the link before any hook: when HR opens it in Desk
the link is taken off and a comment says so (`complaints.unlink_gone_slip`). No slip of a payroll month is submitted with other amounts than its draft, or with an Additional Salary cancelled since, confirmed or not. `payroll.run.confirm` answers the employees who have not confirmed, and the
bank file gets a second sheet "Chưa xác nhận" with their ids (it blocks nothing; HR decides). An employee with a submitted, unreleased
Salary Withholding that touches the month has no row in the file of the month; its sheet "Đang giữ lương" names them.

Each slip comes with how its figures were reached (`payslip_why.py`, "Vì sao ra số này" on the screen): ordered steps of
codes and numbers from the amounts stored on the slip and the salary row it was made from, with every rate, cap and
bracket taken from `vn_payroll` and `vn_pit`. The stored amount is the truth: a step whose numbers do not give it to the
dong (HR changed the line, the salary row was entered again) carries the amount alone (`explained` false), and the screen
points to HR instead of showing a formula. A slip that cannot be explained (no salary row, no reviewed policy) has `why`
null. "Công tính lương" shows the workdays the pay follows, not the payment days hrms counts, and is left out when they
are not known: the slip keeps the days of the newest salary row only, those before a raise are read back from the amounts
they gave. What changed since the month before is worked out on the screen from the amounts of the two slips.

## Leave year opening

`bench --site <site> execute vet_hrm.leave_opening.run --kwargs '{"year": 2027, "dump_dir": "<dir>"}'` previews the
annual leave of the year (`leave_rules`, `leave_opening`): one Leave Allocation of the annual Leave Type per active
employee, carrying the closing balance of the employee's Base row of the year before (table 26, the 31/12 archive when
set) as its hrms carry-forward, which expires after 31 March, plus the seniority days fixed on 1 January. Monthly
accrual is not part of it. A dry-run only reads; `apply=1, confirm="<site>"` on or after 1 January, with a dump at most
48 hours old, sets the Leave Type's carry-forward expiry, creates the Leave Period per company when missing and the
allocations. A rerun creates nothing and sets the carried days again where the Base balance changed (before 31 March).
The apply also marks each person it settled, those with nothing to open included, in the leave ledger (a row of 0 days,
`VETHRM:OPEN:<year>`): from then on no request takes a day of their year before. It is not written for who is listed for HR (a
balance that cannot be read, no row of the year before, HR's own allocation, days that came after 31 March), and a rerun adds
the missing ones. `marked` of the report lists who gets a mark (a dry-run: who would), so ids there for a year opened by an
earlier version ask for one more apply. Restoring the table Leave Ledger Entry takes the marks back. For one person there is no way
back: once marked, cancelling the allocation does not open the old year again, and `leave_ledger.set_manual` (above, "A request
refused because its year is closed") is the way to correct their days, once they have a submitted allocation again.
Someone relieved before 1 January gets nothing even with the status still Active (`relieved_before_year`); an
allocation they already hold is not touched.
With `"source": "erp"` the carried days are ERP's own closing balance of the year before (the hrms balance on 31/12, so
the Leave Applications of the year count) and no dump is needed; the default `"source": "lark"` keeps the Base's.
The year before first gets the days December still earned (`leave_month.close_year`, `year_before` in the report): a 14th
workday on 31 December is only known in January. The nightly accrual does the same until 31 March for whose year is not closed yet.
Apply the opening after the workdays of December are right; when they change later:

- not opened yet: the next night gives the day, and the opening carries it;
- opened already: nothing is given. `bench --site <site> execute vet_hrm.leave_month.close_year --kwargs '{"year": 2027, "apply": 0}'`
  only reads and lists them under `year_closed`; HR gives the day with a Leave Adjustment on the allocation of the new year;
- a first allocation of the old year that comes after the opening (made official in December), whoever the opening listed
  under `errors`, or whose allocation of the new year was cancelled and made again without the carried days: listed under
  `open_again`; apply the opening once more and it carries their days (first cancel a Leave Adjustment that already gave
  them back on the new year, or they count twice);
- days added to the old year's allocation since 1 December with a Leave Adjustment (Allocate): the night adds nothing on top and lists them
  under `added_by_hand`; HR checks the days;
- fewer workdays than before: a day given stays, listed under `more_than_earned`.

HR sees these five lists on the overview of the HR space ("Việc hôm nay" and "Hạn sắp tới") as the last night left them:
`errors` all year, the others until 31 March.
To lower an old year's leave in January, submit a Leave Adjustment (Reduce) on its allocation with 31 December as the
posting date, before the opening. Do not edit the allocation: the night raises its days again.

`bench --site <site> execute vet_hrm.leave_opening.compare --kwargs '{"year": 2027, "dump_dir": "<dir>"}'` only reads
and lists, per size class of the gap, the Employee ids whose ERP and Base closing balances differ, with the ids that
have no Base balance or no ERP allocation and counts of equal, higher and lower; no day count, no name.
The report lists Employee ids and Lark record ids only: negative balances zeroed, employees without a row of the year
before, `nothing_to_open`, HR's own allocations of the year (left alone), and errors by type.
An employee whose record has the "no annual leave" box ticked (`custom_no_annual_leave`, set by HR) gets nothing from the
opening or from the monthly accrual (`leave_month`); both list the Employee id under `no_annual_leave`. Ticking it does
not change an allocation already made. From 2027 ERP also refuses, for a ticked employee, annual leave given by hand or in
bulk, days added to an allocation or by a Leave Adjustment, and a request that takes annual leave on a day no allocation
covers or beyond the days left (the annual Leave Type may go below zero, so hrms alone would accept it): the person files
leave without pay instead. The Lark carry-over lists such a request under `no_annual_leave` and carries no part of it: HR
files a range that crosses into 2027 again in two parts.

## Check-in and location data

Staff check in on the check-in card of the employee portal (`/workspace/hr/my/home`, see "Employee portal"); `/hrms`, the hrms PWA,
redirects there (`website_redirects`): it reads the position before the consent and shows it on a Google map. Notes for the data-protection impact assessment (Decree 13/2023):

- Location data is read on the check-in card only, after the agreement, and is sent to the VET ERP only with a check-in.
  The portal card shows no map and loads none, so Google receives no position;
  `vet_erp` keeps the distance and the verdict, never the coordinates.
- Before the first location read the employee sees the notice `vet_hrm.checkin.consent_notice` (Vietnamese, version
  `NOTICE_VERSION`) and agrees with `vet_hrm.checkin.give_consent`. The agreement (who, when, version) is stored in
  `VET Checkin Consent`, one row per employee, which HR Manager reads; a new notice version asks again, and the earlier
  agreements stay in the row's Version history.
- The employee agrees on the page `/dong-y-cham-cong` of this app (login required; it shows the notice and one
  button, or says the notice was already accepted and links to the portal's check-in card).
- No agreement means no check-in: the save guard refuses a punch of an employee without it and its message gives the
  page's address. A day without a check-in counts only through an approved request, such as the workday request
  ("Giải trình công") that the manager and HR approve. `go_live` does not
  wait for everyone: it lists who has an account and has not agreed (`waiting_for_consent`), and each of them stays
  refused until they agree. `account_not_confirmed` lists the accounts HR must confirm first: they can neither agree nor
  punch. It also shows the position fields of the Desk form to HR only, since that form asks for no consent.
- HR onboarding checklist: a new joiner agrees on that page before their first check-in.
- Coordinates are never stored. vet_erp certifies each new check-in in its save (child-app contract 1.21, this app's
  `CHECKIN_LOCATION` in `vet_contract.py`): it measures the position against office DD01, writes
  `custom_vet_distance_m`, `custom_vet_location_ok` and `custom_vet_source`, clears the position, takes the server's time
  and keeps a stored row fixed. This app keeps per-punch consent and no punching for a colleague (`before_insert`),
  HR-only saves of a stored punch with no change of who, when or which way (`before_validate`), and deletion only
  through `checkin.void` with a reason (`on_trash`).
- The check-in card (`frontend/src/lib/place.ts`) asks for a quick measure (Wi-Fi and cell towers) and GPS at the same
  time, and the first one that is sure ends the read: inside the radius with an error no larger than it, or outside by
  more than its error, which GPS alone may say (the quick one outside counts only when GPS gave nothing). A rough GPS
  measure gets five seconds to improve; a read ends after 20 seconds at the latest, unless the browser still waits for
  the person's answer, and at once when the page is hidden or left. While the card is on screen and the person is not inside, it reads again every minute, and at
  once when the browser says the position was allowed. The server checks the radius again on every punch.
- When the position cannot be used the card says which of these it is, with steps for the device in hand: nobody allowed
  it yet, this site is blocked, the phone or computer blocks the browser, the device could not tell, or its error is too
  large to know. Inside the Lark app it also offers the phone's own browser, through the address parameters Lark
  documents for that (`lk_mobile_jump_to_browser`, `lk_jump_to_browser`), and it always links to the workday request of the day.
- From the office's own network a person's punch needs no position: a desk computer has no GPS, and its browser guesses a
  place kilometres away. The site lists the offices' public addresses in its site config, `vet_hrm_office_networks` (a
  JSON list of addresses or ranges no wider than /29, or /56 for IPv6; `bench --site <site> set-config -p
  vet_hrm_office_networks '["<address>"]'`), never in this repository. The server compares the address of the request
  (as the site's proxy saw it) with that list, stores no address, and marks the punch with `custom_vet_office_network`.
  Without the list, every punch needs a position within the radius. Use a fixed address: when the provider changes it,
  staff in the office need a position again, and the old address must leave the list at once, since whoever gets it next
  counts as the office. When the office loses power or its line, phones on mobile data still punch by position. HR's
  overview says so when ten or more people punched today and none through the listed network. The list says which
  network a device is on, not where its user is: a remote desktop or a VPN into
  the office also counts, so HR reviews the marked punches now and then. After setting it, open the check-in card from
  the office: it says that the office network is recognised.
- `CHECKIN_LOCATION` registers the position and radius of DD01. While the Shift Location DD01 differs from it,
  `checkin.ingress_problems()` is not empty: only HR Manager may insert a punch (without a position, so vet_erp refuses it too), and `go_live` and
  `assert_trusted_ingress` refuse.

## Workday (công)

From the cutover on 2027-01-01 staff check in on the ERP (hrms Employee Checkin) and the app computes each person's
monthly workdays itself: hrms Attendance holds whole and half days only, the Lark rules give fractions such as 0.25 or
0.4 of a session.

- `vet_hrm/attendance/engine.py`, pure: the scoring of the Lark Base (schedule 1.8, score matrix 1.9, punches 35, day
  and month totals 39.1 and 39.3). A punch is classified by its time only (the PWA's IN/OUT is ignored); only the first
  valid punch of a morning or afternoon carries the session's score; approved requests excuse lateness, void punches
  and add their own công; a day is capped at 1 (0.5 on a Saturday from 2026-11-01); the month is the days plus
  holiday credit plus HR's extra, or HR's override.
- `vet_hrm/attendance/calendar.py`: `standard_days("YYYY-MM")`, Monday to Friday plus half of each Saturday
  (every Saturday whole before 2026-11), public holidays inside.
- `VET HR Settings` (HR edits): the dated schedule (`VET Schedule Rule`) and score matrix (`VET Score Rule`), seeded
  once from the Base by the patch `attendance_setup`; forgotten check-outs tolerated a month (2), the Saturday cap (above
  zero) and its start date, and `missed_time_rule`. A score version of a later date replaces the whole table, so a save
  whose newer version lacks a case of the one before it is refused.
- `VET Monthly Workday` (one per employee and month, child `VET Workday Day`): `month_total` and `locked` are what
  payroll and leave read. HR Manager and HR User read every record; only HR Manager writes the extra công or the
  override, each between 0 and the standard days of the month and with a reason (`adjustment_reason`). An employee
  reads only their own (`has_permission` and `permission_query_conditions` of the app). A change of the total clears
  the employee's confirmation.
- Jobs: every night the current month is recomputed, and the previous one while it has records and is not locked
  (queue `resolve`, one job per month). HR queues a recompute with the POST method
  `vet_hrm.attendance.workday.recompute_month`; HR Manager locks a month with `vet_hrm.attendance.workday.lock`, which
  recomputes it from today's data and locks it in one transaction, after which recompute and edits are refused. Each
  lock is journaled as a Comment on the record, and `vet_hrm.attendance.workday.unlock(month, reason)` (HR Manager)
  reopens a month and records the reason the same way. A recompute keeps HR's extra and override and saves nothing
  that did not change. Calculation is refused unless System Settings has the time zone Asia/Ho_Chi_Minh.
  The attendance board's queue also holds, once per person and month, the past working days with no punch, counted request or
  holiday as of the last recompute (not for who is paid the full standard days, `custom_vn_full_cong`), and its lock
  dialog warns of the approved leaves of the month not posted yet.
- Requests come from `vet_hrm.requests.api.month_requests(employee, month)`: approved request days with `date`,
  `session` (Sáng, Chiều, Cả ngày), `type`, `counts_as_workday`, `voids_punch`, `uses_annual_leave` and `cong`. The
  types "Đi trễ" and "Về sớm" excuse lateness and early leave and carry no công of their own (with annual leave too:
  the engine pays the missed time once, as leave). That module is its own pull request (the requests
  module, #13): merge it before this one, otherwise a calculation is refused with a message that says so.

Where the app differs from the Base on purpose:

- `missed_time_rule` = Base matrix (default; the owner signed it on 2026-12-22, decision D1, which closes question H2
  of the design note): the Base scores as the Lark Base paid them. A first arrival after the grace (08:00 in the
  morning, 13:30 in the afternoon) and before the check-out window (09:30, 15:00) earns the session nothing, even
  with an approved late request; a late or early session with an approved request earns 0.25, with annual leave 0.5;
  a first arrival without a check-out earns 0.4 (0.15 when late with a request) for the first `forgot_out_tolerance`
  such sessions of the month and 0.25 after. The patch `base_matrix_default` switches the sites seeded under the old
  default, whose morning check-out window opened at 10:00 (the Base's is 09:30 from 2026-11-01; the second schedule
  version of 2026-11-25 goes). "Proportional" stays a choice for HR and the owner: a matrix row flagged
  `deducts_beyond_missed_time` (late or early without excuse, a forgotten punch on a worked day, an arrival in the
  no-credit window) then pays the time between the session's earliest and latest valid punch, since the Labour Code
  (Article 127) does not allow taking more công than the time missed in place of discipline; the money-affecting
  values the owner may still change (D8: early leave without a request 0.25, a forgotten check-out with a request
  0.15) are one constant each in `attendance/base_rules.py`.
- The portal card says so plainly when a punch would fall in the no-credit window (after the last arrival of the
  session): the session no longer earns công, whatever late request is filed; an approved explanation request is
  what pays it. The button keeps the label of the engine's reading of the time.
- Decision D4 (owner, 2026-12-22): three approved deviations from the Base stay. Request công comes per day, so a
  request over several days no longer adds its whole công to each day; holiday công is counted per date in its own
  month; a holiday inside a leave takes no leave day (the Base takes it).
- A punch on a public holiday earns nothing (the Base needed HR to tick it). Holiday credit counts each holiday date in
  its own month, never a Sunday (a Sunday holiday gets a compensatory day in the Holiday List), and only dates the
  person was employed; a Saturday holiday counts 0.5 from 2026-11-01.
- Only a check-in the employee made themselves (`custom_vet_source` = self) at a certified location earns công; a
  punch typed by HR or imported is kept but earns nothing, and HR corrects through an approved request. A punch on a
  Sunday earns nothing unless an approved request covers the day (nor on a day the company closed without pay), nor does a punch
  outside the employment dates.
- The attendance board shows an approved request outside the employment dates with 0 workday and the reason. The
  request preview of the portal counts no workday for those days and says how many they are; it still tells their
  leave, which hrms takes.
- Check-ins must have trusted server provenance. The check-in module owns `custom_vet_source` (self/hr/import),
  `custom_vet_location_ok`, and `custom_vet_distance_m`. Missing or unknown provenance blocks only that employee's
  month (the record is marked blocked with the count of such check-ins, and a month with a blocked record cannot be
  locked) instead of turning into unpaid absence; the others are still computed. Off-site punches retain class 0. Coordinates are not read.
- Both recompute and lock call `vet_hrm.checkin.assert_trusted_ingress()`. It refuses (fail closed) unless vet_erp's
  `assert_location_ingress()` passes with this app's registration and the registered office equals Shift Location DD01
  (`checkin.ingress_problems()`). There is no setting bypass. A save of DD01 with another position or radius is refused,
  because it would close check-in for everybody; while check-in is closed the HR home says so first.
- A public holiday and a paid request cannot credit the same date twice.

Integration status: the request API, trusted-ingress assertion and holidays are stubbed in this branch's bench tests.
The combined check-in/request/access-baseline bench has not been verified. H3 holiday handling and the missing-punch
assumption of scheduled start/end are provisional policy choices, not HR sign-off. This draft is not payroll-ready.

## MISA AMIS payroll export

The accountant imports the monthly payroll into MISA AMIS Kế toán as the template "Bảng lương cố định"; MISA makes the
accounting voucher from the imported sheet, so there is no voucher file.

- Employee fields (a section "MISA AMIS", entered by HR, never written by the Lark import): `custom_misa_code` (unique;
  a MISA code is `VET` and 3 digits and does not always equal the Employee id, so it is never derived from it),
  `custom_misa_unit` (one of BOD, Design, DVKH, HCNS, KD, TCKT, TNKT, VH; ERP follows MISA) and
  `custom_vn_scale_title` (the official title of HR's salary scale, for MISA and BHXH). `designation` stays the work
  title from Lark. The patch `misa_fields` makes the fields on a site that had the app before.
- `vet_hrm.payroll.misa_export.download(month, allow_missing_code=0)` (GET) returns an .xlsx: the 23 headers of
  the template in row 1, one row per submitted slip of the payroll month (from 2027). It needs the read right on the pay
  level of Salary Slip and Salary Structure Assignment (`access_fields.PAY`) and on the VET Payroll Month, every slip of
  the month must be readable by the caller, and
  each download writes an Access Log row.
- `vet_hrm/payroll/misa.py` holds the columns and `MAPPING`, the one place that says which salary components fill which
  column. "Lương đóng BH" is the insured wage of the salary row in force at the end of the period; "Giảm trừ gia cảnh" and the
  lunch exemption of "Tổng thu nhập chịu thuế" come from `vn_pit` and only for a slip whose salary structure is the progressive one. The insured wage is read from
  the salary row in force at the later of the period start and the joining date, as the slip validation does. A slip
  whose taxable income (TNTT) no longer fits its lines and the slip's dependants (the slip's lines were
  changed after the run) stops the download.
  The employer's occupational accident fund (0.5 %) is counted in "BHXH công ty đóng" (17.5 %), the union levy
  "KPCĐ công ty đóng" is the slip's `KPCD_DN` line, and "KPCĐ nhân viên đóng" is always 0.
- A slip whose employee has no MISA code stops the download and the error lists the employee ids; with
  `allow_missing_code=1` the file is produced and those rows have an empty code (the Access Log row says so). A slip with
  no salary row, whose earning lines do not add up to its gross pay or whose taxable income does not fit, always stops it. A component that appears twice on
  a slip is added up, not overwritten.
- Open for the accountant: which allowances belong to "Phụ cấp thuộc quỹ lương" (now only the responsibility allowance
  `PCTN`; every other earning is in "Phụ cấp khác"), and where a clawback (`TT`) should show (now only in the total of
  deductions).

## Workspace space "Nhân sự"

The Workspace (React app of erp) shows an HR space (`/hr`, feature key `hr.page`) with these screens: overview, requests, leave calendar,
payroll months, the pay-run screens, employees and the monthly report. The screens are in `frontend/` and are compiled into the Workspace shell when the erp image
is built (ADR-14 of erp); `npm run build` there writes `vet_hrm/public/workspace/space.json`, which erp reads for the
sidebar. They read through `vet_hrm/workspace.py` (GET only, `frappe.get_list`, so the permission rules of the Desk apply):
a fixed list of fields, no pay, bank or personal field, no amount, a month of payroll only as month, status and counts.
The overview starts with who is at work today (`vet_hrm/attendance/presence.py`, GET, the same readers, and everybody
whatever User Permission on Employee the reader has, as on the attendance board), read again each minute:
how many of the people who have to punch are in, came late, have not punched, or are on leave or have an approved request for
the whole day without a punch, and the names of who is missing or late. Each punch is read by the engine, so late means what it means on the attendance board; nobody is missing before the
minute that makes an arrival late, and a Sunday, a holiday and a closed check-in say so instead of figures. It tells no reason, type
of absence or place. The result of the day (`VET Monthly Workday`) still comes from the nightly run.
Then comes the work of today (`today`): one row per kind of work, late requests and what stops the pay first,
and each count is the number of rows of the screen or panel the row opens. A reader gets only the kinds they may act on;
a kind that fails is named on the screen and does not take the others away. HR also gets the count of open
complaints of workdays and payslips, which opens the Desk list of them. Two parts go one step further than the lists,
for the readers of those fields only: how many slips of the month have no bank account or MISA code (the count, for who
may open the pay sheet), and who loses a family deduction this month or the next (`upcoming`, for who reads permission
level 7: the employee, the date and how many dependants, never the dependant).
`tests/test_workspace.py` keeps those lists apart from `access_fields.FIELDS`. Check the screens with an erp checkout that
has `npm ci` run in its `frontend`: in `frontend/`, with `VET_ERP_DIR` set to that checkout, run `npm ci`, then
`npm run check:versions`, `lint`, `typecheck`, `test` and `build`. After a change of `VET_ERP_DIR`, delete `node_modules/.vite` and
`node_modules/.vitest-cache`: the cached React of the other checkout fails every test with "reading 'useRef'".

The list of requests (`/hr/requests`) keeps its filters in the address: status, type, department and a text in the name. The
server filters both the rows and the counts of the status chips (`request_list`, `request_summary`), and `request_filters` gives the
choices. Who is not HR is offered no health type and is refused one with the words for a type that does not exist: an answer, an empty
one too, would tell whose private request it is. `can_bulk` marks the rows the reader may approve several at a time, and only
those carry `uses_annual_leave` and `reason`, which the question before the approval shows as the page of the request does; the
three cost at most three queries for the page, whatever its length, and do not look at the leave left.

The page of one request (`/hr/requests/<name>`, `requests/self_service.request_detail`) gives two more answers to a reader
who may decide it now, null for anyone else: `queue`, its place among the requests that wait on them (their open ToDos, oldest
first), and `team`, who else of the same direct manager (else the same department) is away in the weeks shown, as names, days
and waiting or approved only, never the type or the reason. A health check counts as away, and a half day is told only for an
absence of one day that is no Saturday: the session of any other differs between paid and sick leave. After a decision the
screen opens the `next` request that `decide` answers with: one the person may still decide.

The requests that wait on the reader (`/hr/my/duyet`, `requests/self_service.waiting_on_me`, GET, no parameter) are the one list of a
direct manager and of anyone else who decides without an HR role: the pending requests they may decide now, read from the
requests and not from the ToDo, oldest first, at most 200 (`more` says when cut). A row is the row of "Đơn từ" (`workspace.shown_requests`), so a
private request reads and is ticked the same on both, and several are approved the same way. It has no leave left, which hrms counts
with several queries for each person, and no salary advance, which is decided in the Desk. The way there is a card of the personal
home page, shown only while something waits (`to_decide` of `my_home`), also for the board's account without an Employee. The HR roles
do not get the card: "Đơn từ" lists and ticks the same requests for them.

The leave calendar (`requests/team_calendar.month_absences`, GET, `month` and for HR `department`) shows who is away on each
day of a month. The HR roles read everyone or a department (`/hr/team-calendar`, menu key `hr.ops`); a direct manager reads
the active employees who report to them and nobody else (`/hr/my/team`, from a card of the personal home page that only a
manager gets), from last month to three months ahead; everyone else is refused, `VET HR Viewer` too. Both get names, days, half
days and waiting or approved, never the type, the reason or the request. The length of an absence still shows, month by month,
and a long one is easy to guess; so a reader who is not HR is not told of a request that waits on steps without the direct
manager (maternity, suspended contract) before it is approved. The rules of one absence are shared with `team` above
(`team_calendar.absences_between`). A month tells at most 500 absences and 500 people, and says `more` when cut.

A row of the employees screen opens the person's history beside the list (`/hr/employees?open=<employee>`,
`staff_history.employee_history`, GET, `employee`), a module apart from `workspace.py` because it reads pay. Who opens the space
and may read the Employee gets the positions, newest first: the internal work
history of the Employee, where a row that only changes the pay in the Lark Base (empty or repeated title and branch) is merged into
the position it belongs to (a new "4M_LS" rank with the same title is not in that table, so it does not show). `pay`, the submitted Salary
Structure Assignments with the base, the insured wage and the allowances, is for the readers of the pay screens
(`workspace.PAY_ROLES`) as long as the site's rules let them read that DocType and its level 8; anyone else gets null, which does
not tell whether there is any pay. It goes through `frappe.get_list`, writes one Access Log row a read and is not cached. Of the
profile the screen writes one thing, the direct manager (`vet_hrm/managers.py`, POST, HR Manager and HR User): it sets `reports_to`
and empties `leave_approver`, which would go before it (`requests.approval.first_approver`). Anyone who works here may be named but
the person and those under them, and a change since the screen was read is refused. An empty choice takes the manager back, and a
manager without an account is named with a warning: that person cannot send a payment request. The list shows the manager and filters who has
none (`/hr/employees?manager=none`, the row "no_manager" of today's work; holders of `VET HR Viewer`, the board, are left out).
For the rest HR gets links to the Employee form and to the newest assignment in the Desk, to duplicate for each change of pay
(the copy keeps the structure and every allowance; a new form starts with blank ones, which count as 0). From the cutover on it
also links to a new Employee Transfer, the hrms document that sets department, title, branch, manager and leave approver in one
step on or after its date and writes the row of the internal work history. A submitted transfer or promotion cannot be
cancelled (`guards.refuse_cancel_of_position_change`): hrms would delete history rows by value, those of other people too. So one is refused
when it asks for a new employee number or company, starts before the cutover (the nightly import would write over it), or gives a
position that starts before the newest one or before the person joined (`guards.refuse_position_change_that_cannot_be_undone`).
An Employee with a submitted transfer is set to Left, not deleted. It
also says how long a change still belongs in the Lark Base. Positions: until the day before the cutover (`positions_lark_until`),
because the nightly profile import replaces the position rows. Pay: until the last pay copy, in the evening of 30/12/2026
(`pay_lark_until`, `lark_map.LAST_PAY_COPY`); from 31/12/2026 a pay row is added in ERP, because no later copy brings it.

The monthly report (`/hr/report`, `hr_report.month_report`, GET, `month`, without one the last month that is over) gives everyone
who opens the space the staff, workdays, late arrivals, leave and overtime of the company in that month and the 11 before it, the
same figures by department, the requests that start in the month by type, and who is employed at its end by gender, age, seniority,
contract, marital status and qualification. That last part is of the whole company only: in a small department it would tell who is
who. The answer holds counts and sums, no name, no employee id and no pay, so it is read as the system once the role is checked, in
a fixed number of queries. Each figure follows the rule another screen shows it by, and `hr_report_rules.py` only adds them up. What
nobody knows is null and shows as a dash, never as 0: the workdays of a month without records or with one that waits for HR, or the
late arrivals of a month copied from Lark without its days. A department is the people who are in it today, in the months before
too, and someone who came back on the same record counts from the newest joining date. Who is not HR gets no age, contract, marital
status or qualification, and no count of the private request types, approved ones neither: the attendance board shows them those,
so a total would tell how many more are waiting or refused.

### Pay-run screens (`/hr/payroll`, `/hr/pay-sheet`, `/hr/pay-rules`)

Three more screens, listed under the keys `hr.pay` and `hr.page` (`hr.pay` is for the accounting payroll readers, who do not
hold `hr.page`; erp declares it, see below), read through `vet_hrm/payroll/payrun.py`:

- "Kỳ lương" (`month_steps`, GET, the pay roles): the eight steps of a month (the existing statuses of
  `VET Payroll Month`, `payroll/stepper.py`), what blocks the open step and what the last step only reported, each as a
  count with the employees it opens (no amount; blocked workdays link to the attendance board for who may open it, and
  missing bank accounts to "Bảng lương"), for HR Manager and HR User only who leaves in the month with annual leave not
  taken and how many days (`leave_payout.left_on`, until the month is paid; it stops no step; until 31 March the days
  hold the ones carried from the year before, which the report `VET Leave Payout` lists for the March payroll too: pay
  them once), the four milestone dates (`workday_notice_on`, `payslip_notice_on`,
  `cutoff_on`, `pay_on`, in that order as in the Base calendar, saved by HR Manager with `set_milestones`; an overdue one is
  marked) and the steps the person may
  start (HR Manager; `mark_paid` the payroll payer), which are the whitelisted steps of `payroll/run.py` called as they are. It also warns, by name: in Draft, of
  approved leave HR has not submitted and requests of the month still waiting (the screen asks again before the workdays
  are locked); from Inputs ready to Confirmed, of overtime, designer overtime, Sunday trips and advances that would
  now pay or deduct otherwise (approved, withdrawn or changed) than when the inputs were prepared, until the inputs run
  again; from Workdays locked, of an employment type that does not fit the newest salary row of the month (official staff on
  the 10 % structure, or the other way round: `type_against_salary_row`) and of one changed after the last day of the month
  to another stage, read from the form history (`type_changed_after_month`): the slip is made with the type of the day it
  is drafted (months of 2026 are not checked); of draft slips that no longer match the workday
  record or whose month is unlocked (`workday_changed`, a blocker once Confirmed, and `submit_slips` refuses; after a
  slip is submitted, HR cancels the submitted slips before going back to the inputs); and after
  a payment, of a slip newer than the transfer. `create_month` makes a month in Draft.
  HR Manager and VET Payroll Payer see the panel "Tệp chuyển khoản lương" while the month is Confirmed, and "Còn phải
  trả" once it is Paid or Closed; only the payer (`can_download_bank_file`) gets their buttons, and HR Manager is told
  that accounting pays. The panel reads `run.bank_file_check` (GET, for the same people and
  months as `run.download_bank_file`): how many of the people with a slip the file pays, and the total beside the month before (worked
  out with the bank records of today; who is not HR Manager gets it only for a month that had a file). It names
  who has no row (no complete account, two records, nothing to pay, a leave without pay over the whole month, a pay HR
  withholds, a slip on a leaver's Full and Final Statement, who works in the month and has no submitted slip), and what only deserves a look: an account number given for
  several people (the digits are compared; one entry per account), an account number with anything but digits, spaces, dots
  and dashes, a net pay the pay sheet flags as
  moved, a first pay (or no slip the month before), a slip not confirmed. Each reason lists employee ids and names, never an
  account, a bank or one person's amount; each read writes one Access Log row that names the month before as well. The
  screen fetches the file, shows the reason when the server refuses it, and reads the check again after each attempt. While
  a slip has no row because of its account, or pays nothing without such a leave, a question names everybody left out
  first; the step that drafts the slips lists the second kind already, while the inputs can still be corrected.
  `download_bank_file` (POST, so no URL holds an employee id) makes the file of a confirmed month only when `left_out` (a
  JSON list of employee ids) names everybody without a row and nobody who has one by now, and the file of a paid or closed
  month only for `employees` who are still to be paid; `replaces` names the undecided file it replaces. The buttons "Bank transfer file" and, in a closed month,
  "Pay still to be paid" of the Desk form open this screen.
- "Bảng lương" (`sheet_of`, GET): the slips of the month with their lines in groups (income, insurance, tax, other
  deductions, and the memo lines of the taxable income and the employer's share), the totals, and a flag for a new
  joiner, a leaver, a raise, a missing bank record or a missing MISA code. Under each net pay stands how it moved
  from the submitted slips of the month before (that amount is beside the lines of the slip); a move of 10 % or more is
  flagged unless one of the first three flags explains it. Who had a slip the month before, is still employed on the last day of this one and has no slip now
  is listed by name (`missing`), once the month has slips. Only HR Manager, HR User, VET HR Viewer, VET Payroll Reader
  and VET Payroll Payer (`workspace.PAY_ROLES`; the ledger's own role reads totals only, through `ledger_totals`) may call it (`frappe.only_for` first, so any other role gets 403
  before any pay is read); each read writes one Access Log row (`Payroll sheet read`, naming the month before as well); the rows hold the fields of
  `payroll/sheet.py` only; the answer is `Cache-Control: private, no-store`.
- "Thuế và bảo hiểm luật định" (`statutory_rules`, GET): the rows of `vn_pit.RULES`, `vn_payroll.RULES`, the overtime
  rules and the verified periods, each with its dates and the legal source recorded in code (`payroll/statutory.py`).
  The overtime rows start on 2021-01-01 (limits, Labour Code 45/2019/QH14) and 2021-02-01 (rates, Decree 145/2020/ND-CP).

### Employee portal (`/hr/my/*`, feature key `hr.self`)

From 2027-01-01 every employee uses one frame of five tabs, all of the session user (no employee picker; HR and BOD
holders are not bound to an Employee, so they have no portal but the card of the requests that wait on them): "Chấm công" (`/hr/my/home`: the check-in card, today's
punches and four summary cards, one more for a direct manager and one while requests wait on the person, each count the rows of the screen it opens), "Công của tôi" (`/hr/my/cong`, the days of any month or the totals of a year),
"Đơn từ của tôi" (`/hr/my/requests`, all requests of the person with a filter by year and month and how many approval steps a waiting one has passed, and a preview line "adds X công, takes Y days of leave" on the form), "Phép năm"
(`/hr/my/leave`, the annual leave of a year and the balance of each other leave type) and "Thu nhập" (`/hr/my/thu-nhap`, the payslips by year and month). The server side is `vet_hrm/portal.py`: no method takes an Employee or a
time (`tests/test_portal.py` reads the source of every module for a `my_*` method with such a parameter), reads are GET and
filtered on the own Employee, every answer is `Cache-Control: private, no-store`, and a failure carries no message (`safe_error`).

A month the ERP computes lists every past working day in "Công của tôi", also one without a punch or a request (no Sunday,
no holiday, no day outside the employment dates, not today); a month before the cutover of 2027-01-01 stays as it is stored. A day that counts
less than a full one is marked in words and the filter "Chưa đủ công (n)" (`short=1`) shows only those. A date opens the
day (`day=YYYY-MM-DD` in the address, `my_day(date)`): its punches and what the engine made of each, why a session is short
with the times of the rule in force, and its requests. A day of `2026-09` to `2026-12` is explained the same
way, from the punches copied from Lark, but offers no request and says that Lark's credit is the one paid. A month with a check-in HR has to
review says so. The day also shows the note HR wrote for it in **VET HR Settings**
(`day_notes`, one per date, seen by everyone), for example why the office was closed; a note never changes the credit. Under a short session stand the requests that repair it.
`attendance/explain.py` names the candidates of a reason, and `engine.compute`, run once more with the request approved,
decides whether it is offered and what the day would count, so there is no second copy of a rule. A session with a waiting
request, a type the person may not file and a locked month get no button. The button opens the form with
`?type=&day=&session=&annual=1`; the form ignores a value it would not offer.

A month is shown as a calendar; `view=list` and the filter show the table. The date fields of the form for leave, late
arrival and early leave are a calendar too (not when HR files for someone else). Both mark what `my_calendar(from_date, to_date)`
answers (GET, 92 days at most): the public holidays of the person's own list, the half Saturdays, and the own requests that wait
or are approved.

The form starts with a list of types to search: "Hay dùng" holds what the person filed last (`recent` of
`request_types`), filled up with what the company files most (`common`: at least five requests of three people in a year,
never a health type, a resignation or a suspended contract), and the rest keep the groups of the catalogue. A person files annual leave as one choice, "Nghỉ phép" (`rules.ANNUAL_CHOICE`): `file_request` stores the
first of the three types `guards.leave_kind` takes for those days, the leave beside them included. The choice is never
stored, and a call that names an exact type works as before; HR filing for someone else still names one.

`my_request_preview` runs the checks of filing on the unsaved document (`self_service.if_filed`), so there is no second copy
of a rule. It answers `refusal` (the server's sentence and the field to say it beside: `dates`, `session` or `annual`),
`request_type` (the type it would be stored as) and `annual_years`: per year the days asked, left and pending, or `opening`
while nobody's annual leave of that year is opened (`leave_ledger.year_opened`). `opening` never holds a request back, and
sending runs every check again.

Overtime takes several days at once. Each is a request of its own, sent one after the other: a refused day keeps its sentence
and does not hold the others back, a lost connection stops the sending, and a day that was sent is never sent again.

The punch is the one POST, `my_punch(latitude, longitude)`. It is refused for an account without an active Employee, without
the agreement to the location notice (`VET Checkin Consent`), while punching is closed (`checkin.ingress_problems`, HR
Settings), for a position that is not one, and the other way within a minute of the last punch. The same way again within
that minute is the same punch pressed again, for example after a lost answer: nothing is written and the stored punch is
answered, when it is the person's own check-in (not one HR typed) and the rules read both moments the same. Frappe's rate limiter holds it to five calls a
minute per user. It builds the Employee Checkin with the server's time and the way the engine reads that time as
(`engine.way_of`: out for a leave, in otherwise, so the label never disagrees with `check_of`; the day's last punch decides
only where no rule is in force) and nothing the client sends but the position; vet_erp then measures the
distance to the office, refuses outside 200 m, takes the server's time again and clears the position (contract 1.21). The
answer says the session, whether the punch was on time (`engine.check_of`) and the verdict on its place. The card reads the
position when the page opens or is shown again, and on the press only when that read is older than 90 seconds; it computes
the distance itself from the office's fence (`my_home` returns it only to a person who agreed, with the way of the next punch and the
moment the card must ask again: when the way changes, or at midnight) to say why the button is disabled, and the
server decides again. Under the clock one line says where the day stands (before, in or after a session, the hours of the
rule in force from `my_home`, `checkin.shift`) over a bar of the two sessions with the punches on it. Without the agreement the card shows the notice and one button to agree (`checkin.give_consent`).

### The 2026 history in the same screens

2026 has no page of its own: the period filter (`frontend/src/routes/hr/period-filter.tsx`, `?year=` or `?month=`) opens it on
each screen, and an old `/hr/my/2026` link redirects there. "Thu nhập" shows the Lark payslip that was paid
(`VET Lark Payslip`) beside ERP's trial computation (the submitted slips of the 2026 parallel run, flag
`custom_vn_paid_via_lark`); "Công của tôi" the monthly workdays; "Đơn từ của tôi" lists the leave posted without a request among the
requests. It reads through `vet_hrm/self_2026.py`: GET only, no method takes an Employee, each reads the Employee whose
confirmed identity is the session user and filters every query on it (the Employee role still has no read right on the
pay DocTypes), and each read of pay writes an Access Log row. The Lark column ids are shown with the readable Vietnamese
labels of `vet_hrm/payslip_labels.py`; a test fails when a column of the Base has none. Where the site has no flagged
slip field yet, ERP's side says it is not ready and the Lark side still shows.

## Not covered yet

- HR workspaces are not hidden from other users (Module Profile), there is no report of who viewed a payslip, and
  Access Log rows of pay reports are not purged yet.
- Cash lunch allowance before 2026-07-01: the old cap is not set in `vn_pit` (accounting to confirm), so the whole cash
  lunch of January to June is taxable in the formula.
- Uniform, phone and other exempt allowances (company policy; the uniform cap for business expenses is 5 million VND
  per person per year, Decree 320/2025 Article 10 clause 8 point dd).
- Overtime "above the legal limit" (component TCVG): whether that means hours or rates is for accounting to confirm.
- 10% withholding below 5 million VND when the worker asks for it, and a commitment that lapses with the tax year.

## Develop

The app is a VET child app: it reaches `vet_erp` only through `vet_erp.contract`, and `.github/erp-ref` names the erp
release it is tested against. With an erp checkout at that tag in `../erp`:

```
python3 ../erp/scripts/child_app_contract.py .
python3 ../erp/scripts/child_app_hooks.py .
PYTHONPATH="$PWD" python -m pytest -q
ruff check . && ruff format --check .
```

Every figure in `vn_pit.py` cites its legal source; a rule change is a new dated entry, never an edit of a past one.
Never put real names, salaries or other personal data in code, tests, issues or pull requests.

CI runs the same checks, then installs hrms and this app on a test bench and runs `bench run-tests --app vet_hrm`: in a
pull request in three parts, each on a bench of its own (`.github/test-timings.json` keeps them even), on `main` whole on
one site, as erp's CI does.

## Release

App PR merged and tagged, then an erp PR pins the tag in `infra/image/apps.json` (hrms must be in the image first),
then deploy in the evening window. Not pinned in erp yet.
