import { Link, useSearchParams } from 'react-router-dom'
import { Badge, QueryState, formatNumber } from '@vet/ui'
import { HR_PATH, monthInText, monthLabel, useMyDays, useMyWorkdays } from '../../lib/hr-api'
import type { MyWorkdayMonth, WorkdayMonth } from '../../types/hr'
import { ConfirmBar } from './confirm-bar'
import { DayCalendar } from './day-calendar'
import { DayRows } from './day-table'
import { PeriodFilter, dayOf, periodOf, withPeriod } from './period-filter'
import { PortalHead } from './portal-head'
import { Empty, Panel } from './table'

const PILL =
  'inline-flex min-h-11 items-center rounded-pill border border-line bg-surface px-4 text-[13px] text-fg aria-pressed:border-fg aria-pressed:font-medium'

const ASK_HR = 'Nếu bạn nghĩ dữ liệu bị thiếu, báo HR kèm tháng cần kiểm tra.'

/** "Công của tôi": the total of one month over its days, as a calendar or as a list, or the totals of every month of a year. */
export function HrMyDays() {
  const [params, setParams] = useSearchParams()
  const period = periodOf(params)
  const day = dayOf(params)
  // A link to one day needs no month of its own.
  const month = period.month ?? (period.year ? null : (day?.slice(0, 7) ?? null))
  const year = month?.slice(0, 4) ?? period.year
  const query = useMyDays(month)
  const set = (name: 'day' | 'short' | 'view', value: string | null) =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous)
        if (value) next.set(name, value)
        else next.delete(name)
        // A link to one day names no month: the screen stays in it once the day is closed.
        if (month) next.set('month', month)
        return next
      },
      { replace: true },
    )
  const setPeriod = (nextYear: string, nextMonth: string) =>
    setParams(
      (previous) => {
        const next = withPeriod(previous, nextYear, nextMonth)
        next.delete('day')
        return next
      },
      { replace: true },
    )
  return (
    <div className="flex min-w-0 flex-col gap-4 mobile:gap-3">
      <PortalHead
        title="Công của tôi"
        filter={
          query.data?.employee ? (
            <PeriodFilter
              year={year ?? query.data.month.slice(0, 4)}
              month={month ?? (year ? null : query.data.month)}
              years={query.data.months.map((listed) => listed.slice(0, 4))}
              onChange={setPeriod}
            />
          ) : null
        }
      />
      <QueryState query={query}>
        {(data) =>
          data.employee ? (
            year && !month ? <Year year={year} /> : (
              <Month
                data={data}
                reload={query.reload}
                day={day}
                onDay={(date) => set('day', date)}
                shortOnly={params.get('short') === '1'}
                onShortOnly={(only) => set('short', only ? '1' : null)}
                list={params.get('view') === 'list'}
                onList={(list) => set('view', list ? 'list' : null)}
              />
            )
          ) : (
            <Panel label="Công của tôi">
              <Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên. Báo HR để gắn tài khoản trước khi xem công.</Empty>
            </Panel>
          )
        }
      </QueryState>
    </div>
  )
}

/** The totals of each month of `year`, each opening its days. */
function Year({ year }: { year: string }) {
  const query = useMyWorkdays(year)
  return (
    <QueryState query={query}>
      {(data) =>
        data.rows.length ? (
          <ul aria-label={`Công từng tháng năm ${year}`} className="m-0 flex list-none flex-col gap-3 p-0">
            {data.rows.map((row) => (
              <YearRow key={row.month} row={row} />
            ))}
          </ul>
        ) : (
          <Panel label={`Công năm ${year}`}>
            <Empty>{`ERP chưa có công năm ${year} của bạn. ${ASK_HR}`}</Empty>
          </Panel>
        )
      }
    </QueryState>
  )
}

