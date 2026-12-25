// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { TeamCalendar } from '../../types/hr'
import { HrTeamCalendar } from './team-calendar'

vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useTeamCalendar: vi.fn() }))

const answer = <T,>(data: T, extra: Partial<Query<T>> = {}): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {}, ...extra })

// Made-up people: An away 4 to 6 January, Bình waiting for the 5th, Chi half of the 5th, Dũng never.
const team: TeamCalendar = {
  month: '2027-01',
  first_month: '2026-12',
  last_month: '2027-04',
  everyone: false,
  departments: null,
  size: 4,
  more: false,
  holidays: [{ date: '2027-01-01', label: 'Tết Dương lịch' }],
  people: [
    { employee_name: 'Người Mẫu An', absences: [{ from: '2027-01-04', to: '2027-01-06', session: null, status: 'Approved' }] },
    { employee_name: 'Người Mẫu Bình', absences: [{ from: '2027-01-05', to: '2027-01-05', session: null, status: 'Pending' }] },
    { employee_name: 'Người Mẫu Chi', absences: [{ from: '2027-01-05', to: '2027-01-05', session: 'Chiều', status: 'Approved' }] },
    { employee_name: 'Người Mẫu Dũng', absences: [] },
  ],
}
const hr: TeamCalendar = { ...team, first_month: null, last_month: null, everyone: true, departments: ['Thiết kế', 'Xưởng in'], size: 40, people: team.people.slice(0, 3) }

const Address = () => <output>{useLocation().search}</output>
const page = (path = '/?month=2027-01') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <HrTeamCalendar />
      <Address />
    </MemoryRouter>,
  )
const show = (data: TeamCalendar) => vi.mocked(api.useTeamCalendar).mockReturnValue(answer(data))
const screenOf = (phone: boolean) => vi.stubGlobal('matchMedia', () => ({ matches: phone, addEventListener: () => {}, removeEventListener: () => {} }))
const address = () => screen.getByRole('status', { name: '' }).textContent

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2027-01-12T03:00:00Z'), toFake: ['Date'] })
  screenOf(false)
  show(team)
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('the calendar on a desktop', () => {
  it('is a table of every person of the team by every day of the month', () => {
    page()
    const table = screen.getByRole('table', { name: 'Lịch nghỉ tháng 01/2027' })
    expect(within(table).getAllByRole('columnheader')).toHaveLength(1 + 31)
    expect(within(table).getAllByRole('rowheader').map((cell) => cell.textContent)).toEqual(['Số người nghỉ', ...team.people.map((person) => person.employee_name)])
    expect(within(table).getByRole('columnheader', { name: 'Thứ Sáu, 01/01/2027, Tết Dương lịch' })).toBeTruthy()
    expect(within(table).getByRole('columnheader', { name: /hôm nay$/ }).getAttribute('aria-current')).toBe('date')
  })

  it('says in words what a mark is, and in the marks what is not approved or half a day', () => {
    page()
    const cells = (name: string) => within(screen.getByRole('rowheader', { name }).closest('tr')!).getAllByRole('cell')
    expect(cells('Người Mẫu An').flatMap((cell, index) => (cell.textContent ? [[index + 1, cell.textContent]] : []))).toEqual([[4, 'Đã duyệt'], [5, 'Đã duyệt'], [6, 'Đã duyệt']])
    expect(cells('Người Mẫu Bình')[4]!.textContent).toBe('Chờ duyệt')
    expect(cells('Người Mẫu Bình')[4]!.querySelector('[data-status="Pending"]')!.className).toContain('repeating-linear-gradient')
    expect(cells('Người Mẫu Chi')[4]!.textContent).toBe('Đã duyệt, buổi chiều')
    expect(cells('Người Mẫu Dũng').every((cell) => !cell.textContent)).toBe(true)
  })

  it('counts the people away each day and names the peak', () => {
    page()
    const counts = within(screen.getByRole('rowheader', { name: 'Số người nghỉ' }).closest('tr')!).getAllByRole('cell').map((cell) => cell.textContent)
    expect(counts.slice(2, 7)).toEqual(['', '1', '3 nhiều nhất', '1', ''])
    expect(screen.getByRole('heading', { name: '3/4 người nghỉ trong tháng 01/2027' })).toBeTruthy()
    expect(screen.getByText('Nhiều nhất 3 người: T3 05/01')).toBeTruthy()
  })
})

describe('the title', () => {
  it('counts nobody whose absence falls on Sundays and holidays alone', () => {
    show({ ...team, people: [{ employee_name: 'Người Mẫu An', absences: [{ from: '2027-01-01', to: '2027-01-01', session: null, status: 'Approved' }] }, ...team.people.slice(1)] })
    page()
    expect(screen.getByRole('heading', { name: '2/4 người nghỉ trong tháng 01/2027' })).toBeTruthy()
  })
})

