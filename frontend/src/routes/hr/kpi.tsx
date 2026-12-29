import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Badge,
  Button,
  Field,
  Input,
  MOBILE_QUERY,
  Notice,
  PageHeader,
  QueryState,
  ReasonDialog,
  Select,
  Textarea,
  formatDate,
  formatNumber,
  formatServerDayTime,
  formatVnd,
  todayInVietnam,
  useMediaQuery,
  useMutation,
  type UiError,
} from '@vet/ui'
import { monthInText, monthLabel, useHrOps } from '../../lib/hr-api'
import { KPI_FILE_URL, KPI_METHOD, KPI_MISA_URL, KPI_PATH, KPI_STATUS, readLines, useKpiPayment, useKpiPayments, writeLines } from '../../lib/kpi'
import { accountChangeText } from '../../lib/payrun'
import { saveFile } from '../../lib/save-file'
import type { KpiLine, KpiPayment, KpiPayments } from '../../types/kpi'
import { ConfirmDialog } from './confirm-dialog'
import { ErrorNotice } from './error-notice'
import { LEAVE_QUESTION, useLeaveGuard } from './leave-guard'
import { ChipRow } from './list-filters'
import { Empty, Panel, SCREEN, TABLE, TD, TH, dayHint } from './table'

const NUM = 'whitespace-nowrap text-right tabular-nums'
const APPROVE_BLOCK = {
  typed: 'Bạn đã nhập đợt này nên cần người khác duyệt.',
  own: 'Đợt này có KPI của bạn nên cần người khác duyệt.',
  'no employee': 'Tài khoản này chưa gắn với hồ sơ nhân viên nên không duyệt được. Dùng tài khoản riêng của bạn.',
}

/** "Lương KPI": the KPI pay that goes out after the salary, typed before tax, approved by somebody else, paid by a file of its own. */
export function HrKpi() {
  const list = useKpiPayments()
  const [params, setParams] = useSearchParams()
  const chosen = params.get('dot')
  const [editing, setEditing] = useState<{ months: string[]; draft?: KpiPayment } | null>(null)
  // Alone on the page: nothing that reads again, or fails to, takes away what is being typed.
  if (editing)
    return (
      <div className={SCREEN}>
        <PageHeader title={editing.draft ? 'Sửa đợt trả KPI' : 'Lập đợt trả KPI'} />
        <Editor
          {...editing}
          onSaved={(name) => {
            setEditing(null)
            setParams((previous) => withPayment(previous, name), { replace: true })
            list.reload()
          }}
          onClose={() => setEditing(null)}
        />
      </div>
    )
  const months = list.data?.months ?? []
  return (
    <div className={SCREEN}>
      <PageHeader
        title="Lương KPI"
        actions={
          list.data?.enabled && months.length ? (
            <Button size="touch" onClick={() => setEditing({ months })}>
              Lập đợt trả KPI
            </Button>
          ) : null
        }
      />
      <QueryState query={list}>
        {(data) => {
          const name = chosen ?? data.payments[0]?.name ?? null
          return (
            <>
              {data.enabled ? null : <SwitchedOff />}
              {data.payments.length ? <Payments data={data} current={name} /> : null}
              {data.enabled && !name ? <NoPayment months={data.months} /> : null}
              {name ? <Payment key={name} name={name} enabled={data.enabled} onEdit={(draft) => setEditing({ months, draft })} onChanged={list.reload} /> : null}
            </>
          )
        }}
      </QueryState>
    </div>
  )
}

function SwitchedOff() {
  const ops = useHrOps()
  return (
    <Panel label="Chưa bật">
      <Empty>Chưa bật trả lương KPI thành đợt riêng. HR bật mục “Trả lương KPI thành đợt riêng” trong cài đặt nhân sự.</Empty>
      {ops ? (
        <div className="px-4 pb-4">
          <Button size="touch" asChild>
            <a href="/desk/vet-hr-settings">Mở cài đặt</a>
          </Button>
        </div>
      ) : null}
    </Panel>
  )
}

/** The address of a payment: the month chosen on the payroll tabs stays in it. */
function withPayment(params: URLSearchParams, name: string): URLSearchParams {
  const next = new URLSearchParams(params)
  next.set('dot', name)
  return next
}

