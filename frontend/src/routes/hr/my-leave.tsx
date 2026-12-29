import { Link, useSearchParams } from 'react-router-dom'
import { Button, Field, SERIES_FILL, Select, QueryState, cn, formatDate, formatNumber, todayInVietnam } from '@vet/ui'
import { newLeavePath, useMyLeave } from '../../lib/hr-api'
import type { LeaveBalance, MyLeave, MyLeaveBalance, MyLeaveEntry } from '../../types/hr'
import { periodOf } from './period-filter'
import { PortalHead } from './portal-head'
import { Empty, Panel } from './table'

const KIND_LABEL: Record<MyLeaveEntry['kind'], string> = {
  allocation: 'Cấp phép năm',
  carry: 'Phép tồn từ năm trước',
  leave: 'Nghỉ phép',
  expired: 'Phép tồn hết hạn (thanh lý trong lương tháng 3)',
  closed: 'Khép sổ phép cuối năm',
  used: 'Trừ phép (tính vào Đã dùng)',
  adjustment: 'Điều chỉnh',
}

const days = (value: number): string => `${formatNumber(value)} ngày`

/** "Phép năm": the balance of the year broken down, the balance of each other leave type, and the ledger of the year. */
export function HrMyLeave() {
  const [params, setParams] = useSearchParams()
  const { year } = periodOf(params)
  const query = useMyLeave(year)
  const { data: shown } = query
  return (
    <div className="flex min-w-0 flex-col gap-4 mobile:gap-3">
      <PortalHead
        title="Phép năm"
        filter={
          shown?.employee && shown.years.length > 1 ? (
            <Field label="Năm" className="w-[160px] mobile:w-auto mobile:min-w-0 mobile:flex-1">
              <Select value={String(shown.year)} onChange={(event) => setParams({ year: event.target.value }, { replace: true })}>
                {shown.years.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null
        }
        action={
          // it stands while the balance loads, so the balance does not move down when it comes
          (shown?.employee ?? true) ? (
            <Button variant="primary" size="touch" asChild>
              <Link to={newLeavePath}>Xin nghỉ phép</Link>
            </Button>
          ) : null
        }
      />
      <QueryState query={query}>{(data) => <Leave data={data} />}</QueryState>
    </div>
  )
}

function Leave({ data }: { data: MyLeave }) {
  if (!data.employee)
    return (
      <Panel label="Phép năm">
        <Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên. Báo HR để gắn tài khoản trước khi xem phép.</Empty>
      </Panel>
    )
  if (!data.balance)
    return (
      <>
        <Panel label="Phép năm">
          <Empty>
            {`${data.year}-01` >= todayInVietnam().slice(0, 7)
              ? `Phép năm ${data.year} mở sau khi trả xong lương tháng 12/${data.year - 1}. Trong lúc chờ, bạn vẫn nộp đơn nghỉ như thường.`
              : `Bạn chưa có phép năm ${data.year}. Người hưởng phép năm được tự cộng 1 ngày mỗi tháng sau khi có hợp đồng chính thức, ngay khi tháng đó đủ 14 công hoặc khi hết tháng. Hết tháng sau mà vẫn chưa có thì báo HR xem lại hồ sơ.`}
          </Empty>
        </Panel>
        <OtherLeave balances={data.others} />
      </>
    )
  return (
    <div className="grid grid-cols-2 items-start gap-4 mobile:grid-cols-1">
      <Balance balance={data.balance} />
      <div className="flex min-w-0 flex-col gap-4">
        <OtherLeave balances={data.others} />
        <section aria-label="Sổ phép" className="flex min-w-0 flex-col gap-2">
          <h2 className="m-0 text-[14px] font-medium">Sổ phép</h2>
          <Panel label="Sổ phép">
            {data.ledger.length ? (
              <ul aria-label="Sổ phép" className="m-0 list-none p-0">
                {data.ledger.map((entry, index) => (
                  <li
                    key={`${entry.kind}-${entry.from}-${index}`}
                    className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 border-t border-divider px-4 py-3 first:border-t-0"
                  >
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className="text-[13.5px] font-medium">{KIND_LABEL[entry.kind]}</span>
                      <span className="text-[12.5px] text-muted">
                        {entry.to !== entry.from ? `${formatDate(entry.from)} – ${formatDate(entry.to)}` : formatDate(entry.from)}
                      </span>
                    </span>
                    <span className="text-[13.5px] font-medium tabular-nums">{`${entry.days > 0 ? '+' : ''}${formatNumber(entry.days)}`}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>{`Năm ${data.year} chưa có dòng nào trong sổ phép.`}</Empty>
            )}
          </Panel>
        </section>
      </div>
    </div>
  )
}

function OtherLeave({ balances }: { balances: LeaveBalance[] }) {
  if (!balances.length) return null
  return (
    <section aria-label="Loại phép khác" className="flex min-w-0 flex-col gap-2">
      <h2 className="m-0 text-[14px] font-medium">Loại phép khác</h2>
      <Panel label="Loại phép khác">
        <ul aria-label="Loại phép khác" className="m-0 list-none p-0">
          {balances.map((balance) => (
            <li key={balance.leave_type} className="flex flex-col gap-0.5 border-t border-divider px-4 py-3 first:border-t-0">
              <span className="flex flex-wrap items-baseline justify-between gap-x-4 text-[13.5px]">
                <span className="font-medium">{balance.leave_type}</span>
                <span className="tabular-nums">{`Còn ${formatNumber(balance.remaining)} / ${days(balance.total)}`}</span>
              </span>
              <span className="text-[12.5px] text-muted">{`Đã dùng ${days(balance.taken)} · Chờ duyệt ${days(balance.pending)}`}</span>
            </li>
          ))}
        </ul>
      </Panel>
    </section>
  )
}

/** What is left first, then the year as one bar (used, waiting, left), then where the days came from. */
function Balance({ balance }: { balance: MyLeaveBalance }) {
  const parts = [
    { label: 'Đã dùng', value: balance.used, fill: SERIES_FILL[1] },
    { label: 'Đang chờ duyệt', value: balance.pending, fill: 'bg-warn-dot' },
  ]
  const left = balance.left ?? 0 // the days that wait for a decision are still in it
  const rows: [string, string, string?][] = [
    ['Tổng được cấp', days(balance.opening), `Từ ${formatDate(balance.from)} đến ${formatDate(balance.to)}`],
    [
      'Phép tồn từ năm trước',
      days(balance.carried),
      balance.carry_expired ? `Đã hết hạn ngày ${formatDate(balance.carry_until)}` : `Dùng đến hết ngày ${formatDate(balance.carry_until)}`,
    ],
    ['Phép thâm niên', days(balance.seniority)],
    ['Phép tích luỹ hằng tháng', days(balance.accrued)],
    ...(balance.adjusted
      ? ([['Điều chỉnh', `${balance.adjusted > 0 ? '+' : ''}${days(balance.adjusted)}`, 'Số ngày cộng thêm hoặc trừ bớt, ngoài phép được cấp và phép đã dùng.']] as [string, string, string][])
      : []),
    ...(balance.expired > 0 ? ([['Đã hết hạn', days(balance.expired)]] as [string, string][]) : []),
  ]
  return (
    <section aria-label="Số dư phép năm" className="rounded-card border border-line bg-surface">
      <div className="flex flex-col gap-3 px-4 py-4">
        <p className="m-0 flex items-baseline gap-2">
          <span className="text-[14px] font-medium">Còn lại</span>
          <strong className="text-[28px] font-semibold leading-none tabular-nums">{balance.left === null ? '—' : days(balance.left)}</strong>
        </p>
        <div aria-hidden className="flex h-2.5 gap-0.5 overflow-hidden rounded-pill">
          {parts.map(({ label, value, fill }) => (value > 0 ? <span key={label} className={cn('min-w-1', fill)} style={{ flex: `${value} 0 0` }} /> : null))}
          <span className="min-w-1 bg-line" style={{ flex: `${Math.max(left - balance.pending, 0)} 0 0` }} />
        </div>
        <dl className="m-0 flex flex-wrap gap-x-6 gap-y-1 text-[13px]">
          {parts.map(({ label, value, fill }) => (
            <div key={label} className="flex items-center gap-1.5">
              <dt className="flex items-center gap-1.5 text-fg-2">
                <span aria-hidden className={cn('size-2.5 rounded-[3px]', fill)} />
                {label}
              </dt>
              <dd className="m-0 font-medium tabular-nums">{days(value)}</dd>
            </div>
          ))}
        </dl>
      </div>
      <dl className="m-0 flex flex-col">
        {rows.map(([label, value, note]) => (
          <div key={label} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 border-t border-divider px-4 py-3">
            <dt className="text-[13.5px] text-fg-2">{label}</dt>
            <dd className="m-0 text-[13.5px] font-medium tabular-nums">{value}</dd>
            {note ? <dd className="m-0 w-full text-[12.5px] text-muted">{note}</dd> : null}
          </div>
        ))}
      </dl>
    </section>
  )
}
