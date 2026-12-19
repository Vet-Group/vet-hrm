import { useState } from 'react'
import { Field, Input, PageHeader, QueryState, Select, formatDate, useDebounced } from '@vet/ui'
import { EMPLOYEE_STATUS_LABEL, deskForm, statusLabel, useHrEmployees } from '../../lib/hr-api'
import type { EmployeeRow } from '../../types/hr'
import { Empty, Panel, StatusBadge, TABLE, TD, TH } from './table'

/** "Nhân viên": employees by name, the working ones first shown. A row opens the employee in the Desk. */
export function HrEmployees() {
  const [status, setStatus] = useState('Active')
  const [search, setSearch] = useState('')
  const query = useHrEmployees(status, useDebounced(search.trim()))
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader
        title="Nhân viên"
        actions={
          <>
            <Field label="Tìm theo tên">
              <Input value={search} onChange={(event) => setSearch(event.target.value)} />
            </Field>
            <Field label="Trạng thái">
              <Select value={status} onChange={(event) => setStatus(event.target.value)}>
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
      <QueryState query={query}>{(rows) => <EmployeeTable rows={rows} />}</QueryState>
    </div>
  )
}

function EmployeeTable({ rows }: { rows: EmployeeRow[] }) {
  if (!rows.length) return <Panel label="Nhân viên"><Empty>Không có nhân viên nào.</Empty></Panel>
  return (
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
                <StatusBadge label={statusLabel(EMPLOYEE_STATUS_LABEL, row.status)} tone={row.status === 'Active' ? 'success' : 'neutral'} />
              </td>
              <td className={TD}>{row.date_of_joining ? formatDate(row.date_of_joining) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  )
}
