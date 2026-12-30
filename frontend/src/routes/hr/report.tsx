import { useState, type CSSProperties, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Badge, Button, Field, PageHeader, QueryState, SERIES_FILL, Select, cn, formatNumber, percentOf, share, todayInVietnam } from '@vet/ui'
import { ATTENDANCE_PATH, askedMonth, monthOptions } from '../../lib/attendance-api'
import { moveMonth } from '../../lib/calendar'
import { PRIVATE_LABEL, REQUEST_STATUS_LABEL, monthInText, monthLabel, useHrOps } from '../../lib/hr-api'
import { FIGURES, FIGURE_LABEL, TRAITS, TRAIT_LABEL, changeText, figureText, useHrReport, valueLabel } from '../../lib/hr-report'
import type { HrMonthReport, ReportCount, ReportDepartment, ReportFigure, ReportFigures, ReportMonth, ReportRequests, ReportTrait } from '../../types/hr-report'
import { Empty, Panel, SCREEN, TABLE, TD, TH } from './table'

const NUM = 'whitespace-nowrap text-right tabular-nums'
const TITLE = 'm-0 text-[15px] font-semibold'
const SHEET = `${TABLE} [&_td]:px-2 [&_th]:px-2 [&_th:first-child]:pl-4 [&_td:last-child]:pr-4 [&_th:last-child]:pr-4`

/** "Báo cáo": a month of the whole company beside the months before it, then its departments, its requests and its staff. */
export function HrReport() {
  const [params, setParams] = useSearchParams()
  // Without a month in the address: the last one that is over, as the figures of a running month are not whole.
  const month = askedMonth(params.get('month'), moveMonth(todayInVietnam().slice(0, 7), -1))
  const query = useHrReport(month)
  return (
    <div className={SCREEN}>
      <PageHeader title="Báo cáo" />
      <Field label="Tháng" className="w-[200px] mobile:w-full">
        <Select value={month} onChange={(event) => setParams({ month: event.target.value }, { replace: true })}>
          {monthOptions(month).map((value) => (
            <option key={value} value={value}>
              {monthLabel(value)}
            </option>
          ))}
        </Select>
      </Field>
      {/* The month before stays, dimmed, while another one loads. */}
      <QueryState query={{ ...query, loading: query.loading && !query.data }}>
        {({ months, departments, requests, structure }) => {
          const chosen = months.at(-1)!
          return (
            <div aria-busy={query.loading} className={cn('flex min-w-0 flex-col gap-4 transition-opacity duration-150 motion-reduce:transition-none', query.loading && 'opacity-60')}>
              <Headline chosen={chosen} before={months.at(-2)!} />
              <Months months={months} chosen={chosen} />
              <Departments departments={departments} company={chosen} />
              <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] items-start gap-4 mid:grid-cols-1">
                <Requests requests={requests} month={chosen.month} />
                <Structure structure={structure} people={chosen.people} />
              </div>
            </div>
          )
        }}
      </QueryState>
    </div>
  )
}

const HEADLINE: [ReportFigure, string][] = [
  ['people', 'Nhân sự cuối tháng'],
  ['paid_days', 'Tổng ngày công'],
  ['late', FIGURE_LABEL.late],
  ['forgot_out', FIGURE_LABEL.forgot_out],
  ['leave_days', FIGURE_LABEL.leave_days],
]

/** Why the month has a dash, when it has one. */
function unknownText({ month, paid_days, late }: ReportMonth): string | null {
  if (paid_days === null) return `Chưa có đủ bảng công của ${monthInText(month)}.`
  if (late === null) return `Bảng công ${monthInText(month)} lấy từ Lark, chỉ có tổng ngày công nên không đếm được đi trễ, về sớm và quên chấm ra.`
  return null
}

