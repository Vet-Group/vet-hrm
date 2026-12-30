import { memo, useEffect, useMemo, useRef, type CSSProperties, type MouseEvent } from 'react'
import { Badge, formatNumber, todayInVietnam } from '@vet/ui'
import { CHIP, CHIP_ORDER, WEEKDAY, daysOf, holidaysOf } from '../../lib/attendance-api'
import type { BoardPerson, BoardTotals, Chip } from '../../types/attendance'

const SUNDAY = 0
const NUMBER = 'tabular-nums'
const NO_HOLIDAY = 'Không có ngày lễ'

/** The parts a month's total is made of, in the order the screen reads them; a part of 0 says nothing. */
function partsText(totals: BoardTotals): string {
  const parts: [string, number][] = [
    ['Công chấm', totals.punch_total],
    ['Công đơn', totals.request_total],
    ['Công lễ', totals.holiday_credit],
    ['HR thêm', totals.manual_extra],
  ]
  return [...parts.filter(([, value]) => value), ...(totals.override_total === null ? [] : [['Ghi đè', totals.override_total] as const])]
    .map(([label, value]) => `${label} ${formatNumber(value)}`)
    .join(' · ')
}

const MARK = 'inline-flex min-w-5 justify-center rounded-pill px-1 text-[12px] leading-[18px] font-medium'

/** What a legend and a cell share: the letter of a chip on its tone; the words are on what holds it. */
const ChipMark = ({ chip }: { chip: Chip }) => (
  <span aria-hidden className={`${MARK} ${CHIP[chip].box}`}>
    {CHIP[chip].letter}
  </span>
)

/** The day is a holiday of the others and not of this person. */
const NoHolidayMark = () => (
  <span aria-hidden className={`${MARK} text-muted line-through`}>
    {CHIP.holiday.letter}
  </span>
)

/** The corner of a cell that holds more than the mark it shows. */
const More = ({ className }: { className: string }) => <span aria-hidden className={`size-1.5 rounded-pill bg-fg ${className}`} />

export function Legend() {
  return (
    <ul aria-label="Chú giải" className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0 text-[13px] text-muted mobile:hidden">
      {CHIP_ORDER.map((chip) => (
        <li key={chip} className="flex items-center gap-1.5">
          <ChipMark chip={chip} />
          <span>{CHIP[chip].label}</span>
        </li>
      ))}
      <li className="flex items-center gap-1.5">
        <NoHolidayMark />
        <span>{NO_HOLIDAY}</span>
      </li>
      <li className="flex items-center gap-1.5">
        <More className="inline-block" />
        <span>Còn dấu khác</span>
      </li>
    </ul>
  )
}

function StateBadges({ person }: { person: BoardPerson }) {
  if (!person.blocked && !person.from_base) return null
  return (
    <span className="flex flex-wrap gap-1">
      {person.blocked ? <Badge tone="danger">Chưa xác thực</Badge> : null}
      {person.from_base ? <Badge tone="neutral">Số của Lark</Badge> : null}
    </span>
  )
}

interface DayColumn {
  day: number
  weekday: number
  /** A holiday of the month: said once in the head, not in every row. */
  holiday: boolean
  today: boolean
  /** The look of every cell of the column. */
  cell: string
}

/** Widths in px: 31 days, the name and the total are 959, so a month fits a 1280px window beside the open menu and its own scrollbar. */
const NAME = 160
const TOTAL = 55
const DAY = 24

const shade = ({ weekday, holiday }: Pick<DayColumn, 'weekday' | 'holiday'>): string => (weekday === SUNDAY ? 'bg-selected' : holiday ? 'bg-neutral-bg' : '')
const HEAD = 'sticky top-0 border-b border-line py-1.5 text-[12.5px] font-medium text-fg-2'
// The column of the day under the pointer: a tall tint of the cell itself, cut by the clip around the table. CSS only.
const CROSS = "relative hover:after:pointer-events-none hover:after:absolute hover:after:inset-x-0 hover:after:-inset-y-[9999px] hover:after:z-[15] hover:after:bg-fg/5 hover:after:content-['']"

