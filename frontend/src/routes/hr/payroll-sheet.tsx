import { Fragment, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Badge, Button, MOBILE_QUERY, PageHeader, QueryState, formatNumber, formatVnd, useMediaQuery } from '@vet/ui'
import { deskForm, monthInText, monthLabel, useHrPage, usePayrollMonths } from '../../lib/hr-api'
import { FLAG_LABEL, GROUP_LABEL, PAYRUN_PATH, netChangeText, usePayrollSheet } from '../../lib/payrun'
import type { PayrollSheet, PayrunRow, SheetGroup, SheetRow } from '../../types/payrun'
import { Empty, Panel, TABLE, TD, TH } from './table'

const NUM = 'whitespace-nowrap text-right tabular-nums'
const STICKY = 'sticky left-0 bg-surface'
/** Closer cells than the other tables, 16px kept at the edges: a window of 1400px shows all nine columns, the longest flag on one line. */
const SHEET = `${TABLE} [&_td]:px-2 [&_th]:px-2 [&_td:first-child]:pl-4 [&_th:first-child]:pl-4 [&_td:last-child]:pr-4`
/** The columns that add up to the deductions of a slip, then the net pay: the header groups of the sheet. */
const DEDUCTIONS: SheetGroup[] = ['insurance', 'tax', 'other']

/** "Bảng lương": the slips of a month with their line groups and totals. The server answers only the roles that read pay. */
export function HrPayrollSheet() {
  const months = usePayrollMonths()
  const [params, setParams] = useSearchParams()
  const month = params.get('month') ?? months.data?.rows[0]?.month ?? null
  const query = usePayrollSheet(month)
  // The flag is in the address, so a reload or Back keeps the filtered table.
  const flag = params.get('flag')
  const setFlag = (next: string | null) =>
    setParams(
      (previous) => {
        const merged = new URLSearchParams(previous)
        if (next === null) merged.delete('flag')
        else merged.set('flag', next)
        return merged
      },
      { replace: true },
    )
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Bảng lương" subtitle={month ? monthLabel(month) : undefined} />
      {months.data?.rows.length ? (
        <nav aria-label="Các tháng lương" className="flex flex-wrap gap-2">
          {months.data.rows.map((row) => (
            <Link
              key={row.name}
              to={`${PAYRUN_PATH.sheet}?month=${row.month}`}
              aria-current={row.month === month ? 'page' : undefined}
              className="inline-flex min-h-9 items-center mobile:min-h-11 rounded-pill border border-line px-3 text-[13px] text-fg no-underline aria-[current=page]:border-fg aria-[current=page]:font-medium"
            >
              {monthLabel(row.month)}
            </Link>
          ))}
        </nav>
      ) : null}
      {month ? (
        <QueryState query={query}>
          {(sheet) => (
            <>
              <Missing people={sheet.missing} />
              <Flags sheet={sheet} flag={flag} onFlag={setFlag} />
              <SheetTable month={sheet.month} rows={flag ? sheet.rows.filter((row) => row.flags.includes(flag)) : sheet.rows} onClear={flag ? () => setFlag(null) : null} />
            </>
          )}
        </QueryState>
      ) : (
        // No month to ask a sheet for until the months are read: their own failure shows, or that there is none.
        <QueryState query={months}>
          {() => (
            <Panel label="Bảng lương">
              <Empty>Chưa có tháng lương nào.</Empty>
              <div className="px-4 pb-4">
                <Button size="touch" asChild>
                  <Link to={PAYRUN_PATH.months}>Mở kỳ lương</Link>
                </Button>
              </div>
            </Panel>
          )}
        </QueryState>
      )}
    </div>
  )
}

/** Who had a slip the month before and has none now. The accounting payroll readers may not open a profile: they keep the names. */
function Missing({ people }: { people: PayrunRow[] }) {
  const hrPage = useHrPage()
  if (!people.length) return null
  const title = 'Có phiếu tháng trước, tháng này chưa có'
  return (
    <section aria-label={title} className="rounded-card border border-line bg-surface px-4 py-3">
      <h2 className="m-0 text-[14px] font-semibold">{`${title}: ${formatNumber(people.length)}`}</h2>
      <ul className="m-0 mt-1 flex list-none flex-wrap gap-x-5 p-0 text-[13.5px]">
        {people.map(({ id, name }) => (
          <li key={id} className="min-w-0 break-words">
            {hrPage ? (
              <a href={deskForm('employee', id)} className="inline-flex items-center text-fg underline underline-offset-2 mobile:min-h-11">
                {`${name} (${id})`}
              </a>
            ) : (
              `${name} (${id})`
            )}
          </li>
        ))}
      </ul>
    </section>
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
      className="inline-flex min-h-9 items-center gap-2 mobile:min-h-11 rounded-pill border border-line bg-surface px-3 text-[13px] text-fg aria-pressed:border-fg aria-pressed:font-medium"
    >
      {label}
      <span className="tabular-nums text-muted">{formatNumber(n)}</span>
    </button>
  )
}

/** The totals of the rows on show: a filtered table adds up only the slips it lists. */
function totalOf(rows: SheetRow[]) {
  const sum = (pick: (row: SheetRow) => number) => rows.reduce((n, row) => n + pick(row), 0)
  return {
    slips: rows.length,
    net: sum((row) => row.net),
    sums: Object.fromEntries((['income', ...DEDUCTIONS] as SheetGroup[]).map((group) => [group, sum((row) => row.sums[group])])) as Record<SheetGroup, number>,
  }
}