describe('the calendar on a phone', () => {
  beforeEach(() => screenOf(true))

  it('shows the count of each day and the people of the chosen one', () => {
    page()
    expect(screen.queryByText('Nhân viên')).toBeNull()
    // Today first.
    expect(within(screen.getByRole('region', { name: 'Ngày 12/01/2027' })).getByText('Không ai nghỉ.')).toBeTruthy()
    const fifth = screen.getByRole('button', { name: 'Thứ Ba, 05/01/2027: 3 người nghỉ, nhiều nhất' })
    fireEvent.click(fifth)
    expect(fifth.getAttribute('aria-pressed')).toBe('true')
    const day = within(screen.getByRole('region', { name: 'Ngày 05/01/2027' }))
    expect(within(day.getByRole('list', { name: 'Người nghỉ' })).getAllByRole('listitem').map((row) => row.textContent)).toEqual(['Người Mẫu AnĐã duyệt', 'Người Mẫu BìnhChờ duyệt', 'Người Mẫu ChiĐã duyệt, buổi chiều'])
    expect(day.getByText('Không có đơn nghỉ (1): Người Mẫu Dũng')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Thứ Sáu, 01/01/2027: Tết Dương lịch' })).toBeTruthy()
  })

  it('keeps a person at work who has the name of one who is away', () => {
    show({ ...team, size: 2, people: [team.people[0]!, { ...team.people[0]!, absences: [] }] })
    page()
    fireEvent.click(screen.getByRole('button', { name: /^Thứ Ba, 05\/01\/2027/ }))
    expect(screen.getByText('Không có đơn nghỉ (1): Người Mẫu An')).toBeTruthy()
  })

  it('opens another month on its busiest day, and never lists who else there is among everyone', () => {
    vi.setSystemTime(new Date('2027-03-01T03:00:00Z'))
    show(hr)
    page()
    expect(screen.getByRole('region', { name: 'Ngày 05/01/2027' })).toBeTruthy()
    expect(screen.queryByText(/^Không có đơn nghỉ/)).toBeNull()
  })
})

describe('the month and the department', () => {
  it('are in the address', () => {
    show(hr)
    page('/?month=2026-12')
    fireEvent.click(screen.getByRole('button', { name: 'Tháng sau' }))
    expect(address()).toBe('?month=2027-01')
    fireEvent.change(screen.getByRole('combobox', { name: 'Phòng ban' }), { target: { value: 'Xưởng in' } })
    expect(vi.mocked(api.useTeamCalendar)).toHaveBeenLastCalledWith('2027-01', 'Xưởng in')
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Tháng này' }).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Tháng trước' }))
    fireEvent.click(screen.getByRole('button', { name: 'Tháng này' }))
    expect(address()).toBe(`?${new URLSearchParams({ department: 'Xưởng in' })}`)
  })

  it('stop at the months a manager may read, and HR goes on', () => {
    const disabled = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name }).disabled
    page('/?month=2026-12')
    expect([disabled('Tháng trước'), disabled('Tháng sau')]).toEqual([true, false])
    cleanup()
    page('/?month=2027-04')
    expect([disabled('Tháng trước'), disabled('Tháng sau')]).toEqual([false, true])
    cleanup()
    show(hr)
    page('/?month=2027-04')
    expect(disabled('Tháng sau')).toBe(false)
  })

  it('leads a manager back to the home page, which the menu does not', () => {
    page('/hr/my/team?month=2027-01')
    expect(screen.getByRole('link', { name: 'Về Chấm công' }).getAttribute('href')).toBe('/hr/my/home')
    cleanup()
    page('/hr/team-calendar?month=2027-01')
    expect(screen.queryByRole('link', { name: 'Về Chấm công' })).toBeNull()
  })

  it('offers no department to a manager', () => {
    page()
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('lets a department that is refused be taken off', () => {
    vi.mocked(api.useTeamCalendar).mockReturnValue({ ...answer(team), data: null, error: { kind: 'validation', title: 'Phòng ban này không có nhân viên đang làm.' } } as unknown as Query<TeamCalendar>)
    page('/?month=2027-01&department=Old')
    fireEvent.change(screen.getByRole('combobox', { name: 'Phòng ban' }), { target: { value: '' } })
    expect(address()).toBe('?month=2027-01')
  })

  it('keeps the month on screen, marked busy, while another loads', () => {
    vi.mocked(api.useTeamCalendar).mockReturnValue(answer(team, { loading: true }))
    page('/?month=2027-02')
    expect(screen.getByRole('table', { name: 'Lịch nghỉ tháng 01/2027' }).closest('[aria-busy="true"]')).toBeTruthy()
  })
})

describe('a month that is not all there', () => {
  it('says that nobody is away', () => {
    show({ ...hr, people: [] })
    page()
    expect(screen.getByText('Không ai nghỉ trong tháng 01/2027.')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('says that a list is cut', () => {
    show({ ...hr, more: true })
    page()
    expect(screen.getByText(/chỉ hiện một phần/)).toBeTruthy()
  })
})
