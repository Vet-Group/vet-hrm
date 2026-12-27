import { MOBILE_QUERY, PageHeader, QueryState, formatDate, formatNumber, formatVnd, useMediaQuery } from '@vet/ui'
import { AREA_LABEL, ruleLabel, useStatutoryRules } from '../../lib/payrun'
import type { StatutoryRow } from '../../types/payrun'
import { Empty, Panel, TABLE, TD, TH } from './table'

const UNIT_SUFFIX: Record<string, string> = { rate: '%', multiple: ' lần', hours: ' giờ' }

function valueOf(row: StatutoryRow): string {
  if (row.value === null) return 'Chưa xác minh'
  if (row.unit === 'vnd') return formatVnd(Number(row.value))
  if (row.unit === 'rate') return `${formatNumber(Number(row.value) * 100)}%`
  if (row.unit === 'text') return String(row.value ?? '').split(', ').map((code) => ruleLabel(code, null)).join(', ')
  return `${formatNumber(Number(row.value))}${UNIT_SUFFIX[row.unit] ?? ''}`
}

function period(row: StatutoryRow): string {
  if (!row.from && !row.through) return '—'
  return `${row.from ? formatDate(row.from) : '…'} – ${row.through ? formatDate(row.through) : 'nay'}`
}

const keyOf = (row: StatutoryRow, index: number) => `${row.code}-${row.side ?? ''}-${row.region ?? ''}-${row.from ?? ''}-${index}`

/** The value of a row and, for a tax bracket, the income it ends at. */
function RuleValue({ row }: { row: StatutoryRow }) {
  return (
    <>
      {row.area === 'policy' ? '' : valueOf(row)}
      {row.upto != null ? <div className="text-[12px] text-muted">{`đến ${formatVnd(row.upto)}`}</div> : null}
    </>
  )
}

/** An area on a phone: a row's dates and source under its name, where the four columns would not fit. */
function RuleList({ label, rows }: { label: string; rows: StatutoryRow[] }) {
  return (
    <Panel label={label}>
      <h2 className="m-0 px-4 pt-3 pb-2 text-[14px] font-semibold">{label}</h2>
      <ul aria-label={label} className="m-0 list-none p-0">
        {rows.map((row, index) => (
          <li key={keyOf(row, index)} className="flex flex-col gap-1 border-t border-divider px-4 py-2.5 text-[13.5px]">
            <div className="flex items-start justify-between gap-3">
              <span className="min-w-0">{ruleLabel(row.code, row.region, row.side)}</span>
              <div className="shrink-0 text-right tabular-nums">
                <RuleValue row={row} />
              </div>
            </div>
            <span className="text-[12.5px] text-muted">{`Hiệu lực: ${period(row)}`}</span>
            <span className="text-[12.5px] text-fg-2 [overflow-wrap:anywhere]">{`Căn cứ: ${row.source}`}</span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}

/** "Thuế và bảo hiểm luật định": the dated rules payroll runs on, one table per area, each row with its legal source. Read only. */
export function HrPayrollRules() {
  const query = useStatutoryRules()
  const phone = useMediaQuery(MOBILE_QUERY)
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Thuế và bảo hiểm luật định" />
      <QueryState query={query}>
        {(rows) => (
          <>
            {rows.length ? null : (
              <Panel label="Thuế và bảo hiểm luật định">
                <Empty>Chưa có mức thuế hay bảo hiểm nào trong ERP.</Empty>
              </Panel>
            )}
            {Object.entries(AREA_LABEL).map(([area, label]) => {
              const own = rows.filter((row) => row.area === area)
              if (!own.length) return null
              if (phone) return <RuleList key={area} label={label} rows={own} />
              return (
                <Panel key={area} label={label}>
                  <table aria-label={label} className={`${TABLE} min-w-[720px]`}>
                    <caption className="px-4 pt-3 text-left text-[14px] font-semibold">{label}</caption>
                    <thead>
                      <tr>
                        <th className={TH}>Khoản</th>
                        <th className={`${TH} text-right`}>Giá trị</th>
                        <th className={TH}>Hiệu lực</th>
                        <th className={TH}>Căn cứ</th>
                      </tr>
                    </thead>
                    <tbody>
                      {own.map((row, index) => (
                        <tr key={keyOf(row, index)} className="border-t border-divider">
                          <td className={TD}>{ruleLabel(row.code, row.region, row.side)}</td>
                          <td className={`${TD} whitespace-nowrap text-right tabular-nums`}>
                            <RuleValue row={row} />
                          </td>
                          <td className={TD}>{period(row)}</td>
                          <td className={`${TD} text-fg-2`}>{row.source}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Panel>
              )
            })}
          </>
        )}
      </QueryState>
    </div>
  )
}
