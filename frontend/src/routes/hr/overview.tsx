import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge, Button, Notice, PageHeader, QueryState, formatDate, formatNumber } from '@vet/ui'
import { ATTENDANCE_PATH } from '../../lib/attendance-api'
import { HR_PATH, deskForm, deskList, monthInText, monthLabel, useHrAbsences, useHrPresence, useHrToday, useHrUpcoming, waitedLabel } from '../../lib/hr-api'
import { FLAG_LABEL, PAYRUN_PATH } from '../../lib/payrun'
import type { AbsenceRow, HrToday, TodayWork, Upcoming, UpcomingRow } from '../../types/hr'
import { AFTER_LINK, LinkAccountDialog } from './link-account'
import { AWAY_TODAY, PresencePanel } from './presence-panel'
import { Empty, Panel } from './table'

/** "Tổng quan": who is at work today, what waits for HR, the most urgent first, then who is away and the dates coming up. */
export function HrOverview() {
  const presence = useHrPresence()
  const today = useHrToday()
  const absences = useHrAbsences()
  const upcoming = useHrUpcoming()
  const [linking, setLinking] = useState<UpcomingRow | null>(null)
  const [linked, setLinked] = useState<string | null>(null)
  const notice = useRef<HTMLDivElement>(null)
  // The notice stands beside the buttons, off screen on a phone. The window gives the focus back a tick after it closes,
  // so the notice takes it after that.
  useEffect(() => {
    if (!linked) return
    const timer = setTimeout(() => notice.current?.focus())
    return () => clearTimeout(timer)
  }, [linked])
  return (
    <div className="flex min-w-0 flex-col">
      <PageHeader title="Tổng quan" />
      <div className="grid grid-cols-[minmax(0,3fr)_minmax(0,2fr)] items-start gap-4 mid:grid-cols-1">
        <div className="col-span-full min-w-0">
          <PresencePanel query={presence} />
        </div>
        <Panel label="Việc hôm nay">
          <h2 className="m-0 px-4 py-3 text-[15px] font-semibold">Việc hôm nay</h2>
          <QueryState query={today}>{(data) => <Work data={data} onRetry={today.reload} />}</QueryState>
        </Panel>
        <div className="row-span-2 min-w-0 mid:row-span-1">
          <Panel label="Vắng mặt">
            <h2 className="m-0 px-4 py-3 text-[15px] font-semibold">Vắng mặt</h2>
            <QueryState query={absences}>
              {({ today, upcoming }) => (
                <>
                  <div id={AWAY_TODAY} className="scroll-mt-20 target:bg-selected">
                    <AbsenceGroup title="Vắng hôm nay" rows={today} empty="Hôm nay không ai vắng." />
                  </div>
                  <AbsenceGroup title="7 ngày tới" rows={upcoming} empty="Không có ai nghỉ trong 7 ngày tới." />
                </>
              )}
            </QueryState>
          </Panel>
        </div>
        <Panel label="Hạn sắp tới">
          <h2 className="m-0 px-4 py-3 text-[15px] font-semibold">Hạn sắp tới</h2>
          {linked ? (
            <div ref={notice} tabIndex={-1} className="px-4 pb-3">
              <Notice tone="success" title={linked}>
                {AFTER_LINK}
              </Notice>
            </div>
          ) : null}
          <QueryState query={upcoming}>
            {(data) => (
              <UpcomingGroups
                data={data}
                onLink={(row) => {
                  setLinked(null)
                  setLinking(row)
                }}
              />
            )}
          </QueryState>
        </Panel>
      </div>
      {linking ? (
        <LinkAccountDialog
          employee={linking.name}
          onClose={() => setLinking(null)}
          onLinked={(user) => {
            setLinking(null)
            setLinked(`Đã gắn tài khoản ${user} cho ${linking.employee_name}.`)
            upcoming.reload()
          }}
        />
      ) : null}
    </div>
  )
}

const groupId = (key: string): string => `han-${key}`

const nextIn = (days: number): string => (days === 0 ? 'gần nhất là hôm nay' : `gần nhất còn ${days} ngày`)

