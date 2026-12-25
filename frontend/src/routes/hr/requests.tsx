import { useEffect, useRef, useState, type MouseEvent } from 'react'
import { Link, NavLink, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { Badge, Button, Checkbox, Field, Input, MOBILE_QUERY, PageHeader, QueryState, Select, cn, formatNumber, onPlainClick, useMediaQuery } from '@vet/ui'
import { HR_PATH, REQUEST_PAGE, REQUEST_STATUS_LABEL, itemsText, requestPath, spanText, statusLabel, useHrOps, useHrRequestFilters, useHrRequestSummary, useHrRequests, waitedLabel } from '../../lib/hr-api'
import type { HrRequestFilter, HrRequestRow, HrRequestSummary } from '../../types/hr'
import { PersonAvatar } from './person'
import { ApproveBar, BulkResult, rowText, usePicked, type BulkOutcome } from './request-bulk'
import { Empty, Panel, REQUEST_TONE, StatusBadge, TABLE, TD, TH } from './table'

const CELL = cn(TD, 'align-middle')
const CHIP = 'inline-flex items-center gap-1.5 rounded-pill border border-line px-3 py-1 text-[13px] text-fg no-underline hover:bg-selected mobile:min-h-11'

/** The address of the list with `next` in it (an empty text takes a filter off), back on its first page. */
function narrow(params: URLSearchParams, next: Record<string, string>): URLSearchParams {
  const merged = new URLSearchParams(params)
  merged.delete('pages')
  for (const [key, value] of Object.entries(next)) {
    if (value) merged.set(key, value)
    else merged.delete(key)
  }
  return merged
}

const NO_FILTER = { type: '', department: '', q: '' }

/** "Đơn từ": the requests of one status at a time, a page more on asking; pending ones oldest first. A row opens the request's page (the decision box). */
export function HrRequests() {
  // The filters are in the address: the overview links here with ?status=Pending.
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const filter: HrRequestFilter = { status, type: params.get('type') ?? '', department: params.get('department') ?? '', name: params.get('q') ?? '' }
  const filtered = Boolean(filter.type || filter.department || filter.name)
  // How many pages are shown is in the address too, so the way back from a request shows the same list.
  const pages = Math.max(1, Math.floor(Number(params.get('pages'))) || 1)
  const query = useHrRequests(filter, pages)
  const more = () =>
    setParams(
      (previous) => {
        const merged = new URLSearchParams(previous)
        merged.set('pages', String(pages + 1))
        return merged
      },
      { replace: true },
    )
  const hrOps = useHrOps()
  const summary = useHrRequestSummary(filter)
  const counts = summary.data?.by_status
  // One list: another filter starts with nothing ticked and without the last result.
  const list = JSON.stringify(filter)
  const [done, setDone] = useState<{ list: string; outcome: BulkOutcome } | null>(null)
  // Dropped, not hidden: coming back to the first list would show it again and take the focus from the filter.
  if (done && done.list !== list) setDone(null)
  const total = counts ? (status ? (counts[status] ?? 0) : Object.values(counts).reduce((sum, n) => sum + n, 0)) : null
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader
        title="Đơn từ"
        actions={
          hrOps ? (
            <Button size="touch" asChild>
              <Link to={HR_PATH.fileOnBehalf}>Tạo đơn thay</Link>
            </Button>
          ) : undefined
        }
      />
      <RequestTabs />
      <div className="flex min-w-0 flex-col gap-3">
        <StatusChips params={params} counts={counts} />
        <Filters filter={filter} onChange={(next) => setParams((previous) => narrow(previous, next), { replace: true })} />
        <p role="status" className="sr-only">
          {filtered && total !== null ? `${formatNumber(total)} đơn khớp bộ lọc` : ''}
        </p>
      </div>
      {done?.list === list ? <BulkResult outcome={done.outcome} /> : null}
      {/* A page more: the rows shown so far stay, with what is ticked in them. */}
      <QueryState query={pages > 1 ? { ...query, loading: false } : query}>
        {(rows) => (
          <RequestList
            key={list}
            rows={rows}
            total={total}
            status={status}
            filtered={filtered}
            more={more}
            loading={query.loading}
            onApproved={(outcome) => {
              setDone({ list, outcome })
              query.reload()
              summary.reload()
            }}
          />
        )}
      </QueryState>
    </div>
  )
}

