import { useSearchParams } from 'react-router-dom'
import { Badge, Field, PageHeader, QueryState, Select, formatNumber } from '@vet/ui'
import { monthInText, monthLabel, useMyDays } from '../../lib/hr-api'
import type { MyWorkdayMonth } from '../../types/hr'
import { ConfirmBar } from './confirm-bar'
import { DayRows } from './day-table'
import { Empty, Panel } from './table'

const ASK_HR = 'Nếu bạn nghĩ dữ liệu bị thiếu, báo HR kèm tháng cần kiểm tra.'

/** "Công của tôi": the day rows and the total of one month, any month the person has a record of. */
export function HrMyDays() {
  const [params, setParams] = useSearchParams()
  const asked = /^\d{4}-(0[1-9]|1[0-2])$/.test(params.get('month') ?? '') ? params.get('month') : null
  const query = useMyDays(asked)
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader title="Công của tôi" />
      <QueryState query={query}>
        {(data) =>
          data.employee ? (
            <>
              <Field label="Tháng">
                <Select value={data.month} onChange={(event) => setParams({ month: event.target.value }, { replace: true })}>
                  {monthOptions(data).map((month) => (
                    <option key={month} value={month}>
                      {monthLabel(month)}
                    </option>
                  ))}
                </Select>
              </Field>
              <Month data={data} reload={query.reload} />
            </>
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

/** The months with a record, and the month on screen when it has none (this month before its first night's calculation). */
function monthOptions(data: MyWorkdayMonth): string[] {
  return data.months.includes(data.month) ? data.months : [data.month, ...data.months].sort().reverse()
}

function Month({ data, reload }: { data: MyWorkdayMonth; reload: () => void }) {
  if (!data.found || !data.totals)
    return (
      <Panel label={monthLabel(data.month)}>
        <Empty>{`ERP chưa có công của ${monthInText(data.month)}. Công được tính mỗi đêm từ các lần chấm công và đơn đã duyệt. ${ASK_HR}`}</Empty>
      </Panel>
    )
  const totals = data.totals
  return (
    <>
      <section aria-label={`Tổng ${monthInText(data.month)}`} className="flex flex-col gap-2 rounded-card border border-line bg-surface px-4 py-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 className="m-0 text-[14px] font-medium">{monthLabel(data.month)}</h2>
          <strong className="text-[20px] font-semibold tabular-nums">{`${formatNumber(totals.month_total)} công`}</strong>
        </div>
        <p className="m-0 text-[12.5px] text-muted">
          {`Công chấm ${formatNumber(totals.punch_total)} · Công theo ngày ${formatNumber(totals.day_total)} · Công lễ ${formatNumber(totals.holiday_credit)}`}
        </p>
        {data.lark_total !== null ? <p className="m-0 text-[13px]">{`Lark ghi tháng này: ${formatNumber(data.lark_total)} công`}</p> : null}
        <span className="self-start">
          <Badge tone={totals.locked ? 'neutral' : 'info'}>{totals.locked ? 'Đã chốt' : 'Chưa chốt, công còn có thể đổi'}</Badge>
        </span>
        {data.confirm ? <ConfirmBar key={data.month} kind="workday" month={data.month} state={data.confirm} reload={reload} /> : null}
        {totals.blocked ? (
          <p className="m-0 text-[13px] text-warn">{`Tháng này đang chờ vì còn ${totals.unverified_checkins} lần chấm công chưa xác thực. Báo HR để xác thực.`}</p>
        ) : null}
      </section>
      <Panel label={`Công từng ngày ${monthInText(data.month)}`}>
        {data.days.length ? (
          <DayRows days={data.days} label={`Công từng ngày ${monthInText(data.month)}`} />
        ) : (
          <Empty>{`Tháng này chỉ có tổng công, không có chi tiết từng ngày. ${ASK_HR}`}</Empty>
        )}
      </Panel>
    </>
  )
}
