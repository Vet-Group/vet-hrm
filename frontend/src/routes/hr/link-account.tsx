import { useState } from 'react'
import { Notice, QueryState, formatDate, useMutation, type UiError } from '@vet/ui'
import { LINK_METHOD, useLinkOptions } from '../../lib/hr-api'
import type { LinkOptions } from '../../types/hr'
import { ConfirmDialog } from './confirm-dialog'

type Shown = LinkOptions['employee'] & { user: string; full_name: string }

/** What linking alone does not do; the window and the notice after it both say so. */
export const AFTER_LINK =
  'Gắn tài khoản chưa đủ để dùng: hãy nhờ quản trị viên thêm tài khoản vào nhóm nhân viên (employee), sau đó người này mới chấm công và gửi đơn được. Đổi hoặc gỡ liên kết cũng do quản trị viên làm.'

const plain = (name: string): string => name.normalize('NFC').trim().toLocaleLowerCase('vi')

/** HR links the account of an e-mail of the profile: read the two side by side, confirm. Mounted only while open. */
export function LinkAccountDialog({ employee, onClose, onLinked }: { employee: string; onClose: () => void; onLinked: (user: string) => void }) {
  const query = useLinkOptions(employee)
  const link = useMutation<{ employee: string; user: string; shown: Shown }, { user: string }>(LINK_METHOD.link)
  const [error, setError] = useState<UiError | null>(null)
  const account = query.data?.account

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
      confirmLabel={query.data?.problem ? null : 'Gắn tài khoản'}
      busy={link.busy}
      disabled={!account}
      error={error}
      onConfirm={() => void confirm()}
      onClose={onClose}
    >
      <QueryState query={query}>
        {({ employee: person, problem }) => (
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
            {account ? (
              <>
                <Facts
                  title="Tài khoản sẽ gắn"
                  facts={[
                    ['Tên', account.full_name],
                    ['Email đăng nhập', account.user],
                    ['Khớp với', account.matched === 'company' ? 'Email công ty' : 'Email cá nhân'],
                  ]}
                />
                {plain(account.full_name) === plain(person.employee_name) ? null : <p className="m-0 text-muted">Tên tài khoản khác họ tên trên hồ sơ.</p>}
                <p className="m-0">{AFTER_LINK}</p>
              </>
            ) : (
              <Notice tone="warn" title={problem ?? ''} />
            )}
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