function Headline({ chosen, before }: { chosen: ReportMonth; before: ReportMonth }) {
  const unknown = unknownText(chosen)
  return (
    <Panel label="Số liệu của tháng">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
        <h2 className={TITLE}>{chosen.running ? monthLabel(chosen.month) : `${monthLabel(chosen.month)} so với ${monthInText(before.month)}`}</h2>
        {chosen.running ? <Badge tone="neutral">Chưa hết tháng</Badge> : null}
      </div>
      <dl className="m-0 flex flex-wrap gap-px border-t border-divider bg-divider">
        {HEADLINE.map(([figure, label]) => {
          // Part of a month beside a whole one would read as a fall.
          const change = chosen.running ? null : changeText(chosen[figure], before[figure])
          return (
            <div key={figure} className="min-w-0 flex-[1_1_150px] bg-surface px-4 py-3 mobile:first:basis-full">
              <dt className="text-[12.5px] text-muted">{label}</dt>
              <dd className="m-0 font-semibold leading-tight tabular-nums" style={{ fontSize: 'var(--vet-text-kpi)' }}>
                {figureText(figure, chosen[figure])}
              </dd>
              {change ? <dd className="m-0 text-[13px]">{change}</dd> : null}
              {figure === 'people' ? (
                <dd className="m-0 text-[13px] text-muted">{`Vào làm ${figureText('joined', chosen.joined)}, nghỉ việc ${figureText('left', chosen.left)}`}</dd>
              ) : null}
            </div>
          )
        })}
      </dl>
      {unknown ? <p className="m-0 border-t border-divider px-4 py-3 text-[13px] text-muted">{unknown}</p> : null}
    </Panel>
  )
}

/** "11/2026" */
const shortMonth = (month: string): string => `${month.slice(5)}/${month.slice(0, 4)}`

/** The figures of the chart, each with what its number counts. */
const CHART = {
  people: 'Số người đang làm vào cuối tháng.',
  paid_days: 'Số ngày công, cộng của mọi người.',
  late: 'Số ngày có đi trễ, cộng của mọi người.',
  forgot_out: 'Số ngày quên chấm ra, cộng của mọi người.',
  leave_days: 'Số ngày nghỉ đã duyệt, cộng của mọi người.',
  overtime_hours: 'Số giờ tăng ca đã duyệt, cộng của mọi người.',
} as const
type ChartFigure = keyof typeof CHART
const CHART_FIGURES = Object.keys(CHART) as ChartFigure[]

/** One figure of the 12 months as bars, each opening its month, and all of them as a table. */
function Months({ months, chosen }: { months: ReportMonth[]; chosen: ReportMonth }) {
  const [figure, setFigure] = useState<ChartFigure>('people')
  const [table, setTable] = useState(false)
  const most = Math.max(...months.map((row) => row[figure] ?? 0))
  return (
    <Panel label="12 tháng gần đây">
      <div className="flex flex-wrap items-center justify-between gap-x-4 px-4 pt-2">
        <h2 className={TITLE}>12 tháng gần đây</h2>
        <Button size="touch" variant="ghost" aria-expanded={table} onClick={() => setTable(!table)}>
          {table ? 'Ẩn bảng' : 'Xem bảng'}
        </Button>
      </div>
      <div role="group" aria-label="Chọn số liệu" className="flex flex-wrap gap-2 px-4 py-2">
        {CHART_FIGURES.map((key) => (
          <button
            key={key}
            type="button"
            aria-pressed={key === figure}
            onClick={() => setFigure(key)}
            className="inline-flex min-h-9 items-center rounded-pill border border-line bg-surface px-3 text-[13px] text-fg hover:bg-selected aria-pressed:border-fg aria-pressed:bg-selected aria-pressed:font-medium mobile:min-h-11"
          >
            {FIGURE_LABEL[key]}
          </button>
        ))}
      </div>
      <p className="m-0 px-4 pb-2 text-[13px] text-muted">{CHART[figure]}</p>
      <div className="overflow-x-auto px-4 pt-1 pb-3">
        <ol aria-label={`${FIGURE_LABEL[figure]} theo tháng`} className="m-0 flex min-w-[640px] list-none gap-1 p-0 mobile:min-w-0 mobile:flex-col mobile:gap-0">
          {months.map((row) => (
            <Bar key={row.month} row={row} figure={figure} most={most} chosen={row === chosen} />
          ))}
        </ol>
      </div>
      {table ? (
        <FigureTable
          label="Số liệu 12 tháng"
          head="Tháng"
          rows={months.map((row) => ({ key: row.month, name: row.running ? `${shortMonth(row.month)} (chưa hết tháng)` : shortMonth(row.month), figures: row }))}
        />
      ) : null}
    </Panel>
  )
}

