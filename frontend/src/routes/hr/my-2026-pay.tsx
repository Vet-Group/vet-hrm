import type { ReactNode } from 'react'
import { Badge, Notice, QueryState, cn, formatDate, formatNumber, formatVnd } from '@vet/ui'
import { monthInText, useMyPayslips } from '../../lib/hr-api'
import type { ErpPayslip, LarkPayslip, MyPayslips, PayslipLine } from '../../types/hr'
import { Chevron, MonthFold, MonthList } from './month-fold'
import { Empty, Panel } from './table'

/** What a line of a Lark payslip is worth, in its unit: money, days of work, a yes/no flag or a plain number. */
export function lineValue(line: PayslipLine): string {
  switch (line.unit) {
    case 'vnd':
      return formatVnd(line.value)
    case 'day':
      return `${formatNumber(line.value)} công`
    case 'flag':
      return line.value ? 'Có' : 'Không'
    default:
      return formatNumber(line.value)
  }
}

/** The 2026 part of "Thu nhập": each month, or the one chosen, with the Lark payslip that was paid beside ERP's trial computation, each labelled as what it is.
 *  No total and no chart of the year: a Lark payslip has the KPI inside its net pay up to October, and from November the KPI
 *  is paid apart and is not in this data, so both would show a cut in pay that did not happen. */
export function MyPayslips2026({ month }: { month: string | null }) {
  const query = useMyPayslips()
  return <QueryState query={query}>{(data) => <PayslipMonths data={data} only={month} />}</QueryState>
}

function PayslipMonths({ data, only }: { data: MyPayslips; only: string | null }) {
  const months = only ? data.months.filter((month) => month.month === only) : data.months
  if (!data.employee)
    return (
      <Panel label="Lương 2026">
        <Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên. Báo HR để gắn tài khoản trước khi xem lương.</Empty>
      </Panel>
    )
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <Notice tone="info" title="Mỗi tháng có hai phiếu">
        Phiếu lương Lark là số đã trả cho bạn. Phiếu ERP là bản ERP tính thử, có thể khác phiếu Lark và không phải số đã trả. Từ
        tháng 11/2026, lương KPI (nếu có) được trả riêng nên không nằm trong số này.
      </Notice>
      {months.length ? (
        <MonthList key={only}>
          {months.map((month, index) => (
            <MonthFold
              key={month.month}
              month={month.month}
              open={!index}
              net={month.lark?.paid ?? null}
              state={
                month.lark?.paid === null ? null : (
                  <span className="text-[12.5px] font-normal text-muted group-open/month:hidden">{month.lark ? 'Đã trả' : 'Chưa có phiếu Lark'}</span>
                )
              }
            >
              <div className="grid min-w-0 grid-cols-2 gap-x-6 gap-y-4 mobile:grid-cols-1">
                <LarkBlock lark={month.lark} />
                <ErpBlock slips={month.erp} erpReady={data.erp_ready} />
              </div>
            </MonthFold>
          ))}
        </MonthList>
      ) : (
        <Panel label="Lương 2026">
          <Empty>
            {`ERP chưa có phiếu lương ${only ? monthInText(only) : '2026 nào'} của bạn. Phiếu Lark của một tháng được nhập sau khi tháng đó chốt; nếu tháng đã chốt mà chưa thấy, báo HR kèm tên tháng.`}
          </Empty>
        </Panel>
      )}
    </div>
  )
}

// A bordered, chevron-led row (full width, with the border of the workday tab's button): the native marker is gone with
// `flex`, so the chevron says "opens", and it turns down while the <details> is open.
const SUMMARY =
  'flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-card border border-line px-3 text-fg-2 hover:bg-selected focus-visible:outline-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden'

/** A part of a slip that opens under its title. */
export function Fold({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="group text-[13.5px]">
      <summary className={SUMMARY}>
        <Chevron className="group-open:rotate-90" />
        {title}
      </summary>
      {children}
    </details>
  )
}

const BLOCK = 'flex min-w-0 flex-col gap-2'

