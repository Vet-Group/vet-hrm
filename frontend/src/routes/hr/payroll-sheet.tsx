import { Fragment, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Badge, PageHeader, QueryState, formatNumber, formatVnd } from '@vet/ui'
import { usePayrollMonths } from '../../lib/hr-api'
import { FLAG_LABEL, GROUP_LABEL, PAYRUN_PATH, usePayrollSheet } from '../../lib/payrun'
import type { PayrollSheet, SheetGroup, SheetRow } from '../../types/payrun'
import { Empty, Panel, TABLE, TD, TH } from './table'

const NUM = 'text-right tabular-nums'
const STICKY = 'sticky left-0 bg-surface'
/** The columns that add up to the deductions of a slip, then the net pay: the header groups of the sheet. */
const DEDUCTIONS: SheetGroup[] = ['insurance', 'tax', 'other']

/** "Bảng lương": the slips of a month with their line groups and totals. The server answers only the roles that read pay. */
export function HrPayrollSheet() {
  const months = usePayrollMonths()
  const [params] = useSearchParams()
  const month = params.get('month') ?? months.data?.rows[0]?.month ?? null
  const query = usePayrollSheet(month)
  const [flag, setFlag] = useState<string | null>(null)
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Bảng lương" subtitle={month ?? undefined} />
      {months.data?.rows.length ? (
        <nav aria-label="Các tháng lương" className="flex flex-wrap gap-2">
          {months.data.rows.map((row) => (
            <Link
              key={row.name}
              to={`${PAYRUN_PATH.sheet}?month=${row.month}`}
              aria-current={row.month === month ? 'page' : undefined}
              className="inline-flex min-h-9 items-center rounded-pill border border-line px-3 text-[13px] text-fg no-underline aria-[current=page]:border-fg aria-[current=page]:font-medium"
            >
              {row.month}
            </Link>
          ))}
        </nav>
      ) : null}
      <QueryState query={query}>
        {(sheet) => (
          <>
            <Flags sheet={sheet} flag={flag} onFlag={setFlag} />
            <SheetTable sheet={sheet} rows={flag ? sheet.rows.filter((row) => row.flags.includes(flag)) : sheet.rows} />
          </>
        )}
      </QueryState>
    </div>
  )
}

/** One chip per flag with how many slips carry it: the chip filters the table to exactly those slips. */
function Flags({ sheet, flag, onFlag }: { sheet: PayrollSheet; flag: string | null; onFlag: (flag: string | null) => void }) {
  return (
    <nav aria-label="Cờ bất thường" className="flex flex-wrap gap-2">
      <FlagChip label="Tất cả" n={sheet.totals.slips} active={flag === null} onClick={() => onFlag(null)} />
      {Object.entries(FLAG_LABEL).map(([key, label]) => (
        <FlagChip key={key} label={label} n={sheet.totals.flags[key] ?? 0} active={flag === key} onClick={() => onFlag(key)} />
      ))}
    </nav>
  )
}

function FlagChip({ label, n, active, onClick }: { label: string; n: number; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className="inline-flex min-h-9 items-center gap-2 rounded-pill border border-line bg-surface px-3 text-[13px] text-fg aria-pressed:border-fg aria-pressed:font-medium"
    >
      {label}
      <span className="tabular-nums text-muted">{formatNumber(n)}</span>
    </button>
  )
}

