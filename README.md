# VET HRM

HRM and payroll of VET Group, a Frappe app on top of [frappe/hrms](https://github.com/frappe/hrms), ERPNext and
`vet_erp` (the VET ERP app). It adds what Vietnamese payroll needs and hrms does not ship:

- `vet_hrm/vn_pit.py`: personal income tax on salary from tax period 2026 (Law 109/2025/QH15, Decree 253/2026/ND-CP),
  monthly withholding on the 5-bracket schedule, family deductions and the 10% withholding for short contracts. Rules
  carry an effective date, so a later change is a new entry, not an edit.
- `vet_hrm/setup.py`: at install, the Employee fields for dependants and the withholding commitment, and the salary
  components for insurance, taxable income (a memo line kept out of totals and the ledger), PIT and overtime; and the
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
  until the owner decides who reads pay and who pays.
- The full permission rules of the pay DocTypes (Salary Slip, Salary Structure Assignment, Additional Salary, Payroll
  Entry, Employee Advance, Leave Encashment, Employee Incentive, Retention Bonus, Arrear, Payroll Correction, Salary
  Withholding) and Employee Grievance: HR Manager and HR User, plus `VET HR Viewer` read-only on pay. The same HR-only
  rules cover the other DocTypes that hold pay or bank values: Employee Promotion, Employee Benefit Application, Claim
  and Ledger, Employee Other Income, Job Offer, Full and Final Statement, Gratuity, the tax exemption declaration and proof
  submission, and Bank Details Change Request. Travel Request, Appointment Letter and the external work history keep
  the personal and pay values they copy or hold at levels 7 and 8. A test fails closed when an Employee field or a money
  field of a DocType with an Employee link is neither listed nor declared public. The role Employee and Employee Self Service read
  none of them (not even their own slip, benefit claim or bank change request until the self-service pages: employees
  can no longer raise those requests in the desk), and no rule has the e-mail, share or import right. A later migrate puts back what HR changed in Role Permissions Manager.
- Field levels: 7 personal data (HR roles), 8 pay amounts and the `*_in_words` fields (HR roles and the viewer), 9 bank
  (HR Manager; on Salary Slip too, whose bank fields are copied from the Employee). Level 7 also covers the preferred
  e-mail (it copies the personal one), bio, reason for leaving and the education table. Amount fields leave list views
  and standard filters; Employee phone and personal e-mail leave global search (rebuilt for Employee when that changes).
- Release blockers outside this app (the contract allows no fix here): form history stays on and Frappe returns raw
  Version data without field levels (https://github.com/Vet-Group/erp/issues/1421; an asynchronous scrub is not a
  secrecy boundary and is not implemented); Employee copies the date of birth, phone and bio to `User.birth_date`,
  `User.phone` and `User.bio` (level 0, User keeps its history), and ERPNext `get_contact_details` returns the phone and
  e-mails of any Employee its caller may read at level 0, so the User Permission on Employee is part of the boundary; the hrms birthday and profile responses and the heatmap do not apply field levels.
- Every report over these DocTypes or Employee runs only for its roles (a Custom Role per report: HR roles, plus the
  viewer on pay, except Accrued Earnings Report, over a ledger the viewer does not read, and Project Profitability, which
  reads Salary Slip although it is filed under Timesheet); a print format of these DocTypes, Employee or Salary Structure only for the roles that read every
  level (Employee: HR Manager), so a share-key link or any other user gets the standard layout, which hides the levels
  they do not read. Global search drops the rows of a DocType whose personal field leaves it.
- Settings: no payslip e-mail, payroll accounting entries not split per employee, no leave notification, no
  share-key link in desk e-mails (`attach_view_link`); views of Salary Slip and Salary Structure Assignment are logged.
- Guards: a Data Import is refused for the pay and bank DocTypes and Employee Grievance (its file would be kept in R2
  and B2). An Employee Data Import is HR Manager only when it can carry a personal, pay or bank column (level 7 to 9,
  child tables included): a Google Sheets URL always, a file when it has such a column, and again row by row while the
  import runs (the file could be swapped after the check); a file with a `ctc` or bank column is refused for HR Manager
  too, as every row would be. Employee keeps no pay or
  bank value (`ctc`, bank fields): pay lives on the Salary Structure Assignment, and Employee is read by many roles, by
  any code that loads it whole and through Version rows with no field levels.
  hrms' Employee Promotion with a revised CTC and its Bank Details Change Request are refused for that reason.

Check a site (read-only; prints counts, flags and role names, never a user):
`bench --site <site> execute vet_hrm.access.inventory`. When nothing is wrong it records the day as the clean marker
(`vet_hrm.access.clean_on`), which the salary import will require; otherwise it clears it. System Manager reads everything in
Frappe: review that list by hand. It also lists, and never deletes, any rule on a holder DocType that reads or writes
level 7, 8 or 9 beyond the roles listed for that level, and `version_history_open` for each holder DocType whose form
history shows a level-0 reader values it cannot read (Employee): that keeps every site unclean, and the release blocked,
until Vet-Group/erp#1421. It also reports `developer_mode_on` (an unexpected error then stores request bodies and local variables in Error Log)
and `journal_signature_invalid` (the rollback journal fails its signature, e.g. after a restore with another site key:
`apply` carries on and `revert` is refused), both as problems.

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
- Holiday List: Sundays as weekly offs (`weekly_off`), public holidays without it, and a Holiday List Assignment for the
  company; the overtime multiplier depends on that flag.
- The account "Payroll Payable" must have the account type Payable, or Payroll Entry refuses it.
- In a structure, TNTT comes before TNCN, and its row keeps `do_not_include_in_accounts` (the component sets it; a row
  added before that keeps its old value, and the memo amount is then posted to the ledger).
- Deductions computed from `base` turn off "Depends on Payment Days", or the structure does not save.
- One structure per rule period: a component formula is only the default a structure copies when a component is
  picked. When `vn_pit.RULES` gets a new entry, ship a patch that updates the components and make a new structure and
  assignment from that date.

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
   to production only, on a PO order, never to staging: staging gets made-up people only. A second run on the same
   dump changes nothing; a later dump updates what changed in Lark and never deletes. An apply also refuses a dump
   older than 48 hours, and any dump from 2027-01-01 (the cutover: ERP becomes the master) unless site config
   `vet_hrm_import_after_cutover` is set. An Employee update writes a Version row; an empty education cell in Lark
   never clears the education rows of ERP.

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

Allow-list version 2 (`vet_hrm/lark_fields.py`) adds the Lark user of each employee (table 19), the stage rules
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
welcome mail and ERPNext may add the Employee role on bind; `user_id` comes with a User Permission on the Employee.
Refused and listed by employee id: two e-mails that disagree (`email_mismatch`), no e-mail, an e-mail on two
Employees, a disabled User, a User bound to another Employee, a User holding Administrator, System Manager, HR Manager
or HR User (`user_privileged`). A bound `user_id` is never changed: a differing e-mail is listed as `drift` for HR. A
`user_id` set by hand is listed in `needs_confirm` and confirmed only when its employee id is in `"confirm_manual":
[...]`. The confirmation fields are at permlevel 8, which no role has a rule on. HR binds a joiner with the POST method
`vet_hrm.identity.provision_employee` (HR Manager): a dry-run unless `apply=1` with `confirm` the site name, and the
same site flag as the import.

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

CI runs the same checks, then installs hrms and this app on a test bench and runs `bench run-tests --app vet_hrm`.

## Release

App PR merged and tagged, then an erp PR pins the tag in `infra/image/apps.json` (hrms must be in the image first),
then deploy in the evening window. Not pinned in erp yet.
