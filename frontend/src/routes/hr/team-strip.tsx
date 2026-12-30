import { useState } from 'react'
import { Button, addDays, cn } from '@vet/ui'
import { spanText } from '../../lib/hr-api'
import type { RequestTeam, TeamAbsence } from '../../types/hr'

const WEEKDAY = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7']
const weekday = (day: string): number => new Date(`${day}T00:00:00Z`).getUTCDay()

/** The names beside the days, above them on a phone: twelve days then keep a readable width. */
const ROW = 'grid grid-cols-[150px_minmax(0,1fr)] items-center gap-x-3 mobile:grid-cols-1'
/** A pending absence is hatched and an approved one solid, so the two differ without their colour. */
export const BAR = {
  Pending: 'border border-warn-dot bg-[repeating-linear-gradient(135deg,var(--vet-warn-dot)_0_2px,transparent_2px_6px)]',
  Approved: 'border border-success-dot bg-success-dot',
} as const
const STATUS = { Pending: 'Chờ duyệt', Approved: 'Đã duyệt' } as const
/** More people than this fold, so the buttons below stay near. */
const FOLD = 5

/** Who else of the team is away in the weeks around a request (`from` to `to`): one row a person, a bar on their days. */
export function TeamStrip({ team, from, to }: { team: RequestTeam; from: string; to: string }) {
  const [all, setAll] = useState(false)
  // shortcut: two people of one team with the same name share a row; the server sends no key of a person.
  const people = new Map<string, TeamAbsence[]>()
  for (const absence of team.away) people.set(absence.employee_name, [...(people.get(absence.employee_name) ?? []), absence])
  const cut = to > team.to
  if (!people.size) return <p className="m-0 text-[13.5px] text-muted">{cut ? 'Không ai trong nhóm nghỉ trong 14 ngày đầu của đơn.' : 'Không ai trong nhóm nghỉ những ngày này.'}</p>

  const days: string[] = []
  // Nobody works on a Sunday: it shows only when the request starts or ends on it.
  for (let day = team.from; day <= team.to; day = addDays(day, 1)) if (weekday(day) !== 0 || day === from || day === to) days.push(day)
  const columns = { gridTemplateColumns: `repeat(${days.length}, minmax(0, 1fr))` }
  const asked = (day: string) => day >= from && day <= to
  const shown = [...people].slice(0, all ? undefined : FOLD)
  const statuses = (['Approved', 'Pending'] as const).filter((status) => team.away.some((absence) => absence.status === status))

  return (
    <section aria-label="Cùng nhóm nghỉ" className="flex flex-col gap-2">
      <h3 className="m-0 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
        {`Cùng nhóm nghỉ (${people.size}/${team.size} người)${cut ? ' · 14 ngày đầu' : ''}`}
      </h3>
      <div aria-hidden className={ROW}>
        <span className="mobile:hidden" />
        <div className="grid" style={columns}>
          {days.map((day, index) => (
            <span key={day} data-asked={asked(day) || undefined} className={cn('mx-px flex flex-col items-center rounded-control py-0.5 text-[12px] leading-tight text-muted', asked(day) && 'bg-ink font-medium text-on-ink')}>
              <span>{WEEKDAY[weekday(day)]}</span>
              <span>{dayLabel(day, index === 0)}</span>
            </span>
          ))}
        </div>
      </div>
      <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
        {shown.map(([name, absences]) => (
          <li key={name} className={ROW}>
            <span className="text-[13px] [overflow-wrap:anywhere]">
              {name}
              <span className="sr-only">{`: ${absences.map((absence) => `${spanText(absence.from, absence.to, absence.session)}, ${STATUS[absence.status].toLowerCase()}`).join('; ')}`}</span>
            </span>
            <div aria-hidden className="grid h-5" style={columns}>
              {days.map((day, index) => (
                <span key={day} style={{ gridColumn: index + 1, gridRow: 1 }} className={cn('mx-px rounded-[4px] bg-selected', asked(day) && 'bg-info-bg')} />
              ))}
              {absences.map((absence, index) => (
                <Bar key={index} absence={absence} days={days} />
              ))}
            </div>
          </li>
        ))}
      </ul>
      {people.size > shown.length ? (
        <Button variant="ghost" size="touch" className="self-start" onClick={() => setAll(true)}>
          {`Xem thêm ${people.size - shown.length} người`}
        </Button>
      ) : null}
      {team.more ? <p className="m-0 text-[13px] text-muted">Có thể còn người khác nghỉ: danh sách quá dài nên chỉ hiện một phần.</p> : null}
      <p aria-hidden className="m-0 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted">
        <Key className="bg-ink">Ngày của đơn này</Key>
        {statuses.map((status) => (
          <Key key={status} className={BAR[status]}>
            {STATUS[status]}
          </Key>
        ))}
      </p>
    </section>
  )
}

/** "17", with the month on the first day shown and where a month starts: "15/2". */
const dayLabel = (day: string, first: boolean): string => {
  const date = String(Number(day.slice(8)))
  return first || date === '1' ? `${date}/${Number(day.slice(5, 7))}` : date
}

/** The bar of one absence over its days; half a day takes the half of its cell. Nothing on a day the strip leaves out. */
function Bar({ absence, days }: { absence: TeamAbsence; days: string[] }) {
  const covered = days.filter((day) => day >= absence.from && day <= absence.to)
  if (!covered.length) return null
  const start = days.indexOf(covered[0]!)
  const half = absence.session !== null
  return (
    <span
      data-status={absence.status}
      style={{ gridColumn: `${start + 1} / span ${covered.length}`, gridRow: 1 }}
      className={cn('mx-0.5 h-3 self-center rounded-[4px]', BAR[absence.status], half && 'w-[calc(50%-2px)]', half && absence.session === 'Chiều' && 'justify-self-end')}
    />
  )
}

export const Key = ({ className, children }: { className: string; children: string }) => (
  <span className="inline-flex items-center gap-1.5">
    <span className={cn('h-3 w-4 rounded-[4px]', className)} />
    {children}
  </span>
)
