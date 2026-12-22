import { useSearchParams } from 'react-router-dom'
import { Button, Field, Input, MOBILE_QUERY, PageHeader, QueryState, Select, formatDate, formatNumber, useDebounced, useMediaQuery } from '@vet/ui'
import { EMPLOYEE_STATUS_LABEL, deskForm, statusLabel, useHrEmployees } from '../../lib/hr-api'
import type { EmployeeList, EmployeeRow } from '../../types/hr'
import { Empty, Panel, StatusBadge, TABLE, TD, TH } from './table'

/** "Nhân viên": employees by name, the working ones first shown. A row opens the employee in the Desk. */
export function HrEmployees() {
  // Both filters are in the address: the way back from a record in the Desk shows the same list.
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? 'Active'
  const search = params.get('q') ?? ''
  const set = (key: string, value: string | null) =>
    setParams(
      (previous) => {
        const merged = new URLSearchParams(previous)
        if (value === null) merged.delete(key)
        else merged.set(key, value)
        return merged
      },
      { replace: true },
    )
  const query = useHrEmployees(status, useDebounced(search.trim()))
  const filtered = search !== '' || status !== 'Active'
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader
        title="Nhân viên"
        actions={
          <>
            <Field label="Tìm theo tên">
              <Input value={search} onChange={(event) => set('q', event.target.value || null)} />
            </Field>
            <Field label="Trạng thái">
              <Select value={status} onChange={(event) => set('status', event.target.value === 'Active' ? null : event.target.value)}>
                <option value="">Tất cả</option>
                {Object.entries(EMPLOYEE_STATUS_LABEL).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </Field>
          </>
        }
      />
      <QueryState query={query}>
        {(list) => <EmployeeTable list={list} onClear={filtered ? () => setParams({}, { replace: true }) : null} />}
      </QueryState>
    </div>
  )
}

function EmployeeTable({ list: { rows, total }, onClear }: { list: EmployeeList; onClear: (() => void) | null }) {
  const phone = useMediaQuery(MOBILE_QUERY)
  if (!rows.length)
    return (
      <Panel label="Nhân viên">
        <Empty>{onClear ? 'Không có nhân viên nào khớp bộ lọc.' : 'Không có nhân viên nào.'}</Empty>
        {onClear ? (
          <div className="px-4 pb-4">
            <Button size="touch" onClick={onClear}>
              Xoá lọc
            </Button>
          </div>
        ) : null}
      </Panel>
    )
  const all = total ?? rows.length
  return (
    <>
      <p role="status" className="m-0 text-[13.5px] text-muted">
        {`Hiện ${formatNumber(rows.length)} trong ${formatNumber(all)} người.${all > rows.length ? ' Tìm theo tên để thấy người còn lại.' : ''}`}
      </p>
      {phone ? (
        <ul aria-label="Nhân viên" className="m-0 flex list-none flex-col gap-3 p-0">
          {rows.map((row) => (
            <li key={row.name}>
              <a href={deskForm('employee', row.name)} className="flex flex-col gap-1 rounded-card border border-line bg-surface p-3 text-fg no-underline">
                <span className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">{row.employee_name}</span>
                  <EmployeeStatus row={row} />
                </span>
                <span className="text-[13.5px]">{[row.department, row.designation].filter(Boolean).join(' · ') || '—'}</span>
                <span className="text-[12.5px] text-muted">{`Vào làm: ${row.date_of_joining ? formatDate(row.date_of_joining) : '—'}`}</span>
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <Panel label="Nhân viên">
          <table aria-label="Nhân viên" className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Họ tên</th>
                <th className={TH}>Phòng ban</th>
                <th className={TH}>Chức danh</th>
                <th className={TH}>Trạng thái</th>
                <th className={TH}>Ngày vào làm</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name} className="border-t border-divider">
                  <td className={TD}>
                    <a href={deskForm('employee', row.name)} className="font-medium text-fg underline-offset-2 hover:underline">
                      {row.employee_name}
                    </a>
                  </td>
                  <td className={TD}>{row.department ?? '—'}</td>
                  <td className={TD}>{row.designation ?? '—'}</td>
                  <td className={TD}>
                    <EmployeeStatus row={row} />
                  </td>
                  <td className={TD}>{row.date_of_joining ? formatDate(row.date_of_joining) : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}
    </>
  )
}

const EmployeeStatus = ({ row }: { row: EmployeeRow }) => <StatusBadge label={statusLabel(EMPLOYEE_STATUS_LABEL, row.status)} tone={row.status === 'Active' ? 'success' : 'neutral'} />
