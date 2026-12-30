import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button, PageHeader, QueryState, formatNumber } from '@vet/ui'
import { HR_PATH, useRequestsToDecide } from '../../lib/hr-api'
import { BulkResult, type BulkOutcome } from './request-bulk'
import { RequestList } from './requests'
import { Empty, Panel } from './table'

/** "Đơn chờ bạn duyệt": what the person may decide now, oldest first. The one list of requests of a direct manager, who may not open "Đơn từ". */
export function HrRequestsToDecide() {
  const query = useRequestsToDecide()
  const [done, setDone] = useState<BulkOutcome | null>(null)
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader
        title="Đơn chờ bạn duyệt"
        actions={
          // No entry of the menu leads here; on a phone the tabs above do the way back.
          <Button size="touch" variant="ghost" className="mobile:hidden" asChild>
            <Link to={HR_PATH.myHome}>Về Chấm công</Link>
          </Button>
        }
      />
      {done ? <BulkResult outcome={done} /> : null}
      <QueryState query={query}>
        {({ rows, more }) =>
          rows.length ? (
            <>
              <RequestList
                rows={rows}
                total={rows.length}
                status="Pending"
                onApproved={(outcome) => {
                  setDone(outcome)
                  query.reload()
                }}
              />
              {more ? <p className="m-0 text-[13.5px] text-muted">{`Hiện ${formatNumber(rows.length)} đơn chờ lâu nhất.`}</p> : null}
            </>
          ) : (
            <Panel label="Đơn chờ bạn duyệt">
              <Empty>Không có đơn nào chờ bạn duyệt.</Empty>
            </Panel>
          )
        }
      </QueryState>
    </div>
  )
}
