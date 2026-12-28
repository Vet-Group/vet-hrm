import { useMemo, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { Button, Field, MOBILE_QUERY, PageHeader, QueryState, Select, cn, formatDate, formatNumber, todayInVietnam, useMediaQuery } from '@vet/ui'
import { askedMonth } from '../../lib/attendance-api'
import { WEEKDAYS, moveMonth, weekdayName, weekdayOf } from '../../lib/calendar'
import { HR_PATH, REQUEST_STATUS_LABEL, monthInText, monthLabel, useTeamCalendar } from '../../lib/hr-api'
import { absencesOn, peakOf, teamDays, type Absence, type TeamDay } from '../../lib/team-calendar'
import type { TeamCalendar, TeamCalendarPerson } from '../../types/hr'
import { MonthGrid, dayCell } from './month-grid'
import { Empty, Panel, REQUEST_TONE, StatusBadge } from './table'
import { BAR, Key } from './team-strip'

/** "Lịch nghỉ": who is away on each day of a month. HR reads everyone or a department, a direct manager their own team (the server decides which). */
export function HrTeamCalendar() {
  const [params, setParams] = useSearchParams()
  const month = askedMonth(params.get('month'))
  const department = params.get('department') ?? ''
  const query = useTeamCalendar(month, department)
  const set = (name: 'month' | 'department', value: string) =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous)
        if (value) next.set(name, value)
        else next.delete(name)
        return next
      },
      { replace: true },
    )
  // A department the server refuses stays in the list, so it can be taken off.
  const departments = query.data ? query.data.departments : department ? [department] : null
  const now = todayInVietnam().slice(0, 7)
  const { first_month: first, last_month: last } = query.data ?? {}
  // No entry of the menu leads to a manager's calendar; on a phone the tabs above do the way back.
  const ofManager = useLocation().pathname === HR_PATH.myTeam
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader
        title={ofManager ? 'Lịch nghỉ của nhóm' : 'Lịch nghỉ'}
        actions={
          ofManager ? (
            <Button size="touch" variant="ghost" className="mobile:hidden" asChild>
              <Link to={HR_PATH.myHome}>Về Chấm công</Link>
            </Button>
          ) : undefined
        }
      />
      <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
        <div role="group" aria-label="Tháng" className="flex items-center gap-1">
          <Button size="icon" variant="ghost" aria-label="Tháng trước" disabled={!!first && month <= first} onClick={() => set('month', moveMonth(month, -1))}>
            ‹
          </Button>
          <span aria-live="polite" className="min-w-[112px] text-center text-[14px] font-medium tabular-nums">
            {monthLabel(month)}
          </span>
          <Button size="icon" variant="ghost" aria-label="Tháng sau" disabled={!!last && month >= last} onClick={() => set('month', moveMonth(month, 1))}>
            ›
          </Button>
          <Button size="touch" variant="ghost" disabled={month === now} onClick={() => set('month', '')}>
            Tháng này
          </Button>
        </div>
        {departments ? (
          <Field label="Phòng ban" className="w-[240px] mobile:w-full">
            <Select value={department} onChange={(event) => set('department', event.target.value)}>
              <option value="">Tất cả</option>
              {departments.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
      </div>
      {/* The month before stays, dimmed, while another one loads. */}
      <QueryState query={{ ...query, loading: query.loading && !query.data }}>
        {(calendar) => (
          <div aria-busy={query.loading} className={cn('flex min-w-0 flex-col gap-3 transition-opacity duration-150 motion-reduce:transition-none', query.loading && 'opacity-60')}>
            <Month key={calendar.month} calendar={calendar} />
          </div>
        )}
      </QueryState>
    </div>
  )
}

/** "06/01" */
const shortDate = (date: string): string => formatDate(date).slice(0, 5)

function Month({ calendar }: { calendar: TeamCalendar }) {
  const phone = useMediaQuery(MOBILE_QUERY)
  const days = useMemo(() => teamDays(calendar), [calendar])
  const peak = useMemo(() => peakOf(days), [days])
  if (!calendar.people.length)
    return (
      <Panel label="Lịch nghỉ">
        <Empty>{`Không ai nghỉ trong ${monthInText(calendar.month)}.`}</Empty>
      </Panel>
    )
  // Like the counts of the days: an absence of Sundays and holidays alone takes nobody from work.
  const away = calendar.people.filter(({ absences }) => days.some(({ date, off }) => !off && absencesOn(absences, date).length)).length
  const busiest = peak?.dates ?? []
  const Days = phone ? PhoneMonth : TeamGrid
  return (
    <>
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 className="m-0 text-[15px] font-semibold">{`${formatNumber(away)}/${formatNumber(calendar.size)} người nghỉ trong ${monthInText(calendar.month)}`}</h2>
        {peak ? (
          <p className="m-0 text-[13.5px] text-fg-2">
            {`Nhiều nhất ${peak.count} người: ${busiest.slice(0, 3).map((date) => `${WEEKDAYS[weekdayOf(date)]?.short} ${shortDate(date)}`).join(', ')}${busiest.length > 3 ? ` và ${busiest.length - 3} ngày khác` : ''}`}
          </p>
        ) : null}
      </div>
      {calendar.more ? <p className="m-0 text-[13px] text-warn">Có thể còn người khác nghỉ: danh sách quá dài nên chỉ hiện một phần.</p> : null}
      <Days calendar={calendar} days={days} peak={busiest} />
    </>
  )
}

interface DaysProps {
  calendar: TeamCalendar
  days: TeamDay[]
  /** The days with the most people away. */
  peak: string[]
}

const absenceText = ({ status, session }: Absence): string => `${REQUEST_STATUS_LABEL[status]}${session ? `, buổi ${session.toLowerCase()}` : ''}`

/** Widths in px: the name and 31 days are 955, so a month fits a 1366px screen beside the open menu. */
const NAME = 180
const DAY = 25
const shade = ({ off }: TeamDay): string => (off ? (off.word === 'Lễ' ? 'bg-neutral-bg' : 'bg-selected') : 'bg-surface')
const edge = (date: string, today: string): string => (date === today ? 'border-x border-x-fg-2' : '')

/** People by day of the month. The days, the counts and the names stay in view. */
function TeamGrid({ calendar, days, peak }: DaysProps) {
  const today = todayInVietnam()
  const label = `Lịch nghỉ ${monthInText(calendar.month)}`
  const shown = calendar.people.flatMap(({ absences }) => absences)
  return (
    <>
      <Panel label={label}>
        {/* Focusable, so the keyboard scrolls it too. */}
        <div tabIndex={0} role="group" aria-label={`Bảng ${label.toLowerCase()}`} className="max-h-[max(320px,calc(100dvh-96px))] overflow-auto">
          <table aria-label={label} style={{ minWidth: NAME + DAY * days.length }} className="w-full table-fixed border-separate border-spacing-0 text-[13px]">
            <thead className="sticky top-0 z-20">
              <tr>
                <th scope="col" style={{ width: NAME }} className="sticky left-0 z-10 bg-surface px-3 py-1.5 text-left text-[12.5px] font-medium text-muted">
                  Nhân viên
                </th>
                {days.map((day) => (
                  <th
                    key={day.date}
                    scope="col"
                    aria-current={day.date === today ? 'date' : undefined}
                    aria-label={dayName(day, today)}
                    title={dayName(day, today)}
                    className={cn('py-1.5 text-center text-[12px] font-normal text-muted', shade(day), edge(day.date, today), day.date === today && 'border-t border-t-fg-2 text-fg')}
                  >
                    <span className={cn('block text-[12.5px] font-medium tabular-nums', day.date === today && 'font-semibold')}>{Number(day.date.slice(8))}</span>
                    <span className="block">{day.off?.word ?? WEEKDAYS[weekdayOf(day.date)]?.short}</span>
                  </th>
                ))}
              </tr>
              <tr>
                <th scope="row" className="sticky left-0 z-10 border-y border-line bg-surface px-3 py-1.5 text-left text-[12.5px] font-medium">
                  Số người nghỉ
                </th>
                {days.map((day) => {
                  const most = peak.includes(day.date)
                  return (
                    <td key={day.date} className={cn('relative border-y border-line p-0 text-center tabular-nums', shade(day), edge(day.date, today))}>
                      {day.off || !day.away.length ? null : (
                        <span className={cn('inline-flex h-6 min-w-5 items-center justify-center rounded-control', most && 'bg-warn-bg font-semibold text-warn underline underline-offset-2')}>
                          {day.away.length}
                          {most ? <span className="sr-only"> nhiều nhất</span> : null}
                        </span>
                      )}
                    </td>
                  )
                })}
              </tr>
            </thead>
            <tbody>
              {calendar.people.map((person, index) => (
                <PersonRow key={index} person={person} days={days} today={today} />
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      {shown.length ? (
        <p aria-hidden className="m-0 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted">
          {(['Approved', 'Pending'] as const).map((status) =>
            shown.some((absence) => absence.status === status) ? (
              <Key key={status} className={BAR[status]}>
                {REQUEST_STATUS_LABEL[status]!}
              </Key>
            ) : null,
          )}
          {shown.some(({ session }) => session) ? <Key className={cn(BAR.Approved, 'w-2')}>Nửa ngày</Key> : null}
        </p>
      ) : null}
    </>
  )
}

const dayName = (day: TeamDay, today: string): string =>
  `${weekdayName(day.date)}, ${formatDate(day.date)}${day.off?.word === 'Lễ' ? `, ${day.off.label}` : ''}${day.date === today ? ', hôm nay' : ''}`

function PersonRow({ person, days, today }: { person: TeamCalendarPerson; days: TeamDay[]; today: string }) {
  return (
    <tr className="group h-10">
      <th scope="row" className="sticky left-0 z-10 border-t border-divider bg-surface px-3 py-1 text-left leading-4 font-normal [overflow-wrap:anywhere] group-first:border-t-0 group-hover:bg-selected">
        {person.employee_name}
      </th>
      {days.map((day) => {
        const absences = absencesOn(person.absences, day.date)
        const text = absences.map(absenceText).join('; ')
        return (
          <td
            key={day.date}
            title={text ? `${person.employee_name}, ${shortDate(day.date)}: ${text}` : undefined}
            className={cn('relative border-t border-divider p-0 group-first:border-t-0', shade(day), !day.off && 'group-hover:bg-selected', edge(day.date, today))}
          >
            {text ? (
              <>
                <span className="sr-only">{text}</span>
                <span aria-hidden className="mx-0.5 grid h-4 grid-cols-2 gap-px">
                  {absences.map(({ session, status }) => (
                    <span key={session ?? ''} data-status={status} className={cn('rounded-[4px]', BAR[status], session === null ? 'col-span-2' : session === 'Chiều' && 'col-start-2')} />
                  ))}
                </span>
              </>
            ) : null}
          </td>
        )
      })}
    </tr>
  )
}

/** The phone's month: how many are away each day, and who on the chosen one. */
function PhoneMonth({ calendar, days, peak }: DaysProps) {
  const today = todayInVietnam()
  const [chosen, setChosen] = useState(() => (days.some(({ date }) => date === today) ? today : (peak[0] ?? days.find(({ off, away }) => !off && away.length)?.date ?? days[0]!.date)))
  const byDate = new Map(days.map((day) => [day.date, day]))
  const day = byDate.get(chosen)!
  // Of everyone, or when the list is cut, the people without an absence are not all here.
  const others = calendar.everyone || calendar.more ? [] : calendar.people.filter(({ absences }) => !absencesOn(absences, chosen).length)
  return (
    <>
      <div className="rounded-card border border-line bg-surface p-2">
        <MonthGrid
          month={calendar.month}
          label={`Lịch nghỉ ${monthInText(calendar.month)}`}
          day={(date) => {
            const { off, away } = byDate.get(date)!
            const most = peak.includes(date)
            const says = off?.word === 'Lễ' ? off.label : off ? '' : away.length ? `${away.length} người nghỉ${most ? ', nhiều nhất' : ''}` : 'không ai nghỉ'
            return (
              <button
                type="button"
                aria-pressed={date === chosen}
                aria-label={`${weekdayName(date)}, ${formatDate(date)}${says ? `: ${says}` : ''}`}
                onClick={() => setChosen(date)}
                className={dayCell(cn('cursor-pointer transition-opacity', off && 'bg-selected text-muted', date === chosen && 'border-ink font-semibold'))}
              >
                {Number(date.slice(8))}
                <span className={cn('min-h-4 min-w-5 rounded-pill px-1 text-center text-[12px]', off || !away.length ? 'font-normal text-muted' : most ? 'bg-warn-bg font-semibold text-warn underline underline-offset-2' : 'bg-info-bg font-medium text-info')}>
                  {off ? off.word : away.length || ''}
                </span>
              </button>
            )
          }}
        />
      </div>
      <section aria-live="polite" aria-label={`Ngày ${formatDate(chosen)}`} className="flex flex-col rounded-card border border-line bg-surface">
        <h3 className="m-0 px-4 py-3 text-[14px] font-medium">{`${weekdayName(chosen)}, ${formatDate(chosen)}${day.off?.word === 'Lễ' ? ` · ${day.off.label}` : ''}`}</h3>
        {day.away.length ? (
          <ul aria-label="Người nghỉ" className="m-0 list-none p-0">
            {day.away.map(({ name, absences }, index) => (
              <li key={index} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-divider px-4 py-2.5">
                <span className="text-[13.5px] font-medium [overflow-wrap:anywhere]">{name}</span>
                <span className="flex flex-wrap gap-1">
                  {absences.map((absence) => (
                    <StatusBadge key={absence.session ?? ''} label={absenceText(absence)} tone={REQUEST_TONE[absence.status]} />
                  ))}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="m-0 border-t border-divider px-4 py-3 text-[13.5px] text-muted">Không ai nghỉ.</p>
        )}
        {others.length ? <p className="m-0 border-t border-divider px-4 py-3 text-[13px] text-muted">{`Không có đơn nghỉ (${others.length}): ${others.map(({ employee_name }) => employee_name).join(', ')}`}</p> : null}
      </section>
    </>
  )
}
