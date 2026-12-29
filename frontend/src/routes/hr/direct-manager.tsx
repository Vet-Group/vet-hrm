import { useState } from 'react'
import { Button, Field, Notice, QueryState, Select, useMutation, type UiError } from '@vet/ui'
import { MANAGER_METHOD, useManagerOptions } from '../../lib/hr-api'
import type { ManagerCandidate } from '../../types/hr'
import { ErrorNotice } from './error-notice'

/** The direct manager of a person who works here, and HR's change of it. `onSaved`: the list beside it shows the name too. */
export function DirectManager({ employee, onSaved }: { employee: string; onSaved: () => void }) {
  const query = useManagerOptions(employee)
  const change = useMutation<{ employee: string; manager: string; shown: string }, ManagerCandidate>(MANAGER_METHOD.set)
  const [picked, setPicked] = useState<string | null>(null)
  const [saved, setSaved] = useState<ManagerCandidate | null>(null)
  const [error, setError] = useState<UiError | null>(null)

  async function save(manager: string, shown: string) {
    setError(null)
    setSaved(null)
    try {
      setSaved(await change.run({ employee, manager, shown }))
      setPicked(null)
      query.reload()
      onSaved()
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  return (
    <section aria-label="Quản lý trực tiếp" className="flex flex-col gap-2">
      <h3 className="m-0 text-[14px] font-semibold">Quản lý trực tiếp</h3>
      <QueryState query={query}>
        {({ manager, manager_name, people }) => {
          if (!people.length) return <p className="m-0 text-[13.5px]">{manager_name || 'Chưa có.'}</p>
          const value = picked ?? manager
          // A manager who has left is not among the people to pick, but is still the one on the profile.
          const listed = people.some((person) => person.name === manager)
          return (
            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(event) => {
                event.preventDefault()
                void save(value, manager)
              }}
            >
              <Field label="Người duyệt đơn của nhân viên này" className="min-w-0 flex-1">
                <Select value={value} disabled={change.busy} onChange={(event) => setPicked(event.target.value)}>
                  {manager ? null : <option value="">Chưa có</option>}
                  {manager && !listed ? <option value={manager}>{`${manager_name || manager} (không còn chọn được)`}</option> : null}
                  {people.map((person) => (
                    <option key={person.name} value={person.name}>
                      {[person.employee_name, person.department].filter(Boolean).join(' · ')}
                    </option>
                  ))}
                </Select>
              </Field>
              <Button type="submit" size="touch" disabled={change.busy || value === manager}>
                {change.busy ? 'Đang lưu' : 'Lưu quản lý'}
              </Button>
            </form>
          )
        }}
      </QueryState>
      {error ? <ErrorNotice error={error} /> : null}
      {saved ? (
        <Notice tone={saved.has_account ? 'success' : 'warn'} title={`Đã lưu: ${saved.employee_name} là quản lý trực tiếp.`}>
          {saved.has_account
            ? 'Đơn mới và đơn đang chờ quản lý sẽ chuyển tới người này trong vài phút.'
            : 'Người này chưa có tài khoản ERP nên chưa duyệt đơn được. Hãy nhắc họ đăng nhập ERP lần đầu.'}
        </Notice>
      ) : null}
    </section>
  )
}
