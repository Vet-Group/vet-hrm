// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { AnnualYear, RequestPreview, RequestType, RequestTypes } from '../../types/hr'
import { HrRequestForm } from './request-form'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useMyCalendar: vi.fn(() => ({ data: { employee: true, holidays: [], half_saturdays: [], mine: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useRequestTypes: vi.fn(),
  useRequestPreview: vi.fn(),
}))
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))

const run = vi.fn()
const answer = <T,>(data: T, over: Partial<Query<T>> = {}): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {}, ...over })
const type = (name: string, over: Partial<RequestType> = {}): RequestType => ({
  name,
  request_group: 'V. LIÊN QUAN',
  target_doctype: 'VET HR Request',
  may_use_annual_leave: 0,
  is_health: 0,
  is_overtime: 0,
  steps: ['Quản lý trực tiếp', 'HCNS'],
  steps_with_annual_leave: null,
  at_one_time: false,
  max_days: null,
  part_day_cong: null,
  has_items: false,
  ...over,
})
const leave = (name: string, over: Partial<RequestType>) => type(name, { request_group: 'IV. NGHỈ', target_doctype: 'Leave Application', may_use_annual_leave: 1, steps: ['Quản lý trực tiếp'], ...over })
const HALF = 'Nghỉ phép nửa ngày (0.5 ngày)'
const SHORT = 'Nghỉ phép (≤ 3 ngày)'
const LONG = 'Nghỉ phép (trên 3 ngày)'
const TYPES: RequestTypes = {
  employee: 'HR-EMP-00001',
  employee_name: 'Nguyen Van Thu',
  manager_name: 'Le Van Quan',
  advance_kinds: ['Ứng lương'],
  design_items: [],
  types: [
    type('Tăng ca', { is_overtime: 1 }),
    type('Giải trình công', { at_one_time: true }),
    type('Đi trễ', { at_one_time: true, may_use_annual_leave: 1, steps: ['Quản lý trực tiếp'] }),
    leave(LONG, { steps: ['Quản lý trực tiếp', 'HCNS', 'CEO'] }),
    leave(SHORT, { max_days: 3 }),
    leave(HALF, { max_days: 0.5 }),
    type('Nghỉ Chăm sóc con ốm', { request_group: 'III. BHXH', is_health: 1 }),
  ],
}

const asked = (): Record<string, unknown> | null | undefined => vi.mocked(api.useRequestPreview).mock.lastCall?.[0]
const previews = (data: Partial<RequestPreview> | null) => vi.mocked(api.useRequestPreview).mockReturnValue(answer(data && { employee: true, cong: 1, leave_days: 1, leave_type: 'Phép năm', ...data }) as Query<RequestPreview>)
const form = (query = '', types: RequestTypes = TYPES) => {
  vi.mocked(api.useRequestTypes).mockReturnValue(answer(types))
  render(
    <MemoryRouter initialEntries={[`/hr/my/requests/new${query}`]}>
      <Routes>
        <Route path="/hr/my/requests/new" element={<HrRequestForm />} />
        <Route path="/hr/my/requests" element={<h1>danh sách</h1>} />
        <Route path="*" element={<h1>một đơn</h1>} />
      </Routes>
    </MemoryRouter>,
  )
}
const picker = () => screen.getByRole('group', { name: 'Loại đơn' })
const choose = (name: string) => fireEvent.click(within(picker()).getByRole('button', { name }))
const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const send = (name = 'Gửi đơn') => fireEvent.click(screen.getByRole('button', { name }))

beforeEach(() => {
  run.mockReset()
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
  previews(null)
})
afterEach(cleanup)

