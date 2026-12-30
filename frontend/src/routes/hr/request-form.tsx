import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  Box,
  Button,
  Field,
  FieldRow,
  Input,
  PageHeader,
  QueryState,
  Select,
  Textarea,
  formatDate,
  formatNumber,
  fromDatetimeLocal,
  scrollBehavior,
  todayInVietnam,
  useMutation,
  type UiError,
} from '@vet/ui'
import { HR_PATH, LEAVE_NOT_OPENED, REQUEST_METHOD, requestPath, stepLabel, useHrEmployees, useRequestPreview, useRequestTypes } from '../../lib/hr-api'
import type { AnnualYear, LeavePart, RequestPreview, RequestType, RequestTypes } from '../../types/hr'
import { DayPicker } from './day-picker'
import { ErrorNotice } from './error-notice'
import { FieldNote } from './field-note'
import { useLeaveGuard } from './leave-guard'
import { NEW_SHIFT, OvertimeRows, shiftProblem, shiftTimes, type Shift } from './overtime-rows'
import { dayOf } from './period-filter'
import { Panel } from './table'
import { TypePicker, type TypeGroup } from './type-picker'

const SESSIONS = ['Cả ngày', 'Sáng', 'Chiều'] as const
const HALF_DAY_SESSIONS = ['Sáng', 'Chiều'] as const
const ADVANCE = 'advance:'
const TYPE = 'type:'
/** The one choice of annual leave (`ANNUAL_CHOICE` of `vet_hrm/requests/rules.py`): the server stores the type its days ask for. */
const ANNUAL_CHOICE = 'Nghỉ phép'
const BACKWARDS = 'Ngày kết thúc phải từ ngày bắt đầu trở đi.'
/** How many types stand on top of the list. */
const USUAL_TYPES = 6

interface Values {
  choice: string
  from: string
  to: string
  start: string
  end: string
  /** The one day of a late arrival, an early leave or designer overtime. */
  day: string
  session: string
  /** The switch "Dùng phép năm"; null until touched: on for a leave, but not for a half day, and off for the others. */
  annual: boolean | null
  reason: string
  amount: string
  items: ItemRow[]
  /** The days of overtime. */
  shifts: Shift[]
}

interface ItemRow {
  item: string
  quantity: string
}

const NEW_ROW: ItemRow = { item: '', quantity: '1' }
/** The server's ceiling of one item (`design_overtime.MAX_QUANTITY`). */
const MAX_QUANTITY = 1000

const EMPTY: Values = { choice: '', from: '', to: '', start: '', end: '', day: '', session: '', annual: null, reason: '', amount: '', items: [NEW_ROW], shifts: [NEW_SHIFT] }

/**
 * "Tạo đơn": the type first, then only that type's fields (from `VET Request Type`), and who will approve it. HR files
 * for someone else from "Tạo thay" (`onBehalf`), choosing the employee first. The server checks every field again.
 */
export function HrRequestForm({ onBehalf = false }: { onBehalf?: boolean }) {
  const [employee, setEmployee] = useState<string | null>(null)
  // A sending ends by leaving the page, which would take away the form of another person chosen meanwhile.
  const [locked, setLocked] = useState(false)
  const types = useRequestTypes(employee, !onBehalf || employee !== null)
  // The last types that loaded stay, so a lost network or a failed reload does not take the typed form away.
  const [last, setLast] = useState<RequestTypes | null>(null)
  if (types.data && types.data !== last) setLast(types.data)
  const data = types.data ?? (last && (!onBehalf || last.employee === employee) ? last : null)
  return (
    <div className="flex min-w-0 max-w-[560px] flex-col gap-4">
      <PageHeader title={onBehalf ? 'Tạo đơn thay' : 'Tạo đơn'} />
      {onBehalf ? <EmployeePicker value={employee} name={data?.employee_name} locked={locked} onChange={setEmployee} /> : null}
      {onBehalf && !employee ? null : (
        <>
          {data && !types.data ? <QueryState query={types}>{() => null}</QueryState> : null}
          {data ? <RequestFields key={data.employee} data={data} onBehalf={onBehalf} onSending={setLocked} /> : <QueryState query={types}>{() => null}</QueryState>}
        </>
      )}
    </div>
  )
}

/** HR's choice of the person a request is filed for: a name to search, then one of the working employees. The chosen one (`name`) stays in the list whatever is searched next. */
function EmployeePicker({ value, name, locked, onChange }: { value: string | null; name: string | undefined; locked: boolean; onChange: (employee: string | null) => void }) {
  const [search, setSearch] = useState('')
  const employees = useHrEmployees('Active', search.trim())
  return (
    <div className="flex flex-col gap-3">
      <Field label="Tìm nhân viên">
        <Input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Tên nhân viên" />
      </Field>
      <Field label="Nhân viên">
        <Select value={value ?? ''} onChange={(event) => onChange(event.target.value || null)} disabled={locked || !employees.data}>
          <option value="">{employees.loading ? 'Đang tải…' : 'Chọn nhân viên'}</option>
          {value && !employees.data?.rows.some((row) => row.name === value) ? <option value={value}>{name ?? 'Đang tải…'}</option> : null}
          {(employees.data?.rows ?? []).map((row) => (
            <option key={row.name} value={row.name}>
              {row.employee_name}
              {row.department ? ` · ${row.department}` : ''}
            </option>
          ))}
        </Select>
      </Field>
      {employees.error || employees.offline ? <QueryState query={employees}>{() => null}</QueryState> : null}
    </div>
  )
}

