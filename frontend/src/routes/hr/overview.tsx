import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { PageHeader, QueryState, formatNumber } from '@vet/ui'
import { HR_PATH, PAYROLL_STATUS_LABEL, deskList, statusLabel, useHrOverview } from '../../lib/hr-api'

const CARD = 'flex min-w-0 flex-col gap-1 rounded-card border border-line bg-surface p-4 text-fg no-underline hover:bg-selected'

/** "Tổng quan": what waits for HR, one card each, and a click on a card opens the list it counts. */
export function HrOverview() {
  const query = useHrOverview()
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Tổng quan" />
      <QueryState query={query}>
        {(data) => (
          <div className="grid grid-cols-4 gap-4 mid:grid-cols-2 mobile:grid-cols-1">
            <Link to={`${HR_PATH.requests}?status=Pending`} className={CARD}>
              <Figure label="Đơn từ chờ duyệt" value={count(data.requests_pending)} />
            </Link>
            {/* The advances have no screen of their own here: the Desk list is the one that opens them. */}
            <a href={deskList('vet-salary-advance', { status: 'Pending' })} className={CARD}>
              <Figure label="Ứng lương chờ duyệt" value={count(data.advances_pending)} />
            </a>
            <Link to={HR_PATH.payroll} className={CARD}>
              <Figure
                label="Tháng lương mới nhất"
                value={data.latest_payroll_month?.month ?? '—'}
                note={data.latest_payroll_month ? statusLabel(PAYROLL_STATUS_LABEL, data.latest_payroll_month.status) : undefined}
              />
            </Link>
            <Link to={HR_PATH.employees} className={CARD}>
              <Figure label="Nhân viên đang làm" value={count(data.employees_active)} />
            </Link>
          </div>
        )}
      </QueryState>
    </div>
  )
}

/** A count, or a dash where the person may not read what is counted. */
const count = (value: number | null): string => (value === null ? '—' : formatNumber(value))

function Figure({ label, value, note }: { label: string; value: string; note?: ReactNode }) {
  return (
    <>
      <span className="text-[12.5px] font-medium text-muted">{label}</span>{' '}
      <span className="text-[28px] font-semibold leading-tight">{value}</span>{' '}
      {note ? <span className="text-[13px] text-muted">{note}</span> : null}
    </>
  )
}
