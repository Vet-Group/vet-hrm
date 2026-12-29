import { Field, Select } from '@vet/ui'

const MONTHS = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12']

/** The year and the month in the address (`?year=2026&month=2026-03`): a month names its own year. */
export function periodOf(params: URLSearchParams): { year: string | null; month: string | null } {
  const month = /^20\d{2}-(0[1-9]|1[0-2])$/.test(params.get('month') ?? '') ? params.get('month') : null
  const year = /^20\d{2}$/.test(params.get('year') ?? '') ? params.get('year') : null
  return { year: month?.slice(0, 4) ?? year, month }
}

/** The day in the address (`?day=2027-01-05`), when there is such a day. */
export function dayOf(params: URLSearchParams): string | null {
  const day = params.get('day') ?? ''
  const read = /^20\d{2}-\d{2}-\d{2}$/.test(day) ? new Date(`${day}T00:00:00Z`) : null
  // An impossible day is either no date at all or another day (30 February reads as 2 March).
  return read && !Number.isNaN(read.getTime()) && read.toISOString().startsWith(day) ? day : null
}

/** `params` with one period instead of the other: a month, a whole year, or neither. The other filters stay. */
export function withPeriod(params: URLSearchParams, year: string, month: string): URLSearchParams {
  const next = new URLSearchParams(params)
  next.delete('year')
  next.delete('month')
  if (year && month) next.set('month', `${year}-${month}`)
  else if (year) next.set('year', year)
  return next
}

/**
 * The period of a personal screen: the year, then a month of it or the whole year. `allYears` adds "every year" for a
 * list that can show them together.
 */
export function PeriodFilter({
  year,
  month,
  years,
  allYears = false,
  onChange,
}: {
  year: string | null
  month: string | null
  years: string[]
  allYears?: boolean
  onChange: (year: string, month: string) => void
}) {
  const listed = [...new Set(year ? [...years, year] : years)].sort().reverse()
  return (
    <div className="grid w-[320px] grid-cols-2 gap-2 mobile:w-auto mobile:min-w-0 mobile:flex-1">
      <Field label="Năm">
        <Select value={year ?? ''} onChange={(event) => onChange(event.target.value, event.target.value ? (month?.slice(5) ?? '') : '')}>
          {allYears ? <option value="">Tất cả</option> : null}
          {listed.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Tháng">
        <Select value={month?.slice(5) ?? ''} disabled={!year} onChange={(event) => onChange(year ?? '', event.target.value)}>
          <option value="">Cả năm</option>
          {MONTHS.map((value) => (
            <option key={value} value={value}>
              {`Tháng ${value}`}
            </option>
          ))}
        </Select>
      </Field>
    </div>
  )
}
