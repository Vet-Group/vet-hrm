import { useEffect, useRef } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { Button, Field, Input, MOBILE_QUERY, PageHeader, QueryState, Select, cn, formatDate, formatNumber, useDebounced, useMediaQuery } from '@vet/ui'
import { EMPLOYEE_STATUS_LABEL, deskForm, statusLabel, useHrEmployees, useHrOps } from '../../lib/hr-api'
import type { EmployeeList, EmployeeRow } from '../../types/hr'
import { EmployeeHistoryPanel } from './employee-history'
import { FILTER_WIDTH, ListFilters, SEARCH_WIDTH } from './list-filters'
import { PersonAvatar } from './person'
import { Empty, Panel, SCREEN, StatusBadge, TABLE, TD, TH } from './table'

const CELL = cn(TD, 'align-middle')
const rowId = (employee: string): string => `employee-${employee}`

/** "Nhân viên": employees by name, the working ones first shown. A row opens the history of the person beside the list. */
export function HrEmployees() {
  // The filters and the open person are in the address: the way back from a record in the Desk shows the same screen.
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? 'Active'
  const search = params.get('q') ?? ''
  const noManager = params.get('manager') === 'none'
  const open = params.get('open')
  const navigate = useNavigate()
  const opened = (useLocation().state as { panel?: boolean } | null)?.panel === true
  const show = (employee: string | null) => {
    // Closing a panel this screen opened goes back to the list's own history entry.
    if (employee === null && opened) return void navigate(-1)
    setParams(
      (previous) => {
        const merged = new URLSearchParams(previous)
        if (employee === null) merged.delete('open')
        else merged.set('open', employee)
        return merged
      },
      // A panel is a history entry of its own, so the Back button closes it.
      { replace: !employee || open !== null, state: employee && (!open || opened) ? { panel: true } : null },
    )
  }
  // However the panel closes, the keyboard goes on from the row it was opened from, or from the search box when the filters no
  // longer list the person.
  const last = useRef(open)
  const box = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!open && last.current) (document.getElementById(rowId(last.current)) ?? box.current)?.focus()
    last.current = open
  }, [open])
  // The open panel stays. Its history entry loses `panel`, so closing it no longer goes back to the older filters.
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
  const query = useHrEmployees(status, useDebounced(search.trim()), noManager)
  const ops = useHrOps()
  const filtered = search !== '' || status !== 'Active' || noManager
  return (
    <div className="flex min-w-0 items-start gap-4">
      <div className={cn(SCREEN, 'flex-1')}>
        <PageHeader
          title="Nhân viên"
          actions={
            ops ? (
              <Button size="touch" asChild>
                <a href={deskForm('employee', 'new')}>Thêm nhân viên trong Desk</a>
              </Button>
            ) : undefined
          }
        />
        <ListFilters
          active={Number(status !== 'Active') + Number(noManager)}
          search={
            <Field label="Tìm theo tên" className={SEARCH_WIDTH}>
              <Input ref={box} type="search" value={search} onChange={(event) => set('q', event.target.value || null)} />
            </Field>
          }
        >
          <Field label="Trạng thái" className={FILTER_WIDTH}>
            <Select value={status} onChange={(event) => set('status', event.target.value === 'Active' ? null : event.target.value)}>
              <option value="">Tất cả</option>
              {Object.entries(EMPLOYEE_STATUS_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Quản lý trực tiếp" className={FILTER_WIDTH}>
            <Select value={noManager ? 'none' : ''} onChange={(event) => set('manager', event.target.value || null)}>
              <option value="">Tất cả</option>
              <option value="none">Chưa có</option>
            </Select>
          </Field>
        </ListFilters>
        <QueryState query={query}>
          {(list) => <EmployeeTable list={list} mixed={status === ''} open={open} onOpen={show} onClear={filtered ? () => setParams({}, { replace: true }) : null} />}
        </QueryState>
      </div>
      <EmployeeHistoryPanel key={open} employee={open} onClose={() => show(null)} onChanged={query.reload} />
    </div>
  )
}

function EmployeeTable({
  list: { rows, total },
  mixed,
  open,
  onOpen,
  onClear,
}: {
  list: EmployeeList
  /** People of every status: only then a row says its own. */
  mixed: boolean
  open: string | null
  onOpen: (employee: string) => void
  onClear: (() => void) | null
}) {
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
        {all > rows.length ? `Hiện ${formatNumber(rows.length)} trong ${formatNumber(all)} người. Tìm theo tên để thấy người còn lại.` : `${formatNumber(all)} người`}
      </p>
      {phone ? (
        <ul aria-label="Nhân viên" className="m-0 flex list-none flex-col gap-2 p-0">
          {rows.map((row) => (
            <li key={row.name}>
              <button
                type="button"
                id={rowId(row.name)}
                onClick={() => onOpen(row.name)}
                aria-current={open === row.name ? 'true' : undefined}
                className="flex w-full gap-2.5 rounded-card border border-line bg-surface p-3 text-left text-fg"
              >
                <PersonAvatar name={row.employee_name} />
                <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="flex min-h-7 flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">{row.employee_name}</span>
                    {mixed ? <EmployeeStatus row={row} /> : null}
                  </span>
                  <span className="text-[13.5px]">{[row.department, row.designation].filter(Boolean).join(' · ') || '—'}</span>
                  <span className="text-[12.5px] text-muted">{`Quản lý: ${row.manager_name ?? 'chưa có'} · Vào làm: ${row.date_of_joining ? formatDate(row.date_of_joining) : '—'}`}</span>
                </span>
              </button>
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
                <th className={TH}>Quản lý trực tiếp</th>
                {mixed ? <th className={TH}>Trạng thái</th> : null}
                <th className={TH}>Ngày vào làm</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                // The click of the button in the name reaches the row, so the row alone opens the person.
                <tr
                  key={row.name}
                  onClick={() => onOpen(row.name)}
                  aria-current={open === row.name ? 'true' : undefined}
                  className={`cursor-pointer border-t border-divider ${open === row.name ? 'bg-selected' : 'hover:bg-selected'}`}
                >
                  <td className={CELL}>
                    <span className="flex items-center gap-2.5">
                      <PersonAvatar name={row.employee_name} />
                      <button type="button" id={rowId(row.name)} className="text-left font-medium text-fg underline-offset-2 hover:underline">
                        {row.employee_name}
                      </button>
                    </span>
                  </td>
                  <td className={CELL}>{row.department ?? '—'}</td>
                  <td className={CELL}>{row.designation ?? '—'}</td>
                  <td className={CELL}>{row.manager_name ?? '—'}</td>
                  {mixed ? (
                    <td className={CELL}>
                      <EmployeeStatus row={row} />
                    </td>
                  ) : null}
                  <td className={CELL}>{row.date_of_joining ? formatDate(row.date_of_joining) : '—'}</td>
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