describe('the list of types', () => {
  const sections = () => within(picker()).getAllByRole('region').filter((region) => region.getAttribute('aria-label') !== 'Danh sách loại đơn')
  const names = (region: HTMLElement) => within(region).getAllByRole('button').map((button) => button.textContent)

  it('starts with what the person files, then what the company files, and names each type once', () => {
    form('', { ...TYPES, recent: [SHORT, HALF, 'Đi trễ'], common: [SHORT, 'Tăng ca', LONG, 'Đi trễ'] })
    const [usual, ...rest] = sections()
    expect(usual?.getAttribute('aria-label')).toBe('Hay dùng')
    expect(names(usual!)).toEqual(['Nghỉ phép', 'Đi trễ', 'Tăng ca'])
    expect(rest.map((region) => region.getAttribute('aria-label'))).toEqual(['V. LIÊN QUAN', 'III. BHXH', 'Tạm ứng'])
    expect(rest.flatMap(names)).toEqual(['Giải trình công', 'Nghỉ Chăm sóc con ốm', 'Ứng lương'])
  })

  it('finds a type without its marks, the one choice of annual leave by any of its types too', () => {
    form()
    const search = (text: string) => fill('Tìm loại đơn', text)
    search('nghi phep nua ngay')
    expect(within(picker()).getAllByRole('button').map((button) => button.textContent)).toEqual(['Nghỉ phép'])
    search('con om')
    expect(within(picker()).getAllByRole('button').map((button) => button.textContent)).toEqual(['Nghỉ Chăm sóc con ốm'])
    search('xyz')
    expect(screen.getByRole('status').textContent).toBe('Không có loại đơn nào khớp “xyz”.')
  })

  it.each(['phép năm', 'nghỉ nửa ngày', 'không lương', 'phep  nua'])('finds annual leave by the words people type: %s', (words) => {
    form()
    fill('Tìm loại đơn', words)
    expect(within(picker()).getAllByRole('button').map((button) => button.textContent)).toEqual(['Nghỉ phép'])
  })

  it('tells a screen reader how many types a search found, and nothing before one', () => {
    form()
    expect(screen.getByRole('status').textContent).toBe('')
    fill('Tìm loại đơn', 'nghi')
    expect(screen.getByRole('status').textContent).toBe('Có 2 loại đơn.')
  })

  it('folds into the chosen type, and keeps it when the list is opened and closed again', () => {
    form()
    choose('Nghỉ phép')
    expect(screen.queryByLabelText('Tìm loại đơn')).toBeNull()
    expect(document.activeElement).toBe(picker())
    fill('Từ ngày', '2027-01-05')
    fireEvent.click(screen.getByRole('button', { name: 'Đổi loại đơn' }))
    fireEvent.click(within(picker()).getByRole('button', { current: true }))
    expect((screen.getByLabelText('Từ ngày') as HTMLInputElement).value).toBe('2027-01-05')
  })
})

describe('the one choice of annual leave', () => {
  it('files the choice, and shows the type and the steps the server answers', async () => {
    run.mockResolvedValue({ name: 'VHR-1' })
    form()
    choose('Nghỉ phép')
    expect(screen.queryByText('Tính là')).toBeNull()
    previews({ request_type: LONG })
    fill('Từ ngày', '2027-01-04')
    fill('Đến ngày', '2027-01-08')
    expect(asked()).toEqual({ request_type: 'Nghỉ phép', start_at: '2027-01-04 00:00:00', end_at: '2027-01-08 23:59:59', session: 'Cả ngày', uses_annual_leave: 1 })
    expect(screen.getByText(LONG)).toBeTruthy()
    expect(screen.getByText('Quản lý trực tiếp → HR → Ban giám đốc')).toBeTruthy()
    send()
    await screen.findByText('một đơn')
    expect(run).toHaveBeenCalledWith({ request_type: 'Nghỉ phép', start_at: '2027-01-04 00:00:00', end_at: '2027-01-08 23:59:59', session: 'Cả ngày', uses_annual_leave: 1, reason: '' })
  })

  it('says no steps while the type is not known, so a long leave never looks like a short one', () => {
    form()
    choose('Nghỉ phép')
    fill('Từ ngày', '2027-01-04')
    fill('Đến ngày', '2027-01-08')
    expect(screen.queryByText('Quản lý trực tiếp')).toBeNull()
  })

  it.each([HALF, SHORT, LONG])('opens from a link that names %s', (name) => {
    form(`?${new URLSearchParams({ type: name, day: '2027-01-05', session: 'Chiều', annual: '1' })}`)
    expect(asked()).toEqual({ request_type: 'Nghỉ phép', start_at: '2027-01-05 00:00:00', end_at: '2027-01-05 23:59:59', session: 'Chiều', uses_annual_leave: 1 })
  })
})

