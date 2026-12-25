// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/hr-api'
import type { HrRequestRow } from '../../types/hr'
import { HrRequestsToDecide } from './requests-to-decide'

vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useRequestsToDecide: vi.fn() }))

const run = vi.hoisted(() => vi.fn())
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: () => ({ run, busy: false }) }))

const reload = vi.fn()
const phone = (matches: boolean) => vi.stubGlobal('matchMedia', () => ({ matches, addEventListener: () => {}, removeEventListener: () => {} }))
beforeEach(() => {
  phone(false)
  run.mockReset()
  reload.mockReset()
})
afterEach(cleanup)

const row = (n: number, more: Partial<HrRequestRow> = {}): HrRequestRow => ({
  name: `VHR-0000${n}`,
  employee_name: `Nguyen Van ${n}`,
  request_type: 'Đi trễ',
  start_at: `2027-01-0${n} 00:00:00`,
  end_at: `2027-01-0${n} 00:00:00`,
  session: null,
  status: 'Pending',
  waiting_days: 1,
  overdue: false,
  can_bulk: true,
  ...more,
})

/** Where the page went, and what it carried there. */
function Elsewhere() {
  const { pathname, state } = useLocation()
  return <output>{JSON.stringify({ pathname, state })}</output>
}

const tree = () => (
  <MemoryRouter initialEntries={['/hr/my/duyet']}>
    <Routes>
      <Route path="/hr/my/duyet" element={<HrRequestsToDecide />} />
      <Route path="*" element={<Elsewhere />} />
    </Routes>
  </MemoryRouter>
)
const answer = (rows: HrRequestRow[], more = false) =>
  vi.mocked(api.useRequestsToDecide).mockReturnValue({ data: { rows, more }, loading: false, error: null, offline: false, reload })
const show = (rows: HrRequestRow[], more = false) => {
  answer(rows, more)
  return render(tree())
}

describe('the requests that wait on the reader', () => {
  it('lists them in the order of the server, a private one without its type or a tick', () => {
    show([row(2), row(1, { request_type: null, can_bulk: false })])
    const [, first, second] = screen.getAllByRole('row')
    expect(within(first!).getByRole('link', { name: 'Nguyen Van 2' })).toBeTruthy()
    expect(within(first!).getByRole('checkbox')).toBeTruthy()
    expect(within(second!).getByText('Đơn riêng tư')).toBeTruthy()
    expect(within(second!).queryByRole('checkbox')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Tải thêm' })).toBeNull()
    expect(screen.queryByText(/chờ lâu nhất/)).toBeNull()
  })

  it('opens a request with the way back to this list', () => {
    show([row(1)])
    fireEvent.click(screen.getByRole('link', { name: 'Nguyen Van 1' }))
    expect(JSON.parse(screen.getByRole('status').textContent!)).toEqual({ pathname: '/hr/requests/VHR-00001', state: { path: '/hr/my/duyet', list: '' } })
  })

  it('says that none waits, and that the list is cut', () => {
    show([])
    expect(screen.getByText('Không có đơn nào chờ bạn duyệt.')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Xoá lọc' })).toBeNull()
    cleanup()
    show([row(1), row(2)], true)
    expect(screen.getByText('Hiện 2 đơn chờ lâu nhất.')).toBeTruthy()
  })

  it('approves the ticked ones, reads the list again and keeps the result when nothing is left', async () => {
    run.mockResolvedValue({ results: [{ name: 'VHR-00001', approved: true, reason: null }], message: 'Đã duyệt 1 đơn.' })
    const { rerender } = show([row(1)])
    fireEvent.click(screen.getByRole('checkbox', { name: /^Chọn đơn/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Duyệt 1 đơn' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Duyệt 1 đơn' }))
    expect(await screen.findByText('Đã duyệt 1 đơn.')).toBeTruthy()
    expect(run).toHaveBeenCalledExactlyOnceWith({ names: ['VHR-00001'] })
    expect(reload).toHaveBeenCalledOnce()
    answer([])
    rerender(tree())
    expect(screen.getByText('Đã duyệt 1 đơn.')).toBeTruthy()
    expect(screen.getByText('Không có đơn nào chờ bạn duyệt.')).toBeTruthy()
  })

  it('opens a refused request from the result with the way back to this list', async () => {
    run.mockResolvedValue({ results: [{ name: 'VHR-00001', approved: false, reason: 'Không duyệt được.' }], message: 'Chưa duyệt được đơn nào.' })
    show([row(1)])
    fireEvent.click(screen.getByRole('checkbox', { name: /^Chọn đơn/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Duyệt 1 đơn' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Duyệt 1 đơn' }))
    fireEvent.click(await screen.findByRole('link', { name: /^Nguyen Van 1 ·/ }))
    expect(JSON.parse(screen.getByRole('status').textContent!)).toEqual({ pathname: '/hr/requests/VHR-00001', state: { path: '/hr/my/duyet', list: '' } })
  })

  it('is a list of cards on a phone', () => {
    phone(true)
    show([row(1), row(2, { can_bulk: false })])
    expect(screen.queryByRole('table')).toBeNull()
    expect(within(screen.getByRole('list', { name: 'Đơn từ' })).getAllByRole('link')).toHaveLength(2)
    expect(screen.getByRole('checkbox', { name: 'Chọn tất cả' })).toBeTruthy()
  })
})