/** A month of the chart: a column with its value on top, on a phone a row. A month still running is an empty bar. */
function Bar({ row, figure, most, chosen }: { row: ReportMonth; figure: ReportFigure; most: number; chosen: boolean }) {
  const value = row[figure]
  const text = figureText(figure, value)
  return (
    <li className="min-w-0 flex-1">
      <Link
        to={`?month=${row.month}`}
        aria-current={chosen ? 'true' : undefined}
        aria-label={`${monthLabel(row.month)}${row.running ? ', chưa hết tháng' : ''}: ${value === null ? 'chưa có số liệu' : text}`}
        className={cn(
          'flex flex-col-reverse items-center gap-1 rounded-control border border-transparent px-1 py-1.5 text-[13px] text-fg no-underline tabular-nums hover:bg-selected mobile:min-h-11 mobile:flex-row mobile:gap-3 mobile:px-2',
          chosen && 'border-fg font-semibold',
        )}
      >
        <span className="text-center text-[12.5px] mobile:w-16 mobile:shrink-0 mobile:text-left">
          {shortMonth(row.month)}
          {row.running ? <span className="block text-muted">chưa hết</span> : null}
        </span>
        <span className="flex h-36 w-full items-end justify-center mobile:h-3 mobile:min-w-0 mobile:flex-1 mobile:justify-start">
          {value ? (
            <span
              style={{ '--share': share(value, most, 1) } as CSSProperties}
              className={cn(
                'h-(--share) w-full max-w-9 rounded-t-[4px] mobile:h-full mobile:w-(--share) mobile:max-w-none mobile:rounded-t-none mobile:rounded-r-[4px]',
                row.running ? 'border border-series-1' : SERIES_FILL[1],
                // The other months step back, so the chosen one is found at a glance.
                !chosen && 'opacity-50',
              )}
            />
          ) : null}
        </span>
        <span className="mobile:w-16 mobile:shrink-0 mobile:text-right">{text}</span>
      </Link>
    </li>
  )
}

const FIRST = 'sticky left-0 min-w-36 bg-surface text-left'

/** The nine figures of each row; the first column stays while the others scroll inside the card. */
function FigureTable({ label, head, rows, total }: { label: string; head: string; rows: { key: string; name: ReactNode; figures: ReportFigures }[]; total?: ReportFigures }) {
  const cells = (figures: ReportFigures) =>
    FIGURES.map((figure) => (
      <td key={figure} className={cn(TD, NUM)}>
        {figureText(figure, figures[figure])}
      </td>
    ))
  return (
    <div className="overflow-x-auto">
      <p className="sticky left-0 m-0 hidden px-4 pb-2 text-[12.5px] text-muted mobile:block">Vuốt ngang để xem thêm cột.</p>
      <table aria-label={label} className={SHEET}>
        <thead>
          <tr className="border-t border-divider">
            <th scope="col" className={cn(TH, FIRST)}>
              {head}
            </th>
            {FIGURES.map((figure) => (
              <th key={figure} scope="col" className={cn(TH, NUM)}>
                {FIGURE_LABEL[figure]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ key, name, figures }) => (
            <tr key={key} className="border-t border-divider">
              <th scope="row" className={cn(TD, FIRST, 'font-normal')}>
                {name}
              </th>
              {cells(figures)}
            </tr>
          ))}
        </tbody>
        {total ? (
          <tfoot>
            <tr className="border-t border-line font-medium">
              <th scope="row" className={cn(TD, FIRST, 'font-medium')}>
                Toàn công ty
              </th>
              {cells(total)}
            </tr>
          </tfoot>
        ) : null}
      </table>
    </div>
  )
}

function Departments({ departments, company }: { departments: ReportDepartment[]; company: ReportMonth }) {
  // The board tells the departments apart for HR only: for another reader its filter leaves nobody.
  const hr = useHrOps()
  const name = (department: string | null): ReactNode => {
    if (department === null) return 'Chưa có phòng ban'
    if (!hr) return department
    return (
      <Link
        to={`${ATTENDANCE_PATH}?${new URLSearchParams({ month: company.month, department })}`}
        className="font-medium text-fg underline-offset-2 hover:underline mobile:-my-2.5 mobile:inline-block mobile:py-3"
      >
        {department}
      </Link>
    )
  }
  return (
    <Panel label="Theo phòng ban">
      <h2 className={cn(TITLE, 'px-4 py-3')}>
        Theo phòng ban <span className="text-[13px] font-normal text-muted">phòng hiện nay</span>
      </h2>
      {departments.length ? (
        <FigureTable label="Theo phòng ban" head="Phòng ban" rows={departments.map((row) => ({ key: row.department ?? '', name: name(row.department), figures: row }))} total={company} />
      ) : (
        <Empty>{`Không có số liệu của ${monthInText(company.month)}.`}</Empty>
      )}
    </Panel>
  )
}

