import { useState } from 'react'
import { Badge, Button, ErrorNotice, ReasonDialog, formatServerDayTime, useMutation, type UiError } from '@vet/ui'
import { CONFIRM_METHOD, monthLabel } from '../../lib/hr-api'
import type { ConfirmState } from '../../types/hr'

const KIND = {
  workday: { method: CONFIRM_METHOD.confirmWorkday, noun: 'công' },
  payslip: { method: CONFIRM_METHOD.confirmPayslip, noun: 'phiếu lương' },
} as const

/**
 * The buttons under a month of workdays or a payslip: confirm it, or complain before confirming (a grievance only HR
 * reads). What is allowed comes from the server (`ConfirmState`); it decides again on every click. Nothing shows when
 * neither is allowed (a month that is not over, a month HR has locked, a month of 2026).
 */
export function ConfirmBar({ kind, month, state, reload }: { kind: keyof typeof KIND; month: string; state: ConfirmState; reload: () => void }) {
  const { method, noun } = KIND[kind]
  const confirm = useMutation<{ month: string }, { month: string; confirmed_on: string }>(method)
  const complain = useMutation<{ kind: string; month: string; text: string }, { name: string }>(CONFIRM_METHOD.complaint)
  const [error, setError] = useState<UiError | null>(null)
  const [asking, setAsking] = useState(false)
  const [filed, setFiled] = useState(false)

  if (state.confirmed_on) return <Badge tone="success">{`Đã xác nhận lúc ${formatServerDayTime(state.confirmed_on)}`}</Badge>
  if (!state.can_confirm && !state.can_complain) return null

  async function accept() {
    setError(null)
    try {
      await confirm.run({ month })
      reload()
    } catch (failure) {
      setError(failure as UiError)
      reload() // the record may have changed under the person (confirmed elsewhere, locked): show what it is now
    }
  }

  return (
    <div className="flex flex-col gap-2">
      {error ? <ErrorNotice error={error} /> : null}
      <div className="flex flex-wrap items-center gap-2">
        {state.can_confirm ? (
          <Button variant="primary" size="touch" disabled={confirm.busy} onClick={() => void accept()}>
            {`Xác nhận ${noun}`}
          </Button>
        ) : null}
        {state.can_complain && !filed ? (
          <Button size="touch" onClick={() => setAsking(true)}>
            Khiếu nại
          </Button>
        ) : null}
        {filed ? <Badge tone="info">Đã gửi khiếu nại, HR sẽ xem</Badge> : null}
      </div>
      {state.can_confirm ? <p className="m-0 text-[12.5px] text-muted">{`Xác nhận là bạn đồng ý với ${noun} của ${monthLabel(month).toLowerCase()}. Nếu chưa đúng, khiếu nại trước khi xác nhận.`}</p> : null}
      <ReasonDialog
        open={asking}
        title={`Khiếu nại ${noun} ${monthLabel(month).toLowerCase()}`}
        description="HR đọc khiếu nại và liên hệ bạn. Sau khi xác nhận thì không khiếu nại được nữa."
        reasonLabel="Nội dung khiếu nại"
        confirmLabel="Gửi khiếu nại"
        run={async (text) => {
          await complain.run({ kind, month, text })
          return 'Đã gửi khiếu nại.'
        }}
        onClose={() => setAsking(false)}
        onDone={() => {
          setAsking(false)
          setFiled(true)
        }}
      />
    </div>
  )
}
