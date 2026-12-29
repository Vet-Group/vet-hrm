// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { EmployeeRow, LeaveToSubmit, MyRequests, RequestDetail, RequestPreview, RequestTeam, RequestTypes } from '../../types/hr'
import { HrLeaveToSubmit } from './leave-to-submit'
import { HrMyRequests } from './my-requests'
import { HrRequestDetail } from './request-detail'
import { HrRequestForm } from './request-form'
import { HrSettings } from './settings'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useMyCalendar: vi.fn(() => ({ data: { employee: true, holidays: [], half_saturdays: [], mine: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useMyRequests: vi.fn(),
  useMyDirectLeaves: vi.fn(() => ({ data: { employee: true, year: 2026, leaves: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useRequestTypes: vi.fn(),
  useRequestDetail: vi.fn(),
  useLeaveToSubmit: vi.fn(),
  useRequestPreview: vi.fn(),
  useHrEmployees: vi.fn(),
  useHrOps: vi.fn(() => true),
  useHrPage: vi.fn(() => true),
}))

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))

const run = vi.fn()
beforeEach(() => {
  run.mockReset()
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
  vi.mocked(api.useRequestPreview).mockReturnValue(answer<RequestPreview | null>(null) as Query<RequestPreview>)
})
afterEach(cleanup)

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

const page = (element: React.ReactNode, path = '/', route = '*') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={route} element={element} />
        <Route path="*" element={<h1>elsewhere</h1>} />
      </Routes>
    </MemoryRouter>,
  )

describe('my requests', () => {
  const data: MyRequests = {
    employee: true,
    rows: [
      {
        doctype: 'VET HR Request',
        name: 'VHR-00002',
        label: 'Tăng ca',
        session: null,
        start: '2027-01-04 18:00:00',
        end: '2027-01-04 20:00:00',
        status: 'Pending',
        waiting_on: 'Quản lý trực tiếp',
        approver_name: 'Le Van Quan',
        progress: { step: 1, steps: 2 },
        creation: '2027-01-04 09:00:00',
      },
      {
        doctype: 'VET HR Request',
        name: 'VHR-00001',
        label: 'Nghỉ phép (≤ 3 ngày)',
        session: 'Cả ngày',
        start: '2027-01-05 00:00:00',
        end: '2027-01-06 23:59:59',
        status: 'Approved',
        waiting_on: null,
        approver_name: null,
        creation: '2027-01-03 09:00:00',
      },
    ],
  }

  it('lists the own requests with where each waits and how far it got', () => {
    vi.mocked(api.useMyRequests).mockReturnValue(answer(data))
    page(<HrMyRequests />)
    const list = screen.getByRole('list', { name: 'Đơn từ của tôi' })
    const first = within(list).getAllByRole('link')[0]
    expect(first?.getAttribute('href')).toBe('/hr/my/requests/VHR-00002')
    expect(first?.textContent).toContain('Bước 1/2 · Chờ Quản lý trực tiếp (Le Van Quan)')
    expect(first?.textContent).toContain('04/01/2027 18:00 – 20:00')
    expect(within(list).getAllByRole('link')[1]?.textContent).toContain('05/01/2027 – 06/01/2027 · Cả ngày')
    expect(screen.getByRole('link', { name: 'Tạo đơn' }).getAttribute('href')).toBe('/hr/my/requests/new')
  })

  it('lists the requests of the year the address names, and of the one chosen', () => {
    const old = { ...data.rows[1]!, name: 'VHR-00000', start: '2026-12-30 00:00:00', end: '2027-01-02 23:59:59', creation: '2027-01-02 09:00:00' }
    vi.mocked(api.useMyRequests).mockReturnValue(answer({ ...data, rows: [...data.rows, old] }))
    page(<HrMyRequests />, '/?year=2026')
    const rows = () => within(screen.getByRole('list', { name: 'Đơn từ của tôi' })).getAllByRole('link').map((link) => link.getAttribute('href'))
    expect(rows()).toEqual(['/hr/my/requests/VHR-00000'])
    fireEvent.change(screen.getByLabelText('Năm'), { target: { value: '2027' } })
    expect(rows()).toEqual(['/hr/my/requests/VHR-00002', '/hr/my/requests/VHR-00001'])
    fireEvent.change(screen.getByLabelText('Năm'), { target: { value: '' } })
    expect(rows()).toHaveLength(3)
  })

  it('says so when there is none, with one button to file one', () => {
    vi.mocked(api.useMyRequests).mockReturnValue(answer({ ...data, rows: [] }))
    page(<HrMyRequests />)
    expect(screen.getByText('Chưa có đơn nào.')).toBeTruthy()
    expect(screen.getAllByRole('link', { name: 'Tạo đơn' })).toHaveLength(1)
  })

  it('keeps the button in place while the list loads', () => {
    vi.mocked(api.useMyRequests).mockReturnValue({ data: null, loading: true, error: null, offline: false, reload: () => {} })
    page(<HrMyRequests />)
    expect(screen.getByRole('link', { name: 'Tạo đơn' })).toBeTruthy()
  })

  it('files nothing for a login without an employee', () => {
    vi.mocked(api.useMyRequests).mockReturnValue(answer({ employee: false, rows: [] }))
    page(<HrMyRequests />)
    expect(screen.getByText('Tài khoản của bạn chưa gắn với hồ sơ nhân viên.')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Tạo đơn' })).toBeNull()
  })
})

describe('the request form', () => {
  const types: RequestTypes = {
    employee: 'HR-EMP-00001',
    employee_name: 'Nguyen Van Thu',
    manager_name: 'Le Van Quan',
    advance_kinds: ['Ứng lương', 'Ứng thưởng'],
    design_items: ['Banner', 'Mockup'],
    types: [
      { name: 'Tăng ca thiết kế', request_group: 'V. LIÊN QUAN', target_doctype: 'VET HR Request', may_use_annual_leave: 0, is_health: 0, is_overtime: 0, steps: ['Quản lý trực tiếp', 'HCNS'], steps_with_annual_leave: null, at_one_time: false, max_days: null, part_day_cong: null, has_items: true },
      { name: 'Tăng ca', request_group: 'V. LIÊN QUAN', target_doctype: 'VET HR Request', may_use_annual_leave: 0, is_health: 0, is_overtime: 1, steps: ['Quản lý trực tiếp', 'HCNS'], steps_with_annual_leave: null, at_one_time: false, max_days: null, part_day_cong: null, has_items: false },
      { name: 'Nghỉ Ốm đau (Bản thân)', request_group: 'III. BHXH', target_doctype: 'Leave Application', may_use_annual_leave: 0, is_health: 1, is_overtime: 0, steps: ['Quản lý trực tiếp', 'HCNS'], steps_with_annual_leave: null, at_one_time: false, max_days: null, part_day_cong: null, has_items: false },
      { name: 'Nghỉ phép nửa ngày', request_group: 'I. NGHỈ', target_doctype: 'Leave Application', may_use_annual_leave: 1, is_health: 0, is_overtime: 0, steps: ['Quản lý trực tiếp'], steps_with_annual_leave: null, at_one_time: false, max_days: 0.5, part_day_cong: null, has_items: false },
      { name: 'Nghỉ phép (≤ 3 ngày)', request_group: 'IV. NGHỈ', target_doctype: 'Leave Application', may_use_annual_leave: 1, is_health: 0, is_overtime: 0, steps: ['Quản lý trực tiếp'], steps_with_annual_leave: null, at_one_time: false, max_days: 3, part_day_cong: null, has_items: false },
      { name: 'Giải trình công', request_group: 'V. LIÊN QUAN', target_doctype: 'VET HR Request', may_use_annual_leave: 0, is_health: 0, is_overtime: 0, steps: ['Quản lý trực tiếp', 'HCNS'], steps_with_annual_leave: null, at_one_time: true, max_days: null, part_day_cong: null, has_items: false },
      { name: 'Đi trễ', request_group: 'V. LIÊN QUAN', target_doctype: 'VET HR Request', may_use_annual_leave: 1, is_health: 0, is_overtime: 0, steps: ['Quản lý trực tiếp'], steps_with_annual_leave: ['Quản lý trực tiếp', 'HCNS'], at_one_time: true, max_days: null, part_day_cong: null, has_items: false },
    ],
  }

  beforeEach(() => vi.mocked(api.useRequestTypes).mockReturnValue(answer(types)))

  const picker = () => screen.getByRole('group', { name: 'Loại đơn' })
  const choose = (value: string) => {
    const change = screen.queryByRole('button', { name: 'Đổi loại đơn' })
    if (change) fireEvent.click(change)
    fireEvent.click(within(picker()).getByRole('button', { name: value.replace(/^\w+:/, '') }))
  }
  const overtime = (day: string, from: string, to: string) => {
    fireEvent.change(screen.getByLabelText('Ngày'), { target: { value: day } })
    fireEvent.change(screen.getByLabelText('Từ'), { target: { value: from } })
    fireEvent.change(screen.getByLabelText('Đến'), { target: { value: to } })
  }

  it('keeps what was typed when the type changes, but never sends a reason with a health request', () => {
    page(<HrRequestForm />)
    choose('type:Tăng ca')
    fireEvent.change(screen.getByLabelText('Ngày'), { target: { value: '2027-01-04' } })
    fireEvent.change(screen.getByLabelText('Lý do'), { target: { value: 'Giao hàng gấp' } })
    choose('type:Đi trễ')
    expect((screen.getByLabelText('Ngày') as HTMLInputElement).value).toBe('2027-01-04')
    expect((screen.getByLabelText('Lý do') as HTMLTextAreaElement).value).toBe('Giao hàng gấp')
  })

  it('keeps the typed form when a later read fails', () => {
    const screenOf = () => (
      <MemoryRouter>
        <HrRequestForm />
      </MemoryRouter>
    )
    const view = render(screenOf())
    choose('type:Tăng ca')
    fireEvent.change(screen.getByLabelText('Lý do'), { target: { value: 'Giao hàng gấp' } })
    vi.mocked(api.useRequestTypes).mockReturnValue({ data: null, loading: false, error: null, offline: true, reload: () => {} })
    view.rerender(screenOf())
    expect(screen.getByText('Không có mạng')).toBeTruthy()
    expect((screen.getByLabelText('Lý do') as HTMLTextAreaElement).value).toBe('Giao hàng gấp')
  })

  it('asks before leaving with unsent input, and only then', () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
    page(
      <>
        <a href="/away">Rời đi</a>
        <HrRequestForm />
      </>,
    )
    const click = () => fireEvent.click(screen.getByRole('link', { name: 'Rời đi' }))
    click()
    expect(ask).not.toHaveBeenCalled()
    choose('type:Tăng ca')
    fireEvent.change(screen.getByLabelText('Lý do'), { target: { value: 'Giao hàng gấp' } })
    expect(click()).toBe(false)
    expect(ask).toHaveBeenCalledOnce()
    ask.mockRestore()
  })

  it('opens on the type the address names, and on none when the person may not file it', () => {
    page(<HrRequestForm />, api.newLeavePath)
    expect(within(picker()).getByText('Nghỉ phép')).toBeTruthy()
    expect(screen.getByLabelText('Từ ngày')).toBeTruthy()
    cleanup()
    page(<HrRequestForm />, '/hr/my/requests/new?type=Khác')
    expect(screen.queryByRole('button', { name: 'Đổi loại đơn' })).toBeNull()
    expect(screen.queryByLabelText('Lý do')).toBeNull()
  })

  it('names the person HR files for in the picker alone, and keeps them there after another search', () => {
    const row = { name: 'HR-EMP-00001', employee_name: 'Nguyen Van Thu', department: null } as EmployeeRow
    vi.mocked(api.useHrEmployees).mockImplementation((_, search) => answer({ rows: search ? [] : [row], total: search ? 0 : 1 }))
    page(<HrRequestForm onBehalf />)
    const picker = screen.getByLabelText('Nhân viên') as HTMLSelectElement
    fireEvent.change(picker, { target: { value: 'HR-EMP-00001' } })
    expect(screen.getAllByText('Nguyen Van Thu')).toHaveLength(1)
    fireEvent.change(screen.getByLabelText('Tìm nhân viên'), { target: { value: 'khac' } })
    expect(picker.selectedOptions[0]?.textContent).toBe('Nguyen Van Thu')
    expect(screen.getByLabelText('Loại đơn')).toBeTruthy()
  })

  it('says that the employees could not be read, with a retry', () => {
    const reload = vi.fn()
    vi.mocked(api.useHrEmployees).mockReturnValue({ data: null, loading: false, error: { kind: 'server', status: 500, title: 'Lỗi máy chủ.', detail: null }, offline: false, reload })
    page(<HrRequestForm onBehalf />)
    expect(screen.getByText('Lỗi máy chủ.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }))
    expect(reload).toHaveBeenCalled()
  })

  it('asks for the type first, with nothing to send before one is chosen', () => {
    page(<HrRequestForm />)
    expect(screen.queryByLabelText('Lý do')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Gửi đơn' })).toBeNull()
    choose('type:Đi trễ')
    expect(screen.getByRole('button', { name: 'Gửi đơn' })).toBeTruthy()
  })

  it('brings the first wrong field into view at every press, and the answer when the server refuses', async () => {
    const seen: Element[] = []
    Object.assign(Element.prototype, { scrollIntoView(this: Element) { seen.push(this) } }) // jsdom has no layout
    try {
      run.mockRejectedValue({ kind: 'server', status: 500, title: 'Lỗi máy chủ.' })
      page(<HrRequestForm />)
      choose('type:Tăng ca')
      expect(seen).toEqual([])
      const start = screen.getByLabelText('Ngày')
      const send = screen.getByRole('button', { name: 'Gửi đơn' })
      fireEvent.click(send)
      expect(seen).toEqual([start])
      expect(document.activeElement).toBe(start)
      fireEvent.click(send)
      expect(seen).toEqual([start, start])
      overtime('2027-01-04', '18:00', '20:00')
      expect(seen).toHaveLength(2)
      fireEvent.click(send)
      await screen.findByText('Lỗi máy chủ.')
      await waitFor(() => expect(seen).toHaveLength(3)) // the scroll is an effect: it can run after the text shows
      expect(seen[2]?.textContent).toContain('Lỗi máy chủ.')
    } finally {
      Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
    }
  })

  it.each([
    ['offline', 0, false],
    ['server', 504, false],
    ['server', 500, true],
  ] as const)('says that nothing was written only when the server answered: %s %i', async (kind, status, certain) => {
    run.mockRejectedValue({ kind, status, title: 'Lỗi mẫu', detail: null })
    page(<HrRequestForm />)
    choose('type:Tăng ca')
    overtime('2027-01-04', '18:00', '20:00')
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await screen.findByText('Lỗi mẫu')
    expect(Boolean(screen.queryByText(/Chưa có gì được ghi/))).toBe(certain)
    expect(Boolean(screen.queryByText(/Chưa rõ thao tác đã được ghi hay chưa/))).toBe(!certain)
  })

  it('shows an overtime request its times, its reason and its two steps, and sends them', async () => {
    run.mockResolvedValue({ name: 'VHR-00009' })
    page(<HrRequestForm />, '/', '/')
    choose('type:Tăng ca')
    expect(screen.queryByLabelText('Buổi')).toBeNull()
    expect(screen.getByText('Quản lý trực tiếp → HR')).toBeTruthy()
    expect(screen.getByText('Le Van Quan')).toBeTruthy()
    overtime('2027-01-04', '18:00', '20:00')
    fireEvent.change(screen.getByLabelText('Lý do'), { target: { value: 'Giao hàng gấp' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalled())
    expect(run).toHaveBeenCalledWith({
      request_type: 'Tăng ca',
      start_at: '2027-01-04 18:00:00',
      end_at: '2027-01-04 20:00:00',
      session: '',
      uses_annual_leave: 0,
      reason: 'Giao hàng gấp',
    })
    await waitFor(() => expect(screen.getByRole('heading', { name: 'elsewhere' })).toBeTruthy())
  })

  it('says that a request for December 2026 changes no pay, and nothing of the kind from January', () => {
    page(<HrRequestForm />, '/', '/')
    choose('type:Tăng ca')
    const note = () => screen.queryByText(/^Công và lương đến hết tháng 12\/2026 tính theo Lark\./)
    expect(note()).toBeNull()
    fireEvent.change(screen.getByLabelText('Ngày'), { target: { value: '2026-12-31' } })
    expect(note()).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Ngày'), { target: { value: '2027-01-04' } })
    expect(note()).toBeNull()
  })

  it('asks a health leave for no reason, and a half day only on one day', () => {
    page(<HrRequestForm />)
    choose('type:Nghỉ Ốm đau (Bản thân)')
    expect(screen.queryByLabelText('Lý do')).toBeNull()
    fireEvent.change(screen.getByLabelText('Từ ngày'), { target: { value: '2027-01-05' } })
    expect(screen.getByLabelText('Buổi')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Đến ngày'), { target: { value: '2027-01-07' } })
    expect(screen.queryByLabelText('Buổi')).toBeNull()
  })

  it('says at once that a leave ends before it starts, and does not send it', () => {
    page(<HrRequestForm />)
    choose('type:Nghỉ Ốm đau (Bản thân)')
    fireEvent.change(screen.getByLabelText('Từ ngày'), { target: { value: '2027-01-10' } })
    fireEvent.change(screen.getByLabelText('Đến ngày'), { target: { value: '2027-01-06' } })
    expect(screen.getByText('Ngày kết thúc phải từ ngày bắt đầu trở đi.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    expect(run).not.toHaveBeenCalled()
  })

  it('offers the types filed last, and sends the days picked on the calendar', async () => {
    run.mockResolvedValue({ name: 'VHR-00011' })
    vi.mocked(api.useRequestTypes).mockReturnValue(answer({ ...types, recent: ['Nghỉ Ốm đau (Bản thân)'] }))
    page(<HrRequestForm />, '/', '/')
    fireEvent.click(screen.getByRole('button', { name: 'Nghỉ Ốm đau (Bản thân)' }))
    fireEvent.change(screen.getByLabelText('Từ ngày'), { target: { value: '2027-01-05' } })
    fireEvent.click(screen.getByRole('button', { name: /^07\/01\/2027/ }))
    expect((screen.getByLabelText('Đến ngày') as HTMLInputElement).value).toBe('2027-01-07')
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith(expect.objectContaining({ start_at: '2027-01-05 00:00:00', end_at: '2027-01-07 23:59:59' })))
  })

  it('asks one day of a type that counts half a day for its session, and warns about the whole day', async () => {
    run.mockResolvedValue({ name: 'VHR-00012' })
    const out: RequestTypes['types'][number] = { ...types.types[1]!, name: 'Ra ngoài trong giờ làm việc', is_overtime: 0, part_day_cong: 0.5 }
    vi.mocked(api.useRequestTypes).mockReturnValue(answer({ ...types, types: [out] }))
    page(<HrRequestForm />, '/', '/')
    choose('type:Ra ngoài trong giờ làm việc')
    fireEvent.change(screen.getByLabelText('Bắt đầu'), { target: { value: '2027-01-04T13:00' } })
    const session = screen.getByRole('combobox', { name: 'Buổi' }) as HTMLSelectElement
    expect(session.value).toBe('')
    expect(session.getAttribute('aria-required')).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    expect(screen.getByText('Chọn buổi Sáng hoặc Chiều.')).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
    expect(screen.queryByText(/thay cho giờ chấm công/)).toBeNull()
    fireEvent.change(session, { target: { value: 'Cả ngày' } })
    expect(screen.getByText(/tổng cộng 0,5 công và thay cho giờ chấm công/)).toBeTruthy()
    fireEvent.change(session, { target: { value: 'Chiều' } })
    expect(screen.queryByText(/thay cho giờ chấm công/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith(expect.objectContaining({ session: 'Chiều' })))
  })

  it('needs no session for several days of such a type, and says what the whole days count', async () => {
    run.mockResolvedValue({ name: 'VHR-00013' })
    const out: RequestTypes['types'][number] = { ...types.types[1]!, name: 'Ra ngoài trong giờ làm việc', is_overtime: 0, part_day_cong: 0.5 }
    vi.mocked(api.useRequestTypes).mockReturnValue(answer({ ...types, types: [out] }))
    page(<HrRequestForm />, '/', '/')
    choose('type:Ra ngoài trong giờ làm việc')
    fireEvent.change(screen.getByLabelText('Bắt đầu'), { target: { value: '2027-01-04T08:00' } })
    fireEvent.change(screen.getByLabelText('Kết thúc'), { target: { value: '2027-01-05T17:00' } })
    expect(screen.getByText(/thay cho giờ chấm công/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith(expect.objectContaining({ session: '' })))
  })

  /** HR files for someone else (`Tạo đơn thay`), who is chosen first: the exact types of annual leave. */
  const forSomeoneElse = () => {
    const row = { name: 'HR-EMP-00001', employee_name: 'Nguyen Van Thu', department: null } as EmployeeRow
    vi.mocked(api.useHrEmployees).mockReturnValue(answer({ rows: [row], total: 1 }))
    page(<HrRequestForm onBehalf />, '/', '/')
    fireEvent.change(screen.getByLabelText('Nhân viên'), { target: { value: row.name } })
  }

  it('keeps HR on the chosen person until the sending has ended', async () => {
    let fail: (failure: unknown) => void = () => {}
    run.mockReturnValue(new Promise((_, reject) => (fail = reject)))
    forSomeoneElse()
    choose('type:Nghỉ phép nửa ngày')
    fireEvent.change(screen.getByLabelText('Ngày nghỉ'), { target: { value: '2027-01-05' } })
    const person = screen.getByLabelText('Nhân viên') as HTMLSelectElement
    expect(person.disabled).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() => expect(person.disabled).toBe(true))
    fail({ kind: 'offline', status: 0, title: 'Mất mạng', detail: null })
    await waitFor(() => expect(person.disabled).toBe(false))
  })

  it('lets HR file a half-day type for one day and one session, the morning first', async () => {
    run.mockResolvedValue({ name: 'VHR-00010' })
    forSomeoneElse()
    choose('type:Nghỉ phép nửa ngày')
    expect(screen.queryByLabelText('Đến ngày')).toBeNull()
    fireEvent.change(screen.getByLabelText('Ngày nghỉ'), { target: { value: '2027-01-05' } })
    expect(screen.queryByRole('option', { name: 'Cả ngày' })).toBeNull()
    fireEvent.change(screen.getByLabelText('Buổi'), { target: { value: 'Chiều' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() =>
      expect(run).toHaveBeenCalledWith({
        request_type: 'Nghỉ phép nửa ngày',
        start_at: '2027-01-05 00:00:00',
        end_at: '2027-01-05 23:59:59',
        session: 'Chiều',
        uses_annual_leave: 1,
        reason: '',
        employee: 'HR-EMP-00001',
      }),
    )
  })

  it('takes annual leave unless the switch is turned off, and keeps the steps of the type either way', async () => {
    run.mockResolvedValue({ name: 'VHR-00011' })
    forSomeoneElse()
    choose('type:Nghỉ phép (≤ 3 ngày)')
    const switchBox = screen.getByRole('checkbox', { name: 'Dùng phép năm' }) as HTMLInputElement
    expect(switchBox.checked).toBe(true)
    fireEvent.click(switchBox)
    expect(screen.getByText('Quản lý trực tiếp')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Từ ngày'), { target: { value: '2027-01-05' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith(expect.objectContaining({ request_type: 'Nghỉ phép (≤ 3 ngày)', uses_annual_leave: 0 })))
  })

  it('asks an explanation of the punches for one day and its session, which it does not assume', async () => {
    run.mockResolvedValue({ name: 'VHR-00013' })
    page(<HrRequestForm />, '/', '/')
    choose('type:Giải trình công')
    expect(screen.queryByLabelText('Kết thúc')).toBeNull()
    expect(screen.getByRole('option', { name: 'Cả ngày' })).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Ngày'), { target: { value: '2027-01-05' } })
    const session = screen.getByRole<HTMLSelectElement>('combobox', { name: 'Buổi' })
    expect([session.value, session.getAttribute('aria-required')]).toEqual(['', 'true'])
    expect(vi.mocked(api.useRequestPreview).mock.lastCall?.[0]).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    expect(screen.getByRole('alert').textContent).toBe('Chọn buổi.')
    expect(document.activeElement).toBe(session)
    expect(run).not.toHaveBeenCalled()
    fireEvent.change(session, { target: { value: 'Cả ngày' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() =>
      expect(run).toHaveBeenCalledWith(expect.objectContaining({ request_type: 'Giải trình công', start_at: '2027-01-05 00:00:00', end_at: '2027-01-05 00:00:00', session: 'Cả ngày' })),
    )
  })

  it('asks a late arrival for a day and a morning or an afternoon, and adds HR when it takes annual leave', async () => {
    run.mockResolvedValue({ name: 'VHR-00012' })
    page(<HrRequestForm />, '/', '/')
    choose('type:Đi trễ')
    expect(screen.queryByLabelText('Bắt đầu')).toBeNull()
    expect(screen.queryByLabelText('Kết thúc')).toBeNull()
    expect(screen.queryByRole('option', { name: 'Cả ngày' })).toBeNull()
    expect(screen.getByText('Quản lý trực tiếp')).toBeTruthy()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Dùng phép năm' }))
    expect(screen.getByText('Quản lý trực tiếp → HR')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Ngày'), { target: { value: '2027-01-05' } })
    fireEvent.change(screen.getByLabelText('Buổi'), { target: { value: 'Chiều' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() =>
      expect(run).toHaveBeenCalledWith({
        request_type: 'Đi trễ',
        start_at: '2027-01-05 00:00:00',
        end_at: '2027-01-05 00:00:00',
        session: 'Chiều',
        uses_annual_leave: 1,
        reason: '',
      }),
    )
  })

  it('says what a request would count once its dates are chosen, and asks nothing before', () => {
    vi.mocked(api.useRequestPreview).mockReturnValue(answer<RequestPreview>({ employee: true, cong: 0.5, leave_days: 0.5, leave_type: 'Phép năm' }))
    page(<HrRequestForm />, '/', '/')
    choose('type:Nghỉ phép')
    expect(vi.mocked(api.useRequestPreview).mock.lastCall?.[0]).toBeNull()
    fireEvent.change(screen.getByLabelText('Từ ngày'), { target: { value: '2027-01-05' } })
    fireEvent.change(screen.getByLabelText('Buổi'), { target: { value: 'Sáng' } })
    expect(vi.mocked(api.useRequestPreview).mock.lastCall?.[0]).toEqual({
      request_type: 'Nghỉ phép',
      start_at: '2027-01-05 00:00:00',
      end_at: '2027-01-05 23:59:59',
      session: 'Sáng',
      uses_annual_leave: 1,
    })
    expect(screen.getByRole('status', { name: 'Xem trước' }).textContent).toBe('Đơn này cộng 0,5 công, trừ 0,5 ngày phép năm.')
  })

  it('says how many days lie outside the employment dates, and the leave the request still takes', () => {
    vi.mocked(api.useRequestPreview).mockReturnValue(answer<RequestPreview>({ employee: true, cong: 0, leave_days: 0.5, leave_type: 'Phép năm', outside_days: 1 }))
    page(<HrRequestForm />, '/', '/')
    choose('type:Nghỉ phép')
    fireEvent.change(screen.getByLabelText('Từ ngày'), { target: { value: '2027-01-05' } })
    expect(screen.getByRole('status', { name: 'Xem trước' }).textContent).toBe('Đơn này cộng 0 công, trừ 0,5 ngày phép năm. 1 ngày trước ngày vào làm hoặc sau ngày nghỉ việc không cộng công.')
  })

  it('lists items and quantities of designer overtime for one day, with no time and no price', async () => {
    run.mockResolvedValue({ name: 'VHR-00010' })
    page(<HrRequestForm />, '/', '/')
    choose('type:Tăng ca thiết kế')
    expect(screen.queryByLabelText('Bắt đầu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    expect(screen.getByText('Chọn ngày tăng ca.')).toBeTruthy()
    expect(screen.getByText('Chọn hạng mục.')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Ngày tăng ca'), { target: { value: '2027-01-04' } })
    fireEvent.change(screen.getByLabelText('Hạng mục 1'), { target: { value: 'Banner' } })
    fireEvent.change(screen.getByLabelText('Số lượng 1'), { target: { value: '1001' } })
    fireEvent.click(screen.getByRole('button', { name: 'Thêm hạng mục' }))
    fireEvent.change(screen.getByLabelText('Hạng mục 2'), { target: { value: 'Banner' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    expect(screen.getByText('Nhập số nguyên từ 1 đến 1.000.')).toBeTruthy()
    expect(screen.getByText('Hạng mục này đã chọn. Gộp số lượng vào một dòng.')).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Số lượng 1'), { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText('Hạng mục 2'), { target: { value: 'Mockup' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalled())
    expect(run).toHaveBeenCalledWith({
      request_type: 'Tăng ca thiết kế',
      start_at: '2027-01-04 00:00:00',
      end_at: '2027-01-04 23:59:59',
      items: [
        { item: 'Banner', quantity: 3 },
        { item: 'Mockup', quantity: 1 },
      ],
      reason: '',
    })
  })

  it('shows a server refusal in its own words', async () => {
    run.mockRejectedValue({ kind: 'server', title: 'Không gửi được', detail: 'Thứ Bảy là nửa ngày công' })
    page(<HrRequestForm />)
    choose('advance:Ứng lương')
    fireEvent.change(screen.getByLabelText('Ngày ứng'), { target: { value: '2027-01-10' } })
    fireEvent.change(screen.getByLabelText('Số tiền đề nghị (đồng)'), { target: { value: '1000000' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    expect(await screen.findByText('Thứ Bảy là nửa ngày công')).toBeTruthy()
    expect(run).toHaveBeenCalledWith({ kind: 'Ứng lương', advance_date: '2027-01-10', amount: 1000000 })
  })
})

describe('one request', () => {
  const pending: RequestDetail = {
    doctype: 'VET HR Request',
    name: 'VHR-00002',
    label: 'Tăng ca',
    employee: null,
    employee_name: 'Nguyen Van Thu',
    status: 'Pending',
    history: [
      { action: 'created', by: 'Nguyen Van Thu', at: '2027-01-04 09:00:00' },
      { action: 'sent', by: 'Nguyen Van Thu', at: '2027-01-04 09:00:01' },
    ],
    mine: false,
    can_decide: true,
    decide_in_desk: false,
    can_withdraw: false,
    can_cancel: false,
    decision_note: null,
    start: '2027-01-04 18:00:00',
    end: '2027-01-04 20:00:00',
    session: null,
    reason: 'Giao hàng gấp',
    waiting_on: 'Quản lý trực tiếp',
    approver_name: 'Le Van Quan',
    steps: [
      { step: 'Quản lý trực tiếp', state: 'current' },
      { step: 'HCNS', state: 'next' },
    ],
    overtime: { day: 120, night: 0 },
  }

  const reload = vi.fn()
  const open = (doc: RequestDetail) => {
    reload.mockReset()
    vi.mocked(api.useRequestDetail).mockReturnValue({ ...answer(doc), reload })
    page(<HrRequestDetail />, `/requests/${doc.name}`, 'requests/:name')
  }

  it('leads back to the same filtered list after a decision, when opened from it', async () => {
    run.mockResolvedValue({ status: 'Approved', message: 'Đã duyệt đơn.' })
    vi.mocked(api.useRequestDetail).mockReturnValue(answer(pending))
    render(
      <MemoryRouter initialEntries={[{ pathname: `/hr/requests/${pending.name}`, state: { list: '?status=Pending&pages=2' } }]}>
        <Routes>
          <Route path="/hr/requests/:name" element={<HrRequestDetail />} />
        </Routes>
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Duyệt đơn' }))
    expect((await screen.findByRole('link', { name: 'Về danh sách đơn' })).getAttribute('href')).toBe('/hr/requests?status=Pending&pages=2')
  })

  it.each([
    ['the list it was opened from', { path: '/hr/my/duyet', list: '' }, true, '/hr/my/duyet'],
    ['the list a manager may open, when the path is not known', { list: '' }, false, '/hr/my/duyet'],
  ])('leads back to %s', async (_, state, hrPage, href) => {
    vi.mocked(api.useHrPage).mockReturnValue(hrPage)
    run.mockResolvedValue({ status: 'Approved', message: 'Đã duyệt đơn.', next: null })
    vi.mocked(api.useRequestDetail).mockReturnValue(answer(pending))
    render(
      <MemoryRouter initialEntries={[{ pathname: `/hr/requests/${pending.name}`, state }]}>
        <HrRequestDetail />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Duyệt đơn' }))
    expect((await screen.findByRole('link', { name: 'Về danh sách đơn' })).getAttribute('href')).toBe(href)
    vi.mocked(api.useHrPage).mockReturnValue(true)
  })

  it('shows the items and quantities of designer overtime', () => {
    open({ ...pending, label: 'Tăng ca thiết kế', overtime: null, items: [{ item: 'Banner', quantity: 3 }, { item: 'Mockup', quantity: 1000 }] })
    expect(screen.getByRole('region', { name: 'Đơn VHR-00002' }).textContent).toContain('Banner × 3, Mockup × 1.000')
  })

  it('shows the decider what is asked, the reason, then the buttons, and the type and the person in the heading alone', () => {
    open(pending)
    const box = screen.getByRole('region', { name: 'Đơn VHR-00002' })
    const text = box.textContent ?? ''
    expect(screen.getByRole('heading', { name: 'Tăng ca' })).toBeTruthy()
    expect(screen.getByText('VHR-00002 · Nguyen Van Thu')).toBeTruthy()
    expect(text).not.toContain('Nguyen Van Thu')
    expect(text.indexOf('120 phút ngày')).toBeLessThan(text.indexOf('Giao hàng gấp'))
    expect(text.indexOf('Giao hàng gấp')).toBeLessThan(text.indexOf('Duyệt đơn'))
    expect(text).toContain('120 phút ngày · 0 phút đêm')
    expect(within(box).getByRole('button', { name: 'Duyệt đơn' })).toBeTruthy()
    expect(within(box).getByRole('button', { name: 'Từ chối đơn' })).toBeTruthy()
  })

  it('warns the decider when the request asks more annual leave than is left, and still lets them decide', () => {
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: 0.5, asked: 2, over: true } })
    expect(screen.getByRole('alert').textContent).toContain('Vượt phép: còn 0,5, xin 2')
    expect(screen.getByRole('button', { name: 'Duyệt đơn' })).toBeTruthy()
  })

  it('puts the days asked and left in one line when they fit, with no warning', () => {
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: 5, asked: 2, over: false } })
    expect(screen.getByText('Xin 2 ngày, còn 5 ngày')).toBeTruthy()
    expect(screen.queryByText('Dùng phép năm')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  const on = (day: string) => vi.setSystemTime(new Date(`${day}T03:00:00Z`))

  it('says no annual leave is opened, never that 0 days are left or that the balance is exceeded', () => {
    on('2027-02-04')
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: null, asked: 2, over: true } })
    expect(screen.getByRole('alert').textContent).toContain('Đơn xin 2 ngày phép năm, nhưng người này chưa có phép năm 2027')
    expect(screen.getByRole('alert').textContent).toContain('Phép được cộng tự động theo tháng')
    expect(screen.queryByText(/Vượt phép/)).toBeNull()
    vi.useRealTimers()
  })

  it.each(['2026-12-28', '2027-01-04'])('on %s says when the new year opens, not to ask HR for it', (day) => {
    on(day)
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: null, asked: 2, over: true } })
    expect(screen.getByRole('alert').textContent).toContain('Phép năm 2027 mở sau khi trả xong lương tháng 12/2026')
    expect(screen.queryByText(/Báo HR/)).toBeNull()
    vi.useRealTimers()
  })

  const years = (next: number | null) => [
    { year: 2026, balance: 1, asked: 1 },
    { year: 2027, balance: next, asked: 0.5 },
  ]

  it('names the days asked and left of each year for a leave over two years', () => {
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: 1, asked: 1.5, over: false, years: years(10) } })
    expect(screen.getByText('Năm 2026: xin 1 ngày, còn 1 ngày. Năm 2027: xin 0,5 ngày, còn 10 ngày.')).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('warns with the figures of both years when one of them is short or not opened', () => {
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: 1, asked: 1.5, over: true, years: years(0.25) } })
    expect(screen.getByRole('alert').textContent).toContain('Vượt phép năm: xin 1,5 ngày qua hai năm')
    expect(screen.getByRole('alert').textContent).toContain('Năm 2027: xin 0,5 ngày, còn 0,25 ngày.')
    cleanup()
    on('2026-12-28')
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: null, asked: 1.5, over: true, years: years(null) } })
    expect(screen.getByRole('alert').textContent).toContain('người này chưa có phép năm 2027')
    expect(screen.getByRole('alert').textContent).toContain('Năm 2027: xin 0,5 ngày, chưa có phép.')
    expect(screen.getByRole('alert').textContent).toContain('Phép năm 2027 mở sau khi trả xong lương tháng 12/2026')
    vi.useRealTimers()
  })

  it('names the year of the days when a leave over two years takes them of the second only', () => {
    open({ ...pending, uses_annual_leave: true, start: '2026-12-31 00:00:00', annual_leave: { balance: 0.5, asked: 1, over: true, years: [{ year: 2027, balance: 0.5, asked: 1 }] } })
    expect(screen.getByRole('alert').textContent).toContain('Vượt phép: còn 0,5, xin 1')
    expect(screen.getByRole('alert').textContent).toContain('Năm 2027: xin 1 ngày, còn 0,5 ngày.')
    expect(screen.queryByText(/qua hai năm/)).toBeNull()
  })

  it('warns that a closed year cannot be compared, without the two balances that may hold the same day', () => {
    const [first, second] = years(1)
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: 1, asked: 1.5, over: false, years: [{ ...first!, closed: true }, second!] } })
    expect(screen.getByRole('alert').textContent).toContain('phép năm 2026 đã đóng')
    expect(screen.getByRole('alert').textContent).toContain('không duyệt được đơn này nữa')
    // Only the days of the closed year, not the 1.5 days of the whole request.
    expect(screen.getByRole('alert').textContent).toContain('Đơn xin 1 ngày của phép năm 2026')
    expect(screen.getByRole('alert').textContent).toContain('trừ 1 ngày này vào phép năm 2027')
    expect(screen.getByRole('alert').textContent).not.toMatch(/1,5|Leave Adjustment/)
    expect(screen.queryByText(/còn 1 ngày/)).toBeNull()
  })

  it('warns the same for a request that lies wholly in a closed year', () => {
    open({ ...pending, uses_annual_leave: true, annual_leave: { balance: 1, asked: 0.25, over: false, years: [{ year: 2026, balance: 1, asked: 0.25, closed: true }] } })
    expect(screen.getByRole('alert').textContent).toContain('Đơn xin 0,25 ngày của phép năm 2026 đã đóng')
    expect(screen.queryByText(/còn 1 ngày/)).toBeNull()
  })

  it('says the workdays follow tonight only when the server says so', () => {
    const approved = { ...pending, status: 'Approved', can_decide: false, waiting_on: null, approver_name: null }
    open({ ...approved, workday_tonight: true })
    expect(screen.getByText('Công sẽ cập nhật sau lượt tính đêm nay')).toBeTruthy()
    cleanup()
    open({ ...approved, workday_tonight: false })
    expect(screen.queryByText(/lượt tính đêm nay/)).toBeNull()
  })

  const lines = () => within(screen.getByRole('region', { name: 'Tiến trình' })).getAllByRole('listitem').map((item) => item.textContent)

  it('tells what happened, the step it waits on with its approver, and the steps to come, in one list', () => {
    open(pending)
    expect(screen.getAllByText(/Le Van Quan/)).toHaveLength(1)
    expect(lines()).toEqual(['Gửi đơnNguyen Van Thu04/01/2027 09:00', 'Đang chờ Quản lý trực tiếpLe Van Quan', 'HRChưa tới'])
    expect(screen.getByText('Đang chờ Quản lý trực tiếp').closest('li')?.getAttribute('aria-current')).toBe('step')
  })

  it('tells HR alone how to give a waiting request to another manager', () => {
    open({ ...pending, can_decide: false, can_cancel: true })
    expect(screen.getByText(/Người duyệt vắng\?/).closest('li')?.getAttribute('aria-current')).toBe('step')
    cleanup()
    open({ ...pending, can_decide: false, can_cancel: true, approver_name: null })
    expect(screen.queryByText(/Người duyệt vắng\?/)).toBeNull()
    cleanup()
    open({ ...pending, can_decide: false, can_cancel: false })
    expect(screen.queryByText(/Người duyệt vắng\?/)).toBeNull()
    cleanup()
    open({ ...pending, can_cancel: true }) // the reader decides it themselves
    expect(screen.queryByText(/Người duyệt vắng\?/)).toBeNull()
  })

  it('keeps filing and sending apart when another person or another minute did it', () => {
    open({ ...pending, steps: [], history: [pending.history[0]!, { action: 'sent', by: 'Pham Thi Nhan Su', at: '2027-01-04 09:00:30' }] })
    expect(lines()).toEqual(['Tạo đơnNguyen Van Thu04/01/2027 09:00', 'Gửi duyệtPham Thi Nhan Su04/01/2027 09:00'])
    cleanup()
    open({ ...pending, steps: [], history: [pending.history[0]!, { action: 'sent', by: 'Nguyen Van Thu', at: '2027-01-04 09:01:00' }] })
    expect(lines()).toHaveLength(2)
  })

  it('names each step once: a decided one with its person and note, one the history lacks alone, one never reached as such', () => {
    const decided = { ...pending, can_decide: false, waiting_on: null, approver_name: null }
    const approved = { action: 'approved' as const, step: 'Quản lý trực tiếp', by: 'Le Van Quan', at: '2027-01-05 08:00:00', note: 'Đã trao đổi' }
    open({ ...decided, status: 'Approved', history: [...pending.history, approved], steps: [{ step: 'Quản lý trực tiếp', state: 'done' }, { step: 'HCNS', state: 'done' }] })
    expect(lines().slice(1)).toEqual(['Duyệt · Quản lý trực tiếpLe Van Quan05/01/2027 08:00Đã trao đổi', 'Duyệt · HR'])
    cleanup()
    open({ ...decided, status: 'Rejected', decision_note: 'Trùng lịch', history: [...pending.history, { ...approved, action: 'rejected', note: 'Trùng lịch' }], steps: [{ step: 'Quản lý trực tiếp', state: 'next' }, { step: 'HCNS', state: 'next' }] })
    expect(lines().slice(1)).toEqual(['Từ chối · Quản lý trực tiếpLe Van Quan05/01/2027 08:00', 'HRKhông tới bước này'])
  })

  it('names who decided in the history, or in the box when the history of a carried request does not', () => {
    const rejected = { ...pending, status: 'Rejected', can_decide: false, waiting_on: null, approver_name: null, steps: [], decided_by: 'Le Van Quan', decided_on: '2027-01-05 08:00:00', decision_note: 'Trùng lịch' }
    open({ ...rejected, history: [...pending.history, { action: 'rejected', by: 'Le Van Quan', at: '2027-01-05 08:00:00', note: 'Trùng lịch' }] })
    const box = () => within(screen.getByRole('region', { name: 'Đơn VHR-00002' }))
    expect(box().queryByText('Người duyệt')).toBeNull()
    expect(box().getByRole('region', { name: 'Lý do từ chối' }).textContent).toContain('Trùng lịch')
    expect(screen.getAllByText('Trùng lịch')).toHaveLength(1)
    cleanup()
    open(rejected)
    expect(box().getByText('Người duyệt')).toBeTruthy()
    expect(box().getByText(/05\/01\/2027 08:00/)).toBeTruthy()
  })

  it('shows no warning when the balance is enough', () => {
    open(pending)
    expect(screen.queryByText(/Vượt phép/)).toBeNull()
  })

  it('asks a reason before it rejects, and shows the answer of the server', async () => {
    run.mockResolvedValue({ status: 'Rejected', message: 'Đã từ chối đơn.' })
    open(pending)
    fireEvent.click(screen.getByRole('button', { name: 'Từ chối đơn' }))
    fireEvent.click(screen.getByRole('button', { name: 'Xác nhận từ chối' }))
    expect(screen.getByText('Nhập lý do từ chối.')).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Lý do từ chối'), { target: { value: 'Trùng lịch' } })
    fireEvent.click(screen.getByRole('button', { name: 'Xác nhận từ chối' }))
    expect(await screen.findByText('Đã từ chối đơn.')).toBeTruthy()
    expect(run).toHaveBeenCalledWith({ name: 'VHR-00002', action: 'reject', note: 'Trùng lịch' })
  })

  it('approves in one click and shows the sentence of the server', async () => {
    run.mockResolvedValue({ status: 'Pending', message: 'Đã duyệt. Đơn chuyển sang bước HR.' })
    open(pending)
    fireEvent.click(screen.getByRole('button', { name: 'Duyệt đơn' }))
    expect(await screen.findByText('Đã duyệt. Đơn chuyển sang bước HR.')).toBeTruthy()
    expect(run).toHaveBeenCalledWith({ name: 'VHR-00002', action: 'approve' })
    // An answer that names no next request says nothing about what is left.
    expect(screen.queryByText(/Không thấy đơn nào khác/)).toBeNull()
    // The request is no longer the decider's to read: no reload, the way back to their work instead.
    expect(reload).not.toHaveBeenCalled()
    expect(screen.getByRole('link', { name: 'Về Việc của tôi' }).getAttribute('href')).toBe('/my-work')
  })

  it('names a health request it may not know generically, with no reason', () => {
    open({ ...pending, label: null, reason: null, overtime: null })
    expect(screen.getByRole('heading', { name: 'Đơn riêng tư' })).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Lý do' })).toBeNull()
  })

  it('lets the requester withdraw an open request after a confirmation', async () => {
    run.mockResolvedValue('Cancelled')
    open({ ...pending, mine: true, can_decide: false, can_withdraw: true })
    expect(screen.queryByRole('button', { name: 'Duyệt đơn' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Rút đơn' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Rút đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ doctype: 'VET HR Request', name: 'VHR-00002' }))
    expect(await screen.findByText('Đã rút đơn.')).toBeTruthy()
    expect(reload).toHaveBeenCalled()
  })

  describe('the requests that wait on the reader', () => {
    const docs: Record<string, RequestDetail> = {
      'VHR-00001': { ...pending, name: 'VHR-00001', label: 'Đi trễ', queue: { position: 1, total: 3, previous: null, next: 'VHR-00002' } },
      'VHR-00002': { ...pending, queue: { position: 2, total: 3, previous: 'VHR-00001', next: 'VHR-00003' } },
      'VHR-00003': { ...pending, name: 'VHR-00003', label: 'Công tác', queue: { position: 3, total: 3, previous: 'VHR-00002', next: null } },
    }
    /** Opens one of them; the answer renders the page again. */
    const work = (name: string, read = (asked: string): Query<RequestDetail> => answer(docs[asked]!)) => {
      vi.mocked(api.useRequestDetail).mockImplementation(read)
      const tree = () => (
        <MemoryRouter initialEntries={[{ pathname: `/hr/requests/${name}`, state: { list: '?status=Pending' } }]}>
          <Link to="/other">menu</Link>
          <Routes>
            <Route path="/hr/requests/:name" element={<HrRequestDetail />} />
            <Route path="*" element={<h1>elsewhere</h1>} />
          </Routes>
        </MemoryRouter>
      )
      const { rerender } = render(tree())
      return () => rerender(tree())
    }
    const later = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
    afterEach(() => void vi.useRealTimers())

    it('says the place in the queue and leads to the one before and the one after', () => {
      work('VHR-00002')
      const pager = within(screen.getByRole('navigation', { name: 'Đơn chờ bạn duyệt' }))
      expect(pager.getByText('2 / 3')).toBeTruthy()
      expect(pager.getByRole('link', { name: 'Đơn trước' }).getAttribute('href')).toBe('/hr/requests/VHR-00001')
      fireEvent.click(pager.getByRole('link', { name: 'Đơn sau' }))
      expect(screen.getByRole('heading', { name: 'Công tác' })).toBeTruthy()
      expect(screen.queryByRole('link', { name: 'Đơn sau' })).toBeNull()
      expect((screen.getByRole('button', { name: 'Đơn sau' }) as HTMLButtonElement).disabled).toBe(true)
    })

    it('shows no pager when only this one waits', () => {
      open({ ...pending, queue: { position: 1, total: 1, previous: null, next: null } })
      expect(screen.queryByRole('navigation', { name: 'Đơn chờ bạn duyệt' })).toBeNull()
    })

    it('goes on to the next request, says what was decided, and takes the same gesture for no second decision', async () => {
      run.mockResolvedValueOnce({ status: 'Approved', message: 'Đã duyệt đơn của Nguyen Van Thu. Đơn đã được duyệt xong.', next: 'VHR-00003' })
      vi.useFakeTimers()
      work('VHR-00002')
      fireEvent.click(screen.getByRole('button', { name: 'Duyệt đơn' }))
      await later(0)
      expect(screen.getByRole('heading', { name: 'Công tác' })).toBeTruthy()
      expect(screen.getByRole('status', { name: 'Kết quả thao tác' }).textContent).toContain('Đã duyệt đơn của Nguyen Van Thu. Đơn đã được duyệt xong.')
      // The second click of a slow double click lands on the next request.
      const approve = () => screen.getByRole('button', { name: 'Duyệt đơn' })
      expect(approve().getAttribute('aria-disabled')).toBe('true')
      await later(900)
      fireEvent.click(screen.getByRole('button', { name: 'Duyệt đơn' }))
      fireEvent.click(screen.getByRole('button', { name: 'Từ chối đơn' }))
      expect(run).toHaveBeenCalledOnce()
      expect(screen.queryByLabelText('Lý do từ chối')).toBeNull()
      await later(100)
      expect(approve().getAttribute('aria-disabled')).toBeNull()
      run.mockResolvedValueOnce({ status: 'Approved', message: 'Đã duyệt đơn của Nguyen Van Thu.', next: null })
      fireEvent.click(screen.getByRole('button', { name: 'Duyệt đơn' }))
      await later(0)
      expect(screen.getByText('Không thấy đơn nào khác đang chờ bạn duyệt.')).toBeTruthy()
      expect(run).toHaveBeenLastCalledWith({ name: 'VHR-00003', action: 'approve' })
      // The list it all began from is still known, and the last answer stands once.
      expect(screen.getByRole('link', { name: 'Về danh sách đơn' }).getAttribute('href')).toBe('/hr/requests?status=Pending')
      expect(screen.getAllByText(/Đã duyệt đơn của/)).toHaveLength(1)
    })

    it('moves the keyboard to the next request once it can be read', () => {
      const loading: Query<RequestDetail> = { ...answer(docs['VHR-00003']!), data: null, loading: true }
      let shown = loading
      const rerender = work('VHR-00002', (asked) => (asked === 'VHR-00003' ? shown : answer(docs[asked]!)))
      fireEvent.click(screen.getByRole('link', { name: 'Đơn sau' }))
      expect(document.activeElement).toBe(document.body)
      shown = answer(docs['VHR-00003']!)
      rerender()
      expect(document.activeElement).toBe(screen.getByRole('region', { name: 'Công tác · Nguyen Van Thu' }))
    })

    it('locks the pager while a decision is sent, and leaves a person who went away where they are', async () => {
      let send: (value: unknown) => void = () => {}
      run.mockReturnValueOnce(new Promise((done) => (send = done)))
      const rerender = work('VHR-00002')
      fireEvent.click(screen.getByRole('button', { name: 'Duyệt đơn' }))
      vi.mocked(ui.useMutation).mockReturnValue({ run, busy: true })
      rerender()
      expect(screen.queryByRole('link', { name: 'Đơn sau' })).toBeNull()
      expect((screen.getByRole('button', { name: 'Đơn sau' }) as HTMLButtonElement).disabled).toBe(true)
      fireEvent.click(screen.getByRole('link', { name: 'menu' }))
      await act(async () => send({ status: 'Approved', message: 'Đã duyệt đơn của Nguyen Van Thu.', next: 'VHR-00003' }))
      expect(screen.getByRole('heading', { name: 'elsewhere' })).toBeTruthy()
    })

    it('asks before the pager drops a reason that is being typed', () => {
      const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
      work('VHR-00002')
      fireEvent.click(screen.getByRole('button', { name: 'Từ chối đơn' }))
      fireEvent.change(screen.getByLabelText('Lý do từ chối'), { target: { value: 'Trùng lịch' } })
      fireEvent.click(screen.getByRole('link', { name: 'Đơn sau' }))
      expect(ask).toHaveBeenCalledOnce()
      expect((screen.getByLabelText('Lý do từ chối') as HTMLTextAreaElement).value).toBe('Trùng lịch')
      ask.mockReturnValue(true)
      fireEvent.click(screen.getByRole('link', { name: 'Đơn sau' }))
      expect(screen.getByRole('heading', { name: 'Công tác' })).toBeTruthy()
      ask.mockRestore()
    })
  })

  describe('who else of the team is away', () => {
    const leave: RequestDetail = { ...pending, label: 'Nghỉ phép (≤ 3 ngày)', overtime: null, start: '2027-02-17 00:00:00', end: '2027-02-18 23:59:59', session: 'Cả ngày' }
    const team: RequestTeam = {
      from: '2027-02-15',
      to: '2027-02-27',
      size: 6,
      more: false,
      away: [
        { employee_name: 'Tran Thi Lan', from: '2027-02-16', to: '2027-02-19', session: null, status: 'Approved' },
        { employee_name: 'Vo Van Minh', from: '2027-02-17', to: '2027-02-17', session: 'Chiều', status: 'Pending' },
        { employee_name: 'Tran Thi Lan', from: '2027-02-22', to: '2027-02-22', session: 'Sáng', status: 'Pending' },
      ],
    }

    it('shows one row a person above the buttons, their days and status in words, and marks the days asked', () => {
      open({ ...leave, team })
      const strip = screen.getByRole('region', { name: 'Cùng nhóm nghỉ' })
      expect(within(strip).getByRole('heading', { name: 'Cùng nhóm nghỉ (2/6 người)' })).toBeTruthy()
      expect(within(strip).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
        'Tran Thi Lan: 16/02/2027 – 19/02/2027, đã duyệt; 22/02/2027 · Sáng, chờ duyệt',
        'Vo Van Minh: 17/02/2027 · Chiều, chờ duyệt',
      ])
      expect([...strip.querySelectorAll('[data-asked]')].map((day) => day.textContent)).toEqual(['T417', 'T518'])
      // Two weeks without their Sunday, so it fits a phone.
      expect(strip.textContent).not.toContain('CN')
      expect(strip.compareDocumentPosition(screen.getByRole('button', { name: 'Duyệt đơn' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    })

    it('puts a bar on the days of the absence, the 22nd right after the 20th', () => {
      open({ ...leave, team })
      const bars = [...screen.getByRole('region', { name: 'Cùng nhóm nghỉ' }).querySelectorAll<HTMLElement>('[data-status]')]
      expect(bars.map((bar) => [bar.dataset.status, bar.style.gridColumn])).toEqual([['Approved', '2 / span 4'], ['Pending', '7 / span 1'], ['Pending', '3 / span 1']])
    })

    it('says in one line that nobody is, and names the days it knows of a long request', () => {
      open({ ...leave, team: { ...team, away: [] } })
      expect(screen.getByText('Không ai trong nhóm nghỉ những ngày này.')).toBeTruthy()
      expect(screen.queryByRole('region', { name: 'Cùng nhóm nghỉ' })).toBeNull()
      cleanup()
      open({ ...leave, end: '2027-04-30 23:59:59', team: { ...team, away: [] } })
      expect(screen.getByText('Không ai trong nhóm nghỉ trong 14 ngày đầu của đơn.')).toBeTruthy()
    })

    it('says when the list is not whole', () => {
      open({ ...leave, team })
      expect(screen.queryByText(/Có thể còn người khác nghỉ/)).toBeNull()
      cleanup()
      open({ ...leave, team: { ...team, more: true } })
      expect(screen.getByText(/Có thể còn người khác nghỉ/)).toBeTruthy()
    })

    it('folds a long list, so the buttons stay near', () => {
      const away = Array.from({ length: 8 }, (_, index) => ({ ...team.away[0]!, employee_name: `Nguoi ${index}` }))
      open({ ...leave, team: { ...team, away } })
      const people = () => within(screen.getByRole('region', { name: 'Cùng nhóm nghỉ' })).getAllByRole('listitem')
      expect(people()).toHaveLength(5)
      fireEvent.click(screen.getByRole('button', { name: 'Xem thêm 3 người' }))
      expect(people()).toHaveLength(8)
    })
  })

  it('keeps cancelling in a menu while the reader may decide, and still asks first', async () => {
    run.mockResolvedValue('Cancelled')
    open({ ...pending, can_cancel: true })
    expect(screen.queryByRole('button', { name: 'Huỷ đơn' })).toBeNull()
    fireEvent.keyDown(screen.getByRole('button', { name: 'Thêm' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Huỷ đơn' }))
    const dialog = await screen.findByRole('dialog', { name: 'Huỷ đơn này?' })
    expect(run).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Huỷ đơn' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ doctype: 'VET HR Request', name: 'VHR-00002' }))
    cleanup()
    open({ ...pending, status: 'Approved', can_decide: false, can_cancel: true })
    expect(screen.getByRole('button', { name: 'Huỷ đơn' })).toBeTruthy()
  })

  it('tells the requester how to change an approved request that has not ended, and no one else', () => {
    const line = /Báo HR để HR huỷ, rồi gửi đơn mới/
    const approved: RequestDetail = { ...pending, mine: true, status: 'Approved', can_decide: false, end: '2999-01-01 00:00:00' }
    open(approved)
    expect(screen.getByText(line)).toBeTruthy()
    for (const other of [{ end: '2000-01-01 00:00:00' }, { mine: false }, { status: 'Pending' as const }, { can_cancel: true }]) {
      cleanup()
      open({ ...approved, ...other })
      expect(screen.queryByText(line)).toBeNull()
    }
  })

  it('sends HR to the submitted leave that keeps the approval from being cancelled', () => {
    open({ ...pending, status: 'Approved', can_decide: false, leave_application: 'HR-LAP-2027-00001', leave_submitted: true })
    expect(screen.getByRole('link', { name: 'Mở đơn nghỉ trong Desk' }).getAttribute('href')).toBe('/desk/leave-application/HR-LAP-2027-00001')
    expect(screen.queryByRole('button', { name: 'Huỷ đơn' })).toBeNull()
  })

  it('sends the decider of an advance to the Desk, where its amount is', () => {
    open({ ...pending, doctype: 'VET Salary Advance', name: 'VSA-00001', label: 'Ứng lương', is_advance: true, can_decide: false, decide_in_desk: true, steps: [], overtime: null, reason: null })
    expect(screen.getByRole('link', { name: 'Mở trong Desk để duyệt' }).getAttribute('href')).toBe('/desk/vet-salary-advance/VSA-00001')
    expect(screen.queryByRole('button', { name: 'Duyệt đơn' })).toBeNull()
  })
})

describe('leave to submit', () => {
  const rows: LeaveToSubmit[] = [{ name: 'HR-LAP-00001', employee_name: 'Nguyen Van Thu', request_type: 'Nghỉ phép (≤ 3 ngày)', from_date: '2027-01-05', to_date: '2027-01-06', days: 2 }]

  it('lists approved leave and posts one', async () => {
    run.mockResolvedValue({ name: 'HR-LAP-00001', message: 'Đã ghi sổ phép HR-LAP-00001.' })
    vi.mocked(api.useLeaveToSubmit).mockReturnValue(answer(rows))
    page(<HrLeaveToSubmit />)
    const list = screen.getByRole('list', { name: 'Phép chờ ghi sổ' })
    expect(within(list).getByText(/05\/01\/2027 – 06\/01\/2027 · 2 ngày/)).toBeTruthy()
    fireEvent.click(within(list).getByRole('button', { name: 'Ghi sổ phép' }))
    expect(run).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Ghi sổ phép này?' })).getByRole('button', { name: 'Ghi sổ phép' }))
    expect(await screen.findByText('Đã ghi sổ phép HR-LAP-00001.')).toBeTruthy()
    expect(run).toHaveBeenCalledWith({ name: 'HR-LAP-00001' })
  })

  it('says so when nothing waits', () => {
    vi.mocked(api.useLeaveToSubmit).mockReturnValue(answer([]))
    page(<HrLeaveToSubmit />)
    expect(screen.getByText('Không có phép chờ ghi sổ.')).toBeTruthy()
  })
})

describe('the settings', () => {
  it('links each master to its Desk list', () => {
    page(<HrSettings />)
    expect(screen.getAllByText('Mở trong Desk')).toHaveLength(1)
    expect(screen.getByRole('link', { name: /Loại đơn/ }).getAttribute('href')).toBe('/desk/vet-request-type')
    expect(screen.getByRole('link', { name: /Cài đặt công/ }).getAttribute('href')).toBe('/desk/vet-hr-settings')
  })
})