function SheetTable({ month, rows, onClear }: { month: string; rows: SheetRow[]; onClear: (() => void) | null }) {
  const [open, setOpen] = useState<string | null>(null)
  const phone = useMediaQuery(MOBILE_QUERY)
  const total = totalOf(rows)
  if (phone && rows.length) return <SheetCards rows={rows} total={total} />
  if (!rows.length) {
    return (
      <Panel label="Bảng lương">
        <Empty>{onClear ? 'Không có phiếu nào mang cờ này.' : `Chưa có phiếu lương của ${monthInText(month)}. Phiếu có sau bước “Lập phiếu lương” của kỳ lương.`}</Empty>
        {onClear ? (
          <div className="px-4 pb-4">
            <Button size="touch" onClick={onClear}>
              Xoá lọc
            </Button>
          </div>
        ) : (
          <div className="px-4 pb-4">
            <Button size="touch" asChild>
              <Link to={`${PAYRUN_PATH.months}?month=${month}`}>Mở kỳ lương</Link>
            </Button>
          </div>
        )}
      </Panel>
    )
  }
  return (
    <Panel label="Bảng lương">
      <table aria-label="Bảng lương" className={SHEET}>
        <thead>
          <tr>
            <th rowSpan={2} className={`${TH} ${STICKY}`}>Nhân viên</th>
            <th rowSpan={2} className={`${TH} text-right`}>Công</th>
            <th rowSpan={2} className={`${TH} text-right`}>Phụ thuộc</th>
            <th rowSpan={2} className={`${TH} text-right`}>{GROUP_LABEL.income}</th>
            <th colSpan={DEDUCTIONS.length} className={`${TH} border-l border-divider text-center`}>Khấu trừ</th>
            <th rowSpan={2} className={`${TH} border-l border-divider text-right`}>
              Thực lĩnh
              <span className="block font-normal">so với tháng trước</span>
            </th>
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
                <td className={`${TD} ${STICKY} min-w-44`}>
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
                <td className={`${TD} ${NUM} border-l border-divider font-medium`}>
                  {formatVnd(row.net)}
                  <div className="text-[12px] font-normal text-muted">{netChangeText(row)}</div>
                </td>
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
                  <td colSpan={9} className={TD}>
                    <Lines row={row} />
                  </td>
                </tr>
              ) : null}
            </Fragment>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t border-line font-medium">
            <td className={`${TD} ${STICKY}`}>{`Cộng: ${formatNumber(total.slips)} phiếu`}</td>
            <td className={TD} />
            <td className={TD} />
            <td className={`${TD} ${NUM}`}>{formatVnd(total.sums.income)}</td>
            {DEDUCTIONS.map((group, index) => (
              <td key={group} className={`${TD} ${NUM} ${index === 0 ? 'border-l border-divider' : ''}`}>
                {formatVnd(total.sums[group])}
              </td>
            ))}
            <td className={`${TD} ${NUM} border-l border-divider`}>{formatVnd(total.net)}</td>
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
      {row.previous_net === null ? null : <p className="col-span-full m-0 text-[13px]">{`Thực lĩnh tháng trước: ${formatVnd(row.previous_net)}`}</p>}
    </div>
  )
}

/** On a phone each slip is a card: income, deductions and net pay stay in view; the lines open under it. */
function SheetCards({ rows, total }: { rows: SheetRow[]; total: ReturnType<typeof totalOf> }) {
  return (
    <section aria-label="Bảng lương" className="flex flex-col gap-3">
      <ul className="m-0 flex list-none flex-col gap-3 p-0">
        {rows.map((row) => (
          <li key={row.slip} className="rounded-card border border-line bg-surface p-3">
            <div className="font-medium">{row.employee_name}</div>
            <div className="text-[12px] text-muted">
              {row.employee}
              {row.docstatus === 0 ? ' · Nháp' : ''}
              {` · Công ${formatNumber(row.paid_days)} · Phụ thuộc ${formatNumber(row.dependants)}`}
            </div>
            {row.flags.length ? (
              <span className="mt-2 flex flex-wrap gap-1">
                {row.flags.map((flag) => (
                  <Badge key={flag} tone="attention">
                    {FLAG_LABEL[flag] ?? flag}
                  </Badge>
                ))}
              </span>
            ) : null}
            <dl className="m-0 mt-2 grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 text-[13.5px]">
              <dt>{GROUP_LABEL.income}</dt>
              <dd className={`m-0 ${NUM}`}>{formatVnd(row.sums.income)}</dd>
              {DEDUCTIONS.map((group) => (
                <Fragment key={group}>
                  <dt>{GROUP_LABEL[group]}</dt>
                  <dd className={`m-0 ${NUM}`}>{formatVnd(row.sums[group])}</dd>
                </Fragment>
              ))}
              <dt className="font-medium">Thực lĩnh</dt>
              <dd className={`m-0 ${NUM} font-medium`}>{formatVnd(row.net)}</dd>
              {row.net_change === null ? null : (
                <>
                  <dt>So với tháng trước</dt>
                  <dd className={`m-0 ${NUM}`}>{netChangeText(row)}</dd>
                </>
              )}
            </dl>
            <details className="mt-2">
              <summary className="cursor-pointer text-[13px] text-fg-2 mobile:py-3">{`Các khoản của ${row.employee_name}`}</summary>
              <Lines row={row} />
            </details>
          </li>
        ))}
      </ul>
      <p className="m-0 text-[13.5px] font-medium">
        {`Cộng: ${formatNumber(total.slips)} phiếu, thực lĩnh `}
        <span className="whitespace-nowrap">{formatVnd(total.net)}</span>
      </p>
    </section>
  )
}
