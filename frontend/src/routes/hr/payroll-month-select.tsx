import { useSearchParams } from 'react-router-dom'
import { Field, Select } from '@vet/ui'
import { PAYROLL_STATUS_LABEL, monthLabel, statusLabel } from '../../lib/hr-api'
import type { PayrollMonthRow } from '../../types/hr'

/** The month of a payroll screen and where each one stands. A year of months is one line, not a wall of chips. */
export function PayrollMonthSelect({ rows, month }: { rows: PayrollMonthRow[]; month: string | null }) {
  const [, setParams] = useSearchParams()
  return (
    <Field label="Tháng" className="w-[320px] mobile:w-full">
      <Select value={month ?? ''} onChange={(event) => setParams({ month: event.target.value }, { replace: true })}>
        {/* One the address names and ERP does not have: shown, so another can be chosen. */}
        {month && !rows.some((row) => row.month === month) ? <option value={month}>{monthLabel(month)}</option> : null}
        {rows.map((row) => (
          <option key={row.name} value={row.month}>
            {`${monthLabel(row.month)} · ${statusLabel(PAYROLL_STATUS_LABEL, row.status)}`}
          </option>
        ))}
      </Select>
    </Field>
  )
}
