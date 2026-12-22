import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge, Button, DetailPanel, ErrorNotice, Field, FieldRow, Input, QueryState, ReasonField, formatDate, formatNumber, useMutation, type UiError } from '@vet/ui'
import { ATTENDANCE_METHOD, CHIP, REASON_LABEL, WEEKDAY, usePersonMonth } from '../../lib/attendance-api'
import { monthLabel, requestPath, spanText } from '../../lib/hr-api'
import type { PersonDay, PersonMonth, QueueRow } from '../../types/attendance'
import { Empty } from './table'

const NUMBER = 'tabular-nums'

/** "Thứ hai 04/01/2027" from "2027-01-04". */
const dayTitle = (date: string): string => `${WEEKDAY[new Date(`${date}T00:00:00Z`).getUTCDay()]} ${formatDate(date)}`

/** The side panel of one person's month: the totals, what waits on HR, HR's edit and a row per day with its reasons. */
export function PersonPanel({
  employee,
  month,
  day,
  queue,
  canWrite,
  standardDays,
  onClose,
  onChanged,
}: {
  employee: string | null
  month: string
  day: string | null
  queue: QueueRow[]
  canWrite: boolean
  standardDays: number
  onClose: () => void
  onChanged: () => void
}) {
  const query = usePersonMonth(employee, month)
  const title = query.data?.employee_name ?? employee ?? ''
  return (
    <DetailPanel
      open={employee !== null}
      title={title}
      badges={query.data ? <Badge tone={query.data.locked ? 'neutral' : 'info'}>{query.data.locked ? 'Đã khoá' : 'Chưa khoá'}</Badge> : null}
      onClose={onClose}
    >
      <QueryState query={query}>
        {(person) => (
          <PersonBody
            person={person}
            day={day}
            waiting={queue.filter((row) => row.employee === person.employee && row.kind !== 'day')}
            canWrite={canWrite}
            standardDays={standardDays}
            onChanged={() => {
              query.reload()
              onChanged()
            }}
          />
        )}
      </QueryState>
    </DetailPanel>
  )
}

