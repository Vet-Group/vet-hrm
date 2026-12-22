import { Badge, formatNumber } from '@vet/ui'
import { CHIP, CHIP_ORDER, WEEKDAY, daysOf } from '../../lib/attendance-api'
import type { BoardPerson, BoardTotals, Chip } from '../../types/attendance'
import { TD, TH } from './table'

const SUNDAY = 0
const NUMBER = 'tabular-nums'

/** The totals of a month in the order the screen reads them: label and value. */
export function totalsOf(totals: BoardTotals): [string, string][] {
  return [
    ['Công chấm', formatNumber(totals.punch_total)],
    ['Công đơn', formatNumber(totals.request_total)],
    ['Công lễ', formatNumber(totals.holiday_credit)],
    ['HR thêm', formatNumber(totals.manual_extra)],
    ['Ghi đè', totals.override_total === null ? '—' : formatNumber(totals.override_total)],
  ]
}

const words = (chips: Chip[]): string => chips.map((chip) => CHIP[chip].label).join(', ')

/** What a legend and a cell share: the letter of a chip on its tone, the words kept for a screen reader and a hover. */
export function ChipMark({ chip }: { chip: Chip }) {
  return (
    <span title={CHIP[chip].label} aria-hidden className={`inline-flex min-w-5 justify-center rounded-pill px-1 text-[12px] font-medium ${CHIP[chip].box}`}>
      {CHIP[chip].letter}
    </span>
  )
}

export function Legend() {
  return (
    <ul aria-label="Chú giải" className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0 text-[13px] text-muted">
      {CHIP_ORDER.map((chip) => (
        <li key={chip} className="flex items-center gap-1.5">
          <ChipMark chip={chip} />
          <span>{CHIP[chip].label}</span>
        </li>
      ))}
    </ul>
  )
}

function StateBadges({ person }: { person: BoardPerson }) {
  return (
  <>
    {person.blocked ? <Badge tone="danger">{`${person.unverified_checkins} lần chưa xác thực`}</Badge> : null}
    {person.from_base ? <Badge tone="neutral">Số của Lark</Badge> : null}
  </>
  )
}

/** Employee by day of the month, with the month's totals. The name stays on the left and the total on the right. */
export function BoardGrid({ month, people, open, onOpen }: { month: string; people: BoardPerson[]; open: string | null; onOpen: (employee: string) => void }) {
  const days = daysOf(month)
  const head = `${TH} whitespace-nowrap px-2 text-center`
  const totalHeads = ['Công chấm', 'Công đơn', 'Công lễ', 'HR thêm', 'Ghi đè']
  return (
    <div className="overflow-x-auto mobile:hidden">
      <table aria-label={`Bảng công ${month}`} className="w-full border-collapse text-[13px]">
        <thead>
          <tr>
            <th scope="col" className={`${TH} sticky left-0 z-10 min-w-[200px] bg-surface`}>
              Nhân viên
            </th>
            {days.map(({ day, weekday }) => (
              <th key={day} scope="col" aria-label={`Ngày ${day}, ${WEEKDAY[weekday]}`} className={`${TH} min-w-[34px] whitespace-nowrap px-1 text-center ${weekday === SUNDAY ? 'bg-selected' : ''}`}>
                <span className={NUMBER}>{day}</span>
                <span className="block text-[12px] font-normal">{weekday === SUNDAY ? 'CN' : `T${weekday + 1}`}</span>
              </th>
            ))}
            {totalHeads.map((label) => (
              <th key={label} scope="col" className={`${head} text-right`}>
                {label}
              </th>
            ))}
            <th scope="col" className={`${head} sticky right-0 z-10 bg-surface text-right`}>
              Tổng công
            </th>
          </tr>
        </thead>
        <tbody>
          {people.map((person) => (
            <tr key={person.employee} aria-current={open === person.employee ? 'true' : undefined} className="group border-t border-divider">
              <th scope="row" className={`${TD} sticky left-0 z-10 ${open === person.employee ? 'bg-selected' : 'bg-surface'} text-left font-normal`}>
                <button type="button" onClick={() => onOpen(person.employee)} className="min-h-6 text-left font-medium text-fg underline-offset-2 hover:underline">
                  {person.employee_name}
                </button>
                <span className="flex flex-wrap gap-1"><StateBadges person={person} /></span>
              </th>
              {days.map(({ day, weekday }) => {
                const chips = (person.days[String(day)] ?? []).slice().sort((a, b) => CHIP_ORDER.indexOf(a) - CHIP_ORDER.indexOf(b))
                return (
                  <td key={day} aria-label={chips.length ? words(chips) : undefined} className={`px-0.5 py-2.5 text-center align-top ${weekday === SUNDAY ? 'bg-selected' : ''}`}>
                    <span className="flex flex-col items-center gap-0.5">
                      {chips.map((chip) => (
                        <ChipMark key={chip} chip={chip} />
                      ))}
                    </span>
                  </td>
                )
              })}
              {totalsOf(person.totals).map(([label, value]) => (
                <td key={label} className={`${TD} text-right ${NUMBER}`}>
                  {person.from_base && label !== 'Ghi đè' ? '—' : value}
                </td>
              ))}
              <td className={`${TD} sticky right-0 z-10 ${open === person.employee ? 'bg-selected' : 'bg-surface'} text-right font-semibold ${NUMBER}`}>{formatNumber(person.totals.month_total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** The phone's list: a card per person with the total and the parts of it, no grid. */
export function BoardCards({ people, open, onOpen }: { people: BoardPerson[]; open: string | null; onOpen: (employee: string) => void }) {
  return (
    <ul aria-label="Công từng người" className="m-0 hidden list-none flex-col gap-2 p-0 mobile:flex">
      {people.map((person) => (
        <li key={person.employee}>
          <button
            type="button"
            onClick={() => onOpen(person.employee)}
            aria-current={open === person.employee ? 'true' : undefined}
            className="flex min-h-11 w-full flex-col gap-1.5 rounded-card border border-line bg-surface px-4 py-3 text-left"
          >
            <span className="flex items-baseline justify-between gap-3">
              <span className="font-medium">{person.employee_name}</span>
              <strong className={`text-[18px] font-semibold ${NUMBER}`}>{`${formatNumber(person.totals.month_total)} công`}</strong>
            </span>
            <span className="text-[13px] text-muted">{totalsOf(person.totals).map(([label, value]) => `${label} ${value}`).join(' · ')}</span>
            <span className="flex flex-wrap gap-1"><StateBadges person={person} /></span>
          </button>
        </li>
      ))}
    </ul>
  )
}