describe('what filing would answer', () => {
  const refuse = (field: 'dates' | 'session' | 'annual', message = 'Trùng ngày với một đơn khác.') => previews({ refusal: { message, field } })

  it.each([
    ['dates', () => screen.getByLabelText('Từ ngày')],
    ['session', () => screen.getByLabelText('Buổi')],
    ['annual', () => screen.getByRole('checkbox', { name: 'Dùng phép năm' })],
  ] as const)('says a refusal beside the field it is about before it is sent: %s', (field, control) => {
    const reload = vi.fn()
    form()
    choose('Nghỉ phép')
    refuse(field)
    const query = vi.mocked(api.useRequestPreview).getMockImplementation()!
    vi.mocked(api.useRequestPreview).mockImplementation((params) => ({ ...query(params), reload }))
    fill('Từ ngày', '2027-01-05')
    const note = screen.getByText('Trùng ngày với một đơn khác.')
    expect(control().getAttribute('aria-invalid')).toBe('true')
    expect(control().getAttribute('aria-describedby')).toBe(note.id)
    expect(screen.queryByRole('status', { name: 'Xem trước' })).toBeNull()
    // Nothing is sent that is known to be refused; the press asks again, as the answer may be old.
    send()
    expect(run).not.toHaveBeenCalled()
    expect(reload).toHaveBeenCalledOnce()
    expect(document.activeElement).toBe(control())
  })

  it('says it beside the days when its own field is not on the screen', () => {
    form()
    choose('Nghỉ phép')
    refuse('session')
    fill('Từ ngày', '2027-01-05')
    fill('Đến ngày', '2027-01-07')
    expect(screen.queryByLabelText('Buổi')).toBeNull()
    expect(screen.getByLabelText('Từ ngày').getAttribute('aria-invalid')).toBe('true')
  })

  it('refuses nothing on an answer to other days that is still on the screen', async () => {
    run.mockResolvedValue({ name: 'VHR-1' })
    form()
    choose('Nghỉ phép')
    vi.mocked(api.useRequestPreview).mockReturnValue(answer<RequestPreview>({ employee: true, cong: 1, refusal: { message: 'Cũ', field: 'dates' } }, { loading: true }))
    fill('Từ ngày', '2027-01-05')
    expect(screen.queryByText('Cũ')).toBeNull()
    send()
    await waitFor(() => expect(run).toHaveBeenCalled())
  })
})

describe('the days of annual leave left', () => {
  const year = (over: Partial<AnnualYear>): AnnualYear => ({ year: 2027, asked: 1, opening: false, left: 8, pending: 0, ...over })
  const told = (...years: AnnualYear[]) => {
    form()
    choose('Nghỉ phép')
    previews({ annual_years: years })
    fill('Từ ngày', '2027-01-05')
  }

  it('says what is left and what waits', () => {
    told(year({ left: 8.5, pending: 2 }))
    const line = screen.getByText('Phép năm 2027 còn 8,5 ngày, đang chờ duyệt 2 ngày.')
    const described = screen.getByRole('checkbox', { name: 'Dùng phép năm' }).getAttribute('aria-describedby')
    expect(document.getElementById(described!)?.contains(line)).toBe(true)
    expect(screen.queryByText(/nhiều hơn số còn lại/)).toBeNull()
  })

  it('says that the year opens after the December pay, with no number, and still sends', async () => {
    run.mockResolvedValue({ name: 'VHR-1' })
    told(year({ opening: true, left: null, asked: 5 }))
    expect(screen.getByText('Phép năm 2027 mở sau khi trả xong lương tháng 12/2026')).toBeTruthy()
    expect(screen.queryByText(/nhiều hơn|Báo HR|còn/)).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
    send()
    await waitFor(() => expect(run).toHaveBeenCalled())
  })

  it('hints that the requests that wait may take what is left', () => {
    told(year({ asked: 2, left: 3, pending: 2 }))
    expect(screen.getByText('Cộng cả đơn đang chờ duyệt thì có thể vượt số còn lại.')).toBeTruthy()
    expect(screen.queryByText(/nhiều hơn số còn lại/)).toBeNull()
  })

  it('says which days go unpaid when too little is left, and opens the list of what was sent', async () => {
    run.mockResolvedValue({ name: 'VHR-1', names: ['VHR-1', 'VHR-2'] })
    form()
    choose('Nghỉ phép')
    previews({
      annual_years: [year({ asked: 2, left: 0.5 })],
      cong: 0.5,
      leave_days: 0.5,
      parts: [
        { annual: true, from: '2027-01-05', to: '2027-01-05', half: '2027-01-05', session: 'Sáng', days: 0.5 },
        { annual: false, from: '2027-01-05', to: '2027-01-06', half: '2027-01-05', session: 'Chiều', days: 1.5 },
      ],
    })
    fill('Từ ngày', '2027-01-05')
    const parts = screen.getByRole('status', { name: 'Phần vượt phép năm' })
    expect(within(parts).getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'Sáng 05/01/2027: 0,5 ngày phép năm',
      'Chiều 05/01/2027 đến 06/01/2027: 1,5 ngày không lương',
    ])
    expect(screen.getByText('Đơn này cộng 0,5 công, trừ 0,5 ngày phép năm.')).toBeTruthy()
    expect(screen.queryByText(/nhiều hơn số còn lại/)).toBeNull()
    send('Gửi 2 đơn')
    expect(await screen.findByRole('heading', { name: 'danh sách' })).toBeTruthy()
  })

  it('says that the whole leave goes unpaid when not even half a day is left', () => {
    form()
    choose('Nghỉ phép')
    previews({ cong: 0, leave_days: 0, parts: [{ annual: false, from: '2027-01-05', to: '2027-01-05', half: null, session: null, days: 1 }] })
    fill('Từ ngày', '2027-01-05')
    expect(screen.getByRole('status', { name: 'Phần vượt phép năm' }).textContent).toBe('Không còn đủ nửa ngày phép năm nên cả đơn này là nghỉ không lương.')
    expect(screen.getByRole('button', { name: 'Gửi đơn' })).toBeTruthy()
  })

  it('says when a request needs more than is left, and still sends it', async () => {
    run.mockResolvedValue({ name: 'VHR-1' })
    told(year({ asked: 4, left: 3 }))
    expect(screen.getByText('Đơn này cần nhiều hơn số còn lại.')).toBeTruthy()
    send()
    await waitFor(() => expect(run).toHaveBeenCalled())
  })

  it('tells each year of a leave over the year end', () => {
    told(year({ year: 2026, left: 2 }), year({ opening: true, left: null }))
    expect(screen.getByText('Phép năm 2026 còn 2 ngày.')).toBeTruthy()
    expect(screen.getByText('Phép năm 2027 mở sau khi trả xong lương tháng 12/2026')).toBeTruthy()
    expect(screen.getByText('Đơn qua hai năm: nên gửi 2 đơn, mỗi năm một đơn.')).toBeTruthy()
  })
})