function PersonBody({
  person,
  day,
  waiting,
  canWrite,
  standardDays,
  onChanged,
}: {
  person: PersonMonth
  day: string | null
  waiting: QueueRow[]
  canWrite: boolean
  standardDays: number
  onChanged: () => void
}) {
  const [editing, setEditing] = useState(false)
  const totals = person.totals
  return (
    <div className="flex flex-col gap-4">
      <section aria-label={`Tổng ${monthLabel(person.month)}`} className="flex flex-col gap-0.5">
        <FieldRow label="Công chấm" valueClassName={NUMBER}>{formatNumber(totals.punch_total)}</FieldRow>
        <FieldRow label="Công đơn" valueClassName={NUMBER}>{formatNumber(totals.request_total)}</FieldRow>
        <FieldRow label="Công ngày" valueClassName={NUMBER}>{formatNumber(totals.day_total)}</FieldRow>
        <FieldRow label="Công lễ" valueClassName={NUMBER}>{formatNumber(totals.holiday_credit)}</FieldRow>
        <FieldRow label="HR thêm" valueClassName={NUMBER}>{formatNumber(totals.manual_extra)}</FieldRow>
        <FieldRow label="Ghi đè" valueClassName={NUMBER}>{totals.override_total === null ? '—' : formatNumber(totals.override_total)}</FieldRow>
        <FieldRow label="Tổng công" valueClassName={`${NUMBER} font-semibold`}>{formatNumber(totals.month_total)}</FieldRow>
        {person.adjustment_reason ? <FieldRow label="Lý do HR" tone="info">{person.adjustment_reason}</FieldRow> : null}
      </section>
      {waiting.length ? (
        <section aria-label="Việc cần xử lý" className="flex flex-col gap-1">
          <h3 className="m-0 text-[13px] font-medium">{`Việc cần xử lý (${waiting.length})`}</h3>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {waiting.map((row) => (
              <li key={row.kind === 'pending' ? row.request : row.kind}>
                {row.kind === 'pending' ? (
                  <Link to={requestPath(row.request, false)} className="text-fg underline-offset-2 hover:underline">
                    {`${row.request_type ?? 'Đơn riêng tư'} · ${spanText(row.start_at, row.end_at)}`}
                  </Link>
                ) : (
                  <span>{row.kind === 'blocked' ? `${row.count} lần chấm công chưa xác thực` : ''}</span>
                )}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {canWrite && !person.locked && !person.from_base ? (
        editing ? (
          <AdjustForm person={person} standardDays={standardDays} onClose={() => setEditing(false)} onDone={() => { setEditing(false); onChanged() }} />
        ) : (
          <Button size="touch" className="self-start" onClick={() => setEditing(true)}>
            Sửa công HR
          </Button>
        )
      ) : null}
      <Days days={person.days} day={day} fromBase={person.from_base} />
    </div>
  )
}

function Days({ days, day, fromBase }: { days: PersonDay[]; day: string | null; fromBase: boolean }) {
  if (!days.length) return <Empty>{fromBase ? 'Tháng này chỉ có tổng công của Lark, không có từng ngày.' : 'Tháng này chưa có ngày nào.'}</Empty>
  return (
    <ol aria-label="Công từng ngày" className="m-0 flex list-none flex-col p-0">
      {days.map((row) => (
        <li key={row.date} aria-current={row.date === day ? 'date' : undefined} className={`flex flex-col gap-1 border-t border-divider px-2 py-2 ${row.date === day ? 'bg-selected' : ''}`}>
          <div className="flex items-baseline justify-between gap-3">
            <span className="font-medium">{dayTitle(row.date)}</span>
            <span className={`${NUMBER} text-[13px]`}>{`Sáng ${formatNumber(row.morning)} · Chiều ${formatNumber(row.afternoon)} · Tính ${formatNumber(row.day_final)}`}</span>
          </div>
          {row.chips.length ? (
            <div className="flex flex-wrap gap-1">
              {row.chips.map((chip) => (
                <span key={chip} className={`inline-flex rounded-pill px-2 py-px text-[12px] font-medium ${CHIP[chip].box}`}>
                  {CHIP[chip].label}
                </span>
              ))}
            </div>
          ) : null}
          {row.reasons.length ? <p className="m-0 text-[13px] text-danger-strong">{`Cần HR xem: ${row.reasons.map((reason) => REASON_LABEL[reason]).join(', ')}`}</p> : null}
          {row.requests.map((request, index) => (
            <p key={index} className="m-0 text-[13px] text-muted">
              {`${request.type ?? 'Đơn riêng tư'}${request.session ? ` · ${request.session}` : ''} · ${formatNumber(request.cong)} công`}
            </p>
          ))}
        </li>
      ))}
    </ol>
  )
}

/** HR's extra công and total of the month, with the reason: a save of the record, so its history keeps who and why. */
function AdjustForm({ person, standardDays, onClose, onDone }: { person: PersonMonth; standardDays: number; onClose: () => void; onDone: () => void }) {
  const adjust = useMutation<{ employee: string; month: string; manual_extra: number; override: number; override_total: number; reason: string }, { month_total: number }>(ATTENDANCE_METHOD.adjust)
  const [extra, setExtra] = useState(String(person.totals.manual_extra))
  const [override, setOverride] = useState(person.totals.override_total === null ? '' : String(person.totals.override_total))
  const [reason, setReason] = useState('')
  const [tried, setTried] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const within = (value: string): boolean => value !== '' && Number(value) >= 0 && Number(value) <= standardDays
  const extraBad = !within(extra)
  const overrideBad = override !== '' && !within(override)
  const reasonMissing = reason.trim() === ''

  async function save() {
    setTried(true)
    if (extraBad || overrideBad || reasonMissing) return
    setError(null)
    try {
      await adjust.run({ employee: person.employee, month: person.month, manual_extra: Number(extra), override: override === '' ? 0 : 1, override_total: override === '' ? 0 : Number(override), reason: reason.trim() })
      onDone()
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  const limit = `Từ 0 đến ${formatNumber(standardDays)} công.`
  return (
    <section aria-label="Sửa công HR" className="flex flex-col gap-3 rounded-card border border-line p-3">
      {error ? <ErrorNotice error={error} /> : null}
      <Field label="HR thêm (công)" error={tried && extraBad ? limit : undefined}>
        <Input type="number" inputMode="decimal" step="0.5" min={0} max={standardDays} value={extra} onChange={(event) => setExtra(event.target.value)} />
      </Field>
      <Field label="Ghi đè tổng công" hint="Để trống nếu không ghi đè." error={tried && overrideBad ? limit : undefined}>
        <Input type="number" inputMode="decimal" step="0.5" min={0} max={standardDays} value={override} onChange={(event) => setOverride(event.target.value)} />
      </Field>
      <ReasonField label="Lý do" value={reason} onChange={setReason} error={tried && reasonMissing ? 'Cần ghi lý do.' : undefined} />
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" size="touch" disabled={adjust.busy} onClick={() => void save()}>
          {adjust.busy ? 'Đang ghi…' : 'Lưu'}
        </Button>
        <Button size="touch" disabled={adjust.busy} onClick={onClose}>
          Thôi
        </Button>
      </div>
    </section>
  )
}