function LarkBlock({ lark }: { lark: LarkPayslip | null }) {
  return (
    <article aria-label="Phiếu lương Lark, số đã trả" className={BLOCK}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 text-[13.5px] font-medium">Phiếu lương Lark</h3>
        {lark ? <Badge tone="success">Số đã trả</Badge> : null}
      </div>
      {lark ? (
        <>
          <Headline label="Thực nhận" value={lark.paid} />
          <Fold title="Xem từng dòng của phiếu Lark">
            {lark.sections.map((section) => (
              <section key={section.title} aria-label={section.title} className="mt-2 flex flex-col gap-1">
                <h4 className="m-0 text-[12.5px] font-medium text-muted">{section.title}</h4>
                <dl className="m-0 flex flex-col">
                  {section.lines.map((line, index) => (
                    <Row key={`${line.label}-${index}`} label={line.label} value={lineValue(line)} />
                  ))}
                </dl>
              </section>
            ))}
          </Fold>
        </>
      ) : (
        <p className="m-0 text-[13.5px] text-muted">ERP chưa có phiếu Lark của tháng này. Nếu tháng đã chốt, báo HR kèm tên tháng.</p>
      )}
    </article>
  )
}

function ErpBlock({ slips, erpReady }: { slips: ErpPayslip[]; erpReady: boolean }) {
  return (
    <article aria-label="Phiếu ERP tính thử, không phải số đã trả" className={cn(BLOCK, 'mobile:border-t mobile:border-divider mobile:pt-3')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 text-[13.5px] font-medium">Phiếu ERP tính thử</h3>
        <Badge tone="warn">Không phải số đã trả</Badge>
      </div>
      {slips.length ? (
        slips.map((slip) => <ErpSlip key={slip.from} slip={slip} several={slips.length > 1} />)
      ) : (
        <p className="m-0 text-[13.5px] text-muted">
          {erpReady ? 'ERP chưa tính thử tháng này.' : 'ERP chưa có bản tính thử nào cho 2026.'} Số bạn nhận vẫn là phiếu Lark.
        </p>
      )}
    </article>
  )
}

function ErpSlip({ slip, several }: { slip: ErpPayslip; several: boolean }) {
  return (
    <div className="flex flex-col gap-2">
      {several ? <p className="m-0 text-[12.5px] text-muted">{`Kỳ ${formatDate(slip.from)} – ${formatDate(slip.to)}`}</p> : null}
      <Headline label="Thực nhận (ERP tính thử)" value={slip.net} />
      <dl className="m-0 flex flex-col">
        <Row label="Công tính lương" value={`${formatNumber(slip.payment_days)} công`} />
        <Row label="Tổng thu nhập" value={formatVnd(slip.gross)} />
        <Row label="Tổng khấu trừ" value={formatVnd(slip.deduction)} />
      </dl>
      <SlipLines slip={slip} label="Xem từng khoản của phiếu ERP" />
    </div>
  )
}

/** Every group of lines of a slip, folded: the earnings, the deductions and the lines shown out of its totals. */
export function SlipLines({ slip, label = 'Xem từng khoản của phiếu' }: { slip: ErpPayslip; label?: string }) {
  return (
    <Fold title={label}>
      <Components title="Thu nhập" rows={slip.earnings} />
      <Components title="Khấu trừ" rows={slip.deductions} />
      <Components title="Chỉ để xem, không trừ vào lương" rows={slip.memo} />
    </Fold>
  )
}

function Components({ title, rows }: { title: string; rows: ErpPayslip['earnings'] }) {
  if (!rows.length) return null
  return (
    <section aria-label={title} className="mt-2 flex flex-col gap-1">
      <h4 className="m-0 text-[12.5px] font-medium text-muted">{title}</h4>
      <dl className="m-0 flex flex-col">
        {rows.map((row, index) => (
          <Row key={`${row.label}-${index}`} label={row.label} value={formatVnd(row.amount)} />
        ))}
      </dl>
    </section>
  )
}

export function Headline({ label, value }: { label: string; value: number | null }) {
  return (
    <p className="m-0 flex flex-col gap-0.5">
      <span className="text-[12.5px] text-muted">{label}</span>
      <strong className="text-[18px] font-semibold tabular-nums">{value === null ? '—' : formatVnd(value)}</strong>
    </p>
  )
}

export function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-t border-divider py-1.5 first:border-t-0">
      <dt className="min-w-0 text-fg-2 [overflow-wrap:anywhere]">{label}</dt>
      <dd className="m-0 shrink-0 text-right tabular-nums">{value}</dd>
    </div>
  )
}
