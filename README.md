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
   dump changes nothing; a later dump updates what changed in Lark and never deletes.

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
  once from the Base by the patch `attendance_setup`; forgotten check-outs tolerated a month (2), the Saturday cap and
  its start date, and `missed_time_rule`.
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
- Requests come from `vet_hrm.requests.api.month_requests(employee, month)`: approved request days with `date`,
  `session` (Sáng, Chiều, Cả ngày), `type`, `counts_as_workday`, `voids_punch`, `uses_annual_leave` and `cong`. The
  types "Đi trễ" and "Về sớm" excuse lateness and early leave. That module is its own pull request (the requests
  module, #13): merge it before this one, otherwise a calculation is refused with a message that says so.

Where the app differs from the Base on purpose:

- `missed_time_rule` = Proportional (default): a matrix row flagged `deducts_beyond_missed_time` (late or early without
  excuse, a forgotten punch on a worked day, an arrival in the 08:01-09:30 or 13:31-15:00 window) takes more công than
  the time missed, which the Labour Code (Article 127) does not allow in place of discipline. Such a session is paid
  for the time between its earliest and its latest valid punch inside it, and a schedule boundary never stands in for a
  missing punch; a session with one punch gets the Base forgotten-punch score for the first `forgot_out_tolerance`
  such sessions of the month and nothing beyond them, unless an approved explanation request (it voids the punches of
  the session and pays its own công) covers it; with an annual-leave excuse the missed time is paid as leave. "Base matrix" restores the Base scores and is set only once HR and the owner sign the
  matrix.
- A punch on a public holiday earns nothing (the Base needed HR to tick it). Holiday credit counts each holiday date in
  its own month, never a Sunday (a Sunday holiday gets a compensatory day in the Holiday List), and only dates the
  person was employed; a Saturday holiday counts 0.5 from 2026-11-01.
- Request công comes per day, so a request over several days no longer adds its whole công to each day.
- Only a check-in the employee made themselves (`custom_vet_source` = self) at a certified location earns công; a
  punch typed by HR or imported is kept but earns nothing, and HR corrects through an approved request. A punch on a
  Sunday earns nothing unless an approved request covers the day (other weekly offs are not modelled), nor does a punch
  outside the employment dates.
- Check-ins must have trusted server provenance. The check-in module owns `custom_vet_source` (self/hr/import),
  `custom_vet_location_ok`, and `custom_vet_distance_m`. Missing or unknown provenance blocks only that employee's
  month (the record is marked blocked with the count of such check-ins, and a month with a blocked record cannot be
  locked) instead of turning into unpaid absence; the others are still computed. Off-site punches retain class 0. Coordinates are not read.
- Both recompute and lock call `vet_hrm.checkin.assert_trusted_ingress()`. Its current implementation intentionally
  refuses: asynchronous GPS cleanup is not trusted ingress. Until the synchronous check-in route and legacy audit
  land, these operations are blocked even if the custom fields exist. There is no setting bypass.
- A public holiday and a paid request cannot credit the same date twice.

Integration status: the request API, trusted-ingress assertion and holidays are stubbed in this branch's bench tests.
The combined check-in/request/access-baseline bench has not been verified. H3 holiday handling and the missing-punch
assumption of scheduled start/end are provisional policy choices, not HR sign-off. This draft is not payroll-ready.

## Not covered yet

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
