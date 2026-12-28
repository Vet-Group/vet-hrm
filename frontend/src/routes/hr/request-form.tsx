import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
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
  formatNumber,
  fromDatetimeLocal,
  scrollBehavior,
  todayInVietnam,
  useMutation,
  type UiError,
} from '@vet/ui'
import { REQUEST_METHOD, requestPath, stepLabel, useHrEmployees, useRequestPreview, useRequestTypes } from '../../lib/hr-api'
import type { RequestType, RequestTypes } from '../../types/hr'
import { DayPicker } from './day-picker'
import { ErrorNotice } from './error-notice'
import { useLeaveGuard } from './leave-guard'
import { dayOf } from './period-filter'
import { Panel } from './table'

const SESSIONS = ['Cả ngày', 'Sáng', 'Chiều'] as const
const HALF_DAY_SESSIONS = ['Sáng', 'Chiều'] as const
const ADVANCE = 'advance:'
const TYPE = 'type:'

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
}

interface ItemRow {
  item: string
  quantity: string
}

const NEW_ROW: ItemRow = { item: '', quantity: '1' }
/** The server's ceiling of one item (`design_overtime.MAX_QUANTITY`). */
const MAX_QUANTITY = 1000

const EMPTY: Values = { choice: '', from: '', to: '', start: '', end: '', day: '', session: '', annual: null, reason: '', amount: '', items: [NEW_ROW] }

/**
 * "Tạo đơn": the type first, then only that type's fields (from `VET Request Type`), and who will approve it. HR files
 * for someone else from "Tạo thay" (`onBehalf`), choosing the employee first. The server checks every field again.
 */
export function HrRequestForm({ onBehalf = false }: { onBehalf?: boolean }) {
  const [employee, setEmployee] = useState<string | null>(null)
  const types = useRequestTypes(employee, !onBehalf || employee !== null)
  // The last types that loaded stay, so a lost network or a failed reload does not take the typed form away.
  const [last, setLast] = useState<RequestTypes | null>(null)
  if (types.data && types.data !== last) setLast(types.data)
  const data = types.data ?? (last && (!onBehalf || last.employee === employee) ? last : null)
  return (
    <div className="flex min-w-0 max-w-[560px] flex-col gap-4">
      <PageHeader title={onBehalf ? 'Tạo đơn thay' : 'Tạo đơn'} />
      {onBehalf ? <EmployeePicker value={employee} name={data?.employee_name} onChange={setEmployee} /> : null}
      {onBehalf && !employee ? null : (
        <>
          {data && !types.data ? <QueryState query={types}>{() => null}</QueryState> : null}
          {data ? <RequestFields key={data.employee} data={data} onBehalf={onBehalf} /> : <QueryState query={types}>{() => null}</QueryState>}
        </>
      )}
    </div>
  )
}