const TAB = 'inline-flex items-end border-b-2 border-transparent px-1 pb-2 mobile:min-h-11 text-[13.5px] text-fg-2 no-underline hover:text-fg aria-[current=page]:border-fg aria-[current=page]:font-medium aria-[current=page]:text-fg'

/** HR's two lists of requests: all of them, and the approved leave still to post. The board sees no tabs. */
export function RequestTabs() {
  if (!useHrOps()) return null
  return (
    <nav aria-label="Danh sách" className="flex gap-4 border-b border-divider">
      <NavLink end to={HR_PATH.requests} className={TAB}>
        Tất cả đơn
      </NavLink>
      <NavLink to={HR_PATH.leaveToSubmit} className={TAB}>
        Phép chờ ghi sổ
      </NavLink>
    </nav>
  )
}

function Filters({ filter, onChange }: { filter: HrRequestFilter; onChange: (next: Record<string, string>) => void }) {
  const choices = useHrRequestFilters().data
  return (
    <div className="flex flex-wrap items-end gap-3">
      <NameBox name={filter.name} onName={(q) => onChange({ q })} />
      <Choice label="Loại đơn" value={filter.type} options={choices?.types} onValue={(type) => onChange({ type })} />
      <Choice label="Phòng ban" value={filter.department} options={choices?.departments} onValue={(department) => onChange({ department })} />
    </div>
  )
}

const TYPING_PAUSE = 300

/** Asks the server once the typing pauses. The box keeps its own text: the address follows too late for fast typing. */
function NameBox({ name, onName }: { name: string; onName: (name: string) => void }) {
  const [typed, setTyped] = useState(name)
  const sent = useRef(name)
  const timer = useRef<number | undefined>(undefined)
  // The latest one: another filter may change the address between the typing and the pause.
  const send = useRef(onName)
  useEffect(() => {
    send.current = onName
  })
  useEffect(() => {
    if (name === sent.current) return
    window.clearTimeout(timer.current)
    sent.current = name
    setTyped(name)
  }, [name])
  useEffect(() => () => window.clearTimeout(timer.current), [])
  return (
    <Field label="Tìm theo tên" className="w-[220px] mobile:w-full">
      <Input
        type="search"
        value={typed}
        maxLength={80}
        onChange={(event) => {
          const text = event.target.value
          setTyped(text)
          window.clearTimeout(timer.current)
          timer.current = window.setTimeout(() => {
            sent.current = text.trim()
            send.current(sent.current)
          }, TYPING_PAUSE)
        }}
      />
    </Field>
  )
}