const STATUSES = [
  ['approved', 'Approved'],
  ['pending', 'Pending'],
  ['rejected', 'Rejected'],
] as const

function Requests({ requests, month }: { requests: ReportRequests[]; month: string }) {
  const hr = useHrOps()
  return (
    <Panel label="Đơn từ theo loại">
      <h2 className={cn(TITLE, 'px-4 py-3')}>
        Đơn từ theo loại <span className="text-[13px] font-normal text-muted">bắt đầu trong tháng</span>
      </h2>
      {requests.length ? (
        <table aria-label="Đơn từ theo loại" className={SHEET}>
          <thead>
            <tr className="border-t border-divider">
              <th scope="col" className={TH}>
                Loại đơn
              </th>
              {STATUSES.map(([key, status]) => (
                <th key={key} scope="col" className={cn(TH, NUM)}>
                  {REQUEST_STATUS_LABEL[status]}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {requests.map((row) => (
              <tr key={row.request_type} className="border-t border-divider">
                <th scope="row" className={cn(TD, 'text-left font-normal')}>
                  {row.request_type}
                </th>
                {STATUSES.map(([key]) => (
                  <td key={key} className={cn(TD, NUM)}>
                    {formatNumber(row[key])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty>{`ERP không có đơn nào bắt đầu trong ${monthInText(month)}.`}</Empty>
      )}
      {hr ? null : <Empty>{`Bạn không có quyền xem: ${PRIVATE_LABEL}, Tạm hoãn Hợp đồng lao động.`}</Empty>}
    </Panel>
  )
}

function Structure({ structure, people }: { structure: HrMonthReport['structure']; people: number | null }) {
  const unread = TRAITS.filter((trait) => structure[trait] === null)
  return (
    <Panel label="Cơ cấu nhân sự">
      <h2 className={cn(TITLE, 'px-4 py-3')}>
        Cơ cấu nhân sự <span className="text-[13px] font-normal text-muted">cuối tháng</span>
      </h2>
      {people ? (
        <div className="grid grid-cols-2 gap-x-6 gap-y-4 px-4 pb-4 mobile:grid-cols-1">
          {TRAITS.map((trait) => {
            const lines = structure[trait]
            return lines ? <Trait key={trait} trait={trait} lines={lines} people={people} /> : null
          })}
        </div>
      ) : (
        <Empty>Cuối tháng không có ai đang làm.</Empty>
      )}
      {unread.length ? <Empty>{`Bạn không có quyền xem: ${unread.map((trait) => TRAIT_LABEL[trait]).join(', ')}.`}</Empty> : null}
    </Panel>
  )
}

function Trait({ trait, lines, people }: { trait: ReportTrait; lines: ReportCount[]; people: number }) {
  return (
    <div className="min-w-0">
      <h3 className="m-0 pb-1 text-[12.5px] font-medium text-muted">{TRAIT_LABEL[trait]}</h3>
      <ul aria-label={TRAIT_LABEL[trait]} className="m-0 flex list-none flex-col gap-1.5 p-0 text-[13.5px]">
        {lines.map(({ value, count }) => (
          <li key={value ?? ''} className="grid grid-cols-[7.5rem_minmax(0,1fr)_2rem_2.5rem] items-center gap-x-2">
            <span className={cn('min-w-0 [overflow-wrap:anywhere]', value === null && 'text-muted')}>{valueLabel(trait, value)}</span>
            <span aria-hidden className="h-2">
              <span className={cn('block h-full rounded-r-[4px]', SERIES_FILL[1])} style={{ width: share(count, people, 1) }} />
            </span>
            <span className={NUM}>{formatNumber(count)}</span>
            <span className={cn(NUM, 'text-muted')}>{percentOf(count, people)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
