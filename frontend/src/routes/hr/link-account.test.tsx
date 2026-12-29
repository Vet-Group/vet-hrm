// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { LinkOptions, Upcoming } from '../../types/hr'
import { HrOverview } from './overview'

const run = vi.fn()
const reload = vi.fn()

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useHrToday: vi.fn(),
  useHrAbsences: vi.fn(),
  useHrPresence: vi.fn(() => answer({ now: '2027-01-03 09:00:00', state: 'sunday' as const, holiday: null })),
  useHrUpcoming: vi.fn(),
  useLinkOptions: vi.fn(),
}))
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: () => ({ run, busy: false }) }))

const answer = <T,>(data: T | null, more: Partial<Query<T>> = {}): Query<T> => ({ data, loading: false, error: null, offline: false, reload, ...more })

const joiner = { name: 'HR-EMP-1', employee_name: 'Le Van C', department: 'Kho - VET', date: '2026-12-20', days: -8 }
const upcoming = (no_account: boolean): Upcoming => ({ probation: [], contract: [], no_contract: [], no_account: [], left_active: [], leave_check: [], dependants: [], joiners: [{ ...joiner, no_account }] })

const person = { employee: 'HR-EMP-1', employee_number: 'VET900', employee_name: 'Le Van C', department: 'Kho - VET', date_of_joining: '2026-12-20', company_email: 'c@example.test' }
const account = { user: 'c@example.test', full_name: 'Le Van C', matched: 'company' as const }
const ready: LinkOptions = { employee: person, account, problem: null }

function open(options: Query<LinkOptions>) {
  vi.mocked(api.useLinkOptions).mockReturnValue(options)
  render(
    <MemoryRouter>
      <HrOverview />
    </MemoryRouter>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Gắn tài khoản cho Le Van C' }))
}

const confirm = () => screen.getByRole('button', { name: 'Gắn tài khoản' })

beforeEach(() => {
  vi.mocked(api.useHrToday).mockReturnValue(answer({ work: [], failed: [] }))
  vi.mocked(api.useHrAbsences).mockReturnValue(answer({ today: [], upcoming: [] }))
  vi.mocked(api.useHrUpcoming).mockReturnValue(answer(upcoming(true)))
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('linking an account to an employee', () => {
  it('offers nothing when the server does not say the account is missing', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer(upcoming(false)))
    render(
      <MemoryRouter>
        <HrOverview />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('button', { name: /Gắn tài khoản/ })).toBeNull()
  })

  it('shows the account beside the employee and sends what was shown', async () => {
    run.mockResolvedValue({ user: account.user })
    open(answer(ready))
    expect(screen.getByText('VET900')).toBeTruthy()
    expect(screen.getByRole('region', { name: 'Tài khoản sẽ gắn' }).textContent).toContain(account.user)
    expect(screen.getByRole('dialog').textContent).toContain('thêm tài khoản vào nhóm nhân viên (employee)')
    expect(screen.getByRole('region', { name: 'Tài khoản sẽ gắn' }).textContent).toContain('Khớp vớiEmail công ty')
    expect(screen.queryByText(/khác họ tên/)).toBeNull()
    fireEvent.click(confirm())
    await waitFor(() => expect(screen.getByText('Đã gắn tài khoản c@example.test cho Le Van C.')).toBeTruthy())
    const panel = screen.getByRole('region', { name: 'Hạn sắp tới' })
    expect(panel.textContent).toContain('thêm tài khoản vào nhóm nhân viên (employee)')
    await waitFor(() => expect(document.activeElement?.textContent).toContain('Đã gắn tài khoản'))
    expect(panel.contains(document.activeElement)).toBe(true)
    expect(run).toHaveBeenCalledWith({ employee: 'HR-EMP-1', user: account.user, shown: { ...person, user: account.user, full_name: account.full_name } })
    expect(reload).toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('says when the account is the one of the personal e-mail', () => {
    open(answer({ ...ready, account: { ...account, matched: 'personal' } }))
    expect(screen.getByRole('region', { name: 'Tài khoản sẽ gắn' }).textContent).toContain('Khớp vớiEmail cá nhân')
  })

  it('notes a different name without stopping the link', () => {
    open(answer({ ...ready, account: { ...account, full_name: 'Pham Thi D' } }))
    expect(screen.getByText('Tên tài khoản khác họ tên trên hồ sơ.')).toBeTruthy()
    expect((confirm() as HTMLButtonElement).disabled).toBe(false)
  })

  it('lists who has worked without an account, with the same button', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer({ ...upcoming(false), joiners: [], no_account: [{ ...joiner, date: '2026-03-01', days: -302, no_account: true }] }))
    vi.mocked(api.useLinkOptions).mockReturnValue(answer(ready))
    render(
      <MemoryRouter>
        <HrOverview />
      </MemoryRouter>,
    )
    expect(screen.getByRole('list', { name: 'Đang làm nhưng chưa có tài khoản' }).textContent).toContain('Le Van C')
    fireEvent.click(screen.getByRole('button', { name: 'Gắn tài khoản cho Le Van C' }))
    expect(screen.getByRole('dialog')).toBeTruthy()
  })

  it('keeps the window and says why when the server refuses the write', async () => {
    run.mockRejectedValue({ kind: 'server', status: 417, title: 'Thông tin đã đổi từ lúc xem trước.', detail: null })
    open(answer(ready))
    fireEvent.click(confirm())
    await waitFor(() => expect(screen.getByText(/Thông tin đã đổi/)).toBeTruthy())
    expect(screen.getByRole('dialog')).toBeTruthy()
    expect(reload).not.toHaveBeenCalled()
  })

  it('says why and offers no confirm button when no account can be linked', () => {
    const problem = 'Chưa có tài khoản nào dùng email trên hồ sơ. Nhờ quản trị viên tạo.'
    open(answer<LinkOptions>({ employee: person, account: null, problem }))
    expect(screen.getByText(problem)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Gắn tài khoản' })).toBeNull()
  })

  it('cannot confirm while loading', () => {
    open(answer<LinkOptions>(null, { loading: true }))
    expect(screen.queryByRole('region', { name: 'Tài khoản sẽ gắn' })).toBeNull()
    expect((confirm() as HTMLButtonElement).disabled).toBe(true)
  })
})
