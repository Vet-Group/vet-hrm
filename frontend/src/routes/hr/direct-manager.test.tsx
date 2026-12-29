// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as ui from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { ManagerCandidate, ManagerOptions } from '../../types/hr'
import { DirectManager } from './direct-manager'

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))
vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useManagerOptions: vi.fn() }))

const candidate = (name: string, employee_name: string, has_account = true): ManagerCandidate => ({ name, employee_name, department: 'Phòng Mẫu', has_account })
const people = [candidate('HR-EMP-2', 'Người B'), candidate('HR-EMP-3', 'Người C', false)]
const reload = vi.fn()
const run = vi.fn()
const onSaved = vi.fn()

const show = (options: Partial<ManagerOptions> = {}) => {
  const query: Query<ManagerOptions> = { data: { manager: '', manager_name: '', people, ...options }, loading: false, error: null, offline: false, reload }
  vi.mocked(api.useManagerOptions).mockReturnValue(query)
  render(<DirectManager employee="HR-EMP-1" onSaved={onSaved} />)
}
const pick = (value: string) => fireEvent.change(screen.getByLabelText('Người duyệt đơn của nhân viên này'), { target: { value } })
const save = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Lưu quản lý' })

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false } as never)
})
afterEach(cleanup)

describe('the direct manager of a person', () => {
  it('is saved with the one the screen showed, and both the block and the list read again', async () => {
    run.mockResolvedValue(people[0])
    show()
    expect(save().disabled).toBe(true)
    pick('HR-EMP-2')
    fireEvent.click(save())
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Đã lưu: Người B là quản lý trực tiếp.'))
    expect(run).toHaveBeenCalledWith({ employee: 'HR-EMP-1', manager: 'HR-EMP-2', shown: '' })
    expect(reload).toHaveBeenCalledOnce()
    expect(onSaved).toHaveBeenCalledOnce()
  })

  it('says when the new manager cannot decide yet for want of an account', async () => {
    run.mockResolvedValue(people[1])
    show({ manager: 'HR-EMP-2', manager_name: 'Người B' })
    pick('HR-EMP-3')
    fireEvent.click(save())
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('chưa có tài khoản ERP'))
  })

  it('keeps the choice when the server refuses', async () => {
    run.mockRejectedValue({ kind: 'server', status: 417, title: 'Không lưu được', detail: 'Quản lý của người này vừa được đổi ở nơi khác.' })
    show()
    pick('HR-EMP-2')
    fireEvent.click(save())
    await waitFor(() => expect(screen.getByText(/vừa được đổi ở nơi khác/)).toBeTruthy())
    expect(screen.getByLabelText<HTMLSelectElement>('Người duyệt đơn của nhân viên này').value).toBe('HR-EMP-2')
    expect(onSaved).not.toHaveBeenCalled()
  })

  it('still shows a manager who has left, and only the name for a person who has left', () => {
    show({ manager: 'HR-EMP-9', manager_name: 'Người Cũ' })
    expect(screen.getByLabelText<HTMLSelectElement>('Người duyệt đơn của nhân viên này').selectedOptions[0]!.textContent).toBe('Người Cũ (không còn chọn được)')
    cleanup()
    show({ manager: 'HR-EMP-2', manager_name: 'Người B', people: [] })
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.getByText('Người B')).toBeTruthy()
  })
})
