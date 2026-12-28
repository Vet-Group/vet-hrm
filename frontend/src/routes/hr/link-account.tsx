import { useState } from 'react'
import { Field, Notice, QueryState, Select, formatDate, useMutation, type UiError } from '@vet/ui'
import { LINK_METHOD, useLinkOptions } from '../../lib/hr-api'
import type { LinkOptions } from '../../types/hr'
import { ConfirmDialog } from './confirm-dialog'
import { Empty } from './table'

type Shown = LinkOptions['employee'] & { user: string; full_name: string }

/** What linking alone does not do; the window and the notice after it both say so. */
export const AFTER_LINK =
  'Gắn tài khoản chưa đủ để dùng: hãy nhờ quản trị viên thêm tài khoản vào nhóm employee, sau đó người này mới chấm công và gửi đơn được. Đổi hoặc gỡ liên kết cũng do quản trị viên làm.'

/** HR links an account to an employee without one: pick it, read the two side by side, confirm. Mounted only while open. */
export function LinkAccountDialog({ employee, onClose, onLinked }: { employee: string; onClose: () => void; onLinked: (user: string) => void }) {
  const query = useLinkOptions(employee)
  const link = useMutation<{ employee: string; user: string; shown: Shown }, { user: string }>(LINK_METHOD.link)
  const [picked, setPicked] = useState<string | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  // The suggestion (the same company e-mail) stands until HR picks.
  const user = picked ?? query.data?.accounts.find((row) => row.suggested)?.user ?? ''
  const account = query.data?.accounts.find((row) => row.user === user)

  async function confirm() {
    if (!query.data || !account) return
    setError(null)
    try {
      await link.run({ employee, user: account.user, shown: { ...query.data.employee, user: account.user, full_name: account.full_name } })
      onLinked(account.user)
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  return (
    <ConfirmDialog
      open
      title="Gắn tài khoản cho nhân viên"
      confirmLabel="Gắn tài khoản"
      busy={link.busy}
      disabled={!account}
      error={error}
      onConfirm={() => void confirm()}
      onClose={onClose}
    >
      <QueryState query={query}>
        {({ employee: person, accounts }) => (
          <>
            <Facts
              title="Nhân viên"
              facts={[
                ['Mã nhân viên', person.employee_number],
                ['Họ tên', person.employee_name],
                ['Phòng ban', person.department],
                ['Ngày vào làm', person.date_of_joining ? formatDate(person.date_of_joining) : ''],
                ['Email công ty', person.company_email],
              ]}
            />
            {accounts.length ? (
              <Field label="Tài khoản">
                <Select value={user} onChange={(event) => setPicked(event.target.value)}>
                  <option value="">Chọn tài khoản</option>
                  {accounts.map((row) => (
                    <option key={row.user} value={row.user}>
                      {`${row.full_name || row.user} · ${row.user}${row.suggested ? ' (trùng email công ty)' : ''}`}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : (
              <Empty>Không có tài khoản nào khớp email công ty hay họ tên. Nếu người này chưa có tài khoản, nhờ quản trị viên tạo.</Empty>
            )}
            {account ? (
              <>
                <Facts
                  title="Tài khoản sẽ gắn"
                  facts={[
                    ['Tên', account.full_name],
                    ['Email đăng nhập', account.user],
                  ]}
                />
                {person.company_email ? null : <Notice tone="warn" title="Hồ sơ chưa có email công ty để đối chiếu." />}
                {account.email_differs ? <Notice tone="warn" title="Email đăng nhập khác email công ty trên hồ sơ." /> : null}
                {account.name_differs ? <Notice tone="warn" title="Tên tài khoản khác họ tên nhân viên." /> : null}
              </>
            ) : null}
            <p className="m-0">{AFTER_LINK}</p>
          </>
        )}
      </QueryState>
    </ConfirmDialog>
  )
}

function Facts({ title, facts }: { title: string; facts: [string, string][] }) {
  return (
    <section aria-label={title}>
      <h3 className="m-0 text-[12.5px] font-medium text-muted">{title}</h3>
      <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13.5px]">
        {facts.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="m-0 break-words">{value || '—'}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