/** HR's choice of the person a request is filed for: a name to search, then one of the working employees. The chosen one (`name`) stays in the list whatever is searched next. */
function EmployeePicker({ value, name, onChange }: { value: string | null; name: string | undefined; onChange: (employee: string | null) => void }) {
  const [search, setSearch] = useState('')
  const employees = useHrEmployees('Active', search.trim())
  return (
    <div className="flex flex-col gap-3">
      <Field label="Tìm nhân viên">
        <Input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Tên nhân viên" />
      </Field>
      <Field label="Nhân viên">
        <Select value={value ?? ''} onChange={(event) => onChange(event.target.value || null)} disabled={!employees.data}>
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

/** The types grouped as the catalogue groups them, and the advances last. */
function groups(data: RequestTypes): [string, RequestType[]][] {
  const found = new Map<string, RequestType[]>()
  for (const row of data.types) found.set(row.request_group, [...(found.get(row.request_group) ?? []), row])
  return [...found.entries()]
}

/** The sessions the form offers for a type that names one. Only a late arrival or an early leave (annual leave) and a half
 *  day of leave are a morning or an afternoon; an explanation may take the day. */
const sessionsOf = (kind: RequestType | null): readonly [string, ...string[]] =>
  kind && (kind.at_one_time ? kind.may_use_annual_leave : kind.max_days === 0.5) ? HALF_DAY_SESSIONS : SESSIONS

/** The form as the address asks for it (`?type=&day=&session=&annual=1`): a type the person may not file is left out, and
 *  so is every value the form would not offer for it. */
function askedFor(data: RequestTypes, params: URLSearchParams): Values {
  const kind = data.types.find((row) => row.name === params.get('type'))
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

function RequestFields({ data, onBehalf }: { data: RequestTypes; onBehalf: boolean }) {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [opened] = useState<Values>(() => askedFor(data, params))
  const [values, setValues] = useState<Values>(opened)
  const [error, setError] = useState<UiError | null>(null)
  const [attempts, setAttempts] = useState(0)
  const tried = attempts > 0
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
  const fileRequest = useMutation<Record<string, unknown>, { name: string }>(REQUEST_METHOD.file)
  const fileAdvance = useMutation<Record<string, unknown>, { name: string }>(REQUEST_METHOD.fileAdvance)
  const set = (patch: Partial<Values>) => setValues((old) => ({ ...old, ...patch }))
  const kind = values.choice.startsWith(TYPE) ? data.types.find((row) => `${TYPE}${row.name}` === values.choice) ?? null : null
  const advance = values.choice.startsWith(ADVANCE) ? values.choice.slice(ADVANCE.length) : null
  const leave = kind?.target_doctype === 'Leave Application'
  // A half-day type is one day and one session: morning or afternoon.
  const halfDay = leave && kind?.max_days === 0.5
  const oneDay = leave && values.from !== '' && (halfDay || values.to === '' || values.to === values.from)
  // A late arrival or an early leave names a day and a morning or an afternoon, like a half day of leave.
  const atOneTime = kind?.at_one_time === true
  const oneTimeSessions = sessionsOf(kind)
  const oneTimeSession = values.session || oneTimeSessions[0]
  const annual = values.annual ?? leave
  const usesAnnualLeave = annual && (kind?.may_use_annual_leave === 1)
  const busy = fileRequest.busy || fileAdvance.busy
  const hasItems = kind?.has_items === true
  // A type that counts less than a day per request: one day of it names its session (the server refuses a blank one).
  const partDayCong = kind?.part_day_cong ?? null
  const severalDays = values.start !== '' && values.end.slice(0, 10) > values.start.slice(0, 10)
  const needsSession = partDayCong !== null && !severalDays
  const sessionMissing = needsSession && !values.session
  const wholeDay = partDayCong !== null && (values.session === 'Cả ngày' || (severalDays && !values.session))
  // What the address filled in is not typed: leaving it behind loses nothing.
  const typed = (['from', 'to', 'start', 'end', 'day', 'reason', 'amount'] as const).some((field) => values[field] !== '' && values[field] !== opened[field])
  useLeaveGuard(typed || values.items.some((row) => row.item !== ''))

  /** Another type keeps what was typed: the date moves to the field the new type reads it from. */
  function choose(choice: string) {
    const date = advance || leave ? values.from : atOneTime || hasItems ? values.day : values.start.slice(0, 10)
    set({ choice, session: '', annual: null, from: date || values.from, day: date || values.day })
    setAttempts(0)
  }
  // What the request would count, asked of the server once its dates are chosen: only for the person's own requests.
  const preview = (() => {
    if (onBehalf || !kind || kind.is_overtime || kind.has_items) return null
    if (leave) {
      if (!values.from) return null
      const to = halfDay ? values.from : values.to || values.from
      return { request_type: kind.name, start_at: `${values.from} 00:00:00`, end_at: `${to} 23:59:59`, session: halfDay ? values.session || 'Sáng' : oneDay ? values.session || 'Cả ngày' : 'Cả ngày', uses_annual_leave: usesAnnualLeave ? 1 : 0 }
    }
    if (atOneTime) {
      return values.day ? { request_type: kind.name, start_at: `${values.day} 00:00:00`, end_at: `${values.day} 00:00:00`, session: oneTimeSession, uses_annual_leave: usesAnnualLeave ? 1 : 0 } : null
    }
    const start = fromDatetimeLocal(values.start)
    const end = fromDatetimeLocal(values.end)
    return start && end && !sessionMissing ? { request_type: kind.name, start_at: start, end_at: end, session: values.session, uses_annual_leave: usesAnnualLeave ? 1 : 0 } : null
  })()

  // Up to December 2026 people are paid from Lark, and nothing copies a request filed here to it.
  const firstDay = !kind ? '' : leave ? values.from : atOneTime || hasItems ? values.day : values.start.slice(0, 10)

  /** What is missing, by field; all of it at once, so each field says its own. */
  function problems(): Partial<Record<'choice' | 'from' | 'amount' | 'day' | 'start' | 'end' | 'session' | 'items', string>> {
    if (!kind && !advance) return { choice: 'Chọn loại đơn.' }
    if (advance) return { ...(values.from ? {} : { from: 'Chọn ngày ứng.' }), ...(Number(values.amount) > 0 ? {} : { amount: 'Nhập số tiền đề nghị.' }) }
    if (leave) return values.from ? {} : { from: 'Chọn ngày nghỉ.' }
    // The fields of the items say what is wrong with them themselves.
    if (hasItems) {
      if (!data.design_items.length) return { items: 'Chưa có hạng mục để chọn.' }
      const rowsOk = values.items.every((_, index) => Object.values(rowProblem(values.items, index)).every((why) => !why))
      return { ...(values.day ? {} : { day: 'Chọn ngày tăng ca.' }), ...(rowsOk ? {} : { items: 'Kiểm tra lại các ô báo lỗi.' }) }
    }
    if (atOneTime) return values.day ? {} : { day: 'Chọn ngày.' }
    return {
      ...(values.start ? {} : { start: 'Chọn giờ bắt đầu.' }),
      ...(values.end ? {} : { end: 'Chọn giờ kết thúc.' }),
      ...(sessionMissing ? { session: 'Chọn buổi Sáng hoặc Chiều.' } : {}),
    }
  }
  const wrong = tried ? problems() : {}

  async function submit(event: FormEvent) {
    event.preventDefault()
    setAttempts((count) => count + 1)
    setError(null)
    if (Object.keys(problems()).length) return
    const who = onBehalf ? { employee: data.employee } : {}
    try {
      let answer: { name: string }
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
          session: kind.is_overtime ? '' : values.session,
          uses_annual_leave: usesAnnualLeave ? 1 : 0,
          reason: kind.is_health ? '' : values.reason,
          ...who,
        })
      } else return
      navigate(requestPath(answer.name, !onBehalf))
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  const recent = values.choice ? [] : (data.recent ?? [])
  // The calendar is the session user's own, so HR filing for someone else types the dates.
  const picker = onBehalf || !kind ? null : leave ? (
    <DayPicker from={values.from} to={halfDay ? '' : values.to} range={!halfDay} onPick={(from, to) => set({ from, to })} />
  ) : atOneTime || hasItems ? (
    <DayPicker from={values.day} to="" range={false} onPick={(day) => set({ day })} />
  ) : null

  const chain = advance ? ['HR hoặc Ban giám đốc'] : kind ? (usesAnnualLeave && kind.steps_with_annual_leave ? kind.steps_with_annual_leave : kind.steps).map(stepLabel) : []
  const manager = kind?.steps[0] === 'Quản lý trực tiếp' ? (data.manager_name ?? 'HR (chưa có quản lý trực tiếp)') : null
  return (
    <form ref={form} onSubmit={submit} noValidate className="flex flex-col gap-4">
      <Field label="Loại đơn" error={wrong.choice}>
        <Select value={values.choice} onChange={(event) => choose(event.target.value)}>
          <option value="">Chọn loại đơn</option>
          {groups(data).map(([group, rows]) => (
            <optgroup key={group} label={group}>
              {rows.map((row) => (
                <option key={row.name} value={`${TYPE}${row.name}`}>
                  {row.name}
                </option>
              ))}
            </optgroup>
          ))}
          <optgroup label="Tạm ứng">
            {data.advance_kinds.map((name) => (
              <option key={name} value={`${ADVANCE}${name}`}>
                {name}
              </option>
            ))}
          </optgroup>
        </Select>
      </Field>
      {recent.length ? (
        <div role="group" aria-label="Loại đơn vừa dùng" className="flex flex-wrap gap-2">
          {recent.map((name) => (
            <Button key={name} size="touch" onClick={() => choose(`${TYPE}${name}`)}>
              {name}
            </Button>
          ))}
        </div>
      ) : null}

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
              <Input type="date" value={values.from} onChange={(event) => set({ from: event.target.value, to: values.to && values.to < event.target.value ? event.target.value : values.to })} />
            </Field>
            {halfDay ? null : (
              <Field label="Đến ngày">
                <Input type="date" value={values.to || values.from} min={values.from || undefined} onChange={(event) => set({ to: event.target.value })} />
              </Field>
            )}
          </div>
          {picker}
          {halfDay ? (
            <SessionField value={values.session || 'Sáng'} onChange={(session) => set({ session })} options={HALF_DAY_SESSIONS} />
          ) : oneDay ? (
            <SessionField value={values.session || 'Cả ngày'} onChange={(session) => set({ session })} options={SESSIONS} />
          ) : null}
          {kind.may_use_annual_leave ? <AnnualLeaveSwitch checked={annual} onChange={(checked) => set({ annual: checked })} note="Tắt: nghỉ không lương, vẫn đi theo luồng duyệt của loại đơn này." /> : null}
        </>
      ) : null}

      {kind && !leave && atOneTime ? (
        <>
          <Field label="Ngày" error={wrong.day}>
            <Input type="date" value={values.day} onChange={(event) => set({ day: event.target.value })} />
          </Field>
          {picker}
          <SessionField value={oneTimeSession} onChange={(session) => set({ session })} options={oneTimeSessions} />
          {kind.may_use_annual_leave ? <AnnualLeaveSwitch checked={annual} onChange={(checked) => set({ annual: checked })} note="Trừ 0,25 ngày phép năm, đơn đi thêm bước HR." /> : null}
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

      {kind && !leave && !atOneTime && !hasItems ? (
        <>
          <div className="grid grid-cols-2 gap-3 mobile:grid-cols-1">
            <Field label="Bắt đầu" error={wrong.start}>
              <Input type="datetime-local" value={values.start} onChange={(event) => set({ start: event.target.value, end: values.end || event.target.value })} />
            </Field>
            <Field label="Kết thúc" error={wrong.end}>
              <Input type="datetime-local" value={values.end} min={values.start || undefined} onChange={(event) => set({ end: event.target.value })} />
            </Field>
          </div>
          {kind.is_overtime ? null : needsSession ? (
            <SessionField value={values.session} onChange={(session) => set({ session })} options={['', ...HALF_DAY_SESSIONS, 'Cả ngày']} blank="Chọn buổi" required error={wrong.session} />
          ) : (
            <SessionField value={values.session} onChange={(session) => set({ session })} options={['', ...SESSIONS]} />
          )}
          {wholeDay ? (
            <p role="status" className="m-0 text-[13px] text-warn">
              Cả ngày: mỗi ngày chỉ tính tổng cộng {formatNumber(partDayCong)} công và thay cho giờ chấm công. Chỉ cần một buổi thì chọn Sáng hoặc Chiều.
            </p>
          ) : null}
          {kind.may_use_annual_leave ? <AnnualLeaveSwitch checked={annual} onChange={(checked) => set({ annual: checked })} /> : null}
        </>
      ) : null}

      {kind && !kind.is_health ? (
        <Field label="Lý do">
          <Textarea value={values.reason} onChange={(event) => set({ reason: event.target.value })} rows={3} maxLength={500} />
        </Field>
      ) : null}

      <PreviewLine params={preview} excused={atOneTime && usesAnnualLeave ? kind?.name : undefined} />
      {firstDay && firstDay < '2027-01-01' ? (
        <p role="status" className="m-0 text-[13px] text-warn">
          Công và lương đến hết tháng 12/2026 tính theo Lark. Đơn này không đổi lương tháng 12: đến hết 31/12/2026 nộp trên Lark, sau đó báo HR.
        </p>
      ) : null}

      {chain.length ? (
        <Panel label="Người duyệt">
          <div className="flex flex-col gap-1 p-2">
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
        <Button type="submit" variant="primary" size="touch" disabled={busy}>
          {busy ? 'Đang gửi…' : 'Gửi đơn'}
        </Button>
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

/** "Tính 1 công, trừ 1 ngày phép năm": what the server says the request would count if it were approved. A late arrival
 *  or an early leave with annual leave (`excused`) adds no workday of its own: it repairs the session's, given its punches. */
function PreviewLine({ params, excused }: { params: Record<string, unknown> | null; excused?: string }) {
  const query = useRequestPreview(params)
  const data = query.data
  if (!params || query.loading || !data?.employee || data.cong === undefined) return null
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

/** "Dùng phép năm": on, the request takes annual leave; `note` says what the switch does for this kind of request. */
function AnnualLeaveSwitch({ checked, onChange, note }: { checked: boolean; onChange: (checked: boolean) => void; note?: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <label className="flex items-center gap-2 text-[13.5px] mobile:min-h-11">
        <input type="checkbox" className="size-4" checked={checked} onChange={(event) => onChange(event.target.checked)} />
        Dùng phép năm
      </label>
      {note ? <span className="text-[12.5px] text-muted">{note}</span> : null}
    </div>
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
