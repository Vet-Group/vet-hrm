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
  incompatible component flags cause refusal rather than silently changing HR configuration. It currently works for January 2027 and region II only (the one entry of `VERIFIED_POLICIES`). Component accounts remain accounting's.
- Bench evidence: hrms refuses submission of a Payroll Entry whose employees already have slips for the same dates.
  Its queued creation can make drafts before the run sets workday fields and saves them, but **an explicit reviewed
  region must also reach every draft before validation**. The field default `PAYROLL_REGION` supplies it.
- `vn_payroll.insured(...)`: official staff only, uninsured when 14 or more standard days are unpaid. The days of a
  salary row that starts in the month count only with `joiner=True` (a new joiner); a later row, such as a raise, never
  shortens the month. HR's flag wins either way.
- Employer contributions, TNTT and PIT (TNCN, TNCN10) are memo lines, excluded from both totals and accounts. PIT is
  for reference only (owner decision 2026-12-18): accounting withholds and files it in MISA AMIS, and the slip's net
  pay never deducts it. The validation still recomputes and checks its amount.
- One validation boundary runs on every covered slip save and submit (`refuse_unverified_payroll`): reviewed policy
  for the period and region; structure company, exact earning and deduction order, component identity, empty
  conditions, period formulas and flags; live Salary Component metadata; then the saved lines. Statutory deductions
  (insurance, TNTT, TNCN, TNCN10, employer memo) are recomputed from the final earnings with the same context hrms
  uses, so an Additional Salary that replaces one is refused. Approved earning, advance and clawback Additional
  Salary stays allowed. A covered slip takes only VET components, one row each: hrms evaluates formulas against only
  the last row of a repeated component.

### Outstanding payroll requirements (release blockers, not dropped scope)

- Insurance rates, caps, base salary and the regional minimum wages are read in primary sources for January 2027,
  region II, and that one policy is verified (`vn_payroll.policy(date(2027, 1, 1), date(2027, 1, 31), (2,))`). From
  2027-02-01 the occupational accident fund is 0.3 % (Decree 424/2026/ND-CP, until 2027-12-31, then 0.5 % again); that
  period has its own `RULES` row and is **not** promoted, and a policy cannot span two rule rows. Laws 52/2026/QH16 and
  53/2026/QH16 amend the social insurance and employment laws from 2027-03-01: re-check them before approving any month
  from then. The 2028 base salary and minimum wages are unknown. Map the actual work location to a region.
- Union member fee is not deducted (owner decision). If it is enabled later it is 0.5 % of the social insurance
  salary, at most 10 % of the base salary (Decision 61/QD-TLD, from 2025-07-01, trade-union members of private companies).
- Design 5.6 requires resident status and contract-duration routing. The existing stage helper is provisional and
  insufficient; non-resident withholding must not silently use resident rules.
- Qualified cash-uniform exemption with the annual cap/pro-rata allowance is still missing. PCK must not be presumed
  all uniform, but taxing the whole allowance is not an accepted replacement either; explicit qualifying inputs and
  tracking are needed.
- The access baseline integration and production queued-run orchestration are pending.

Closed by owner decision (2026-12-18, accounting to reconfirm): no employee union fee is collected, so the app has no
union-fee deduction. The employer union levy memo line (`KPCD_DN`) is separate and its rate stays TODO-verify.

Historical parallel-run overrides, automatic mid-month splitting, filing and payment orchestration are outside this
structure patch under the cutover plan; the requirements above are not.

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
