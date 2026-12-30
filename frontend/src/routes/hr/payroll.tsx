import { useEffect, useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Check, ChevronDown } from 'lucide-react'
import {
  Badge,
  Button,
  Checkbox,
  Field,
  Input,
  MOBILE_QUERY,
  Notice,
  PageHeader,
  Select,
  QueryState,
  ReasonDialog,
  cn,
  formatClock,
  formatDate,
  formatNumber,
  formatServerDayTime,
  formatVnd,
  todayInVietnam,
  useMediaQuery,
  useMutation,
  type Query,
  type UiError,
} from '@vet/ui'
import { ATTENDANCE_PATH } from '../../lib/attendance-api'
import { PAYROLL_STATUS_LABEL, monthInText, monthLabel, statusLabel, useHrOps, useHrPage, usePayrollMonths } from '../../lib/hr-api'
import {
  BANK_FILE_URL,
  MILESTONE_LABEL,
  PAYRUN_METHOD,
  PAYRUN_PATH,
  PROBLEM_LABEL,
  RUN_ACTION,
  accountChangeText,
  bankFileLabel,
  fileTimeOf,
  netChangeText,
  newMonthOptions,
  notInFile,
  peopleIn,
  runConsequence,
  UNPAID_LABEL,
  WAITS_FOR_HR,
  toLookAt,
  useBankFileCheck,
  usePayrunMonth,
} from '../../lib/payrun'
import { saveFile } from '../../lib/save-file'
import type { PayrunMilestone, PayrunMonth, PayrunProblem, PayrunRow, PayrunStep } from '../../types/payrun'
import { ConfirmDialog } from './confirm-dialog'
import { ErrorNotice } from './error-notice'
import { PayrollMonthSelect } from './payroll-month-select'
import { Empty, Panel, SCREEN, dayHint } from './table'

/** "Kỳ lương": a month at a time, the eight steps it goes through, what blocks the open one and the steps HR Manager starts. */
export function HrPayroll() {
  const months = usePayrollMonths()
  const ops = useHrOps()
  const [params] = useSearchParams()
  const chosen = params.get('month')
  const latest = months.data?.rows[0]?.month ?? null
  const month = chosen ?? latest
  // Kept here: a month newer than the others opens itself, which draws the form anew.
  const [created, setCreated] = useState<string | null>(null)
  const create = <CreateMonth created={created} onDone={(made) => (setCreated(made), months.reload())} />
  return (
    <div className={SCREEN}>
      <PageHeader title="Kỳ lương" />
      <QueryState query={months}>
        {({ rows }) =>
          rows.length ? (
            <PayrollMonthSelect rows={rows} month={month} />
          ) : (
            <>
              <Panel label="Kỳ lương">
                <Empty>Chưa có tháng lương nào.</Empty>
              </Panel>
              {ops ? create : null}
            </>
          )
        }
      </QueryState>
      {month ? <MonthDetail key={month} month={month} create={create} /> : null}
    </div>
  )
}

/** Makes the month HR chooses; the server refuses a month no reviewed policy covers, in its own words. */
function CreateMonth({ created, onDone }: { created: string | null; onDone: (month: string) => void }) {
  const create = useMutation<{ month: string }, { month: string }>(PAYRUN_METHOD.createMonth)
  const [month, setMonth] = useState('')
  const [error, setError] = useState<UiError | null>(null)
  const submit = async () => {
    setError(null)
    try {
      await create.run({ month })
      setMonth('')
      onDone(month)
    } catch (failure) {
      setError(failure as UiError)
    }
  }
  return (
    <form
      aria-label="Tạo tháng lương"
      className="flex flex-wrap items-end gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        void submit()
      }}
    >
      <Field label="Tháng mới" className="w-48">
        <Select value={month} onChange={(event) => setMonth(event.target.value)}>
          <option value="">Chọn tháng</option>
          {newMonthOptions().map((value) => (
            <option key={value} value={value}>
              {monthLabel(value)}
            </option>
          ))}
        </Select>
      </Field>
      <Button type="submit" size="touch" disabled={create.busy || !month}>
        Tạo tháng
      </Button>
      {error ? <ErrorNotice error={error} /> : created ? <Notice tone="success" className="w-full" title={`Đã tạo ${monthInText(created)}`} /> : null}
    </form>
  )
}

function MonthDetail({ month, create }: { month: string; create: ReactNode }) {
  const query = usePayrunMonth(month)
  const phone = useMediaQuery(MOBILE_QUERY)
  return (
    <QueryState query={query}>
      {(data) => (
        <MonthBody data={data} query={query} phone={phone} create={create} />
      )}
    </QueryState>
  )
}

