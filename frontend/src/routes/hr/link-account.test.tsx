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
  useHrUpcoming: vi.fn(),
  useLinkOptions: vi.fn(),
}))
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: () => ({ run, busy: false }) }))

const answer = <T,>(data: T | null, more: Partial<Query<T>> = {}): Query<T> => ({ data, loading: false, error: null, offline: false, reload, ...more })

const joiner = { name: 'HR-EMP-1', employee_name: 'Le Van C', department: 'Kho - VET', date: '2026-12-20', days: -8 }
const upcoming = (no_account: boolean): Upcoming => ({ probation: [], contract: [], no_contract: [], no_account: [], left_active: [], leave_check: [], dependants: [], joiners: [{ ...joiner, no_account }] })

const person = { employee: 'HR-EMP-1', employee_number: 'VET900', employee_name: 'Le Van C', department: 'Kho - VET', date_of_joining: '2026-12-20', company_email: 'c@example.test' }
const same = { user: 'c@example.test', full_name: 'Le Van C', suggested: true, email_differs: false, name_differs: false }
const other = { user: 'd@example.test', full_name: 'Pham Thi D', suggested: false, email_differs: true, name_differs: true }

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

  it('shows the suggested account beside the employee and sends what was shown', async () => {
    run.mockResolvedValue({ user: same.user })
    open(answer<LinkOptions>({ employee: person, accounts: [same, other] }))
    expect(screen.getByText('VET900')).toBeTruthy()
    expect((screen.getByLabelText('Tài khoản') as HTMLSelectElement).value).toBe(same.user)
    expect(screen.getByRole('dialog').textContent).toContain('thêm tài khoản vào nhóm employee')
    expect(screen.queryByText(/chưa có email công ty/)).toBeNull()
    expect(screen.queryByText(/khác email công ty/)).toBeNull()
    fireEvent.click(confirm())
    await waitFor(() => expect(screen.getByText('Đã gắn tài khoản c@example.test cho Le Van C.')).toBeTruthy())
    const panel = screen.getByRole('region', { name: 'Hạn sắp tới' })
    expect(panel.textContent).toContain('thêm tài khoản vào nhóm employee')
    await waitFor(() => expect(document.activeElement?.textContent).toContain('Đã gắn tài khoản'))
    expect(panel.contains(document.activeElement)).toBe(true)
    expect(run).toHaveBeenCalledWith({ employee: 'HR-EMP-1', user: same.user, shown: { ...person, user: same.user, full_name: 'Le Van C' } })
    expect(reload).toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('chooses nothing without a suggestion and warns when the e-mail and name differ', () => {
    open(answer<LinkOptions>({ employee: person, accounts: [other] }))
    expect((confirm() as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Tài khoản'), { target: { value: other.user } })
    expect(screen.getByText(/khác email công ty/)).toBeTruthy()
    expect(screen.getByText(/khác họ tên nhân viên/)).toBeTruthy()
    expect((confirm() as HTMLButtonElement).disabled).toBe(false)
  })

  it('warns that there is no company e-mail to compare with', () => {
    open(answer<LinkOptions>({ employee: { ...person, company_email: '' }, accounts: [{ ...other, name_differs: false, email_differs: false }] }))
    fireEvent.change(screen.getByLabelText('Tài khoản'), { target: { value: other.user } })
    expect(screen.getByText('Hồ sơ chưa có email công ty để đối chiếu.')).toBeTruthy()
  })

  it('lists who has worked without an account, with the same button', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer({ ...upcoming(false), joiners: [], no_account: [{ ...joiner, date: '2026-03-01', days: -302, no_account: true }] }))
    vi.mocked(api.useLinkOptions).mockReturnValue(answer<LinkOptions>({ employee: person, accounts: [same] }))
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
    open(answer<LinkOptions>({ employee: person, accounts: [same] }))
    fireEvent.click(confirm())
    await waitFor(() => expect(screen.getByText(/Thông tin đã đổi/)).toBeTruthy())
    expect(screen.getByRole('dialog')).toBeTruthy()
    expect(reload).not.toHaveBeenCalled()
  })

  it('says so when no account can be linked', () => {
    open(answer<LinkOptions>({ employee: person, accounts: [] }))
    expect(screen.getByText(/Không có tài khoản nào khớp email công ty hay họ tên/)).toBeTruthy()
    expect((confirm() as HTMLButtonElement).disabled).toBe(true)
  })

  it('cannot confirm while loading', () => {
    open(answer<LinkOptions>(null, { loading: true }))
    expect(screen.queryByLabelText('Tài khoản')).toBeNull()
    expect((confirm() as HTMLButtonElement).disabled).toBe(true)
  })
})
