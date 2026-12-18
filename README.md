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