/** What a piece of work is in few words, the fact that makes it press, and where it is done. */
function describe(work: TodayWork): { label: string; fact?: string; to?: string; href?: string } {
  switch (work.key) {
    case 'requests': {
      const oldest = `cũ nhất chờ ${waitedLabel(work.oldest_days).toLowerCase()}`
      return {
        label: 'Đơn chờ duyệt',
        fact: work.overdue ? `${formatNumber(work.overdue)} đơn quá ${work.overdue_days} ngày · ${oldest}` : oldest,
        to: `${HR_PATH.requests}?status=Pending`,
      }
    }
    case 'attendance':
      return { label: 'Người có chấm công chưa xác thực', fact: `${monthLabel(work.month)} chưa khoá công được`, to: `${ATTENDANCE_PATH}?${new URLSearchParams({ month: work.month, show: 'blocked' })}` }
    case 'board_queue':
      return {
        label: 'Việc bảng công cần xử lý',
        fact: [monthLabel(work.month), work.unverified ? `gồm ${formatNumber(work.unverified)} người chưa xác thực` : null].filter(Boolean).join(' · '),
        to: `${ATTENDANCE_PATH}?${new URLSearchParams({ month: work.month })}`,
      }
    case 'left_active':
      return { label: UPCOMING_TITLE.left_active, fact: `lâu nhất quá ${work.days} ngày`, href: `#${groupId(work.key)}` }
    case 'contract':
      return {
        label: UPCOMING_TITLE.contract,
        fact: [
          work.ended ? `${formatNumber(work.ended)} đã hết` : null,
          work.no_end ? `${formatNumber(work.no_end)} thiếu ngày kết thúc` : null,
          work.days === null ? null : nextIn(work.days),
        ]
          .filter(Boolean)
          .join(' · '),
        href: `#${groupId(work.key)}`,
      }
    case 'no_contract':
    case 'leave_check':
      return { label: UPCOMING_TITLE[work.key], href: `#${groupId(work.key)}` }
    case 'no_manager':
      return { label: 'Chưa có quản lý trực tiếp', to: `${HR_PATH.employees}?manager=none` }
    case 'probation':
      return { label: UPCOMING_TITLE.probation, fact: nextIn(work.days), href: `#${groupId(work.key)}` }
    case 'no_bank':
    case 'no_misa_code':
      return { label: FLAG_LABEL[work.key]!, fact: `bảng lương ${monthInText(work.month)}`, to: `${PAYRUN_PATH.sheet}?${new URLSearchParams({ month: work.month, flag: work.key })}` }
    case 'holiday_list':
      return { label: `Chưa gán lịch nghỉ lễ năm ${work.year}`, href: '/desk/holiday-list-assignment' }
    case 'leave_to_submit':
      return { label: 'Phép chờ ghi sổ', fact: `sớm nhất nghỉ từ ${formatDate(work.from_date)}`, to: HR_PATH.leaveToSubmit }
    case 'checkin_closed':
      return { label: 'Chấm công đang đóng', fact: 'nhân viên không chấm được, báo quản trị viên' }
    case 'office_network':
      return { label: 'Người đã chấm công, không ai qua mạng văn phòng', fact: 'báo IT xem mạng có mất hay vừa đổi địa chỉ IP' }
    case 'complaints':
      // The complaints have no screen of their own here: the Desk list, narrowed to the open ones.
      return { label: 'Khiếu nại chờ xử lý', href: deskList('employee-grievance', { status: JSON.stringify(['in', ['Open', 'Investigated']]) }) }
    case 'advances':
      // The advances have no screen of their own here: the Desk list is the one that opens them.
      return { label: 'Ứng lương chờ duyệt', href: deskList('vet-salary-advance', { status: 'Pending' }) }
    default:
      return { label: 'Việc khác' }
  }
}

/** The parts of the work the server names when it could not read them. */
const PART_LABEL: Record<string, string> = {
  requests: 'đơn từ',
  attendance: 'bảng công',
  left_active: 'nghỉ việc',
  contract: 'hợp đồng',
  no_contract: 'người chưa có hợp đồng',
  leave_check: 'phép năm cần xem lại',
  no_manager: 'người chưa có quản lý trực tiếp',
  probation: 'thử việc',
  pay: 'bảng lương',
  holiday_list: 'lịch nghỉ lễ',
  leave_to_submit: 'phép chờ ghi sổ',
  checkin_closed: 'trạng thái chấm công',
  office_network: 'mạng văn phòng',
  complaints: 'khiếu nại',
  advances: 'ứng lương',
}

