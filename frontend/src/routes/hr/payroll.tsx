import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Badge,
  Button,
  ErrorNotice,
  Field,
  Input,
  Notice,
  PageHeader,
  QueryState,
  ReasonDialog,
  formatDate,
  formatNumber,
  useMutation,
  type Query,
  type UiError,
} from '@vet/ui'
import { PAYROLL_STATUS_LABEL, statusLabel, useHrOps, usePayrollMonths } from '../../lib/hr-api'
import { MILESTONE_LABEL, PAYRUN_METHOD, PAYRUN_PATH, PROBLEM_LABEL, RUN_ACTION, usePayrunMonth } from '../../lib/payrun'
import type { PayrunMilestone, PayrunMonth, PayrunProblem, PayrunStep } from '../../types/payrun'
import { Empty, Panel, StatusBadge } from './table'

/** "Kỳ lương": a month at a time, the eight steps it goes through, what blocks the open one and the steps HR Manager starts. */
export function HrPayroll() {
  const months = usePayrollMonths()
  const ops = useHrOps()
  const [params] = useSearchParams()
  const chosen = params.get('month')
  const latest = months.data?.rows[0]?.month ?? null
  const month = chosen ?? latest
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Kỳ lương" />
      <QueryState query={months}>
        {({ rows }) =>
          rows.length ? (
            <nav aria-label="Các tháng lương" className="flex flex-wrap gap-2">
              {rows.map((row) => (
                <Link
                  key={row.name}
                  to={`${PAYRUN_PATH.months}?month=${row.month}`}
                  aria-current={row.month === month ? 'page' : undefined}
                  className="inline-flex min-h-9 items-center gap-2 rounded-pill border border-line px-3 text-[13px] text-fg no-underline aria-[current=page]:border-fg aria-[current=page]:font-medium"
                >
                  {row.month}
                  <span className="text-muted">{statusLabel(PAYROLL_STATUS_LABEL, row.status)}</span>
                </Link>
              ))}
            </nav>
          ) : (
            <>
              <Panel label="Kỳ lương">
                <Empty>Chưa có tháng lương nào.</Empty>
              </Panel>
              {ops ? <CreateMonth onDone={months.reload} /> : null}
            </>
          )
        }
      </QueryState>
      {month ? <MonthDetail key={month} month={month} onCreated={months.reload} /> : null}
    </div>
  )
}

/** Makes the month HR types; the server refuses a month no reviewed policy covers, in its own words. */
function CreateMonth({ onDone }: { onDone: () => void }) {
  const create = useMutation<{ month: string }, { month: string }>(PAYRUN_METHOD.createMonth)
  const [month, setMonth] = useState('')
  const [error, setError] = useState<UiError | null>(null)
  const submit = async () => {
    setError(null)
    try {
      await create.run({ month: month.trim() })
      setMonth('')
      onDone()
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
      <Field label="Tháng mới (YYYY-MM)" className="w-44">
        <Input value={month} onChange={(event) => setMonth(event.target.value)} placeholder="2027-01" inputMode="numeric" />
      </Field>
      <Button type="submit" disabled={create.busy}>
        Tạo tháng
      </Button>
      {error ? <ErrorNotice error={error} /> : null}
    </form>
  )
}

function MonthDetail({ month, onCreated }: { month: string; onCreated: () => void }) {
  const query = usePayrunMonth(month)
  return (
    <QueryState query={query}>
      {(data) => (
        <div className="flex min-w-0 flex-col gap-5">
          {data.can_run ? <CreateMonth onDone={onCreated} /> : null}
          <Stepper steps={data.steps} lark={data.parallel === 1 && data.status === 'Closed by Lark'} />
          {data.failed ? <Notice tone="danger" title="Bước chạy nền thất bại">{data.failed}</Notice> : null}
          <Problems steps={data.steps} warnings={data.warnings} />
          <Actions data={data} query={query} />
          <Milestones data={data} onSaved={query.reload} />
        </div>
      )}
    </QueryState>
  )
}

const STATE_LABEL = { done: 'Đã xong', current: 'Đang ở bước này', todo: 'Chưa tới' } as const
const STATE_TONE = { done: 'success', current: 'info', todo: 'neutral' } as const

function Stepper({ steps, lark }: { steps: PayrunStep[]; lark: boolean }) {
  return (
    <Panel label="Các bước kỳ lương">
      <ol aria-label="Các bước kỳ lương" className="m-0 grid list-none grid-cols-8 gap-2 p-3 mobile:grid-cols-1">
        {steps.map((step, index) => (
          <li
            key={step.status}
            aria-current={step.state === 'current' ? 'step' : undefined}
            className="flex min-w-0 flex-col gap-1 rounded-control border border-line p-2.5 aria-[current=step]:border-fg"
          >
            <span className="text-[12px] text-muted">{`Bước ${index + 1}`}</span>
            <span className="text-[13.5px] font-medium">{statusLabel(PAYROLL_STATUS_LABEL, step.status)}</span>
            <StatusBadge label={STATE_LABEL[step.state]} tone={STATE_TONE[step.state]} />
          </li>
        ))}
      </ol>
      {lark ? <Notice tone="info" title="Tháng 2026 đã đóng qua Lark" className="m-3 mt-0" /> : null}
    </Panel>
  )
}

/** A problem with its count; opening it lists exactly the rows the count is made of. */
function Problem({ problem }: { problem: PayrunProblem }) {
  return (
    <details className="rounded-control border border-line px-3 py-2">
      <summary className="cursor-pointer text-[13.5px]">
        {`${PROBLEM_LABEL[problem.code] ?? problem.code}: `}
        <strong>{formatNumber(problem.count)}</strong>
      </summary>
      <ul className="m-0 mt-2 list-none p-0 text-[13px] text-fg-2">
        {problem.rows.map((row) => (
          <li key={row.id}>{row.name === row.id ? row.id : `${row.name} (${row.id})`}</li>
        ))}
      </ul>
    </details>
  )
}

function Problems({ steps, warnings }: { steps: PayrunStep[]; warnings: PayrunProblem[] }) {
  const blockers = steps.flatMap((step) => step.blockers)
  if (!blockers.length && !warnings.length) return null
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {blockers.length ? (
        <section aria-label="Việc chặn bước này" className="flex flex-col gap-2">
          <h2 className="m-0 text-[14px] font-semibold">Chặn bước này</h2>
          {blockers.map((problem) => (
            <Problem key={problem.code} problem={problem} />
          ))}
        </section>
      ) : null}
      {warnings.length ? (
        <section aria-label="Việc bước vừa chạy báo lại" className="flex flex-col gap-2">
          <h2 className="m-0 text-[14px] font-semibold">Bước vừa chạy báo lại</h2>
          {warnings.map((problem) => (
            <Problem key={problem.code} problem={problem} />
          ))}
        </section>
      ) : null}
    </div>
  )
}

