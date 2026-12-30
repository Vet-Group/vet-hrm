import { useEffect, useId, useRef, useState } from 'react'
import { Button, Field, Input, addDays, formatDate } from '@vet/ui'
import { useRequestPreview } from '../../lib/hr-api'
import { FieldNote } from './field-note'

/** One day of overtime, sent as a request of its own. */
export interface Shift {
  id: number
  day: string
  from: string
  to: string
  /** The request it was sent as: it is never sent again. */
  sent?: string
  /** The server's sentence when it refused this day. */
  refused?: string
  /** A sending of this day got no answer, so it may be filed already. */
  unanswered?: boolean
}

export const NEW_SHIFT: Shift = { id: 0, day: '', from: '', to: '' }

/** Overtime that ends at or before the hour it starts runs past midnight, into the next day. */
const endDay = (shift: Shift): string => (shift.to < shift.from ? addDays(shift.day, 1) : shift.day)

export const shiftTimes = (shift: Shift): { start_at: string; end_at: string } => ({ start_at: `${shift.day} ${shift.from}:00`, end_at: `${endDay(shift)} ${shift.to}:00` })

type Missing = Partial<Record<'day' | 'from' | 'to', string>>

export function shiftProblem(shift: Shift): Missing {
  if (shift.sent) return {}
  return {
    ...(shift.day ? {} : { day: 'Chọn ngày.' }),
    ...(shift.from ? {} : { from: 'Chọn giờ.' }),
    ...(!shift.to ? { to: 'Chọn giờ.' } : shift.to === shift.from ? { to: 'Phải khác giờ bắt đầu.' } : {}),
  }
}

/** The days of overtime of one sending: each with its own hours, all with the reason below. */
export function OvertimeRows({ type, shifts, tried, own, busy, onChange }: { type: string; shifts: Shift[]; tried: boolean; own: boolean; busy: boolean; onChange: (shifts: Shift[]) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const [added, setAdded] = useState<number | null>(null)
  const last = shifts.at(-1) ?? NEW_SHIFT
  return (
    <div role="group" aria-label="Ngày tăng ca" ref={box} tabIndex={-1} className="flex min-w-0 flex-col gap-3 outline-none">
      <ol className="m-0 flex list-none flex-col gap-3 p-0">
        {shifts.map((shift, index) => (
          <li key={shift.id} aria-label={`Ngày tăng ca ${index + 1}`} className={shifts.length > 1 ? 'border-t border-divider pt-3 first:border-t-0 first:pt-0' : ''}>
            {shift.sent ? (
              <p className="m-0 flex flex-wrap justify-between gap-x-4 text-[14px]">
                <span className="tabular-nums">{`${formatDate(shift.day)}, ${shift.from} – ${shift.to}`}</span>
                <span className="font-medium">Đã gửi</span>
              </p>
            ) : (
              <ShiftFields
                type={type}
                position={index + 1}
                shift={shift}
                wrong={tried ? shiftProblem(shift) : {}}
                own={own}
                disabled={busy}
                fresh={added === shift.id}
                onChange={(change) => onChange(shifts.map((row) => (row.id === shift.id ? { ...row, refused: undefined, ...(change.day === undefined ? {} : { unanswered: undefined }), ...change } : row)))}
                onRemove={
                  shifts.length > 1
                    ? () => {
                        onChange(shifts.filter((row) => row.id !== shift.id))
                        box.current?.focus()
                      }
                    : null
                }
              />
            )}
          </li>
        ))}
      </ol>
      <div>
        <Button
          size="touch"
          disabled={busy}
          onClick={() => {
            // The hours of one evening are mostly those of the next.
            const row = { id: last.id + 1, day: '', from: last.from, to: last.to }
            setAdded(row.id)
            onChange([...shifts, row])
          }}
        >
          Thêm ngày
        </Button>
      </div>
    </div>
  )
}

function ShiftFields({ type, position, shift, wrong, own, disabled, fresh, onChange, onRemove }: { type: string; position: number; shift: Shift; wrong: Missing; own: boolean; disabled: boolean; fresh: boolean; onChange: (change: Partial<Shift>) => void; onRemove: (() => void) | null }) {
  const note = useId()
  const day = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (fresh) day.current?.focus()
    // Only the row that was just added, once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const complete = Object.keys(shiftProblem(shift)).length === 0
  const preview = useRequestPreview(own && complete ? { request_type: type, ...shiftTimes(shift), session: '', uses_annual_leave: 0 } : null)
  const refusal = shift.refused ?? (complete && !preview.loading ? preview.data?.refusal?.message : undefined)
  return (
    <div className="flex flex-col gap-1">
      <div className={`grid items-start gap-3 mobile:grid-cols-2 ${onRemove ? 'grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1fr)_auto]' : 'grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1fr)]'}`}>
        <Field label="Ngày" error={wrong.day} className={onRemove ? undefined : 'mobile:col-span-2'}>
          <Input ref={day} type="date" value={shift.day} disabled={disabled} aria-invalid={refusal ? true : undefined} aria-describedby={refusal ? note : undefined} onChange={(event) => onChange({ day: event.target.value })} />
        </Field>
        <Field label="Từ" error={wrong.from} className="mobile:order-2">
          <Input type="time" value={shift.from} disabled={disabled} onChange={(event) => onChange({ from: event.target.value })} />
        </Field>
        <Field label="Đến" error={wrong.to} className="mobile:order-3">
          <Input type="time" value={shift.to} disabled={disabled} onChange={(event) => onChange({ to: event.target.value })} />
        </Field>
        {onRemove ? (
          <Button size="touch" className="mt-[22px] mobile:order-1 mobile:justify-self-end" aria-label={`Xoá ngày tăng ca ${position}`} disabled={disabled} onClick={onRemove}>
            Xoá
          </Button>
        ) : null}
      </div>
      {complete && shift.to < shift.from ? <p className="m-0 text-[13px] text-muted">{`Kết thúc ${shift.to} ngày ${formatDate(endDay(shift))}`}</p> : null}
      {refusal ? (
        <FieldNote id={note}>{shift.unanswered ? `${refusal} Lần gửi trước không nhận được trả lời nên đơn có thể đã gửi rồi: xem ở mục “${own ? 'Đơn từ của tôi' : 'Đơn từ'}”.` : refusal}</FieldNote>
      ) : null}
    </div>
  )
}