/** The open step, what blocks it, its buttons, then the rest of the month; on a phone the buttons come before what blocks it. */
function MonthBody({ data, query, phone, create }: { data: PayrunMonth; query: Query<PayrunMonth>; phone: boolean; create: ReactNode }) {
  const actions = <Actions data={data} query={query} />
  const stepper = <Stepper steps={data.steps} lark={data.parallel === 1 && data.status === 'Closed by Lark'} phone={phone} />
  // HR Manager keeps the accounts, so follows the payment accounting makes: the check and who is left, not its controls.
  const follows = data.can_download_bank_file || data.can_run
  // The server refuses the payment file while a slip is a draft.
  const fileReady = follows && !data.steps.some((step) => step.blockers.some((problem) => problem.code === 'slips_not_submitted'))
  const bankFile =
    data.status === 'Confirmed' && follows ? (
      <BankFile month={data.month} ready={fileReady} file={data.file} pays={data.can_download_bank_file} onDownloaded={query.reload} />
    ) : null
  const stillToPay = (data.status === 'Paid' || data.status === 'Closed') && follows ? <StillToPay data={data} onChanged={query.reload} /> : null
  // A paid month lists who is held under "Còn phải trả"; a confirmed one waits for the release here before it is marked.
  const held = data.status === 'Confirmed' && data.can_run ? (data.unpaid ?? []).filter((row) => row.withheld) : []
  const holds = held.length ? (
    <Panel label="Đang giữ lương">
      <div className="flex flex-col gap-3 p-4">
        <h2 className="m-0 text-[14px] font-semibold">Đang giữ lương</h2>
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {held.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-3">
              <p className="m-0 py-1 text-[13.5px]">{`${row.name} (${row.id})`}</p>
              <ReleaseHold month={data.month} row={row} onChanged={query.reload} />
            </li>
          ))}
        </ul>
      </div>
    </Panel>
  ) : null
  // The panel of the payment file names who has no account, no pay or a pay withheld, as of now: the page counts them once.
  const counted = bankFile && fileReady ? ['no_bank_account', 'no_net_pay', 'withheld'] : []
  const warnings = data.warnings.filter((problem) => !counted.includes(problem.code))
  return (
    <div className="flex min-w-0 flex-col gap-5">
      {stepper}
      {phone ? actions : null}
      {data.failed ? (
        <Notice tone="danger" title="Chưa lập được phiếu lương">
          <span>{data.failed}</span>
          <span className="mt-1 block">Chưa có phiếu nào được lập. Sửa theo lỗi trên rồi bấm “Lập phiếu lương” lại; nếu vẫn lỗi, báo người quản trị.</span>
        </Notice>
      ) : null}
      <Problems month={data.month} steps={data.steps} warnings={warnings} />
      {phone ? null : actions}
      {bankFile}
      {holds}
      {stillToPay}
      <Milestones data={data} onSaved={query.reload} />
      {data.can_run ? create : null}
    </div>
  )
}

const STATE_LABEL = { done: 'Đã xong', current: 'Đang ở đây', todo: 'Chưa tới' } as const
const STATE_BAR = { done: 'bg-success-dot', current: 'bg-fg', todo: 'bg-line-strong' } as const

/** The eight steps as one bar, the open one in ink with its name in bold. On a phone the names fold under the open one. */
function Stepper({ steps, lark, phone }: { steps: PayrunStep[]; lark: boolean; phone: boolean }) {
  const at = steps.findIndex((step) => step.state === 'current')
  const bar = (step: PayrunStep) => <span key={step.status} aria-hidden className={cn('h-1.5 flex-1 rounded-pill', STATE_BAR[step.state])} />
  const names = (
    <ol aria-label="Các bước kỳ lương" className="m-0 grid list-none grid-cols-4 gap-x-1.5 gap-y-3 p-0 wide:grid-cols-8 mobile:grid-cols-1 mobile:gap-y-1.5">
      {steps.map((step, index) => (
        <li
          key={step.status}
          aria-current={step.state === 'current' ? 'step' : undefined}
          className={cn('flex min-w-0 flex-col gap-1.5 text-[13px]', step.state === 'current' ? 'font-semibold' : 'text-muted')}
        >
          {phone ? null : <span className="flex">{bar(step)}</span>}
          <span className="pr-1">
            {step.state === 'done' ? <Check aria-hidden className="mr-1 inline size-3.5 align-[-2px] text-success" /> : `${index + 1}. `}
            {statusLabel(PAYROLL_STATUS_LABEL, step.status)}
            <span className="sr-only">{`, ${STATE_LABEL[step.state]}`}</span>
          </span>
        </li>
      ))}
    </ol>
  )
  return (
    <Panel label="Tiến độ kỳ lương">
      {phone ? (
        <details className="group">
          <summary className="flex cursor-pointer list-none flex-col gap-2.5 px-4 py-3 [&::-webkit-details-marker]:hidden">
            <span className="flex items-center justify-between gap-2 text-[14px] font-semibold">
              {at < 0 ? `${steps.length} bước` : `Bước ${at + 1}/${steps.length}: ${statusLabel(PAYROLL_STATUS_LABEL, steps[at]!.status)}`}
              <ChevronDown aria-hidden className="size-4 shrink-0 text-muted group-open:rotate-180" />
            </span>
            <span className="flex gap-1">{steps.map(bar)}</span>
          </summary>
          <div className="px-4 pb-3">{names}</div>
        </details>
      ) : (
        <div className="px-4 py-3">{names}</div>
      )}
      {lark ? <Notice tone="info" title="Tháng 2026 đã đóng qua Lark" className="m-3 mt-0" /> : null}
    </Panel>
  )
}

/** The rows a problem counts: a person by name and id, or the month itself. */
/** `file`: the undecided one, for the rows that name a changed account. */
const Rows = ({ rows, file = null }: { rows: PayrunRow[]; file?: PayrunMonth['file'] }) => (
  <ul className="m-0 mt-2 list-none p-0 text-[13px] text-fg-2">
    {rows.map((row) => (
      <li key={row.id}>
        {row.name !== row.id ? `${row.name} (${row.id})` : /^\d{4}-\d{2}$/.test(row.id) ? monthLabel(row.id) : row.id}
        {row.days ? `: còn ${formatNumber(row.days)} ngày` : ''}
        {row.account_changed ? `: ${accountChangeText(row.account_changed, fileTimeOf(file, row.id))}` : ''}
      </li>
    ))}
  </ul>
)

