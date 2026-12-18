# VET HRM

HRM and payroll of VET Group, a Frappe app on top of [frappe/hrms](https://github.com/frappe/hrms), ERPNext and
`vet_erp` (the VET ERP app). It adds what Vietnamese payroll needs and hrms does not ship:

- `vet_hrm/vn_pit.py`: personal income tax on salary from tax period 2026 (Law 109/2025/QH15, Decree 253/2026/ND-CP),
  monthly withholding on the 5-bracket schedule, family deductions and the 10% withholding for short contracts. Rules
  carry an effective date, so a later change is a new entry, not an edit.
- `vet_hrm/setup.py`: at install, the Employee fields for dependants and the withholding commitment, and the salary
  components for insurance, taxable income (a memo line kept out of totals and the ledger), PIT and overtime.

hrms' own Income Tax Slab projects annual income and spreads the tax over the year; Vietnam withholds on each month's
income, so this app computes PIT with a salary component formula instead. The approach, its checks on hrms v16.61.0 and
the hrms settings it needs are recorded in `plans/261218-1140-hrms-vn-pit-spike/` of the erp repository.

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