function Choice({ label, value, options = [], onValue }: { label: string; value: string; options?: string[]; onValue: (value: string) => void }) {
  return (
    <Field label={label} className="w-[220px] mobile:w-auto mobile:min-w-0 mobile:flex-1">
      <Select value={value} onChange={(event) => onValue(event.target.value)}>
        <option value="">Tất cả</option>
        {/* One the address names and the choices do not have: shown, so it can be taken off. */}
        {(value && !options.includes(value) ? [value, ...options] : options).map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </Select>
    </Field>
  )
}

/** One chip per status with how many requests it holds; the chip of the address's status is the current one. The other filters stay. */
function StatusChips({ params, counts }: { params: URLSearchParams; counts: HrRequestSummary['by_status'] | undefined }) {
  const status = params.get('status') ?? ''
  const all = counts ? formatNumber(Object.values(counts).reduce((sum, n) => sum + n, 0)) : null
  const chips = [{ value: '', label: 'Tất cả', n: all }, ...Object.entries(REQUEST_STATUS_LABEL).map(([value, label]) => ({ value, label, n: counts ? formatNumber(counts[value] ?? 0) : null }))]
  return (
    <nav aria-label="Trạng thái" className="flex flex-wrap gap-2">
      {chips.map(({ value, label, n }) => (
        <Link
          key={value}
          to={`?${narrow(params, { status: value })}`}
          replace
          aria-current={value === status ? 'page' : undefined}
          className={`${CHIP} aria-[current=page]:border-fg aria-[current=page]:bg-selected aria-[current=page]:font-medium`}
        >
          {label}
          {n === null ? null : <span className="text-muted">{n}</span>}
        </Link>
      ))}
    </nav>
  )
}

/** The rows of a list of requests, as a table or as cards on a phone, with the ticks and the bar that approve several. `more`: asks for a page more. */
export function RequestList({
  rows,
  total,
  status,
  filtered = false,
  more,
  loading = false,
  onApproved,
}: {
  rows: HrRequestRow[]
  total: number | null
  status: string
  filtered?: boolean
  more?: () => void
  loading?: boolean
  onApproved: (outcome: BulkOutcome) => void
}) {
  const phone = useMediaQuery(MOBILE_QUERY)
  // The list this request was opened from, so its page can lead back here after a decision.
  const { pathname, search } = useLocation()
  const back = { path: pathname, list: search }
  const navigate = useNavigate()
  // The name is the one link of a row; a pointer may press anywhere on it. A text being selected and a click with a key
  // held (a new tab, from the name) stay what they are.
  const openRow = (name: string) => (event: MouseEvent) => {
    if (window.getSelection()?.toString()) return
    onPlainClick(() => void navigate(requestPath(name, false), { state: back }))(event)
  }
  const picked = usePicked(status === 'Pending' ? rows : [])
  const ticks = picked.offered.length > 0
  const tick = (row: HrRequestRow, className?: string) =>
    ticks && row.can_bulk ? (
      <Checkbox
        aria-label={`Chọn đơn: ${rowText(row)}`}
        checked={picked.has(row.name)}
        disabled={picked.full && !picked.has(row.name)}
        onCheckedChange={() => picked.toggle(row.name)}
        className={className}
      />
    ) : null
  if (!rows.length)
    return (
      <Panel label="Đơn từ">
        <Empty>{filtered ? 'Không có đơn nào khớp bộ lọc.' : status ? 'Không có đơn nào ở trạng thái này.' : 'Chưa có đơn nào.'}</Empty>
        {status || filtered ? (
          <div className="px-4 pb-4">
            <Button size="touch" asChild>
              <Link to={`?${filtered ? narrow(new URLSearchParams(search), NO_FILTER) : ''}`} replace>
                Xoá lọc
              </Link>
            </Button>
          </div>
        ) : null}
      </Panel>
    )
  // Without the counts, a full page means there may be more.
  const hasMore = more && (total === null ? rows.length % REQUEST_PAGE === 0 : total > rows.length)
  return (
    <>
      {phone && ticks ? (
        <label className="-mb-3 flex min-h-11 items-center gap-2.5 self-start text-[13.5px]">
          <Checkbox checked={picked.all} onCheckedChange={picked.toggleAll} />
          Chọn tất cả
        </label>
      ) : null}
      {phone ? (
        <ul aria-label="Đơn từ" className="m-0 flex list-none flex-col gap-3 p-0">
          {rows.map((row) => (
            <li key={row.name} className="relative">
              <Link to={requestPath(row.name, false)} state={back} className="flex flex-col gap-1 rounded-card border border-line bg-surface p-3 text-fg no-underline">
                <span className={cn('flex flex-wrap items-center justify-between gap-2', ticks && 'pr-9')}>
                  <span className="flex min-w-0 items-center gap-2 font-medium">
                    <PersonAvatar name={row.employee_name} />
                    {row.employee_name}
                  </span>
                  {status ? null : <RequestBadge row={row} />}
                </span>
                <span className="text-[13.5px]">{row.request_type ?? 'Đơn riêng tư'}</span>
                {row.items ? <span className="text-[12.5px] text-muted [overflow-wrap:anywhere]">{itemsText(row.items)}</span> : null}
                <span className="text-[12.5px] text-muted">{spanText(row.start_at, row.end_at, row.session)}</span>
                {row.waiting_days === null ? null : (
                  <span className="text-[12.5px] text-muted">
                    <Waited label={`Đã chờ ${waitedLabel(row.waiting_days).toLowerCase()}`} overdue={row.overdue} />
                  </span>
                )}
              </Link>
              {/* Beside the link, not in it; the hit area of the box fills the corner of the card. */}
              {tick(row, 'absolute right-3 top-3')}
            </li>
          ))}
        </ul>
      ) : (
        <Panel label="Đơn từ">
          <table aria-label="Đơn từ" className={TABLE}>
            <thead>
              <tr>
                {ticks ? (
                  <th className={cn(TH, 'w-0 pr-0')}>
                    <Checkbox aria-label="Chọn tất cả" checked={picked.all} onCheckedChange={picked.toggleAll} />
                  </th>
                ) : null}
                <th className={TH}>Nhân viên</th>
                <th className={TH}>Loại đơn</th>
                <th className={TH}>Thời gian</th>
                {status ? null : <th className={TH}>Trạng thái</th>}
                <th className={TH}>Đã chờ</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name} onClick={openRow(row.name)} className="cursor-pointer border-t border-divider hover:bg-selected">
                  {ticks ? (
                    <td className={cn(CELL, 'w-0 cursor-default pr-0')} onClick={(event) => event.stopPropagation()}>
                      {tick(row)}
                    </td>
                  ) : null}
                  <td className={CELL}>
                    <span className="flex items-center gap-2.5">
                      <PersonAvatar name={row.employee_name} />
                      <Link to={requestPath(row.name, false)} state={back} className="font-medium text-fg underline-offset-2 hover:underline">
                        {row.employee_name}
                      </Link>
                    </span>
                  </td>
                  <td className={CELL}>
                    {row.request_type ?? 'Đơn riêng tư'}
                    {row.items ? <div className="text-[12.5px] text-muted [overflow-wrap:anywhere]">{itemsText(row.items)}</div> : null}
                  </td>
                  <td className={CELL}>{spanText(row.start_at, row.end_at, row.session)}</td>
                  {status ? null : (
                    <td className={CELL}>
                      <RequestBadge row={row} />
                    </td>
                  )}
                  <td className={CELL}>{row.waiting_days === null ? '—' : <Waited label={waitedLabel(row.waiting_days)} overdue={row.overdue} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}
      {hasMore ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button size="touch" disabled={loading} onClick={more}>
            {loading ? 'Đang tải…' : 'Tải thêm'}
          </Button>
          {total === null ? null : <span className="text-[13.5px] text-muted">{`Hiện ${formatNumber(rows.length)} trong ${formatNumber(total)} đơn.`}</span>}
        </div>
      ) : null}
      <ApproveBar
        rows={picked.chosen}
        onClear={picked.clear}
        onDone={(outcome) => {
          picked.clear()
          onApproved(outcome)
        }}
      />
    </>
  )
}

const RequestBadge = ({ row }: { row: HrRequestRow }) => (
  <StatusBadge label={statusLabel(REQUEST_STATUS_LABEL, row.status)} tone={REQUEST_TONE[row.status as keyof typeof REQUEST_TONE] ?? 'neutral'} />
)

const Waited = ({ label, overdue }: { label: string; overdue: boolean }) => (
  <span className="inline-flex flex-wrap items-center gap-1.5">
    {label}
    {overdue ? <Badge tone="warn">Quá hạn</Badge> : null}
  </span>
)