/** A leave that takes annual leave: the server has three such types, told apart by their days alone. */
const isAnnual = (row: RequestType): boolean => row.target_doctype === 'Leave Application' && row.may_use_annual_leave === 1

/** The types the form offers. A person files annual leave as one choice; HR filing for someone else names the exact type,
 *  since only the owner of a request gets the preview that tells which one it becomes. */
function offered(data: RequestTypes, onBehalf: boolean): RequestType[] {
  const annual = data.types.filter(isAnnual)
  // The first steps to show are those of a short leave: the preview answers with the real ones once the days are known.
  const [first] = [...annual].sort((a, b) => a.steps.length - b.steps.length)
  if (onBehalf || !first) return data.types
  return data.types.flatMap((row) => (!isAnnual(row) ? [row] : row === annual[0] ? [{ ...first, name: ANNUAL_CHOICE, request_group: row.request_group, max_days: null }] : []))
}

/** The list of the picker: what this person files most, filled up with what the company does; then the rest as the
 *  catalogue groups it, and the advances last. */
function pickerGroups(data: RequestTypes, types: RequestType[], onBehalf: boolean): TypeGroup[] {
  const names = new Set(types.map((row) => row.name))
  const annual = new Set(data.types.filter(isAnnual).map((row) => row.name))
  const usual = [...new Set([...(data.recent ?? []), ...(data.common ?? [])].map((name) => (!onBehalf && annual.has(name) ? ANNUAL_CHOICE : name)))].filter((name) => names.has(name)).slice(0, USUAL_TYPES)
  // People also look for annual leave by the name of its days, and for leave without pay, which is its switch turned off.
  const also = (name: string) => (name === ANNUAL_CHOICE || annual.has(name) ? { also: `phép năm không lương ${name === ANNUAL_CHOICE ? [...annual].join(' ') : ''}` } : {})
  const row = (name: string) => ({ value: `${TYPE}${name}`, label: name, ...also(name) })
  const rest = new Map<string, string[]>()
  for (const { name, request_group } of types) if (!usual.includes(name)) rest.set(request_group, [...(rest.get(request_group) ?? []), name])
  return [
    { label: 'Hay dùng', rows: usual.map(row) },
    ...[...rest].map(([label, found]) => ({ label, rows: found.map(row) })),
    { label: 'Tạm ứng', rows: data.advance_kinds.map((name) => ({ value: `${ADVANCE}${name}`, label: name })) },
  ]
}

/** The sessions the form offers for a type that names one. Only a late arrival or an early leave (annual leave) and a half
 *  day of leave are a morning or an afternoon; an explanation may take the day. */
const sessionsOf = (kind: RequestType | null): readonly [string, ...string[]] =>
  kind && (kind.at_one_time ? kind.may_use_annual_leave : kind.max_days === 0.5) ? HALF_DAY_SESSIONS : SESSIONS

/** The form as the address asks for it (`?type=&day=&session=&annual=1`): a type the person may not file is left out, and
 *  so is every value the form would not offer for it. */
function askedFor(data: RequestTypes, types: RequestType[], params: URLSearchParams): Values {
  const asked = data.types.find((row) => row.name === params.get('type'))
  const kind = types.find((row) => row.name === asked?.name) ?? (asked && isAnnual(asked) ? types.find(isAnnual) : undefined)
  if (!kind) return EMPTY
  const values = { ...EMPTY, choice: `${TYPE}${kind.name}` }
  const leave = kind.target_doctype === 'Leave Application'
  if (!leave && !kind.at_one_time) return values
  const day = dayOf(params) ?? ''
  const session = params.get('session') ?? ''
  return {
    ...values,
    ...(leave ? { from: day } : { day }),
    session: sessionsOf(kind).includes(session) ? session : '',
    annual: params.get('annual') === '1' && kind.may_use_annual_leave === 1 ? true : null,
  }
}

