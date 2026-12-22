import { Link } from 'react-router-dom'
import { Badge, Button, PageHeader, QueryState, formatDate, formatNumber, formatVnd } from '@vet/ui'
import { HR_PATH, monthLabel, useMyIncome } from '../../lib/hr-api'
import type { ConfirmState, IncomePayslip, MyIncome } from '../../types/hr'
import { ConfirmBar } from './confirm-bar'
import { Headline, Row, SlipLines } from './my-2026-pay'
import { Empty, Panel } from './table'

/** "Thu nhập": the person's own payslips from 2027 on, once HR has published the month; confirm, or complain first. */
export function HrMyIncome() {
  const query = useMyIncome()
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader title="Thu nhập" />
      <QueryState query={query}>{(data) => <Months data={data} reload={query.reload} />}</QueryState>
    </div>
  )
}

/** One state for the month: confirmed when every slip is, and the buttons while any slip can still be. */
function monthState(slips: IncomePayslip[]): ConfirmState {
  const confirmed = slips.every((slip) => slip.confirmed_on)
  return {
    confirmed_on: confirmed ? (slips[0]?.confirmed_on ?? null) : null,
    can_confirm: slips.some((slip) => slip.can_confirm),
    can_complain: !confirmed && slips.some((slip) => slip.can_complain),
  }
}

function Months({ data, reload }: { data: MyIncome; reload: () => void }) {
  if (!data.employee)
    return (
      <Panel label="Thu nhập">
        <Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên. Báo HR để gắn tài khoản trước khi xem lương.</Empty>
      </Panel>
    )
  if (!data.slips.length)
    return (
      <Panel label="Thu nhập">
        <Empty>Chưa có phiếu lương nào được công bố. Phiếu hiện ở đây khi HR công bố tháng lương, kèm thông báo nếu HR đã bật. Phiếu của năm 2026 nằm ở Lịch sử 2026.</Empty>
        <div className="px-4 pb-4">
          <Button size="touch" asChild>
            <Link to={{ pathname: HR_PATH.my2026, search: '?tab=luong' }}>Xem phiếu lương 2026</Link>
          </Button>
        </div>
      </Panel>
    )
  const months = [...new Set(data.slips.map((slip) => slip.month))]
  return (
    <div className="flex min-w-0 flex-col gap-4">
      {months.map((month) => {
        const slips = data.slips.filter((slip) => slip.month === month)
        return (
          <section key={month} aria-label={monthLabel(month)} className="flex min-w-0 flex-col gap-2 rounded-card border border-line bg-surface px-4 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="m-0 text-[14px] font-medium">{monthLabel(month)}</h2>
              {monthState(slips).confirmed_on ? null : <Badge tone="warn">Chưa xác nhận</Badge>}
            </div>
            {slips.map((slip) => (
              <div key={slip.from} className="flex flex-col gap-2">
                {slips.length > 1 ? <p className="m-0 text-[12.5px] text-muted">{`Kỳ ${formatDate(slip.from)} – ${formatDate(slip.to)}`}</p> : null}
                <Headline label="Thực nhận" value={slip.net} />
                <dl className="m-0 flex flex-col">
                  <Row label="Công tính lương" value={`${formatNumber(slip.payment_days)} công`} />
                  <Row label="Tổng thu nhập" value={formatVnd(slip.gross)} />
                  <Row label="Tổng khấu trừ" value={formatVnd(slip.deduction)} />
                </dl>
                <SlipLines slip={slip} />
              </div>
            ))}
            <ConfirmBar kind="payslip" month={month} state={monthState(slips)} reload={reload} />
          </section>
        )
      })}
    </div>
  )
}
