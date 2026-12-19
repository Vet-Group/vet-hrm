import { PageHeader, QueryState } from '@vet/ui'
import { PAYROLL_STATUS_LABEL, deskForm, statusLabel, usePayrollMonths } from '../../lib/hr-api'
import { Empty, Panel, StatusBadge, TABLE, TD, TH } from './table'

/** "Tháng lương": the payroll months with their status and how many months each status holds. No pay figure. */
export function HrPayroll() {
  const query = usePayrollMonths()
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Tháng lương" />
      <QueryState query={query}>
        {({ rows, by_status }) => (
          <>
            <ul aria-label="Số tháng theo trạng thái" className="m-0 flex list-none flex-wrap gap-x-5 gap-y-1 p-0 text-[13px] text-muted">
              {Object.entries(by_status).map(([status, count]) => (
                <li key={status}>{`${statusLabel(PAYROLL_STATUS_LABEL, status)}: ${count}`}</li>
              ))}
            </ul>
            <Panel label="Tháng lương">
              {rows.length ? (
                <table aria-label="Tháng lương" className={TABLE}>
                  <thead>
                    <tr>
                      <th className={TH}>Tháng</th>
                      <th className={TH}>Trạng thái</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.name} className="border-t border-divider">
                        <td className={TD}>
                          <a href={deskForm('vet-payroll-month', row.name)} className="font-medium text-fg underline-offset-2 hover:underline">
                            {row.month}
                          </a>
                        </td>
                        <td className={TD}>
                          <StatusBadge label={statusLabel(PAYROLL_STATUS_LABEL, row.status)} tone="info" />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <Empty>Chưa có tháng lương nào.</Empty>
              )}
            </Panel>
          </>
        )}
      </QueryState>
    </div>
  )
}