function YearRow({ row }: { row: WorkdayMonth }) {
  return (
    <li className="min-w-0">
      <Link
        to={`${HR_PATH.myDays}?month=${row.month}`}
        className="flex flex-col gap-1 rounded-card border border-line bg-surface px-4 py-3 text-fg no-underline hover:bg-selected"
      >
        <span className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <span className="text-[14px] font-medium">{monthLabel(row.month)}</span>
          <strong className="text-[16px] font-semibold tabular-nums">{`${formatNumber(row.month_total)} công`}</strong>
        </span>
        <span className="text-[12.5px] text-muted">
          {`Công chấm ${formatNumber(row.punch_total)} · Công theo ngày ${formatNumber(row.day_total)} · Công lễ ${formatNumber(row.holiday_credit)}`}
        </span>
        {row.locked ? (
          <span>
            <Badge tone="neutral">Đã chốt</Badge>
          </span>
        ) : null}
        {row.blocked ? <span className="text-[13px] text-warn">{`Đang chờ vì còn ${row.unverified_checkins} lần chấm công chưa xác thực. Báo HR để xác thực.`}</span> : null}
      </Link>
    </li>
  )
}

function Month({
  data,
  reload,
  day,
  onDay,
  shortOnly,
  onShortOnly,
  list,
  onList,
}: {
  data: MyWorkdayMonth
  reload: () => void
  day: string | null
  onDay: (date: string | null) => void
  shortOnly: boolean
  onShortOnly: (only: boolean) => void
  list: boolean
  onList: (list: boolean) => void
}) {
  if (!data.found || !data.totals)
    return (
      <Panel label={monthLabel(data.month)}>
        <Empty>{`ERP chưa có công của ${monthInText(data.month)}. Công được tính mỗi đêm từ các lần chấm công và đơn đã duyệt. ${ASK_HR}`}</Empty>
      </Panel>
    )
  const totals = data.totals
  const short = data.days.filter((row) => row.short)
  const rows = shortOnly ? short : data.days
  const label = `Công từng ngày ${monthInText(data.month)}`
  const total = (
    <section aria-label={`Tổng ${monthInText(data.month)}`} className="flex flex-col gap-2 rounded-card border border-line bg-surface px-4 py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="m-0 flex items-center gap-2 text-[14px] font-medium">
          {monthLabel(data.month)}
          <Badge tone={totals.locked ? 'neutral' : 'info'}>{totals.locked ? 'Đã chốt' : 'Chưa chốt'}</Badge>
        </h2>
        <strong className="text-[20px] font-semibold tabular-nums">{`${formatNumber(totals.month_total)} công`}</strong>
      </div>
      <p className="m-0 text-[12.5px] text-muted">
        {`Công chấm ${formatNumber(totals.punch_total)} · Công theo ngày ${formatNumber(totals.day_total)} · Công lễ ${formatNumber(totals.holiday_credit)}`}
      </p>
      {data.lark_total !== null ? <p className="m-0 text-[13px]">{`Lark ghi tháng này: ${formatNumber(data.lark_total)} công`}</p> : null}
      {data.confirm ? <ConfirmBar key={data.month} kind="workday" month={data.month} state={data.confirm} reload={reload} /> : null}
      {totals.blocked ? (
        <p className="m-0 text-[13px] text-warn">{`Tháng này đang chờ vì còn ${totals.unverified_checkins} lần chấm công chưa xác thực. Báo HR để xác thực.`}</p>
      ) : null}
    </section>
  )
  return (
    <>
      <div className="flex flex-wrap gap-2">
        {data.days.length ? (
          <button type="button" aria-pressed={list} onClick={() => onList(!list)} className={PILL}>
            Xem dạng bảng
          </button>
        ) : null}
        {short.length || shortOnly ? (
          <button type="button" aria-pressed={shortOnly} onClick={() => onShortOnly(!shortOnly)} className={PILL}>
            {`Chưa đủ công (${formatNumber(short.length)})`}
          </button>
        ) : null}
      </div>
      {rows.length && !list && !shortOnly ? (
        <DayCalendar month={data.month} days={rows} label={label} open={day} onOpen={onDay} total={total} />
      ) : (
        <>
          {total}
          <Panel label={label}>
            {rows.length ? (
              <DayRows days={rows} label={label} open={day} onOpen={onDay} />
            ) : shortOnly ? (
              <Empty>Không có ngày nào chưa đủ công.</Empty>
            ) : (
              <Empty>{`Tháng này chỉ có tổng công, không có chi tiết từng ngày. ${ASK_HR}`}</Empty>
            )}
          </Panel>
        </>
      )}
    </>
  )
}