/** A problem with its count: a link where another screen lists the same people, else it opens to the rows it counts. */
function Problem({ month, problem, label = PROBLEM_LABEL[problem.code] ?? problem.code, file }: { month: string; problem: PayrunProblem; label?: string; file?: PayrunMonth['file'] }) {
  const hrPage = useHrPage()
  const place =
    problem.code === 'no_bank_account'
      ? { to: `${PAYRUN_PATH.sheet}?month=${month}&flag=no_bank`, label: 'Xem trong Bảng lương' }
      : // The accounting payroll readers may not open the board: they keep the names here.
        problem.code === 'workday_blocked' && hrPage
        ? { to: `${ATTENDANCE_PATH}?month=${month}`, label: 'Xem trong Bảng công' }
        : null
  if (place)
    return (
      <p className="m-0 flex flex-wrap items-center gap-x-3 rounded-control border border-line bg-surface px-3 py-2 text-[13.5px]">
        <span>
          {`${label}: `}
          <strong>{formatNumber(problem.count)}</strong>
        </span>
        <Link to={place.to} className="inline-flex items-center text-fg underline underline-offset-2 mobile:min-h-11">
          {place.label}
        </Link>
      </p>
    )
  return (
    // A changed account is read before the file, not found after it: it starts open.
    <details open={problem.code === 'account_changed'} className="rounded-control border border-line bg-surface px-3 py-2">
      <summary className="cursor-pointer text-[13.5px] mobile:py-3">
        {`${label}: `}
        <strong>{formatNumber(problem.count)}</strong>
      </summary>
      <Rows rows={problem.rows} file={file} />
    </details>
  )
}

function Problems({ month, steps, warnings }: { month: string; steps: PayrunStep[]; warnings: PayrunProblem[] }) {
  const blockers = steps.flatMap((step) => step.blockers)
  if (!blockers.length && !warnings.length) return null
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {blockers.length ? (
        <section aria-label="Việc chặn bước này" className="flex flex-col gap-2">
          <h2 className="m-0 text-[14px] font-semibold text-danger-strong">Chặn bước này</h2>
          {blockers.map((problem) => (
            <Problem key={problem.code} month={month} problem={problem} />
          ))}
        </section>
      ) : null}
      {warnings.length ? (
        <section aria-label="Việc cần xem lại" className="flex flex-col gap-2">
          <h2 className="m-0 text-[14px] font-semibold">Cần xem lại, không chặn bước này</h2>
          {warnings.map((problem) => (
            <Problem key={problem.code} month={month} problem={problem} />
          ))}
        </section>
      ) : null}
    </div>
  )
}