function Work({ data: { work, failed }, onRetry }: { data: HrToday; onRetry: () => void }) {
  return (
    <>
      {work.length ? (
        <ul aria-label="Việc hôm nay" className="m-0 flex list-none flex-col p-0">
          {work.map((entry) => (
            <WorkRow key={`${entry.key}-${'month' in entry ? entry.month : ''}`} work={entry} />
          ))}
        </ul>
      ) : failed.length ? null : (
        <Empty>Hôm nay không còn việc nào chờ.</Empty>
      )}
      {failed.length ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 border-t border-divider px-4 py-3 text-[13.5px]">
          <span className="text-danger-strong">{`Chưa đọc được: ${failed.map((part) => PART_LABEL[part] ?? part).join(', ')}. Danh sách này có thể còn thiếu việc.`}</span>
          <Button size="touch" onClick={onRetry}>
            Thử lại
          </Button>
        </div>
      ) : null}
    </>
  )
}

/** One piece of work: the whole row opens the place where it is done. */
function WorkRow({ work }: { work: TodayWork }) {
  const { label, fact, to, href } = describe(work)
  const look = 'grid min-h-11 grid-cols-[1.75rem_minmax(0,1fr)_auto] items-center gap-x-3 px-4 py-2 text-fg no-underline'
  const body = (
    <>
      <span className="text-right text-[18px] font-semibold tabular-nums">{formatNumber(work.count)}</span>{' '}
      <span className="min-w-0">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          <span className="text-[14px] font-medium">{label}</span> {work.urgent ? <Badge tone="warn">Gấp</Badge> : null}
        </span>{' '}
        {fact ? <span className="block text-[13px] text-muted">{fact[0]!.toUpperCase() + fact.slice(1)}</span> : null}
      </span>
    </>
  )
  const arrow = (
    <span aria-hidden className="text-icon">
      →
    </span>
  )
  return (
    <li className="border-t border-divider">
      {to ? (
        <Link to={to} className={`${look} hover:bg-selected`}>
          {body}
          {arrow}
        </Link>
      ) : href ? (
        <a href={href} className={`${look} hover:bg-selected`}>
          {body}
          {arrow}
        </a>
      ) : (
        <div className={look}>{body}</div>
      )}
    </li>
  )
}

const GroupTitle = ({ children }: { children: string }) => <h2 className="m-0 px-4 pt-3 pb-1 text-[12.5px] font-medium text-muted">{children}</h2>

/** "19/12" for a day, "19/12 – 21/12" for a stretch of days. */
const dates = (row: AbsenceRow): string => {
  const start = formatDate(row.start_at).slice(0, 5)
  const end = formatDate(row.end_at).slice(0, 5)
  return start === end ? start : `${start} – ${end}`
}