/** Employee by day of the month. The head, the name and the total stay in view; the parts of the total are in the person's panel. */
export function BoardGrid({
  month,
  people,
  everyone,
  open,
  day,
  onOpen,
}: {
  month: string
  people: BoardPerson[]
  /** The people of the month, filtered out or not: what makes a day a holiday of the company. */
  everyone: BoardPerson[]
  open: string | null
  /** The day the panel is open at ("2027-02-04"). */
  day: string | null
  onOpen: (employee: string, day: string | null) => void
}) {
  const columns = useMemo<DayColumn[]>(() => {
    const holidays = holidaysOf(everyone)
    const today = todayInVietnam()
    return daysOf(month).map(({ day: number, weekday }) => {
      const holiday = holidays.has(number)
      const now = `${month}-${String(number).padStart(2, '0')}` === today
      return {
        day: number,
        weekday,
        holiday,
        today: now,
        cell: `border-t border-divider p-0 text-center ${now ? 'border-x border-x-fg-2' : ''} ${shade({ weekday, holiday })} ${CROSS}`,
      }
    })
  }, [month, everyone])

  // One handler for the whole grid: a cell opens its day, the name opens the person (and is the way of the keyboard).
  const click = (event: MouseEvent<HTMLElement>) => {
    const at = event.target as HTMLElement
    const employee = at.closest('tr')?.dataset.employee
    if (!employee) return
    const number = at.closest('td')?.dataset.day
    if (number) onOpen(employee, `${month}-${number.padStart(2, '0')}`)
    else if (at.closest('button')) onOpen(employee, null)
  }

  // Where the month is wider than its box (a tablet, or the panel beside it), the open day is kept in view. Today is only where a month starts: closing the day leaves the grid where it is.
  const box = useRef<HTMLDivElement>(null)
  const started = useRef('')
  useEffect(() => {
    const grid = box.current!
    let width = 0
    const watch = new ResizeObserver(() => {
      if (grid.clientWidth === width) return
      width = grid.clientWidth
      const wanted = day ? `th[data-day="${Number(day.slice(-2))}"]` : started.current === month ? null : 'th[aria-current="date"]'
      started.current = month
      const column = wanted && grid.querySelector(wanted)?.getBoundingClientRect()
      if (!column) return
      const left = grid.getBoundingClientRect().left + NAME
      const right = left + width - NAME - TOTAL
      if (column.left < left || column.right > right) grid.scrollLeft += column.left - (left + right - DAY) / 2
    })
    watch.observe(grid)
    return () => watch.disconnect()
  }, [month, day])

  const width: CSSProperties = { minWidth: NAME + TOTAL + DAY * columns.length }
  return (
    <div ref={box} className="max-h-[max(320px,calc(100dvh-96px))] overflow-auto mobile:hidden">
      <div className="overflow-clip" style={width}>
        <table aria-label={`Bảng công ${month}`} className="w-full table-fixed border-separate border-spacing-0 text-[13px]">
          <thead>
            <tr>
              <th scope="col" style={{ width: NAME }} className={`${HEAD} left-0 z-30 bg-surface px-3 text-left`}>
                Nhân viên
              </th>
              {columns.map((column) => (
                <th
                  key={column.day}
                  data-day={column.day}
                  scope="col"
                  aria-current={column.today ? 'date' : undefined}
                  aria-label={`Ngày ${column.day}, ${WEEKDAY[column.weekday]}${column.holiday ? ', ngày lễ' : ''}${column.today ? ', hôm nay' : ''}`}
                  title={`${WEEKDAY[column.weekday]}${column.holiday ? ', ngày lễ' : ''}${column.today ? ', hôm nay' : ''}`}
                  className={`${HEAD} z-10 px-0 text-center ${shade(column) || 'bg-surface'} ${column.today ? 'border-x border-t border-x-fg-2 border-t-fg-2 text-fg' : ''}`}
                >
                  <span className={`block ${NUMBER} ${column.today ? 'font-semibold' : ''}`}>{column.day}</span>
                  <span className="block text-[12px] font-normal">{column.holiday ? 'Lễ' : column.weekday === SUNDAY ? 'CN' : `T${column.weekday + 1}`}</span>
                </th>
              ))}
              <th scope="col" style={{ width: TOTAL }} className={`${HEAD} right-0 z-30 bg-surface px-1.5 text-right`}>
                Tổng công
              </th>
            </tr>
          </thead>
          <tbody onClick={click}>
            {people.map((person) => (
              <PersonRow key={person.employee} person={person} columns={columns} open={open === person.employee} openDay={open === person.employee && day ? Number(day.slice(8)) : null} />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

/** Memoized: a filter, the panel or a reload of the same data draws only the rows that change. */
const PersonRow = memo(function PersonRow({ person, columns, open, openDay }: { person: BoardPerson; columns: DayColumn[]; open: boolean; openDay: number | null }) {
  const side = `sticky z-20 border-t border-divider ${open ? 'bg-selected' : 'bg-surface group-hover:bg-selected'}`
  return (
    <tr data-employee={person.employee} aria-current={open ? 'true' : undefined} className={`group h-9 ${open ? 'bg-selected' : 'hover:bg-selected'}`}>
      <th scope="row" className={`${side} left-0 px-3 py-0.5 text-left font-normal`}>
        <button type="button" title={person.employee_name} className="line-clamp-3 min-h-6 text-left leading-4 font-medium text-fg underline-offset-2 hover:underline">
          {person.employee_name}
        </button>
        <StateBadges person={person} />
      </th>
      {columns.map((column) => (
        <DayCell key={column.day} column={column} chips={person.days[String(column.day)]} noHoliday={column.holiday && !person.from_base} chosen={openDay === column.day} />
      ))}
      <td className={`${side} right-0 px-1.5 text-right font-semibold ${NUMBER}`}>{formatNumber(person.totals.month_total)}</td>
    </tr>
  )
})

/** The most serious mark of a day, with a dot when there are more; every word is in the name and the hover of the cell. */
function DayCell({ column, chips = [], noHoliday, chosen }: { column: DayColumn; chips?: Chip[]; noHoliday: boolean; chosen: boolean }) {
  // The head says the holiday: a row says only who does not have it.
  const marks = CHIP_ORDER.filter((chip) => chips.includes(chip) && !(column.holiday && chip === 'holiday'))
  const without = noHoliday && !chips.includes('holiday')
  const words = [...marks.map((chip) => CHIP[chip].label), ...(without ? [NO_HOLIDAY] : [])].join(', ')
  return (
    <td data-day={column.day} aria-label={words || undefined} title={words || undefined} className={`cursor-pointer ${column.cell} ${chosen ? 'outline-2 -outline-offset-2 outline-ring' : ''}`}>
      {marks[0] ? (
        <span className="relative inline-block align-middle">
          <ChipMark chip={marks[0]} />
          {marks.length + Number(without) > 1 ? <More className="absolute -top-0.5 -right-0.5 ring-1 ring-surface" /> : null}
        </span>
      ) : without ? (
        <NoHolidayMark />
      ) : null}
    </td>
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
              <strong className={`shrink-0 text-[18px] font-semibold ${NUMBER}`}>{`${formatNumber(person.totals.month_total)} công`}</strong>
            </span>
            {partsText(person.totals) ? <span className="text-[13px] text-muted">{partsText(person.totals)}</span> : null}
            <StateBadges person={person} />
          </button>
        </li>
      ))}
    </ul>
  )
}
