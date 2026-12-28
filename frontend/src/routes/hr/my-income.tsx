import { useSearchParams } from 'react-router-dom'
import { Badge, PageHeader, QueryState, formatDate, formatVnd } from '@vet/ui'
import { monthInText, monthLabel, useMyIncome } from '../../lib/hr-api'
import type { ConfirmState, IncomePayslip, MyIncome, PaidKpi } from '../../types/hr'
import { ConfirmBar } from './confirm-bar'
import { Headline, MyPayslips2026, Row, SlipLines } from './my-2026-pay'
import { PaidDays, PayWhy, netChange } from './pay-why'
import { PeriodFilter, periodOf, withPeriod } from './period-filter'
import { Empty, Panel } from './table'

/** The year ERP ran beside Lark: its months show the Lark payslip that was paid and ERP's trial slip. */
const LARK_YEAR = '2026'

/** "Thu nhập": the person's own payslips by year and month. From 2027 on, once HR has published the month; confirm, or
 *  complain first. */
export function HrMyIncome() {
  const [params, setParams] = useSearchParams()
  const { year, month } = periodOf(params)
  const query = useMyIncome()
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="mobile:sr-only">
        <PageHeader title="Thu nhập" />
      </div>
      <QueryState query={query}>
        {(data) => {
          if (!data.employee) return <NoEmployee />
          const years = [...new Set([...data.slips.map((slip) => slip.month.slice(0, 4)), LARK_YEAR])].sort().reverse()
          const shown = year ?? years[0] ?? LARK_YEAR
          return (
            <>
              <PeriodFilter
                year={shown}
                month={month}
                years={years}
                onChange={(nextYear, nextMonth) => setParams((previous) => withPeriod(previous, nextYear, nextMonth), { replace: true })}
              />
              {shown === LARK_YEAR ? <MyPayslips2026 month={month} /> : <Months data={data} year={shown} month={month} reload={query.reload} />}
            </>
          )
        }}
      </QueryState>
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

function NoEmployee() {
  return (
    <Panel label="Thu nhập">
      <Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên. Báo HR để gắn tài khoản trước khi xem lương.</Empty>
    </Panel>
  )
}

/** The KPI of the month, paid on a day of its own after the salary, and what both come to. */
function PaidKpiRows({ salary, rows }: { salary: number; rows: PaidKpi[] }) {
  if (!rows.length) return null
  return (
    <div className="flex flex-col gap-2 border-t border-divider pt-2">
      {rows.map((row, index) => (
        <div key={index} className="flex flex-col gap-1">
          <Headline label={`Lương KPI, trả ${formatDate(row.paid_on)}`} value={row.net} />
          <dl className="m-0 flex flex-col">
            <Row label="KPI trước thuế" value={formatVnd(row.kpi)} />
            <Row label="Thuế TNCN trên KPI" value={formatVnd(row.tax)} />
          </dl>
        </div>
      ))}
      <Headline label="Tổng lương và KPI thực nhận" value={rows.reduce((sum, row) => sum + row.net, salary)} />
    </div>
  )
}

function Months({ data, year, month: only, reload }: { data: MyIncome; year: string; month: string | null; reload: () => void }) {
  const months = [...new Set(data.slips.map((slip) => slip.month))].filter((month) => month.startsWith(only ?? year))
  if (!months.length)
    return (
      <Panel label="Thu nhập">
        <Empty>{`Chưa có phiếu lương nào được công bố cho ${only ? monthInText(only) : `năm ${year}`}. Phiếu hiện ở đây khi HR công bố tháng lương, kèm thông báo nếu HR đã bật.`}</Empty>
      </Panel>
    )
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
            {slips.map((slip, index) => (
              <div key={slip.from} className="flex flex-col gap-2">
                {slips.length > 1 ? <p className="m-0 text-[12.5px] text-muted">{`Kỳ ${formatDate(slip.from)} – ${formatDate(slip.to)}`}</p> : null}
                <Headline label="Thực nhận" value={slip.net} />
                <dl className="m-0 flex flex-col">
                  <PaidDays slip={slip} />
                  <Row label="Tổng thu nhập" value={formatVnd(slip.gross)} />
                  <Row label="Tổng khấu trừ" value={formatVnd(slip.deduction)} />
                </dl>
                <SlipLines slip={slip} />
                <PayWhy slip={slip} change={index ? null : netChange(data.slips, month)} />
              </div>
            ))}
            <ConfirmBar kind="payslip" month={month} state={monthState(slips)} reload={reload} />
            {/* below the confirmation, which is about the payslip alone */}
            <PaidKpiRows salary={slips.reduce((sum, slip) => sum + (slip.net ?? 0), 0)} rows={(data.kpi ?? []).filter((row) => row.month === month)} />
          </section>
        )
      })}
    </div>
  )
}