function RequestFields({ data, onBehalf, onSending }: { data: RequestTypes; onBehalf: boolean; onSending: (sending: boolean) => void }) {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const types = offered(data, onBehalf)
  const [opened] = useState<Values>(() => askedFor(data, types, params))
  const [values, setValues] = useState<Values>(opened)
  const [error, setError] = useState<UiError | null>(null)
  const [attempts, setAttempts] = useState(0)
  const tried = attempts > 0
  /** Which of the overtime requests is on its way. */
  const [sending, setSending] = useState<{ at: number; of: number } | null>(null)
  const datesNote = useId()
  const form = useRef<HTMLFormElement>(null)
  const refused = useRef<HTMLDivElement>(null)
  // On a phone the button stands far below the first field and the menu bar covers the end of the page, so what is
  // wrong is brought to the middle of the screen: the first wrong field at each press, or the answer to the request.
  useEffect(() => {
    const field = attempts ? form.current?.querySelector<HTMLElement>('[aria-invalid="true"], [role="alert"]') : null
    field?.focus({ preventScroll: true })
    field?.scrollIntoView?.({ block: 'center', behavior: scrollBehavior() })
  }, [attempts])
  useEffect(() => {
    if (error) refused.current?.scrollIntoView?.({ block: 'center', behavior: scrollBehavior() })
  }, [error])
  const fileRequest = useMutation<Record<string, unknown>, { name: string; names?: string[] }>(REQUEST_METHOD.file)
  const fileAdvance = useMutation<Record<string, unknown>, { name: string }>(REQUEST_METHOD.fileAdvance)
  const set = (patch: Partial<Values>) => setValues((old) => ({ ...old, ...patch }))
  const kind = values.choice.startsWith(TYPE) ? types.find((row) => `${TYPE}${row.name}` === values.choice) ?? null : null
  const advance = values.choice.startsWith(ADVANCE) ? values.choice.slice(ADVANCE.length) : null
  const leave = kind?.target_doctype === 'Leave Application'
  // A half-day type is one day and one session: morning or afternoon.
  const halfDay = leave && kind?.max_days === 0.5
  // typed by hand, past what the picker allows: said at once, as the preview has no answer for it
  const backwards = leave && !halfDay && values.to !== '' && values.to < values.from
  const oneDay = leave && values.from !== '' && (halfDay || values.to === '' || values.to === values.from)
  // A late arrival or an early leave names a day and a morning or an afternoon, like a half day of leave.
  const atOneTime = kind?.at_one_time === true
  const oneTimeSessions = sessionsOf(kind)
  // An explanation of the punches is mostly for half a day, so its session is asked and never assumed.
  const explains = atOneTime && kind?.may_use_annual_leave !== 1
  const oneTimeSession = values.session || (explains ? '' : oneTimeSessions[0])
  const annual = values.annual ?? leave
  const usesAnnualLeave = annual && (kind?.may_use_annual_leave === 1)
  const busy = fileRequest.busy || fileAdvance.busy
  const hasItems = kind?.has_items === true
  const overtime = kind?.is_overtime === 1
  const unsent = values.shifts.filter((shift) => !shift.sent)
  const sentShifts = values.shifts.length - unsent.length
  // A type that counts less than a day per request: one day of it names its session (the server refuses a blank one).
  const partDayCong = kind?.part_day_cong ?? null
  const severalDays = values.start !== '' && values.end.slice(0, 10) > values.start.slice(0, 10)
  const needsSession = partDayCong !== null && !severalDays
  const sessionMissing = needsSession && !values.session
  const wholeDay = partDayCong !== null && (values.session === 'Cả ngày' || (severalDays && !values.session))
  // What the address filled in is not typed: leaving it behind loses nothing.
  const typed = (['from', 'to', 'start', 'end', 'day', 'reason', 'amount'] as const).some((field) => values[field] !== '' && values[field] !== opened[field])
  // Overtime with every day sent leaves nothing behind, whatever its reason says.
  const allSent = overtime && unsent.length === 0
  useLeaveGuard(!allSent && (typed || values.items.some((row) => row.item !== '') || unsent.some((shift) => shift.day !== '')))

  /** Another type keeps what was typed: the date moves to the field the new type reads it from. */
  function choose(choice: string) {
    const date = firstDay
    const [shift = NEW_SHIFT, ...others] = values.shifts
    set({ choice, session: '', annual: null, from: date || values.from, day: date || values.day, shifts: shift.day || !date ? values.shifts : [{ ...shift, day: date }, ...others] })
    setAttempts(0)
    setError(null)
  }
  // What the request would count, asked of the server once its dates are chosen: only for the person's own requests.
  const asked = (() => {
    if (onBehalf || !kind || overtime || hasItems) return null
    if (leave) {
      if (!values.from) return null
      const to = halfDay ? values.from : values.to || values.from
      return { request_type: kind.name, start_at: `${values.from} 00:00:00`, end_at: `${to} 23:59:59`, session: halfDay ? values.session || 'Sáng' : oneDay ? values.session || 'Cả ngày' : 'Cả ngày', uses_annual_leave: usesAnnualLeave ? 1 : 0 }
    }
    if (atOneTime) {
      return values.day && oneTimeSession ? { request_type: kind.name, start_at: `${values.day} 00:00:00`, end_at: `${values.day} 00:00:00`, session: oneTimeSession, uses_annual_leave: usesAnnualLeave ? 1 : 0 } : null
    }
    const start = fromDatetimeLocal(values.start)
    const end = fromDatetimeLocal(values.end)
    return start && end && !sessionMissing ? { request_type: kind.name, start_at: start, end_at: end, session: values.session, uses_annual_leave: usesAnnualLeave ? 1 : 0 } : null
  })()
  const preview = useRequestPreview(asked)
  // An answer kept from other values stays on the screen while the new one loads, but refuses nothing.
  const answered = asked && !preview.loading && preview.data?.employee ? preview.data : null
  const refusal = answered?.refusal ?? null
  const parts = answered?.parts ?? []
  // Beside the field it is about, or beside the days when that field is not on the screen.
  const sessionShown = leave ? oneDay : true
  const refusedField = !refusal ? null : (refusal.field === 'session' && sessionShown) || (refusal.field === 'annual' && kind?.may_use_annual_leave) ? refusal.field : 'dates'
  const refusedAt = (field: 'session' | 'annual') => (refusedField === field ? refusal?.message : undefined)
  const pointsAtDates = refusedField === 'dates' ? { 'aria-invalid': true, 'aria-describedby': datesNote } : {}
  const datesRefused = refusal && refusedField === 'dates' ? <FieldNote id={datesNote}>{refusal.message}</FieldNote> : null

  // Up to December 2026 people are paid from Lark, and nothing copies a request filed here to it.
  const firstDay = advance || leave ? values.from : atOneTime || hasItems ? values.day : overtime ? (values.shifts.map((shift) => shift.day).filter(Boolean).sort()[0] ?? '') : values.start.slice(0, 10)

  /** What is missing, by field; all of it at once, so each field says its own. */
  function problems(): Partial<Record<'from' | 'to' | 'amount' | 'day' | 'start' | 'end' | 'session' | 'items' | 'shifts', string>> {
    if (advance) return { ...(values.from ? {} : { from: 'Chọn ngày ứng.' }), ...(Number(values.amount) > 0 ? {} : { amount: 'Nhập số tiền đề nghị.' }) }
    if (leave) return !values.from ? { from: 'Chọn ngày nghỉ.' } : backwards ? { to: BACKWARDS } : {}
    // The fields of the items say what is wrong with them themselves.
    if (hasItems) {
      if (!data.design_items.length) return { items: 'Chưa có hạng mục để chọn.' }
      const rowsOk = values.items.every((_, index) => Object.values(rowProblem(values.items, index)).every((why) => !why))
      return { ...(values.day ? {} : { day: 'Chọn ngày tăng ca.' }), ...(rowsOk ? {} : { items: 'Kiểm tra lại các ô báo lỗi.' }) }
    }
    if (atOneTime) return { ...(values.day ? {} : { day: 'Chọn ngày.' }), ...(oneTimeSession ? {} : { session: 'Chọn buổi.' }) }
    // The rows say what is missing in them themselves.
    if (overtime) return unsent.some((shift) => Object.keys(shiftProblem(shift)).length) ? { shifts: 'missing' } : {}
    return {
      ...(values.start ? {} : { start: 'Chọn giờ bắt đầu.' }),
      ...(values.end ? {} : { end: 'Chọn giờ kết thúc.' }),
      ...(sessionMissing ? { session: 'Chọn buổi Sáng hoặc Chiều.' } : {}),
    }
  }
  const wrong = tried ? problems() : {}

  /** Each day of overtime is a request of its own, one after the other. What was sent stays sent; a day the server
   *  refuses keeps its sentence and does not hold the others back, and any other failure stops the sending. */
  async function sendShifts(type: string, who: Record<string, string>) {
    const mark = (id: number, change: Partial<Shift>) => setValues((old) => ({ ...old, shifts: old.shifts.map((shift) => (shift.id === id ? { ...shift, ...change } : shift)) }))
    let refused = 0
    let name = ''
    for (const [index, shift] of unsent.entries()) {
      setSending({ at: index + 1, of: unsent.length })
      try {
        const answer = await fileRequest.run({ request_type: type, ...shiftTimes(shift), session: '', uses_annual_leave: 0, reason: values.reason, ...who })
        name = answer.name
        mark(shift.id, { sent: name, refused: undefined })
      } catch (failure) {
        const { kind: why, status, title, detail } = failure as UiError
        // No answer (the network, or a server that failed on the way back): the request may be filed all the same.
        if (why === 'offline' || !status || status >= 500) mark(shift.id, { unanswered: true })
        if ((why !== 'server' && why !== 'permission') || !status || status >= 500) throw failure
        refused += 1
        mark(shift.id, { refused: detail ?? title })
      }
    }
    if (refused) setAttempts((count) => count + 1)
    else navigate(values.shifts.length === 1 ? requestPath(name, !onBehalf) : onBehalf ? HR_PATH.requests : HR_PATH.myRequests)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setAttempts((count) => count + 1)
    setError(null)
    if (Object.keys(problems()).length) return
    // The answer on the screen may be older than what changed elsewhere, so it is asked again.
    if (refusal) return preview.reload()
    const who: Record<string, string> = onBehalf ? { employee: data.employee } : {}
    onSending(true)
    try {
      if (kind && overtime) return await sendShifts(kind.name, who)
      let answer: { name: string; names?: string[] }
      if (advance) {
        answer = await fileAdvance.run({ kind: advance, advance_date: values.from, amount: Number(values.amount), ...who })
      } else if (kind && leave) {
        const to = halfDay ? values.from : values.to || values.from
        answer = await fileRequest.run({
          request_type: kind.name,
          start_at: `${values.from} 00:00:00`,
          end_at: `${to} 23:59:59`,
          session: halfDay ? values.session || 'Sáng' : oneDay ? values.session || 'Cả ngày' : 'Cả ngày',
          uses_annual_leave: usesAnnualLeave ? 1 : 0,
          reason: kind.is_health ? '' : values.reason,
          ...who,
        })
      } else if (kind && hasItems) {
        answer = await fileRequest.run({
          request_type: kind.name,
          start_at: `${values.day} 00:00:00`,
          end_at: `${values.day} 23:59:59`,
          items: values.items.map((row) => ({ item: row.item, quantity: Number(row.quantity) })),
          reason: values.reason,
          ...who,
        })
      } else if (kind && atOneTime) {
        answer = await fileRequest.run({
          request_type: kind.name,
          start_at: `${values.day} 00:00:00`,
          end_at: `${values.day} 00:00:00`,
          session: oneTimeSession,
          uses_annual_leave: usesAnnualLeave ? 1 : 0,
          reason: kind.is_health ? '' : values.reason,
          ...who,
        })
      } else if (kind) {
        answer = await fileRequest.run({
          request_type: kind.name,
          start_at: fromDatetimeLocal(values.start),
          end_at: fromDatetimeLocal(values.end),
          session: values.session,
          uses_annual_leave: usesAnnualLeave ? 1 : 0,
          reason: kind.is_health ? '' : values.reason,
          ...who,
        })
      } else return
      // A leave filed in parts has no page of its own: the list shows them all.
      navigate((answer.names?.length ?? 1) > 1 ? (onBehalf ? HR_PATH.requests : HR_PATH.myRequests) : requestPath(answer.name, !onBehalf))
    } catch (failure) {
      setError(failure as UiError)
    } finally {
      setSending(null)
      onSending(false)
    }
  }

  // The calendar is the session user's own, so HR filing for someone else types the dates.
  const picker = onBehalf || !kind ? null : leave ? (
    <DayPicker from={values.from} to={halfDay ? '' : values.to} range={!halfDay} onPick={(from, to) => set({ from, to })} />
  ) : atOneTime || hasItems ? (
    <DayPicker from={values.day} to="" range={false} onPick={(day) => set({ day })} />
  ) : null

  // The one choice of annual leave goes through the steps of the type it becomes.
  const chosen = kind?.name === ANNUAL_CHOICE
  const stored = chosen && asked ? (data.types.find((row) => row.name === preview.data?.request_type) ?? null) : null
  const walked = chosen && asked ? stored : kind
  const chain = advance ? ['HR hoặc Ban giám đốc'] : walked ? (usesAnnualLeave && walked.steps_with_annual_leave ? walked.steps_with_annual_leave : walked.steps).map(stepLabel) : []
  const manager = kind?.steps[0] === 'Quản lý trực tiếp' ? (data.manager_name ?? 'HR (chưa có quản lý trực tiếp)') : null
  return (
    <form ref={form} onSubmit={submit} noValidate className="flex flex-col gap-4">
      <fieldset disabled={sending !== null} className="contents">
        <TypePicker value={values.choice} groups={pickerGroups(data, types, onBehalf)} onChoose={choose} />
      </fieldset>

      {advance ? (
        <>
          <Field label="Ngày ứng" error={wrong.from}>
            <Input type="date" value={values.from} min={todayInVietnam()} onChange={(event) => set({ from: event.target.value })} />
          </Field>
          <Field label="Số tiền đề nghị (đồng)" error={wrong.amount}>
            <Input type="number" inputMode="numeric" min={1} step={1000} value={values.amount} onChange={(event) => set({ amount: event.target.value })} />
          </Field>
        </>
      ) : null}

      {kind && leave ? (
        <>
          <div className="grid grid-cols-2 gap-3">
            <Field label={halfDay ? 'Ngày nghỉ' : 'Từ ngày'} error={wrong.from}>
              <Input type="date" value={values.from} {...pointsAtDates} onChange={(event) => set({ from: event.target.value, to: values.to && values.to < event.target.value ? event.target.value : values.to })} />
            </Field>
            {halfDay ? null : (
              <Field label="Đến ngày" error={backwards ? BACKWARDS : undefined}>
                <Input type="date" value={values.to || values.from} min={values.from || undefined} onChange={(event) => set({ to: event.target.value })} />
              </Field>
            )}
          </div>
          {datesRefused}
          {picker}
          {halfDay ? (
            <SessionField value={values.session || 'Sáng'} onChange={(session) => set({ session })} options={HALF_DAY_SESSIONS} error={refusedAt('session')} />
          ) : oneDay ? (
            <SessionField value={values.session || 'Cả ngày'} onChange={(session) => set({ session })} options={SESSIONS} error={refusedAt('session')} />
          ) : null}
          {kind.may_use_annual_leave ? <AnnualLeaveSwitch checked={annual} onChange={(checked) => set({ annual: checked })} note="Tắt: nghỉ không lương, vẫn đi theo luồng duyệt của loại đơn này." error={refusedAt('annual')} years={answered?.annual_years} split={parts.length > 0} /> : null}
        </>
      ) : null}

      {kind && !leave && atOneTime ? (
        <>
          <Field label="Ngày" error={wrong.day}>
            <Input type="date" value={values.day} {...pointsAtDates} onChange={(event) => set({ day: event.target.value })} />
          </Field>
          {datesRefused}
          {picker}
          {explains ? (
            <SessionField value={values.session} onChange={(session) => set({ session })} options={['', ...HALF_DAY_SESSIONS, 'Cả ngày']} blank="Chọn buổi" required error={wrong.session ?? refusedAt('session')} />
          ) : (
            <SessionField value={oneTimeSession} onChange={(session) => set({ session })} options={oneTimeSessions} error={refusedAt('session')} />
          )}
          {kind.may_use_annual_leave ? <AnnualLeaveSwitch checked={annual} onChange={(checked) => set({ annual: checked })} note="Trừ 0,25 ngày phép năm, đơn đi thêm bước HR." error={refusedAt('annual')} years={answered?.annual_years} /> : null}
        </>
      ) : null}

      {kind && hasItems ? (
        <>
          <Field label="Ngày tăng ca" error={wrong.day}>
            <Input type="date" value={values.day} onChange={(event) => set({ day: event.target.value })} />
          </Field>
          {picker}
          <DesignItems choices={data.design_items} rows={values.items} tried={tried} onChange={(items) => set({ items })} />
        </>
      ) : null}

      {kind && overtime ? <OvertimeRows type={kind.name} shifts={values.shifts} tried={tried} own={!onBehalf} busy={busy || sending !== null} onChange={(shifts) => set({ shifts })} /> : null}

      {kind && !leave && !atOneTime && !hasItems && !overtime ? (
        <>
          <div className="grid grid-cols-2 gap-3 mobile:grid-cols-1">
            <Field label="Bắt đầu" error={wrong.start}>
              <Input type="datetime-local" value={values.start} {...pointsAtDates} onChange={(event) => set({ start: event.target.value, end: values.end || event.target.value })} />
            </Field>
            <Field label="Kết thúc" error={wrong.end}>
              <Input type="datetime-local" value={values.end} min={values.start || undefined} onChange={(event) => set({ end: event.target.value })} />
            </Field>
          </div>
          {datesRefused}
          {needsSession ? (
            <SessionField value={values.session} onChange={(session) => set({ session })} options={['', ...HALF_DAY_SESSIONS, 'Cả ngày']} blank="Chọn buổi" required error={wrong.session ?? refusedAt('session')} />
          ) : (
            <SessionField value={values.session} onChange={(session) => set({ session })} options={['', ...SESSIONS]} error={refusedAt('session')} />
          )}
          {wholeDay ? (
            <p role="status" className="m-0 text-[13px] text-warn">
              Cả ngày: mỗi ngày chỉ tính tổng cộng {formatNumber(partDayCong)} công và thay cho giờ chấm công. Chỉ cần một buổi thì chọn Sáng hoặc Chiều.
            </p>
          ) : null}
          {kind.may_use_annual_leave ? <AnnualLeaveSwitch checked={annual} onChange={(checked) => set({ annual: checked })} error={refusedAt('annual')} years={answered?.annual_years} /> : null}
        </>
      ) : null}

      {kind && !kind.is_health ? (
        <Field label="Lý do">
          <Textarea disabled={sending !== null} value={values.reason} onChange={(event) => set({ reason: event.target.value })} rows={3} maxLength={500} />
        </Field>
      ) : null}

      {refusal ? null : <PartsLine parts={parts} />}
      {refusal ? null : <PreviewLine data={answered} excused={atOneTime && usesAnnualLeave ? kind?.name : undefined} />}
      {firstDay && firstDay < '2027-01-01' ? (
        <p role="status" className="m-0 text-[13px] text-warn">
          Công và lương đến hết tháng 12/2026 tính theo Lark. Đơn này không đổi lương tháng 12: đến hết 31/12/2026 nộp trên Lark, sau đó báo HR.
        </p>
      ) : null}

      {chain.length ? (
        <Panel label="Người duyệt">
          <div className="flex flex-col gap-1 p-2">
            {stored ? <FieldRow label="Tính là">{stored.name}</FieldRow> : null}
            <FieldRow label="Duyệt">{chain.join(' → ')}</FieldRow>
            {manager ? <FieldRow label="Quản lý">{manager}</FieldRow> : null}
          </div>
        </Panel>
      ) : null}

      {error ? (
        <div ref={refused}>
          <ErrorNotice error={error} />
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        {!kind && !advance ? null : allSent ? (
          <Button asChild variant="primary" size="touch">
            <Link to={onBehalf ? HR_PATH.requests : HR_PATH.myRequests}>Xem đơn đã gửi</Link>
          </Button>
        ) : (
          <Button type="submit" variant="primary" size="touch" disabled={busy || sending !== null}>
            {sending && sending.of > 1 ? `Đang gửi ${sending.at}/${sending.of}…` : busy ? 'Đang gửi…' : !overtime || values.shifts.length === 1 ? (parts.length > 1 ? `Gửi ${parts.length} đơn` : 'Gửi đơn') : sentShifts ? `Gửi ${unsent.length} đơn còn lại` : `Gửi ${unsent.length} đơn`}
          </Button>
        )}
        {overtime && sentShifts && !sending ? <span role="status" className="text-[13px]">{`Đã gửi ${sentShifts}/${values.shifts.length} đơn.`}</span> : null}
        {/* The fields of the items are checked as they are typed, so the summary goes once they are right. */}
        {wrong.items ? (
          <span role="alert" className="text-[13px] text-danger-strong">
            {wrong.items}
          </span>
        ) : null}
      </div>
    </form>
  )
}

function rowProblem(rows: ItemRow[], index: number): { item: string | null; quantity: string | null } {
  const row = rows[index] ?? NEW_ROW
  const quantity = Number(row.quantity)
  return {
    item: !row.item ? 'Chọn hạng mục.' : rows.findIndex((other) => other.item === row.item) < index ? 'Hạng mục này đã chọn. Gộp số lượng vào một dòng.' : null,
    quantity: Number.isInteger(quantity) && quantity >= 1 && quantity <= MAX_QUANTITY ? null : `Nhập số nguyên từ 1 đến ${formatNumber(MAX_QUANTITY)}.`,
  }
}

/** The items of designer overtime: what was made and how many. No price is known to this screen. */
function DesignItems({ choices, rows, tried, onChange }: { choices: string[]; rows: ItemRow[]; tried: boolean; onChange: (rows: ItemRow[]) => void }) {
  if (!choices.length) return <Box tone="info">Chưa có hạng mục để chọn. Nhờ HR thêm hạng mục.</Box>
  const patch = (index: number, change: Partial<ItemRow>) => onChange(rows.map((row, at) => (at === index ? { ...row, ...change } : row)))
  return (
    <fieldset className="m-0 flex min-w-0 flex-col gap-3 border-0 p-0">
      <legend className="mb-2 p-0 text-[13px] font-medium">Hạng mục đã làm</legend>
      {rows.map((row, index) => {
        const why = tried ? rowProblem(rows, index) : null
        return (
          <div key={index} className="grid grid-cols-[minmax(0,1fr)_5.5rem_auto] items-start gap-2">
            <Field label={`Hạng mục ${index + 1}`} error={why?.item}>
              <Select value={row.item} onChange={(event) => patch(index, { item: event.target.value })}>
                <option value="">Chọn hạng mục</option>
                {choices.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={`Số lượng ${index + 1}`} error={why?.quantity}>
              <Input type="number" inputMode="numeric" min={1} max={MAX_QUANTITY} step={1} value={row.quantity} onChange={(event) => patch(index, { quantity: event.target.value })} />
            </Field>
            {rows.length > 1 ? (
              <Button type="button" size="touch" className="mt-[22px]" aria-label={`Xoá dòng ${index + 1}`} onClick={() => onChange(rows.filter((_, at) => at !== index))}>
                Xoá
              </Button>
            ) : null}
          </div>
        )
      })}
      <div>
        <Button type="button" size="touch" disabled={rows.length >= choices.length} onClick={() => onChange([...rows, NEW_ROW])}>
          Thêm hạng mục
        </Button>
      </div>
    </fieldset>
  )
}

/** "Sáng 30/12/2026", "Chiều 30/12/2026 đến 31/12/2026": the time of one part; only its first or its last day may be a half. */
function partTime({ from, to, half, session }: LeavePart): string {
  const name = (day: string) => (day === half && session ? `${session.toLowerCase()} ${formatDate(day)}` : formatDate(day))
  const text = from === to ? name(from) : `${name(from)} đến ${name(to)}`
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** A leave that asks more annual leave than is left goes unpaid for the rest: what is sent, said before it is sent. */
function PartsLine({ parts }: { parts: LeavePart[] }) {
  if (!parts.length) return null
  const lead = !parts.some((part) => part.annual)
    ? 'Không còn đủ nửa ngày phép năm nên cả đơn này là nghỉ không lương.'
    : `Phép năm không đủ cho cả đơn, phần vượt là nghỉ không lương. Hệ thống gửi thành ${parts.length} đơn:`
  return (
    <Box tone="warn" role="status" aria-label="Phần vượt phép năm">
      {lead}
      {parts.length > 1 ? (
        <ul className="m-0 mt-1 pl-5">
          {parts.map((part) => (
            <li key={`${part.from}${part.annual}`}>{`${partTime(part)}: ${formatNumber(part.days)} ngày ${part.annual ? 'phép năm' : 'không lương'}`}</li>
          ))}
        </ul>
      ) : null}
    </Box>
  )
}

/** "Tính 1 công, trừ 1 ngày phép năm": what the server says the request would count if it were approved. A late arrival
 *  or an early leave with annual leave (`excused`) adds no workday of its own: it repairs the session's, given its punches. */
function PreviewLine({ data, excused }: { data: RequestPreview | null; excused?: string }) {
  if (data?.cong === undefined) return null
  const cong = data.cong
  const leaveDays = data.leave_days ?? 0
  const text =
    cong === 0 && leaveDays === 0
      ? 'Đơn này không cộng công và không trừ phép.'
      : cong === 0 && excused && !data.outside_days
        ? `Đơn này trừ ${formatNumber(leaveDays)} ngày phép năm để bù phần công bị trừ vì ${excused.toLowerCase()}. Buổi đó vẫn cần lần chấm vào và chấm ra hợp lệ.`
        : `Đơn này cộng ${formatNumber(cong)} công${leaveDays > 0 ? `, trừ ${formatNumber(leaveDays)} ngày ${(data.leave_type ?? 'phép năm').toLowerCase()}` : ''}.`
  const outside = data.outside_days ? ` ${formatNumber(data.outside_days)} ngày trước ngày vào làm hoặc sau ngày nghỉ việc không cộng công.` : ''
  return (
    <Box tone="info" role="status" aria-label="Xem trước">
      {`${text}${outside}`}
    </Box>
  )
}

/** "Dùng phép năm": on, the request takes annual leave; `note` says what the switch does for this kind of request, and
 *  `years` how much is left to take. `split`: the page tells already what becomes of the days beyond it. */
function AnnualLeaveSwitch({ checked, onChange, note, error, years = [], split = false }: { checked: boolean; onChange: (checked: boolean) => void; note?: string; error?: string; years?: AnnualYear[]; split?: boolean }) {
  const id = useId()
  return (
    <div className="flex flex-col gap-0.5">
      <label className="flex items-center gap-2 text-[13.5px] mobile:min-h-11">
        <input type="checkbox" className="size-4" checked={checked} aria-invalid={error ? true : undefined} aria-describedby={error || years.length ? id : undefined} onChange={(event) => onChange(event.target.checked)} />
        Dùng phép năm
      </label>
      {error ? (
        <FieldNote id={id}>{error}</FieldNote>
      ) : years.length ? (
        <span id={id} className="flex flex-col gap-0.5">
          {years.map((row) => (
            <YearLeft key={row.year} row={row} split={split} />
          ))}
          {years.filter((row) => row.asked > 0).length > 1 ? <span className="text-[13px]">Đơn qua hai năm: nên gửi 2 đơn, mỗi năm một đơn.</span> : null}
        </span>
      ) : null}
      {note ? <span className="text-[12.5px] text-muted">{note}</span> : null}
    </div>
  )
}

/** What is left of a year on the first day the request takes in it, or why there is no figure. More days than are left is
 *  said, and holds nothing back: a late arrival or an early leave is taken all the same, a leave is `split`. */
function YearLeft({ row, split }: { row: AnnualYear; split: boolean }) {
  if (row.opening) return <span className="text-[13px]">{`Phép năm ${row.year} mở sau khi trả xong lương tháng 12/${row.year - 1}`}</span>
  if (row.left === null) return <span className="text-[13px]">{`Phép năm ${row.year}: ${LEAVE_NOT_OPENED}`}</span>
  const short = !split && row.asked > 0 && row.asked > row.left
  // what waits may still be days that end before this request: a hint, not a fact
  const maybe = !split && !short && row.asked > 0 && row.asked + row.pending > row.left
  return (
    <span className="text-[13px]">
      {`Phép năm ${row.year} còn ${formatNumber(row.left)} ngày${row.pending > 0 ? `, đang chờ duyệt ${formatNumber(row.pending)} ngày` : ''}.`}
      {short ? <span className="text-warn"> Đơn này cần nhiều hơn số còn lại.</span> : null}
      {maybe ? <span className="text-warn"> Cộng cả đơn đang chờ duyệt thì có thể vượt số còn lại.</span> : null}
    </span>
  )
}

function SessionField({ value, onChange, options, blank = 'Không chọn', required, error }: { value: string; onChange: (value: string) => void; options: readonly string[]; blank?: string; required?: boolean; error?: string }) {
  return (
    <Field label="Buổi" required={required} error={error}>
      <Select value={value} onChange={(event) => onChange(event.target.value)}>
        {options.map((option) => (
          <option key={option} value={option}>
            {option || blank}
          </option>
        ))}
      </Select>
    </Field>
  )
}