function Actions({ data, query }: { data: PayrunMonth; query: Query<PayrunMonth> }) {
  const [done, setDone] = useState<string | null>(null)
  // The status a queued step started from: the wait ends when the month leaves it.
  const [waitingFor, setWaitingFor] = useState<string | null>(null)
  const waiting = waitingFor === data.status
  // A step the server queues ends later: read the month again until its status moves (or a minute has passed).
  useEffect(() => {
    if (!waiting) return
    let reads = 0
    const timer = setInterval(() => {
      reads += 1
      query.reload()
      if (reads >= 15) setWaitingFor(null)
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
          onDone={(message, queued) => {
            setDone(queued ? `${message}, đang chạy nền` : message)
            setWaitingFor(queued ? data.status : null)
            query.reload()
          }}
        />
      ))}
      {data.slips ? (
        <Link to={`${PAYRUN_PATH.sheet}?month=${data.month}`} className="text-[13.5px] text-fg underline-offset-2 hover:underline">
          {`Bảng lương: ${formatNumber(data.slips)} phiếu`}
        </Link>
      ) : null}
      {done ? <Notice tone="success" title={done} /> : null}
    </section>
  )
}

function ActionButton({ action, month, primary, onDone }: { action: string; month: string; primary: boolean; onDone: (message: string, queued: boolean) => void }) {
  const step = RUN_ACTION[action]
  const call = useMutation<{ month: string; reason?: string }, { queued?: number } | null>(step?.method ?? '')
  const [error, setError] = useState<UiError | null>(null)
  const [asking, setAsking] = useState(false)
  if (!step) return null
  const run = async () => {
    setError(null)
    try {
      const result = await call.run({ month })
      onDone(`Đã chạy: ${step.label}`, Boolean(result?.queued))
    } catch (failure) {
      setError(failure as UiError)
    }
  }
  return (
    <span className="flex flex-col gap-1">
      <Button size="touch" variant={primary && !step.reason ? 'primary' : 'secondary'} disabled={call.busy} onClick={() => (step.reason ? setAsking(true) : void run())}>
        {step.label}
      </Button>
      {error ? <ErrorNotice error={error} /> : null}
      {step.reason ? (
        <ReasonDialog
          open={asking}
          title={step.label}
          description="Xoá các phiếu nháp và quay lại bước đầu vào."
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
        <ul className="m-0 grid list-none grid-cols-4 gap-3 p-0 mobile:grid-cols-1">
          {data.milestones.map((m) => (
            <li key={m.key} className="flex min-w-0 flex-col gap-1">
              {ops ? (
                <Field label={MILESTONE_LABEL[m.key]}>
                  <Input type="date" value={value(m)} onChange={(event) => setEdits({ ...edits, [m.key]: event.target.value })} />
                </Field>
              ) : (
                <>
                  <span className="text-[13px] font-medium">{MILESTONE_LABEL[m.key]}</span>
                  <span className="text-[13.5px]">{m.date ? formatDate(m.date) : '—'}</span>
                </>
              )}
              {m.overdue ? <Badge tone="attention">{`Quá hạn, bước ${statusLabel(PAYROLL_STATUS_LABEL, m.step)}`}</Badge> : null}
            </li>
          ))}
        </ul>
        {ops ? (
          <div className="flex flex-wrap items-center gap-3">
            <Button disabled={save.busy} onClick={() => void submit()}>
              Lưu ngày mốc
            </Button>
            {error ? <ErrorNotice error={error} /> : null}
          </div>
        ) : null}
      </div>
    </Panel>
  )
}