function Actions({ data, query }: { data: PayrunMonth; query: Query<PayrunMonth> }) {
  const [done, setDone] = useState<string | null>(null)
  const [warning, setWarning] = useState<string | null>(null)
  // The status a queued step started from: the wait ends when the month leaves it.
  const [waitingFor, setWaitingFor] = useState<string | null>(null)
  const waiting = waitingFor === data.status
  // The wait is over but the month has not moved: the step may still be running.
  const [stalledAt, setStalledAt] = useState<string | null>(null)
  const stalled = stalledAt === data.status && !data.failed
  // A step the server queues ends later: read the month again until its status moves (or a minute has passed).
  useEffect(() => {
    if (!waiting) return
    let reads = 0
    const timer = setInterval(() => {
      reads += 1
      query.reload()
      if (reads >= 15) {
        setWaitingFor(null)
        setStalledAt(data.status)
      }
    }, 4000)
    return () => clearInterval(timer)
    // `query` is a new object each render; `reload` only asks again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waiting])
  return (
    <section aria-label="Thao tác" className="flex flex-wrap items-center gap-3">
      {data.actions.map((key, index) => (
        <ActionButton
          key={key}
          action={key}
          primary={index === 0}
          month={data.month}
          slips={data.slips}
          status={data.status}
          warnings={data.warnings}
          pay={key === 'mark_paid' ? data : undefined}
          onRefused={query.reload}
          onDone={(message, queued, warned) => {
            setWarning(warned ?? null)
            setStalledAt(null)
            setDone(queued ? `${message}, đang chạy nền` : message)
            setWaitingFor(queued ? data.status : null)
            query.reload()
          }}
        />
      ))}
      {data.status === 'Confirmed' && data.can_run && !data.can_download_bank_file ? (
        <p className="m-0 text-[13.5px]">Kế toán chuyển lương và đánh dấu đã trả.</p>
      ) : null}
      {data.slips ? (
        <Link to={`${PAYRUN_PATH.sheet}?month=${data.month}`} className="inline-flex items-center text-[13.5px] text-fg underline underline-offset-2 mobile:min-h-11">
          {`Bảng lương: ${formatNumber(data.slips)} phiếu`}
        </Link>
      ) : null}
      {stalled ? (
        <Notice tone="info" title="Vẫn đang chạy nền" action={<Button size="touch" onClick={query.reload}>Tải lại</Button>}>
          Bước này lâu hơn bình thường. Bấm Tải lại để xem tháng đã sang bước mới chưa.
        </Notice>
      ) : done ? (
        <Notice tone="success" title={done} />
      ) : null}
      {warning ? <Notice tone="warn" title={warning} /> : null}
    </section>
  )
}

function ActionButton({
  action,
  month,
  slips,
  status,
  warnings,
  pay,
  primary,
  onDone,
  onRefused,
}: {
  action: string
  month: string
  slips: number
  status: string
  warnings: PayrunProblem[]
  /** Marking as paid only: the file not yet decided and who is still to be paid. */
  pay?: Pick<PayrunMonth, 'file' | 'unpaid'>
  primary: boolean
  onDone: (message: string, queued: boolean, warning?: string) => void
  onRefused: () => void
}) {
  const step = RUN_ACTION[action]
  const call = useMutation<{ month: string; reason?: string; file?: string; sent?: number }, { queued?: number; wider?: string[] } | null>(step?.method ?? '')
  const [error, setError] = useState<UiError | null>(null)
  const [asking, setAsking] = useState(false)
  // Whether the file was sent is said of one file: another one may be there once the page reads the month again.
  const [answer, setAnswer] = useState<{ file: string; sent: boolean } | null>(null)
  const sent = answer && answer.file === pay?.file?.id ? answer.sent : null
  if (!step) return null
  const consequence = runConsequence(action, month, undefined, warnings)
  // From publishing on the staff see the drafts and may have confirmed them.
  const shown = status === 'Published' || status === 'Confirmed'
  const label = monthLabel(month)
  const run = async () => {
    setError(null)
    try {
      const result = await call.run(pay?.file ? { month, file: pay.file.id, sent: sent ? 1 : 0 } : { month })
      setAsking(false)
      const held = (result?.wider ?? []).map((id) => pay?.unpaid?.find((row) => row.id === id)?.name ?? id)
      const warning = held.length ? `Khoản giữ lương của ${held.join(', ')} vẫn còn mở dù lương tháng này đã chuyển: nhờ HR huỷ nó rồi tạo khoản giữ mới cho tháng còn lại.` : undefined
      onDone(`Đã chạy: ${step.label}`, Boolean(result?.queued), warning)
    } catch (failure) {
      setError(failure as UiError)
      // The file and the people may be others by now.
      setAnswer(null)
      if (pay) onRefused()
    }
  }
  return (
    <span className="flex flex-col gap-1">
      <Button size="touch" variant={primary && !step.reason ? 'primary' : 'secondary'} disabled={call.busy} onClick={() => {
          setError(null)
          setAnswer(null)
          if (step.reason || consequence) setAsking(true)
          else void run()
        }}
      >
        {step.label}
      </Button>
      {error && !asking ? <ErrorNotice error={error} /> : null}
      {consequence ? (
        <ConfirmDialog
          open={asking}
          title={`${step.label}: ${monthInText(month)}?`}
          confirmLabel={step.label}
          busy={call.busy}
          disabled={Boolean(pay?.file) && sent === null}
          error={error}
          onConfirm={() => void run()}
          onClose={() => setAsking(false)}
        >
          <p className="m-0 font-medium">{`${label} · ${formatNumber(slips)} phiếu lương`}</p>
          <p className="m-0">{consequence}</p>
          {pay ? <PaidQuestion pay={pay} sent={sent} onSent={(value) => pay.file && setAnswer({ file: pay.file.id, sent: value })} /> : null}
        </ConfirmDialog>
      ) : null}
      {step.reason ? (
        <ReasonDialog
          open={asking}
          title={`${step.label}: ${monthInText(month)}`}
          description={`Xoá ${formatNumber(slips)} phiếu lương nháp của ${monthInText(month)} và quay lại bước đầu vào.${shown ? ' Phiếu đã công bố và các xác nhận của nhân viên bị xoá; công bố lại thì nhân viên xác nhận lại.' : ''}`}
          reasonLabel="Lý do"
          confirmLabel={step.label}
          run={async (reason) => {
            await call.run({ month, reason })
            return `Đã chạy: ${step.label}`
          }}
          onClose={() => setAsking(false)}
          onDone={(message) => (setAsking(false), onDone(message, false))}
        />
      ) : null}
    </span>
  )
}

/** The payment file of a confirmed month, and what to look at before it: money sent cannot be taken back. */
function BankFile({ month, ready, file, pays, onDownloaded }: { month: string; ready: boolean; file: PayrunMonth['file']; pays: boolean; onDownloaded: () => void }) {
  return (
    <Panel label="Tệp chuyển khoản lương">
      <div className="flex flex-col gap-3 p-4">
        <h2 className="m-0 text-[14px] font-semibold">Tệp chuyển khoản lương</h2>
        {ready ? <BankFileBody month={month} file={file} pays={pays} onDownloaded={onDownloaded} /> : <p className="m-0 text-[13.5px]">Chưa có tệp. Tệp có sau bước “Chốt phiếu lương”.</p>}
      </div>
    </Panel>
  )
}

function BankFileBody({ month, file, pays, onDownloaded }: { month: string; file: PayrunMonth['file']; pays: boolean; onDownloaded: () => void }) {
  const query = useBankFileCheck(month)
  const [reading, setReading] = useState(false)
  const [readAt, setReadAt] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const readAgain = async () => {
    setReading(true)
    setReadAt('')
    await query.refetch?.().catch(() => null)
    setReadAt(formatClock(new Date()))
    setReading(false)
  }
  // The check is read again after a refusal and after a file: the records it was made from may have changed since.
  const download = async (leftOut: string[], replaces: string) => {
    setSaving(true)
    setError(null)
    const body = new URLSearchParams({ month, left_out: JSON.stringify(leftOut), replaces })
    await saveFile(BANK_FILE_URL, body).catch((failure) => setError(failure as UiError))
    onDownloaded()
    await readAgain()
    setSaving(false)
  }
  const reasons = (title: string, problems: PayrunProblem[], percent: number) =>
    problems.length ? (
      <section aria-label={title} className="flex flex-col gap-2">
        <h3 className="m-0 text-[13.5px] font-medium">{title}</h3>
        {problems.map((problem) => (
          <Problem key={`${problem.code} ${problem.rows[0]?.id}`} month={month} problem={problem} label={bankFileLabel(problem.code, percent)} file={file} />
        ))}
      </section>
    ) : null
  return (
    <QueryState query={query} rows={2} access="đọc tài khoản ngân hàng">
      {(check) => (
        <>
          <p className="m-0 text-[13.5px]">
            {`Tệp có ${formatNumber(check.people)}/${formatNumber(check.with_slip)} người có phiếu lương, tổng ${formatVnd(check.total)}. `}
            {check.previous_total === null
              ? 'Không có số tháng trước để so.'
              : `Tháng trước ${formatVnd(check.previous_total)} (tính theo hồ sơ hôm nay), ${netChangeText({ net_change: check.change })?.toLowerCase()}.`}
          </p>
          {reasons('Không có trong tệp', notInFile(check), check.change_percent)}
          {reasons('Nên xem lại', toLookAt(check), check.change_percent)}
          {check.blockers.length || check.warnings.length ? null : <p className="m-0 text-[13.5px]">Không có điểm nào cần xem lại.</p>}
          {file ? <FileNote file={file} /> : null}
          {error ? <ErrorNotice error={error} /> : null}
          <div className="flex flex-wrap items-center gap-3">
            {check.people === 0 ? (
              <p className="m-0 text-[13.5px]">Chưa có ai để chuyển khoản nên chưa có tệp.</p>
            ) : pays ? (
              <DownloadFile
                month={month}
                label={check.blockers.length ? `Tải tệp, bỏ qua ${formatNumber(peopleIn(notInFile(check)).length)} người` : 'Tải tệp chuyển khoản'}
                file={file}
                absent={check.blockers.length ? notInFile(check) : []}
                percent={check.change_percent}
                saving={saving}
                onConfirm={(replaces) => void download(peopleIn(notInFile(check)), replaces)}
              />
            ) : null}
            <Button size="touch" loading={reading} onClick={() => void readAgain()}>
              Kiểm tra lại
            </Button>
            <span role="status" className="text-[13px] text-muted">
              {readAt ? `Kiểm tra lúc ${readAt}` : ''}
            </span>
          </div>
        </>
      )}
    </QueryState>
  )
}

/** The bank file downloaded and not yet decided. */
function FileNote({ file }: { file: NonNullable<PayrunMonth['file']> }) {
  return <p className="m-0 text-[13.5px]">{`Đã tải tệp lúc ${formatServerDayTime(file.on)} (${file.by}) cho ${formatNumber(file.employees.length)} người, chưa ghi nhận.`}</p>
}

/** HR Manager lifts the salary hold of one person, after a question: accounting can then pay them. */
function ReleaseHold({ month, row, onChanged }: { month: string; row: { id: string; name: string }; onChanged: () => void }) {
  const release = useMutation<{ month: string; employees: string }, { released: number }>(PAYRUN_METHOD.releaseHold)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const run = async () => {
    setError(null)
    try {
      await release.run({ month, employees: JSON.stringify([row.id]) })
      setAsking(false)
      onChanged()
    } catch (failure) {
      setError(failure as UiError)
      onChanged()
    }
  }
  return (
    <>
      <Button
        size="touch"
        onClick={() => {
          setError(null)
          setAsking(true)
        }}
      >
        Bỏ lệnh giữ lương
      </Button>
      <ConfirmDialog
        open={asking}
        title={`Bỏ lệnh giữ lương: ${row.name}?`}
        confirmLabel="Bỏ lệnh giữ lương"
        busy={release.busy}
        error={error}
        onConfirm={() => void run()}
        onClose={() => setAsking(false)}
      >
        <p className="m-0 font-medium">{`Lương ${monthInText(month)} của ${row.name} (${row.id}) sẽ không còn bị giữ.`}</p>
        <p className="m-0">Bước này không ghi là đã trả: kế toán chuyển lương sau.</p>
      </ConfirmDialog>
    </>
  )
}

/** Who pays says that the file not yet decided was not sent to the bank, when no other file takes its place. */
function FileNotSent({ month, file, onDone, onRefused }: { month: string; file: NonNullable<PayrunMonth['file']>; onDone: () => void; onRefused: () => void }) {
  const drop = useMutation<{ month: string; file: string }, null>(PAYRUN_METHOD.fileNotSent)
  // The id of the file the question is about, as in `DownloadFile`.
  const [askedAbout, setAskedAbout] = useState<string | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const open = askedAbout === file.id
  const run = async () => {
    setError(null)
    try {
      await drop.run({ month, file: file.id })
      setAskedAbout(null)
      onDone()
    } catch (failure) {
      setError(failure as UiError)
      onRefused()
    }
  }
  return (
    <>
      <Button
        size="touch"
        onClick={() => {
          setError(null)
          setAskedAbout(file.id)
        }}
      >
        Tệp chưa gửi
      </Button>
      {error && !open ? <ErrorNotice error={error} /> : null}
      <ConfirmDialog
        open={open}
        title={`Tệp chưa gửi: ${monthInText(month)}?`}
        confirmLabel="Ghi là chưa gửi"
        busy={drop.busy}
        error={error}
        onConfirm={() => void run()}
        onClose={() => setAskedAbout(null)}
      >
        <p className="m-0 font-medium">{`Tệp tải lúc ${formatServerDayTime(file.on)} (${file.by}) đã gửi ngân hàng chưa? Chỉ ghi khi chắc chắn chưa gửi.`}</p>
        <p className="m-0">ERP bỏ tệp này, không ghi ai đã được trả.</p>
      </ConfirmDialog>
    </>
  )
}

/** Downloads a bank file. It asks first when people are left out of it, or when it replaces one not yet decided. */
function DownloadFile({
  month,
  label,
  file,
  absent = [],
  doubtful = [],
  percent = 0,
  saving,
  disabled,
  onConfirm,
}: {
  month: string
  label: string
  file: PayrunMonth['file']
  absent?: PayrunProblem[]
  /** Who may have been paid already (`MaybePaid`). */
  doubtful?: PayrunRow[]
  percent?: number
  saving: boolean
  disabled?: boolean
  /** `replaces`: the id of the file the reader says was not sent to the bank, or empty. */
  onConfirm: (replaces: string) => void
}) {
  // The id of the file the question is about: it closes when another file has taken its place.
  const [askedAbout, setAskedAbout] = useState<string | null>(null)
  const current = file?.id ?? ''
  return (
    <>
      <Button size="touch" loading={saving} disabled={disabled} onClick={() => (file || absent.length || doubtful.length ? setAskedAbout(current) : onConfirm(''))}>
        {label}
      </Button>
      <ConfirmDialog
        open={askedAbout === current}
        title={`${label}: ${monthInText(month)}?`}
        confirmLabel={file ? 'Chưa gửi, tải tệp mới' : label}
        busy={false}
        onConfirm={() => {
          setAskedAbout(null)
          onConfirm(current)
        }}
        onClose={() => setAskedAbout(null)}
      >
        {file ? <p className="m-0 font-medium">{`Tệp tải lúc ${formatServerDayTime(file.on)} (${file.by}) đã gửi ngân hàng chưa? Chỉ tải tệp mới khi chắc chắn chưa gửi.`}</p> : null}
        <MaybePaid rows={doubtful} />
        {absent.length ? <p className="m-0">Những người dưới đây không có trong tệp.</p> : null}
        {absent.map((problem) => (
          <div key={problem.code}>
            <p className="m-0 font-medium">{bankFileLabel(problem.code, percent)}</p>
            <Rows rows={problem.rows} />
          </div>
        ))}
      </ConfirmDialog>
    </>
  )
}

const SENT_CHOICES = [
  [true, 'Đã gửi tệp này cho ngân hàng'],
  [false, 'Chưa gửi, không ghi ai đã được trả'],
] as const

/** Who of the undecided file no longer has the slip it was made from. */
function ChangedSlips({ file, unpaid }: { file: PayrunMonth['file']; unpaid: PayrunRow[] }) {
  return file?.changed.length ? (
    <div>
      <p className="m-0 font-medium">Phiếu lương đã đổi sau khi tải tệp, kiểm tra số tiền đã chuyển.</p>
      <Rows rows={file.changed.map((id) => unpaid.find((row) => row.id === id) ?? { id, name: id })} />
    </div>
  ) : null
}

/** Asks who pays about who a leaver statement was recorded as paying, when that statement was cancelled since. */
function MaybePaid({ rows }: { rows: PayrunRow[] }) {
  return rows.length ? (
    <div>
      <p className="m-0 font-medium">Bảng quyết toán đã ghi trả cho những người dưới đây đã bị huỷ, có thể họ đã nhận tiền. Chỉ tiếp tục khi chắc chắn tiền của bảng đó chưa chuyển.</p>
      <p className="m-0">Nếu bảng đó đã trả họ, nhờ HR sửa đổi bảng (Amend) rồi ghi trả qua bảng mới.</p>
      <Rows rows={rows} />
    </div>
  ) : null
}

/** What marking as paid records: whether the file was sent, and who stays listed as still to be paid. */
function PaidQuestion({ pay, sent, onSent }: { pay: Pick<PayrunMonth, 'file' | 'unpaid'>; sent: boolean | null; onSent: (sent: boolean) => void }) {
  const { file } = pay
  const unpaid = pay.unpaid ?? []
  const left = sent && file ? unpaid.filter((row) => !file.employees.includes(row.id)) : unpaid
  return (
    <>
      {file ? (
        <fieldset className="m-0 flex flex-col border-0 p-0">
          <legend className="p-0">
            <FileNote file={file} />
          </legend>
          {SENT_CHOICES.map(([value, label]) => (
            <label key={label} className="flex min-h-9 items-center gap-2.5 mobile:min-h-11">
              <input type="radio" name="file-sent" checked={sent === value} onChange={() => onSent(value)} className="size-4 shrink-0 accent-accent" />
              {label}
            </label>
          ))}
        </fieldset>
      ) : (
        <p className="m-0">Chưa tải tệp chuyển khoản nào nên chưa ghi ai đã được trả.</p>
      )}
      <ChangedSlips file={file} unpaid={unpaid} />
      {(!file || sent !== null) && left.length ? (
        <>
          <p className="m-0 font-medium">{`Còn phải trả sau khi đánh dấu: ${formatNumber(left.length)} người.`}</p>
          {Object.entries(UNPAID_LABEL).map(([reason, label]) => {
            const rows = left.filter((row) => row.reason === reason)
            return rows.length ? (
              <div key={reason}>
                <p className="m-0">{label}</p>
                <Rows rows={rows} />
              </div>
            ) : null
          })}
        </>
      ) : null}
    </>
  )
}

/** Who of a paid or closed month is still to be paid: for who pays, a file for the chosen people and, after the transfer, the record; for HR Manager, the list. */
function StillToPay({ data, onChanged }: { data: PayrunMonth; onChanged: () => void }) {
  const transfer = useMutation<{ month: string; employees: string; paid_on: string; not_paid: string }, { recorded: number }>(PAYRUN_METHOD.recordTransfer)
  const byStatement = useMutation<{ month: string; employees: string; paid_on: string; statements: string }, { recorded: number }>(PAYRUN_METHOD.recordStatementPayment)
  const [picked, setPicked] = useState<string[]>([])
  const [paidOn, setPaidOn] = useState(() => todayInVietnam())
  const [asking, setAsking] = useState(false)
  // What the open question records: the pay went out by the leaver statement, not by a transfer of its own.
  const [settled, setSettled] = useState(false)
  const [saving, setSaving] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const busy = transfer.busy || byStatement.busy
  const markLabel = settled ? 'Đã trả qua quyết toán' : 'Đánh dấu đã chuyển'
  const pays = data.can_download_bank_file
  const unpaid = data.unpaid ?? []
  const waitFor = (row: (typeof unpaid)[number]) => (row.withheld ? WAITS_FOR_HR.withheld : WAITS_FOR_HR[row.reason])
  // HR Manager who also pays may pay held pay: the server lets them.
  const blocked = (row: (typeof unpaid)[number]) => pays && !data.can_run && Boolean(waitFor(row))
  const chosen = unpaid.filter((row) => picked.includes(row.id) && !blocked(row))
  const ids = chosen.map((row) => row.id)
  const doubtful = chosen.filter((row) => row.statement_cancelled)
  // Sent only from a question that names them.
  const notPaid = JSON.stringify(doubtful.map((row) => row.id))
  const statements = [...new Set(chosen.flatMap((row) => row.statement ?? []))]
  if (data.unpaid && !unpaid.length && !done && !data.file) return null
  const download = async (replaces: string) => {
    setSaving(true)
    setError(null)
    setDone(null)
    const body = new URLSearchParams({ month: data.month, employees: JSON.stringify(ids), replaces, not_paid: notPaid })
    await saveFile(BANK_FILE_URL, body).catch((failure) => setError(failure as UiError))
    onChanged()
    setSaving(false)
  }
  const ask = (statement: boolean) => {
    setError(null)
    setDone(null)
    setSettled(statement)
    setAsking(true)
  }
  const mark = async () => {
    setError(null)
    try {
      const payment = { month: data.month, employees: JSON.stringify(ids), paid_on: paidOn }
      await (settled ? byStatement.run({ ...payment, statements: JSON.stringify(statements) }) : transfer.run({ ...payment, not_paid: notPaid }))
      setAsking(false)
      setPicked([])
      setDone(settled ? `Đã ghi trả lương qua bảng quyết toán cho ${formatNumber(ids.length)} người` : `Đã ghi đã chuyển lương cho ${formatNumber(ids.length)} người`)
      onChanged()
    } catch (failure) {
      setError(failure as UiError)
      onChanged()
    }
  }
  return (
    <Panel label="Còn phải trả">
      <div className="flex flex-col gap-3 p-4">
        <h2 className="m-0 text-[14px] font-semibold">Còn phải trả</h2>
        {data.unpaid === null ? <p className="m-0 text-[13.5px]">Tháng này được đánh dấu đã trả trước khi ERP ghi ai đã được chuyển, nên không liệt kê ai.</p> : null}
        <ChangedSlips file={data.file} unpaid={unpaid} />
        {data.file ? (
          <div className="flex flex-wrap items-center gap-3">
            <FileNote file={data.file} />
            {pays ? (
              <FileNotSent
                month={data.month}
                file={data.file}
                onDone={() => {
                  setError(null)
                  setDone('Đã ghi tệp chưa gửi ngân hàng')
                  onChanged()
                }}
                onRefused={onChanged}
              />
            ) : null}
          </div>
        ) : null}
        {unpaid.length ? (
          <>
            <p className="m-0 text-[13.5px]">{`Còn ${formatNumber(unpaid.length)} người chưa nhận lương của ${monthInText(data.month)}.`}</p>
            {pays || unpaid.some(waitFor) ? null : <p className="m-0 text-[13.5px]">Kế toán chuyển lương cho những người này.</p>}
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {unpaid.map((row) => {
                const text = `${row.name} (${row.id}) · ${UNPAID_LABEL[row.reason] ?? row.reason}${
                  row.statement_cancelled ? ' · Bảng quyết toán đã ghi trả bị huỷ, kiểm tra tiền đã chuyển chưa' : ''
                }${blocked(row) ? `, ${waitFor(row)}` : ''}${row.account_changed ? ` · ${accountChangeText(row.account_changed, fileTimeOf(data.file, row.id))}` : ''}`
                return (
                  <li key={row.id} className="flex flex-wrap items-center gap-x-3">
                    {pays ? (
                      <label className="flex min-h-9 items-center gap-2.5 text-[13.5px] mobile:min-h-11">
                        <Checkbox
                          disabled={blocked(row)}
                          checked={picked.includes(row.id) && !blocked(row)}
                          onCheckedChange={(on) => setPicked(on === true ? [...picked, row.id] : picked.filter((id) => id !== row.id))}
                        />
                        {text}
                      </label>
                    ) : (
                      <p className="m-0 py-1 text-[13.5px]">{text}</p>
                    )}
                    {data.can_run && row.withheld ? <ReleaseHold month={data.month} row={row} onChanged={onChanged} /> : null}
                  </li>
                )
              })}
            </ul>
            {!pays || ids.length ? null : <p className="m-0 text-[13px] text-muted">Chưa chọn ai. Tích vào tên để dùng nút bên dưới.</p>}
            {pays ? (
              <div className="flex flex-wrap items-center gap-3">
                <DownloadFile month={data.month} label="Tải tệp cho người đã chọn" file={data.file} doubtful={doubtful} saving={saving} disabled={!ids.length} onConfirm={(replaces) => void download(replaces)} />
                <Button size="touch" disabled={!ids.length || busy} onClick={() => ask(false)}>
                  Đánh dấu đã chuyển
                </Button>
                {unpaid.some((row) => row.reason === 'in_statement') ? (
                  <Button size="touch" disabled={!ids.length || busy || chosen.some((row) => row.reason !== 'in_statement')} onClick={() => ask(true)}>
                    Đã trả qua quyết toán
                  </Button>
                ) : null}
              </div>
            ) : null}
          </>
        ) : null}
        {error && !asking ? <ErrorNotice error={error} /> : null}
        {done ? <Notice tone="success" title={done} /> : null}
      </div>
      <ConfirmDialog
        open={asking}
        title={`${markLabel}: ${monthInText(data.month)}?`}
        confirmLabel={markLabel}
        busy={busy}
        error={error}
        onConfirm={() => void mark()}
        onClose={() => setAsking(false)}
      >
        <p className="m-0">
          {settled
            ? 'Những người dưới đây được ghi là đã nhận lương tháng này qua bảng quyết toán nghỉ việc: chỉ bấm khi tiền của bảng đó đã chuyển và có cả khoản lương này. Nếu bảng bị huỷ, họ trở lại danh sách còn phải trả.'
            : 'Những người dưới đây được ghi là đã trả, không hoàn tác được: chỉ bấm khi đã chuyển khoản.'}
        </p>
        <Rows rows={settled ? chosen.map((row) => ({ ...row, name: row.statement ? `${row.statement}: ${row.name}` : row.name })) : chosen} />
        {settled ? null : <MaybePaid rows={doubtful} />}
        <Field label="Ngày chuyển khoản" hint={dayHint(paidOn)}>
          <Input type="date" max={todayInVietnam()} value={paidOn} onChange={(event) => setPaidOn(event.target.value)} />
        </Field>
      </ConfirmDialog>
    </Panel>
  )
}

function Milestones({ data, onSaved }: { data: PayrunMonth; onSaved: () => void }) {
  const ops = data.can_run
  const save = useMutation<Record<string, unknown>, unknown>(PAYRUN_METHOD.setMilestones)
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [error, setError] = useState<UiError | null>(null)
  const value = (m: PayrunMilestone) => edits[m.key] ?? m.date ?? ''
  const submit = async () => {
    setError(null)
    try {
      await save.run({ month: data.month, ...Object.fromEntries(data.milestones.map((m) => [m.key, value(m)])) })
      setEdits({})
      onSaved()
    } catch (failure) {
      setError(failure as UiError)
    }
  }
  return (
    <Panel label="Ngày mốc">
      <div className="flex flex-col gap-3 p-4">
        <h2 className="m-0 text-[14px] font-semibold">Ngày mốc</h2>
        <ul className="m-0 grid list-none grid-cols-4 gap-3 p-0 mobile:grid-cols-2">
          {data.milestones.map((m) => (
            <li key={m.key} className="flex min-w-0 flex-col gap-1">
              {ops ? (
                <Field label={MILESTONE_LABEL[m.key]} hint={dayHint(value(m))}>
                  <Input type="date" value={value(m)} onChange={(event) => setEdits({ ...edits, [m.key]: event.target.value })} />
                </Field>
              ) : (
                <>
                  <span className="text-[13px] font-medium">{MILESTONE_LABEL[m.key]}</span>
                  <span className="text-[13.5px]">{m.date ? formatDate(m.date) : '—'}</span>
                </>
              )}
              {m.overdue ? <Badge className="self-start" tone="attention">{`Quá hạn, bước ${statusLabel(PAYROLL_STATUS_LABEL, m.step)}`}</Badge> : null}
            </li>
          ))}
        </ul>
        {ops ? (
          <div className="flex flex-wrap items-center gap-3">
            <Button size="touch" disabled={save.busy} onClick={() => void submit()}>
              Lưu ngày mốc
            </Button>
            {error ? <ErrorNotice error={error} /> : null}
          </div>
        ) : null}
      </div>
    </Panel>
  )
}
