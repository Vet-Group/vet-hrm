import { Link } from 'react-router-dom'
import { Button, PageHeader, QueryState, formatNumber } from '@vet/ui'
import { HR_PATH, requestPath, spanText, useMyRequests } from '../../lib/hr-api'
import type { MyRequestRow, MyRequests } from '../../types/hr'
import { Empty, Panel, RequestStatus } from './table'

/** "Đơn từ của tôi": the person's own requests and advances, newest first, and the annual leave left. */
export function HrMyRequests() {
  const query = useMyRequests()
  const mayFile = query.data?.employee ?? false
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader
        title="Đơn từ của tôi"
        actions={
          mayFile ? (
            <Button variant="primary" size="touch" asChild>
              <Link to={HR_PATH.newRequest}>Tạo đơn</Link>
            </Button>
          ) : undefined
        }
      />
      <QueryState query={query}>{(data) => <MyList data={data} />}</QueryState>
    </div>
  )
}

function MyList({ data }: { data: MyRequests }) {
  if (!data.employee) return <Panel label="Đơn từ của tôi"><Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên.</Empty></Panel>
  return (
    <>
      {data.annual_leave === null ? null : (
        <p className="m-0 text-[13.5px] text-fg-2">
          Phép năm còn <strong className="font-semibold text-fg">{formatNumber(data.annual_leave)} ngày</strong>
        </p>
      )}
      <Panel label="Đơn từ của tôi">
        {data.rows.length ? (
          <ul aria-label="Đơn từ của tôi" className="m-0 list-none p-0">
            {data.rows.map((row) => (
              <MyRow key={row.name} row={row} />
            ))}
          </ul>
        ) : (
          <div className="flex flex-col items-start gap-3 px-4 py-4">
            <p className="m-0 text-[13.5px] text-muted">Chưa có đơn nào.</p>
            <Button variant="primary" size="touch" asChild>
              <Link to={HR_PATH.newRequest}>Tạo đơn</Link>
            </Button>
          </div>
        )}
      </Panel>
    </>
  )
}

/** One request: its type and when on the left, its status on the right; on a phone the status goes under. */
function MyRow({ row }: { row: MyRequestRow }) {
  return (
    <li className="border-t border-divider first:border-t-0">
      <Link
        to={requestPath(row.name, true)}
        className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 px-4 py-3 text-fg no-underline hover:bg-selected mobile:grid-cols-1 mobile:items-start"
      >
        <span className="flex min-w-0 flex-col gap-0.5">
          <span className="text-[13.5px] font-medium [overflow-wrap:anywhere]">{row.label}</span>
          <span className="text-[12.5px] text-muted">{spanText(row.start, row.end, row.session)}</span>
        </span>
        <span>
          <RequestStatus status={row.status} waitingOn={row.waiting_on} approver={row.approver_name} />
        </span>
      </Link>
    </li>
  )
}