function SheetTable({ sheet, rows }: { sheet: PayrollSheet; rows: SheetRow[] }) {
  const [open, setOpen] = useState<string | null>(null)
  if (!rows.length) {
    return (
      <Panel label="Bảng lương">
        <Empty>Không có phiếu lương.</Empty>
      </Panel>
    )
  }
  const columns = 10
  return (
    <Panel label="Bảng lương">
      <table aria-label="Bảng lương" className={`${TABLE} min-w-[1100px]`}>
        <thead>
          <tr>
            <th rowSpan={2} className={`${TH} ${STICKY}`}>Nhân viên</th>
            <th rowSpan={2} className={`${TH} text-right`}>Công</th>
            <th rowSpan={2} className={`${TH} text-right`}>Phụ thuộc</th>
            <th rowSpan={2} className={`${TH} text-right`}>{GROUP_LABEL.income}</th>
            <th colSpan={DEDUCTIONS.length} className={`${TH} border-l border-divider text-center`}>Khấu trừ</th>
            <th rowSpan={2} className={`${TH} border-l border-divider text-right`}>Thực lĩnh</th>
            <th rowSpan={2} className={TH}>Cờ</th>
          </tr>
          <tr>
            {DEDUCTIONS.map((group, index) => (
              <th key={group} className={`${TH} text-right ${index === 0 ? 'border-l border-divider' : ''}`}>
                {GROUP_LABEL[group]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <Fragment key={row.slip}>
              <tr className="border-t border-divider">
                <td className={`${TD} ${STICKY}`}>
                  <button
                    type="button"
                    aria-expanded={open === row.slip}
                    onClick={() => setOpen(open === row.slip ? null : row.slip)}
                    className="text-left font-medium text-fg underline-offset-2 hover:underline"
                  >
                    {row.employee_name}
                  </button>
                  <div className="text-[12px] text-muted">
                    {row.employee}
                    {row.docstatus === 0 ? ' · Nháp' : ''}
                  </div>
                </td>
                <td className={`${TD} ${NUM}`}>{formatNumber(row.paid_days)}</td>
                <td className={`${TD} ${NUM}`}>{formatNumber(row.dependants)}</td>
                <td className={`${TD} ${NUM}`}>{formatVnd(row.sums.income)}</td>
                {DEDUCTIONS.map((group, index) => (
                  <td key={group} className={`${TD} ${NUM} ${index === 0 ? 'border-l border-divider' : ''}`}>
                    {formatVnd(row.sums[group])}
                  </td>
                ))}
                <td className={`${TD} ${NUM} border-l border-divider font-medium`}>{formatVnd(row.net)}</td>
                <td className={TD}>
                  <span className="flex flex-wrap gap-1">
                    {row.flags.map((flag) => (
                      <Badge key={flag} tone="attention">
                        {FLAG_LABEL[flag] ?? flag}
                      </Badge>
                    ))}
                  </span>
                </td>
              </tr>
              {open === row.slip ? (
                <tr className="bg-selected">
                  <td colSpan={columns - 1} className={TD}>
                    <Lines row={row} />
                  </td>
                </tr>
              ) : null}
            </Fragment>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t border-line font-medium">
            <td className={`${TD} ${STICKY}`}>{`Cộng: ${formatNumber(sheet.totals.slips)} phiếu`}</td>
            <td className={TD} />
            <td className={TD} />
            <td className={`${TD} ${NUM}`}>{formatVnd(sheet.totals.sums.income)}</td>
            {DEDUCTIONS.map((group, index) => (
              <td key={group} className={`${TD} ${NUM} ${index === 0 ? 'border-l border-divider' : ''}`}>
                {formatVnd(sheet.totals.sums[group])}
              </td>
            ))}
            <td className={`${TD} ${NUM} border-l border-divider`}>{formatVnd(sheet.totals.net)}</td>
            <td className={TD} />
          </tr>
        </tfoot>
      </table>
    </Panel>
  )
}

const LINE_GROUPS: SheetGroup[] = ['income', 'insurance', 'tax', 'other', 'taxable', 'employer']

/** The lines of one slip under their groups; the last two groups are memo lines, out of the totals. */
function Lines({ row }: { row: SheetRow }) {
  return (
    <div className="grid grid-cols-3 gap-4 mobile:grid-cols-1">
      {LINE_GROUPS.map((group) => {
        const lines = row.lines.filter((line) => line.group === group)
        return lines.length ? (
          <section key={group} aria-label={GROUP_LABEL[group]} className="min-w-0">
            <h3 className="m-0 mb-1 text-[12.5px] font-medium text-muted">{group === 'taxable' || group === 'employer' ? `${GROUP_LABEL[group]} (không cộng vào tổng)` : GROUP_LABEL[group]}</h3>
            <dl className="m-0 grid grid-cols-[1fr_auto] gap-x-3 text-[13px]">
              {lines.map((line) => (
                <Fragment key={line.abbr}>
                  <dt className="min-w-0 break-words">{line.label}</dt>
                  <dd className={`m-0 ${NUM}`}>{formatVnd(line.amount)}</dd>
                </Fragment>
              ))}
            </dl>
          </section>
        ) : null
      })}
    </div>
  )
}