function AbsenceGroup({ title, rows, empty }: { title: string; rows: AbsenceRow[]; empty: string }) {
  return (
    <>
      <GroupTitle>{title}</GroupTitle>
      {rows.length ? (
        <ul aria-label={title} className="m-0 flex list-none flex-col p-0 text-[13.5px]">
          {rows.map((row) => (
            <li key={row.name} className="flex flex-wrap justify-between gap-x-3 border-t border-divider px-4 py-2">
              <span className="font-medium">{row.employee_name}</span>
              <span className="text-muted">{`${row.request_type ?? 'Đơn riêng tư'} · ${dates(row)}`}</span>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>{empty}</Empty>
      )}
    </>
  )
}

/** "hôm nay", "còn 12 ngày"; once passed "đã hết 10 ngày" where the group has a word for it (a joiner is simply in). */
const daysLabel = (days: number, past?: string): string => (days === 0 ? 'hôm nay' : days > 0 ? `còn ${days} ngày` : past ? `${past} ${-days} ngày` : '')

const UPCOMING_TITLE: Record<keyof Upcoming, string> = {
  left_active: 'Đã qua ngày nghỉ việc, hồ sơ vẫn đang làm',
  probation: 'Hết thử việc',
  contract: 'Hết hợp đồng',
  no_contract: 'Đang làm nhưng chưa có hợp đồng',
  no_account: 'Đang làm nhưng chưa có tài khoản',
  leave_check: 'Phép năm cần xem lại',
  dependants: 'Hết giảm trừ người phụ thuộc',
  joiners: 'Người mới',
}
const UPCOMING_GROUPS: { key: keyof Upcoming; note?: string; past?: string }[] = [
  { key: 'left_active', past: 'quá' },
  { key: 'probation' },
  { key: 'contract', past: 'đã hết' },
  { key: 'no_contract', past: 'đã vào làm' },
  { key: 'no_account', past: 'đã vào làm' },
  { key: 'leave_check' },
  { key: 'dependants', past: 'đã hết' },
  { key: 'joiners', note: 'sắp vào' },
]

/** Why the nightly run left a person's annual leave to HR, and what to do. */
const LEAVE_REASON: Record<NonNullable<UpcomingRow['reason']>, string> = {
  errors: 'chưa ghi được phép, hệ thống thử lại mỗi đêm; còn sau vài ngày thì báo kỹ thuật',
  year_closed: 'phép năm trước còn thiếu ngày: lập phiếu điều chỉnh trên phép năm nay',
  open_again: 'phép năm trước chưa chuyển sang năm nay: báo kỹ thuật chạy lại bước mở phép năm',
  added_by_hand: 'phép năm trước đã được cộng tay: hệ thống không tự cộng ngày tháng 12, kiểm tra lại số ngày',
  more_than_earned: 'phép năm trước nhiều hơn số tính theo công: hệ thống giữ nguyên',
  short_by_hr: 'phép năm do HR tạo tay đang ít hơn số đã được hưởng: hệ thống không tự cộng cho phiếu này, HR sửa số ngày trên phiếu phép',
}

/** The groups of "Hạn sắp tới" that have rows, or one line when there is none; what the person may not read is named. */
function UpcomingGroups({ data, onLink }: { data: Upcoming; onLink: (row: UpcomingRow) => void }) {
  const groups = UPCOMING_GROUPS.flatMap((group) => {
    const rows = data[group.key]
    return rows?.length ? [{ ...group, rows }] : []
  })
  const unread = UPCOMING_GROUPS.filter(({ key }) => data[key] === null)
  // `no_account` is empty, not unread, for who may not link.
  if (UPCOMING_GROUPS.every(({ key }) => key === 'no_account' || data[key] === null)) return <Empty>Bạn không có quyền xem hồ sơ nhân viên.</Empty>
  return (
    <>
      {groups.map(({ key, note, past, rows }) => (
        // The rows of "Việc hôm nay" jump here: the group they name is tinted.
        <div key={key} id={groupId(key)} className="scroll-mt-20 target:bg-selected">
          <GroupTitle>{UPCOMING_TITLE[key]}</GroupTitle>
          <ul aria-label={UPCOMING_TITLE[key]} className="m-0 flex list-none flex-col p-0 text-[13.5px]">
            {rows.map((row) => (
              <UpcomingItem key={`${row.name}-${row.date}`} row={row} note={row.days && row.days > 0 ? note : undefined} past={past} onLink={onLink} />
            ))}
          </ul>
        </div>
      ))}
      {unread.length ? (
        <Empty>{`Bạn không có quyền xem: ${unread.map(({ key }) => UPCOMING_TITLE[key]).join(', ')}.`}</Empty>
      ) : groups.length ? null : (
        <Empty>Không có hạn nào trong 45 ngày tới.</Empty>
      )}
    </>
  )
}

function UpcomingItem({ row, note, past, onLink }: { row: UpcomingRow; note?: string; past?: string; onLink: (row: UpcomingRow) => void }) {
  const people = row.count && row.count > 1 ? `${row.count} người` : undefined
  const when = row.reason ? [LEAVE_REASON[row.reason], row.adjusted ? 'năm nay đã có phiếu điều chỉnh phép' : null].filter(Boolean).join(' · ') : row.date === null || row.days === null ? 'thiếu ngày kết thúc' : [people, formatDate(row.date), note, daysLabel(row.days, past)].filter(Boolean).join(' · ')
  return (
    <li className="flex flex-wrap justify-between gap-x-3 border-t border-divider px-4 py-2">
      <span>
        <a href={deskForm('employee', row.name)} className="inline-flex items-center font-medium text-fg underline-offset-2 hover:underline mobile:min-h-11">
          {row.employee_name}
        </a>
        {row.department ? <span className="text-muted">{` · ${row.department}`}</span> : null}
      </span>
      <span className="text-muted">{when}</span>
      {row.no_account ? (
        <span className="flex w-full flex-wrap items-center justify-between gap-2 pt-1">
          <span className="text-muted">Chưa có tài khoản</span>
          <Button size="touch" aria-label={`Gắn tài khoản cho ${row.employee_name}`} onClick={() => onLink(row)}>
            Gắn tài khoản
          </Button>
        </span>
      ) : null}
    </li>
  )
}
