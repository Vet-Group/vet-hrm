import { useState } from 'react'
import { Button, QueryState, formatNumber, type Query } from '@vet/ui'
import { HR_METHOD } from '../../lib/hr-api'
import type { Presence, PresenceOpen, PresencePerson } from '../../types/hr'
import { Empty, Panel } from './table'

/** The list "Vắng hôm nay" of the panel "Vắng mặt": the names of who is on leave stand there, once on the page. */
export const AWAY_TODAY = 'vang-hom-nay'

/** The names of a group shown before "Xem tất cả". */
const SHOWN = 6

const DAY_OFF = { sunday: 'Hôm nay là Chủ nhật, không ai phải chấm công.', closed: 'Hôm nay chưa có số liệu.' }

/** "Chấm công hôm nay": how many people are in, late, not in yet or away, then the names to ask about. */
export function PresencePanel({ query }: { query: Query<Presence> }) {
  // The shell may be newer than the server, which then names the method it does not have.
  const unknown = query.error?.kind === 'server' && query.error.detail?.includes(HR_METHOD.presence)
  return (
    <Panel label="Chấm công hôm nay">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 px-4 py-3">
        <h2 className="m-0 text-[15px] font-semibold">Chấm công hôm nay</h2>
        {query.data ? <span className="text-[13px] text-muted">{`Cập nhật lúc ${query.data.now.slice(11, 16)}`}</span> : null}
      </div>
      {unknown ? (
        <Empty>Máy chủ chưa có phần này. Số liệu sẽ hiện sau lần cập nhật ERP tới.</Empty>
      ) : (
        <QueryState query={query} rows={3}>
          {(data) => (data.state === 'open' ? <Figures data={data} /> : <Empty>{data.state === 'holiday' ? `Hôm nay nghỉ lễ${data.holiday ? ` (${data.holiday})` : ''}, không ai phải chấm công.` : DAY_OFF[data.state]}</Empty>)}
        </QueryState>
      )}
    </Panel>
  )
}

function Figures({ data }: { data: PresenceOpen }) {
  const { expected, punched, waiting, away, late, no_in, missing, starts_at } = data
  if (!expected && !away) return <Empty>Hôm nay không ai phải chấm công.</Empty>
  const parts = [
    { label: 'Đã vào', count: punched - late.length, fill: 'bg-success-dot' },
    { label: 'Vào trễ', count: late.length, fill: 'bg-warn-dot' },
    { label: 'Chưa chấm', count: missing.length, fill: 'bg-critical-dot' },
    { label: 'Chưa đến giờ', count: waiting, fill: 'bg-line-control' },
    { label: 'Nghỉ hoặc có đơn cả ngày', count: away, fill: 'bg-info', to: `#${AWAY_TODAY}` },
  ].filter(({ count }) => count > 0)
  return (
    <>
      <div className="flex flex-col gap-2.5 px-4 pb-3">
        {expected ? (
          <p className="m-0 text-[14px]">
            <span className="text-[22px] font-semibold tabular-nums">{`${formatNumber(punched)}/${formatNumber(expected)}`}</span> người đã chấm công
            {starts_at ? <span className="text-muted">{` · vào ca lúc ${starts_at}`}</span> : null}
          </p>
        ) : null}
        {/* The legend below says the same in words. */}
        <div aria-hidden className="flex h-3 gap-0.5">
          {parts.map(({ label, count, fill }) => (
            <span key={label} className={`min-w-1 rounded-[3px] ${fill}`} style={{ flexGrow: count, flexBasis: 0 }} />
          ))}
        </div>
        <ul aria-label="Chấm công hôm nay" className="m-0 flex list-none flex-wrap items-center gap-x-5 gap-y-1 p-0 text-[13.5px]">
          {parts.map(({ label, count, fill, to }) => (
            <li key={label} className="flex items-center gap-1.5">
              <span aria-hidden className={`inline-block size-2.5 rounded-[3px] ${fill}`} />
              {label} <span className="font-semibold tabular-nums">{formatNumber(count)}</span>
              {/* Not everybody counted is in that list (an approved explanation is no absence), so the link names the list. */}
              {to ? (
                <a href={to} className="inline-flex items-center text-fg underline underline-offset-2 mobile:min-h-11">
                  Xem “Vắng hôm nay”
                </a>
              ) : null}
            </li>
          ))}
        </ul>
      </div>
      <People title="Chưa chấm công" rows={missing} note={(row) => [row.late_request ? 'có đơn đi trễ' : null, row.uncounted_punch ? 'có lần chấm không được tính' : null].filter(Boolean).join(' · ')} />
      <People title="Vào trễ" rows={late} note={(row) => (row.no_credit ? `${row.time} · buổi này không tính công` : row.time)} />
      <People title="Chưa có giờ vào" rows={no_in} note={(row) => `chấm lần đầu ${row.time}`} />
    </>
  )
}

/** The people of one group by department, the first ones until "Xem tất cả"; nothing when there is nobody. */
function People<T extends PresencePerson>({ title, rows, note }: { title: string; rows: T[]; note: (row: T) => string }) {
  const [all, setAll] = useState(false)
  if (!rows.length) return null
  return (
    <div className="border-t border-divider px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-x-3">
        <h3 className="m-0 text-[12.5px] font-medium text-muted">{title}</h3>
        {rows.length > SHOWN ? (
          <Button size="touch" aria-expanded={all} aria-label={`${all ? 'Thu gọn' : 'Xem tất cả'}: ${title}`} onClick={() => setAll(!all)}>
            {all ? 'Thu gọn' : 'Xem tất cả'}
          </Button>
        ) : null}
      </div>
      <ul aria-label={title} className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(min(100%,17rem),1fr))] gap-x-6 gap-y-2 p-0 pt-2 text-[13.5px]">
        {(all ? rows : rows.slice(0, SHOWN)).map((row) => {
          const facts = [row.department, note(row)].filter(Boolean).join(' · ')
          return (
            <li key={row.employee} className="min-w-0">
              <span className="font-medium">{row.employee_name}</span>
              {facts ? <span className="block text-[13px] text-muted">{facts}</span> : null}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