function Payments({ data, current }: { data: KpiPayments; current: string | null }) {
  const [params] = useSearchParams()
  return (
    <ChipRow label="Các đợt trả KPI">
      {data.payments.map((row) => (
        <Link
          key={row.name}
          to={`${KPI_PATH}?${withPayment(params, row.name)}`}
          aria-current={row.name === current ? 'page' : undefined}
          className="inline-flex min-h-9 items-center gap-2 mobile:min-h-11 rounded-pill border border-line px-3 text-[13px] text-fg no-underline aria-[current=page]:border-fg aria-[current=page]:font-medium"
        >
          {`KPI ${monthInText(row.month)}, trả ${formatDate(row.pay_date)}`}
          <span className="text-muted">{KPI_STATUS[row.status].label}</span>
        </Link>
      ))}
    </ChipRow>
  )
}

const NoPayment = ({ months }: { months: string[] }) => (
  <Panel label="Các đợt trả KPI">
    <Empty>
      {months.length
        ? 'Chưa có đợt trả KPI nào.'
        : 'Chưa có tháng nào lập được đợt trả KPI: lương của tháng phải được đánh dấu đã trả trước.'}
    </Empty>
  </Panel>
)

/** Types a payment, or a draft again: one person per line, as a sheet pastes them. */
function Editor({ months, draft, onSaved, onClose }: { months: string[]; draft?: KpiPayment; onSaved: (name: string) => void; onClose: () => void }) {
  const save = useMutation<{ month: string; pay_date: string; lines: string; name: string }, KpiPayment>(KPI_METHOD.save)
  const [month, setMonth] = useState(draft?.month ?? months[0] ?? '')
  const [payDate, setPayDate] = useState(draft?.pay_date ?? todayInVietnam())
  const [text, setText] = useState(draft ? writeLines(draft.lines) : '')
  const [first] = useState(text)
  const dirty = text !== first && text.trim() !== ''
  useLeaveGuard(dirty)
  const [error, setError] = useState<UiError | null>(null)
  const { lines, bad } = readLines(text)
  const submit = async () => {
    setError(null)
    try {
      onSaved((await save.run({ month, pay_date: payDate, lines: JSON.stringify(lines), name: draft?.name ?? '' })).name)
    } catch (failure) {
      setError(failure as UiError)
    }
  }
  return (
    <form
      aria-label={draft ? 'Sửa đợt trả KPI' : 'Lập đợt trả KPI'}
      className="flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface p-4"
      onSubmit={(event) => {
        event.preventDefault()
        void submit()
      }}
    >
      <div className="flex flex-wrap gap-3">
        <Field label="KPI của tháng" className="w-44">
          <Select value={month} disabled={Boolean(draft)} onChange={(event) => setMonth(event.target.value)}>
            {(months.includes(month) ? months : [month, ...months]).map((value) => (
              <option key={value} value={value}>
                {monthLabel(value)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Ngày trả" className="w-44" hint={dayHint(payDate)}>
          <Input type="date" value={payDate} onChange={(event) => setPayDate(event.target.value)} />
        </Field>
      </div>
      <Field label="Nhân viên và KPI trước thuế" hint="Mỗi dòng một người: mã nhân viên, KPI trước thuế, rồi lý do nếu trả thêm. Dán được từ bảng tính.">
        <Textarea rows={8} className="font-mono" value={text} onChange={(event) => setText(event.target.value)} spellCheck={false} />
      </Field>
      {bad.length ? <p role="alert" className="m-0 text-[13px] text-danger">{`Dòng ${bad.join(', ')} chưa đúng: cần mã nhân viên rồi số tiền nguyên, ví dụ VET001 1.500.000.`}</p> : null}
      {lines.length ? <p className="m-0 text-[13px] text-muted">{`${formatNumber(lines.length)} người, tổng KPI trước thuế ${formatVnd(lines.reduce((sum, line) => sum + line.kpi, 0))}.`}</p> : null}
      {error ? <ErrorNotice error={error} /> : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" size="touch" loading={save.busy} disabled={!lines.length || bad.length > 0 || !month || !payDate}>
          Tính thuế và lưu nháp
        </Button>
        <Button size="touch" disabled={save.busy} onClick={() => (!dirty || window.confirm(LEAVE_QUESTION)) && onClose()}>
          Đóng
        </Button>
      </div>
    </form>
  )
}

function Payment({ name, enabled, onEdit, onChanged }: { name: string; enabled: boolean; onEdit: (draft: KpiPayment) => void; onChanged: () => void }) {
  const query = useKpiPayment(name)
  const reload = () => {
    query.reload()
    onChanged()
  }
  return (
    <QueryState query={query}>
      {(data) => (
          <section aria-label={`KPI ${monthInText(data.month)}`} className="flex min-w-0 flex-col gap-4">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="m-0 text-[16px] font-semibold">{`KPI ${monthInText(data.month)}, trả ${formatDate(data.pay_date)}`}</h2>
              <Badge tone={KPI_STATUS[data.status].tone}>{KPI_STATUS[data.status].label}</Badge>
            </div>
            <p className="m-0 text-[13px] text-muted">
              {`Người nhập: ${data.typed_by.join(', ')}.`}
              {data.approved_by ? ` Người duyệt: ${data.approved_by}.` : ''}
            </p>
            {data.note ? <Notice tone="warn" title="Bị trả lại">{data.note}</Notice> : null}
            <Lines data={data} />
            {enabled ? <Actions data={data} onEdit={() => onEdit(data)} onChanged={reload} /> : null}
          </section>
      )}
    </QueryState>
  )
}

function lineNotes(line: KpiLine): string[] {
  return [
    line.flat ? 'Khấu trừ 10%' : '',
    line.reason ? `Trả thêm: ${line.reason}` : '',
    line.state === 'Paid' && line.paid_on ? `Đã trả ${formatDate(line.paid_on)}` : '',
    line.state === 'In file' ? 'Trong file chưa chốt' : '',
    line.state === 'Dropped' ? 'Đã bỏ khỏi đợt' : '',
    (line.state === '' || line.state === 'In file') && line.no_bank ? 'Thiếu tài khoản ngân hàng' : '',
  ].filter(Boolean)
}

function Lines({ data }: { data: KpiPayment }) {
  const phone = useMediaQuery(MOBILE_QUERY)
  const counted = data.lines.filter((line) => line.state !== 'Dropped')
  const sum = (pick: (line: KpiLine) => number) => formatVnd(counted.reduce((total, line) => total + pick(line), 0))
  const total = `${formatNumber(counted.length)} người`
  if (phone)
    return (
      <Panel label="Nhân viên trong đợt">
        <ul className="m-0 flex list-none flex-col p-0">
          {data.lines.map((line) => (
            <li key={line.employee} className="flex flex-col gap-1 border-t border-divider px-4 py-3 first:border-t-0">
              <div className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 font-medium">{line.employee_name}</span>
                <strong className="shrink-0 tabular-nums">{formatVnd(line.net)}</strong>
              </div>
              <span className="text-[13px] text-muted">{`${line.employee} · KPI ${formatVnd(line.kpi)} · thuế ${formatVnd(line.tax)}`}</span>
              {lineNotes(line).map((note) => (
                <span key={note} className="text-[13px] text-fg-2">
                  {note}
                </span>
              ))}
            </li>
          ))}
          <li className="flex items-baseline justify-between gap-3 border-t border-line px-4 py-3 font-semibold">
            <span>{`Thực nhận, ${total}`}</span>
            <span className="tabular-nums">{sum((line) => line.net)}</span>
          </li>
        </ul>
      </Panel>
    )
  return (
    <Panel label="Nhân viên trong đợt">
      <table className={TABLE} aria-label="Nhân viên trong đợt">
        <thead>
          <tr>
            <th className={TH}>Nhân viên</th>
            <th className={`${TH} ${NUM}`}>KPI trước thuế</th>
            <th className={`${TH} ${NUM}`}>Thuế TNCN</th>
            <th className={`${TH} ${NUM}`}>Thực nhận</th>
            <th className={TH}>Ghi chú</th>
          </tr>
        </thead>
        <tbody>
          {data.lines.map((line) => (
            <tr key={line.employee} className="border-t border-divider">
              <td className={TD}>
                {line.employee_name}
                <span className="block text-[12.5px] text-muted">{line.employee}</span>
              </td>
              <td className={`${TD} ${NUM}`}>{formatVnd(line.kpi)}</td>
              <td className={`${TD} ${NUM}`}>{formatVnd(line.tax)}</td>
              <td className={`${TD} ${NUM}`}>{formatVnd(line.net)}</td>
              <td className={TD}>{lineNotes(line).join(' · ')}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t border-line font-semibold">
            <td className={TD}>{total}</td>
            <td className={`${TD} ${NUM}`}>{sum((line) => line.kpi)}</td>
            <td className={`${TD} ${NUM}`}>{sum((line) => line.tax)}</td>
            <td className={`${TD} ${NUM}`}>{sum((line) => line.net)}</td>
            <td className={TD} />
          </tr>
        </tfoot>
      </table>
    </Panel>
  )
}

/** A button that asks first; a refusal stays in its window. */
function Step({
  label,
  method,
  args,
  primary,
  disabled,
  onDone,
  children,
}: {
  label: string
  method: string
  args: Record<string, string | number>
  primary?: boolean
  /** The question of the window is not answered yet. */
  disabled?: boolean
  onDone: () => void
  children: ReactNode
}) {
  const call = useMutation<Record<string, string | number>, unknown>(method)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const run = async () => {
    setError(null)
    try {
      await call.run(args)
      setAsking(false)
      onDone()
    } catch (failure) {
      setError(failure as UiError)
    }
  }
  return (
    <>
      <Button
        variant={primary ? 'primary' : undefined}
        size="touch"
        onClick={() => {
          setError(null)
          setAsking(true)
        }}
      >
        {label}
      </Button>
      <ConfirmDialog open={asking} title={`${label}?`} confirmLabel={label} busy={call.busy} disabled={disabled} error={error} onConfirm={() => void run()} onClose={() => setAsking(false)}>
        {children}
      </ConfirmDialog>
    </>
  )
}

function Actions({ data, onEdit, onChanged }: { data: KpiPayment; onEdit: () => void; onChanged: () => void }) {
  const name = { name: data.name }
  const net = formatVnd(data.lines.reduce((sum, line) => sum + (line.state === 'Dropped' ? 0 : line.net), 0))
  const summary = <p className="m-0 font-medium">{`KPI ${monthInText(data.month)}: ${formatNumber(data.lines.length)} người, thực nhận ${net}, trả ${formatDate(data.pay_date)}.`}</p>
  const untouched = data.lines.every((line) => line.state === '')
  if (data.status === 'Draft')
    return (
      <div className="flex flex-wrap gap-2">
        <Step label="Gửi duyệt" method={KPI_METHOD.send} args={name} primary onDone={onChanged}>
          {summary}
          <p className="m-0">Một người khác trong nhóm được xem lương sẽ duyệt.</p>
        </Step>
        <Button size="touch" onClick={onEdit}>
          Sửa
        </Button>
        <Cancel name={data.name} onDone={onChanged} />
      </div>
    )
  if (data.status === 'Pending')
    return (
      <div className="flex flex-wrap items-center gap-2">
        {!data.approve_block ? (
          <Step label="Duyệt" method={KPI_METHOD.approve} args={{ ...name, version: data.version }} primary onDone={onChanged}>
            {summary}
            <p className="m-0">Sau khi duyệt, kế toán tải được file chuyển khoản.</p>
          </Step>
        ) : (
          <p className="m-0 text-[13px] text-muted">{APPROVE_BLOCK[data.approve_block]}</p>
        )}
        <SendBack name={data.name} onDone={onChanged} />
        <Cancel name={data.name} onDone={onChanged} />
      </div>
    )
  if (data.status === 'Paid') return <MisaFile name={data.name} />
  if (data.status !== 'Approved') return null
  return (
    <div className="flex flex-col gap-3">
      {data.can_pay ? null : <p className="m-0 text-[13px] text-muted">Kế toán tải file ngân hàng và ghi nhận đã chuyển.</p>}
      {data.can_correct ? <Money data={data} onChanged={onChanged} /> : null}
      {data.can_correct && untouched ? (
        <div>
          <SendBack name={data.name} onDone={onChanged} />
        </div>
      ) : null}
    </div>
  )
}

const Cancel = ({ name, onDone }: { name: string; onDone: () => void }) => (
  <Step label="Huỷ đợt này" method={KPI_METHOD.cancel} args={{ name }} onDone={onDone}>
    <p className="m-0">Chưa ai được trả từ đợt này. Đợt đã huỷ không mở lại được, cần thì lập đợt mới.</p>
  </Step>
)

function SendBack({ name, onDone }: { name: string; onDone: () => void }) {
  const call = useMutation<{ name: string; note: string }, unknown>(KPI_METHOD.sendBack)
  const [asking, setAsking] = useState(false)
  return (
    <>
      <Button size="touch" onClick={() => setAsking(true)}>
        Trả lại
      </Button>
      <ReasonDialog
        open={asking}
        title="Trả lại đợt trả KPI"
        description="Đợt này về trạng thái đang nhập để người nhập sửa rồi gửi duyệt lại."
        reasonLabel="Cần sửa gì"
        confirmLabel="Trả lại"
        run={async (note) => {
          await call.run({ name, note })
          return 'Đã trả lại đợt trả KPI'
        }}
        onClose={() => setAsking(false)}
        onDone={() => (setAsking(false), onDone())}
      />
    </>
  )
}

/** The KPI, tax and net of everybody paid, for accounting to type into MISA. */
function MisaFile({ name }: { name: string }) {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const download = async () => {
    setSaving(true)
    setError(null)
    await saveFile(KPI_MISA_URL, new URLSearchParams({ name })).catch((failure) => setError(failure as UiError))
    setSaving(false)
  }
  return (
    <div className="flex flex-col items-start gap-3">
      <Button size="touch" loading={saving} onClick={() => void download()}>
        Tải file nhập MISA
      </Button>
      {error ? <ErrorNotice error={error} /> : null}
    </div>
  )
}

/** The bank file of an approved payment, then whether it was sent, for who pays; HR Manager takes the unpaid off it. */
function Money({ data, onChanged }: { data: KpiPayment; onChanged: () => void }) {
  const [paidOn, setPaidOn] = useState(() => todayInVietnam())
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const { file } = data
  const left = data.lines.filter((line) => line.state === '')
  const inFile = data.lines.filter((line) => line.state === 'In file')
  // Also of a file not yet decided: an account can change between this read and the file.
  const moved = data.lines.flatMap((line) => (line.account_changed ? { line, change: line.account_changed } : []))
  const changes = moved.length ? (
    <Notice tone="warn" title="Tài khoản đổi từ lần trả trước">
      <ul className="m-0 list-none p-0">
        {moved.map(({ line, change }) => (
          <li key={line.employee}>{`${line.employee_name} (${line.employee}): ${accountChangeText(change, line.state === 'In file' ? file?.on : null)}`}</li>
        ))}
      </ul>
    </Notice>
  ) : null
  const download = async () => {
    setSaving(true)
    setError(null)
    await saveFile(KPI_FILE_URL, new URLSearchParams({ name: data.name })).catch((failure) => setError(failure as UiError))
    setSaving(false)
    onChanged()
  }
  if (file) {
    const answer = { name: data.name, file: file.id }
    const loaded = `Tải lúc ${formatServerDayTime(file.on)} (${file.by}), có ${formatNumber(inFile.length)} người.`
    return (
      <div className="flex flex-col gap-3">
        {changes}
        {data.can_pay ? (
          <Notice tone="warn" title="File đã gửi ngân hàng chưa?">
            <div className="flex flex-col gap-3">
              <p className="m-0">{loaded}</p>
              <div className="flex flex-wrap gap-2">
                <Step label="Đã chuyển khoản" method={KPI_METHOD.decideFile} args={{ ...answer, sent: 1, paid_on: paidOn }} primary disabled={!paidOn} onDone={onChanged}>
                  <p className="m-0">{`${formatNumber(inFile.length)} người được ghi là đã trả và thấy KPI ở mục Thu nhập.`}</p>
                  <Field label="Ngày chuyển" className="w-44" hint={dayHint(paidOn)}>
                    <Input type="date" value={paidOn} max={todayInVietnam()} onChange={(event) => setPaidOn(event.target.value)} />
                  </Field>
                </Step>
                <Step label="Chưa gửi, bỏ file" method={KPI_METHOD.decideFile} args={{ ...answer, sent: 0 }} onDone={onChanged}>
                  <p className="m-0">Chỉ chọn khi chắc chắn ngân hàng chưa nhận file này, nếu không nhân viên có thể được trả hai lần.</p>
                </Step>
              </div>
            </div>
          </Notice>
        ) : (
          <p className="m-0 text-[13.5px]">{loaded}</p>
        )}
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-3">
      {changes}
      <div className="flex flex-wrap gap-2">
        {data.can_pay ? (
          <Button variant="primary" size="touch" loading={saving} disabled={left.every((line) => line.no_bank)} onClick={() => void download()}>
            Tải file ngân hàng
          </Button>
        ) : null}
        {left.length < data.lines.length ? (
          <Step label="Bỏ người chưa trả" method={KPI_METHOD.drop} args={{ name: data.name, employees: JSON.stringify(left.map((line) => line.employee)) }} onDone={onChanged}>
          <p className="m-0">{`${formatNumber(left.length)} người chưa được trả sẽ ra khỏi đợt này. Lập đợt mới để trả cho họ.`}</p>
          <ul className="m-0 pl-5">
            {left.map((line) => (
              <li key={line.employee}>{`${line.employee_name} (${line.employee})`}</li>
            ))}
          </ul>
          </Step>
        ) : null}
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </div>
  )
}
