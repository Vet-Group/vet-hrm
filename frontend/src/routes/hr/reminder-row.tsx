import { Bell, BellOff, BellRing } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button, useMutation, type UiError } from '@vet/ui'
import { useDeviceReminders, type DeviceReminders } from '../../lib/device-reminders'
import { PORTAL_METHOD } from '../../lib/hr-api'
import { ErrorNotice } from './error-notice'

/** What this device needs before it can remind, and the words of the way there. */
const TURN_ON: Record<Exclude<DeviceReminders, 'checking' | 'on'>, { text: string; link: string }> = {
  off: { text: 'Đến giờ mà bạn chưa chấm, máy này sẽ báo. Đã chấm thì không nhắc.', link: 'Bật nhắc' },
  denied: { text: 'Trình duyệt đang chặn thông báo trên máy này.', link: 'Cách mở lại' },
  unsupported: { text: 'Máy này chưa nhận được thông báo.', link: 'Cách bật' },
}

/** The reminders of a forgotten punch: how to turn them on for this device (the sheet belongs to the shell), and for who
 *  has them, how to stop them while today still waits for a punch. */
export function ReminderRow({ quiet, waiting, reload }: { quiet: boolean; waiting: boolean; reload: () => void }) {
  const device = useDeviceReminders()
  const turn = useMutation<{ quiet: boolean }, { quiet: boolean }>(PORTAL_METHOD.reminders)
  const [error, setError] = useState<UiError | null>(null)
  if (device === 'checking' || (device === 'on' && !waiting)) return null
  const off = device === 'on' ? null : TURN_ON[device]
  const Icon = quiet ? BellOff : off ? Bell : BellRing

  async function change() {
    setError(null)
    try {
      await turn.run({ quiet: !quiet })
      reload()
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  return (
    <section aria-label="Nhắc chấm công" className="flex flex-col gap-2 border-t border-divider pt-3">
      <div className="flex items-center gap-3">
        <span aria-hidden className="flex size-9 shrink-0 items-center justify-center rounded-pill bg-neutral-bg text-fg-2">
          <Icon className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="m-0 text-sm font-medium">{quiet ? 'Hôm nay không nhắc nữa' : off ? 'Nhắc chấm công' : 'Đang bật nhắc'}</p>
          <p className="m-0 text-xs text-muted">{quiet ? 'Ngày làm việc sau sẽ nhắc lại như thường.' : off ? off.text : 'Chưa chấm thì nhắc lại, chấm rồi thì thôi.'}</p>
        </div>
        {off && !quiet ? (
          <Link
            to="?push_setup=1"
            className="inline-flex min-h-11 shrink-0 items-center rounded-control border border-line-control bg-surface px-3 text-sm font-medium text-fg no-underline hover:bg-selected"
          >
            {off.link}
          </Link>
        ) : (
          <Button size="touch" className="shrink-0" disabled={turn.busy} onClick={() => void change()}>
            {quiet ? 'Nhắc lại' : 'Tắt hôm nay'}
          </Button>
        )}
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  )
}