describe('several days of overtime in one sending', () => {
  const rows = () => screen.getAllByRole('listitem')
  const row = (index: number) => within(rows()[index]!)
  const put = (index: number, day: string, from?: string, to?: string) => {
    fireEvent.change(row(index).getByLabelText('Ngày'), { target: { value: day } })
    if (from) fireEvent.change(row(index).getByLabelText('Từ'), { target: { value: from } })
    if (to) fireEvent.change(row(index).getByLabelText('Đến'), { target: { value: to } })
  }
  const three = () => {
    form()
    choose('Tăng ca')
    put(0, '2027-01-04', '18:00', '20:00')
    fireEvent.click(screen.getByRole('button', { name: 'Thêm ngày' }))
    put(1, '2027-01-05')
    fireEvent.click(screen.getByRole('button', { name: 'Thêm ngày' }))
    put(2, '2027-01-06', '18:00', '00:30')
    fill('Lý do', 'Giao hàng gấp')
  }
  const days = () => run.mock.calls.map(([args]) => (args as { start_at: string }).start_at.slice(0, 10))
  const refusal = { kind: 'server', status: 417, title: 'Máy chủ báo lỗi', detail: 'Trùng giờ với một đơn tăng ca khác.' }

  it('sends each day as its own request with the shared reason, past midnight into the next day', async () => {
    run.mockResolvedValue({ name: 'VHR-1' })
    three()
    expect(screen.getByText('Kết thúc 00:30 ngày 07/01/2027')).toBeTruthy()
    send('Gửi 3 đơn')
    await screen.findByText('danh sách')
    const same = { request_type: 'Tăng ca', session: '', uses_annual_leave: 0, reason: 'Giao hàng gấp' }
    expect(run.mock.calls.map(([args]) => args as unknown)).toEqual([
      { ...same, start_at: '2027-01-04 18:00:00', end_at: '2027-01-04 20:00:00' },
      { ...same, start_at: '2027-01-05 18:00:00', end_at: '2027-01-05 20:00:00' },
      { ...same, start_at: '2027-01-06 18:00:00', end_at: '2027-01-07 00:30:00' },
    ])
  })

  it('keeps what was sent when a day in the middle is refused, and sends only that day again', async () => {
    run.mockResolvedValueOnce({ name: 'VHR-1' }).mockRejectedValueOnce(refusal).mockResolvedValueOnce({ name: 'VHR-3' })
    three()
    send('Gửi 3 đơn')
    expect(await screen.findByText('Đã gửi 2/3 đơn.')).toBeTruthy()
    expect(days()).toEqual(['2027-01-04', '2027-01-05', '2027-01-06'])
    expect(rows().map((item) => item.textContent?.includes('Đã gửi'))).toEqual([true, false, true])
    expect(row(1).getByRole('alert').textContent).toBe('Trùng giờ với một đơn tăng ca khác.')
    await waitFor(() => expect(document.activeElement).toBe(row(1).getByLabelText('Ngày')))
    run.mockClear()
    run.mockResolvedValueOnce({ name: 'VHR-2' })
    put(1, '2027-01-07')
    expect(row(1).queryByRole('alert')).toBeNull()
    send('Gửi 1 đơn còn lại')
    await screen.findByText('danh sách')
    expect(days()).toEqual(['2027-01-07'])
  })

  it('stops at a day whose outcome is unknown, and never sends the days before it again', async () => {
    run.mockResolvedValueOnce({ name: 'VHR-1' }).mockRejectedValueOnce({ kind: 'offline', status: 0, title: 'Mất mạng', detail: null })
    three()
    send('Gửi 3 đơn')
    expect(await screen.findByText('Mất mạng')).toBeTruthy()
    expect(screen.getByText(/Chưa rõ thao tác đã được ghi hay chưa/)).toBeTruthy()
    expect(days()).toEqual(['2027-01-04', '2027-01-05'])
    run.mockClear()
    // The day had reached the server: its own check of the hours refuses the second copy.
    run.mockRejectedValueOnce(refusal).mockResolvedValueOnce({ name: 'VHR-3' })
    send('Gửi 2 đơn còn lại')
    await waitFor(() => expect(screen.getByText('Đã gửi 2/3 đơn.')).toBeTruthy())
    expect(days()).toEqual(['2027-01-05', '2027-01-06'])
    // The refusal alone would read as if the day had never been filed.
    expect(row(1).getByRole('alert').textContent).toBe('Trùng giờ với một đơn tăng ca khác. Lần gửi trước không nhận được trả lời nên đơn có thể đã gửi rồi: xem ở mục “Đơn từ của tôi”.')
    const leaving = () => !window.dispatchEvent(new Event('beforeunload', { cancelable: true }))
    expect(leaving()).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Xoá ngày tăng ca 2' }))
    // Every day that is left was sent: there is nothing to lose, the typed reason included.
    expect(leaving()).toBe(false)
    expect(screen.getByRole('link', { name: 'Xem đơn đã gửi' }).getAttribute('href')).toBe('/hr/my/requests')
  })

  it('points at the own requests after a server failed on the way back, until the day is changed', async () => {
    run.mockRejectedValueOnce({ kind: 'server', status: 504, title: 'Máy chủ báo lỗi', detail: null }).mockRejectedValue(refusal)
    three()
    send('Gửi 3 đơn')
    expect(await screen.findByText('Máy chủ báo lỗi')).toBeTruthy()
    expect(run).toHaveBeenCalledTimes(1)
    send('Gửi 3 đơn')
    await waitFor(() => expect(run).toHaveBeenCalledTimes(4))
    // Only the day whose answer was lost: the others were refused with an answer.
    await waitFor(() => expect(rows().map((item) => item.textContent?.includes('Đơn từ của tôi'))).toEqual([true, false, false]))
    put(0, '2027-01-07')
    expect(row(0).queryByRole('alert')).toBeNull()
  })

  it('says the progress and holds the button while it sends', async () => {
    let answerFirst: (value: { name: string }) => void = () => {}
    run.mockReturnValueOnce(new Promise((resolve) => (answerFirst = resolve))).mockResolvedValue({ name: 'VHR-2' })
    three()
    send('Gửi 3 đơn')
    const button = await screen.findByRole<HTMLButtonElement>('button', { name: 'Đang gửi 1/3…' })
    expect(button.disabled).toBe(true)
    // What the days share stays as it was sent with the first one.
    expect((screen.getByLabelText('Lý do') as HTMLTextAreaElement).disabled).toBe(true)
    expect(screen.getByRole('button', { name: 'Đổi loại đơn' }).matches(':disabled')).toBe(true)
    answerFirst({ name: 'VHR-1' })
    await screen.findByText('danh sách')
    expect(run).toHaveBeenCalledTimes(3)
  })

  it('sends nothing while a day is not filled in, and says a refusal at its row before sending', () => {
    vi.mocked(api.useRequestPreview).mockImplementation((params) => answer({ employee: true, refusal: String(params?.start_at).startsWith('2027-01-05') ? { message: 'Trùng giờ.', field: 'dates' } : null }) as Query<RequestPreview>)
    three()
    expect(row(0).queryByRole('alert')).toBeNull()
    expect(row(1).getByRole('alert').textContent).toBe('Trùng giờ.')
    put(2, '')
    send('Gửi 3 đơn')
    expect(row(2).getByRole('alert').textContent).toBe('Chọn ngày.')
    expect(run).not.toHaveBeenCalled()
  })
})
