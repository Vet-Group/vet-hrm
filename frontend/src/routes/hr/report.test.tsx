// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as hr from '../../lib/hr-api'
import * as api from '../../lib/hr-report'
import type { HrMonthReport, ReportMonth } from '../../types/hr-report'
import { HrReport } from './report'
import { outsideHr, report, running } from './report.fixtures'

vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useHrOps: vi.fn() }))
vi.mock('../../lib/hr-report', async (original) => ({ ...(await original<typeof import('../../lib/hr-report')>()), useHrReport: vi.fn() }))

const answer = (data: HrMonthReport | null, extra: Partial<Query<HrMonthReport>> = {}): Query<HrMonthReport> => ({
  data,
  loading: false,
  error: null,
  offline: false,
  reload: () => {},
  ...extra,
})
const show = (data: HrMonthReport | null, extra?: Partial<Query<HrMonthReport>>) => vi.mocked(api.useHrReport).mockReturnValue(answer(data, extra))

const Address = () => {
  const { pathname, search } = useLocation()
  return <output aria-label="Địa chỉ">{pathname + search}</output>
}
const page = (path = '/hr/report') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <HrReport />
      <Address />
    </MemoryRouter>,
  )
const address = () => screen.getByRole('status', { name: 'Địa chỉ' }).textContent
const block = (name: string) => within(screen.getByRole('region', { name }))
/** Each row of a table as one line. */
const rows = (name: string) => screen.getAllByRole('row').filter((row) => row.closest('table')?.getAttribute('aria-label') === name).map((row) => [...row.children].map((cell) => cell.textContent).join(' | '))
/** Each figure of the month as one line: its name, its number and what is said of it. */
const headline = () => block('Số liệu của tháng').getAllByRole('term').map((term) => [...term.parentElement!.children].map((part) => part.textContent).join(' | '))
/** The report of the last of `months`, whatever its other parts say. */
const upTo = (...months: ReportMonth[]): HrMonthReport => ({ ...report, months })

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-12-14T03:00:00Z'), toFake: ['Date'] })
  vi.mocked(hr.useHrOps).mockReturnValue(true)
  show(report)
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('the month of the report', () => {
  it.each([
    ['/hr/report', '2026-11', 'the last one that is over'],
    ['/hr/report?month=2026-08', '2026-08', 'the one in the address'],
    ['/hr/report?month=2026-13', '2026-11', 'not one that does not exist'],
  ])('%s asks for %s: %s', (path, month) => {
    page(path)
    expect(vi.mocked(api.useHrReport)).toHaveBeenLastCalledWith(month)
    expect(screen.getByLabelText<HTMLSelectElement>('Tháng').value).toBe(month)
  })

  it('is in the address once it is picked, or once its bar is opened', () => {
    page()
    fireEvent.change(screen.getByLabelText('Tháng'), { target: { value: '2026-10' } })
    expect(address()).toBe('/hr/report?month=2026-10')
    expect(vi.mocked(api.useHrReport)).toHaveBeenLastCalledWith('2026-10')
    fireEvent.click(screen.getByRole('link', { name: 'Tháng 09/2026: 40' }))
    expect(address()).toBe('/hr/report?month=2026-09')
    expect(vi.mocked(api.useHrReport)).toHaveBeenLastCalledWith('2026-09')
  })
})

describe('the figures of the month', () => {
  it('says how each moved since the month before', () => {
    page()
    expect(block('Số liệu của tháng').getByRole('heading').textContent).toBe('Tháng 11/2026 so với tháng 10/2026')
    expect(headline()).toEqual([
      'Nhân sự cuối tháng | 40 | Tăng 1 | Vào làm 2, nghỉ việc 1',
      'Tổng ngày công | 1.004,5 | Giảm 8',
      'Đi trễ | 27 | Tăng 3',
      'Quên chấm ra | 12 | Giảm 2',
      'Ngày nghỉ | 22 | Không đổi',
    ])
  })

  it('marks a month that still runs, and does not compare it', () => {
    show(running)
    page('/hr/report?month=2026-12')
    expect(block('Số liệu của tháng').getByRole('heading').textContent).toBe('Tháng 12/2026')
    expect(block('Số liệu của tháng').getByText('Chưa hết tháng')).toBeTruthy()
    expect(headline()).toEqual([
      'Nhân sự cuối tháng | 40 | Vào làm 0, nghỉ việc 0',
      'Tổng ngày công | 483,5',
      'Đi trễ | 14',
      'Quên chấm ra | 6',
      'Ngày nghỉ | 8,5',
    ])
    expect(screen.getByRole('link', { name: 'Tháng 12/2026, chưa hết tháng: 40' }).textContent).toContain('chưa hết')
  })

  it('writes a dash, and why, for what a month copied from Lark cannot tell', () => {
    show(upTo(...report.months.slice(0, 9)))
    page('/hr/report?month=2026-08')
    expect(headline().slice(1)).toEqual(['Tổng ngày công | 955 | Giảm 7,5', 'Đi trễ | —', 'Quên chấm ra | —', 'Ngày nghỉ | 27,5 | Tăng 3,5'])
    expect(screen.getByText('Bảng công tháng 08/2026 lấy từ Lark, chỉ có tổng ngày công nên không đếm được đi trễ, về sớm và quên chấm ra.')).toBeTruthy()
  })

  it('writes a dash, and why, for a month without all its workdays', () => {
    const [december, january] = report.months
    show(upTo(january!, december!))
    page('/hr/report?month=2025-12')
    expect(headline().slice(1)).toEqual(['Tổng ngày công | —', 'Đi trễ | —', 'Quên chấm ra | —', 'Ngày nghỉ | —'])
    expect(screen.getByText('Chưa có đủ bảng công của tháng 12/2025.')).toBeTruthy()
  })

  it('keeps a fraction of a workday and cuts the hours of overtime to one decimal', () => {
    expect(api.figureText('paid_days', 20.375)).toBe('20,375')
    expect(api.figureText('overtime_hours', 36.333)).toBe('36,3')
  })
})

describe('the 12 months', () => {
  const bars = () => block('12 tháng gần đây').getAllByRole('link').map((bar) => bar.getAttribute('aria-label'))
  const height = (name: string) => screen.getByRole('link', { name }).querySelector<HTMLElement>('[style]')?.style.getPropertyValue('--share')

  it('draws the figure that is chosen, the month of the report marked', () => {
    page()
    expect(block('12 tháng gần đây').getAllByRole('button', { pressed: true }).map((button) => button.textContent)).toEqual(['Nhân sự'])
    expect(bars()).toHaveLength(12)
    expect(block('12 tháng gần đây').getAllByRole('link', { current: true }).map((bar) => bar.getAttribute('aria-label'))).toEqual(['Tháng 11/2026: 40'])

    fireEvent.click(screen.getByRole('button', { name: 'Giờ tăng ca' }))
    expect(screen.getByRole('list', { name: 'Giờ tăng ca theo tháng' })).toBeTruthy()
    expect(screen.getByText('Số giờ tăng ca đã duyệt, cộng của mọi người.')).toBeTruthy()
    expect(bars().at(-1)).toBe('Tháng 11/2026: 58,5')
    expect(height('Tháng 11/2026: 58,5')).toBe('100%')
    expect(Number.parseFloat(height('Tháng 09/2026: 41')!)).toBeCloseTo((41 / 58.5) * 100)
  })

  it('has no bar for a month nobody counted: a dash, not a 0', () => {
    page()
    fireEvent.click(screen.getByRole('button', { name: 'Đi trễ' }))
    const unknown = screen.getByRole('link', { name: 'Tháng 08/2026: chưa có số liệu' })
    expect(unknown.textContent).toBe('08/2026—')
    expect(unknown.querySelector('[style]')).toBeNull()
  })

  it('gives the same months as a table', () => {
    page()
    expect(rows('Số liệu 12 tháng')).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Xem bảng' }))
    const table = rows('Số liệu 12 tháng')
    expect(table).toHaveLength(1 + 12)
    expect(table[0]).toBe('Tháng | Nhân sự | Vào làm | Nghỉ việc | Ngày công | Đi trễ | Về sớm | Quên chấm ra | Ngày nghỉ | Giờ tăng ca')
    expect(table[1]).toBe('12/2025 | 34 | 1 | 0 | — | — | — | — | — | —')
    expect(table.at(-1)).toBe('11/2026 | 40 | 2 | 1 | 1.004,5 | 27 | 7 | 12 | 22 | 58,5')
    fireEvent.click(screen.getByRole('button', { name: 'Ẩn bảng' }))
    expect(rows('Số liệu 12 tháng')).toEqual([])
  })
})

describe('the departments', () => {
  const number = (text: string) => Number(text.replaceAll('.', '').replace(',', '.'))

  it('add up to the figures of the month', () => {
    page()
    const [, ...table] = rows('Theo phòng ban').map((row) => row.split(' | '))
    const total = table.pop()!
    expect(total).toEqual(['Toàn công ty', '40', '2', '1', '1.004,5', '27', '7', '12', '22', '58,5'])
    expect(table.map(([name]) => name)).toEqual(['Chăm sóc khách hàng', 'Thiết kế', 'Vận hành', 'Xưởng in', 'Chưa có phòng ban'])
    for (const column of total.keys()) {
      if (column) expect(table.reduce((sum, row) => sum + number(row[column]!), 0)).toBe(number(total[column]!))
    }
  })

  it('open their attendance board for HR alone, whose board tells them apart', () => {
    page()
    const board = screen.getByRole('link', { name: 'Thiết kế' }).getAttribute('href')!
    expect(board.split('?')[0]).toBe('/hr/attendance')
    expect(Object.fromEntries(new URLSearchParams(board.split('?')[1]))).toEqual({ month: '2026-11', department: 'Thiết kế' })
    expect(block('Theo phòng ban').getAllByRole('link')).toHaveLength(4)
    cleanup()
    vi.mocked(hr.useHrOps).mockReturnValue(false)
    page()
    expect(block('Theo phòng ban').queryByRole('link')).toBeNull()
    expect(rows('Theo phòng ban')[2]).toMatch(/^Thiết kế \| 10 \|/)
  })
})

describe('the requests and the staff', () => {
  const trait = (name: string) => within(screen.getByRole('list', { name })).getAllByRole('listitem').map((line) => [...line.children].map((part) => part.textContent).filter(Boolean).join(' | '))

  it('counts the requests of each type', () => {
    page()
    expect(rows('Đơn từ theo loại').slice(0, 2)).toEqual(['Loại đơn | Đã duyệt | Chờ duyệt | Từ chối', 'Giải trình công | 14 | 2 | 1'])
  })

  it('shows each trait with its counts and shares, an empty field as a line of its own', () => {
    page()
    expect(trait('Giới tính')).toEqual(['Nữ | 22 | 55%', 'Nam | 18 | 45%'])
    expect(trait('Độ tuổi')).toEqual(['Dưới 25 | 9 | 23%', '25–34 | 19 | 48%', '35–44 | 8 | 20%', 'Từ 45 | 3 | 8%', 'Chưa ghi | 1 | 3%'])
    expect(trait('Thâm niên')[0]).toBe('Dưới 1 năm | 12 | 30%')
    expect(trait('Loại hợp đồng')[0]).toBe('Có thời hạn | 21 | 53%')
    expect(trait('Loại hợp đồng').at(-1)).toBe('Không có hợp đồng còn hạn | 3 | 8%')
    expect(trait('Tình trạng hôn nhân')[0]).toBe('Độc thân | 21 | 53%')
    expect(trait('Trình độ').at(-1)).toBe('Chưa ghi | 5 | 13%')
  })

  it('names what a reader outside HR may not see', () => {
    page()
    expect(block('Đơn từ theo loại').queryByText(/Bạn không có quyền xem/)).toBeNull()
    cleanup()
    vi.mocked(hr.useHrOps).mockReturnValue(false)
    show(outsideHr)
    page()
    expect(block('Đơn từ theo loại').getByText('Bạn không có quyền xem: Đơn riêng tư, Tạm hoãn Hợp đồng lao động.')).toBeTruthy()
    expect(rows('Đơn từ theo loại').join()).not.toMatch(/Ốm|riêng tư/)
    expect(trait('Giới tính')).toHaveLength(2)
    expect(screen.queryByRole('list', { name: 'Độ tuổi' })).toBeNull()
    expect(screen.getByText('Bạn không có quyền xem: Độ tuổi, Loại hợp đồng, Tình trạng hôn nhân, Trình độ.')).toBeTruthy()
  })
})

describe('the states', () => {
  it('says so when the month has nothing in a part', () => {
    const empty = { ...report.months[0]!, people: 0, joined: 0, left: 0 }
    show({ ...upTo(empty, empty), departments: [], requests: [] })
    page('/hr/report?month=2025-12')
    for (const text of ['Không có số liệu của tháng 12/2025.', 'ERP không có đơn nào bắt đầu trong tháng 12/2025.', 'Cuối tháng không có ai đang làm.'])
      expect(screen.getByText(text)).toBeTruthy()
  })

  it('shows no figure to who may not see the screen', () => {
    show(null, { error: { kind: 'permission', status: 403, title: 'Bạn không có quyền thực hiện việc này', detail: null } })
    page()
    expect(screen.getByText('Bạn không có quyền thực hiện việc này')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.queryByRole('region')).toBeNull()
  })

  it('waits for the first month, then keeps the one on screen while another loads', () => {
    show(null, { loading: true })
    page()
    expect(screen.getByRole('status', { name: 'Đang tải' })).toBeTruthy()
    cleanup()
    show(report, { loading: true })
    page('/hr/report?month=2026-10')
    expect(screen.getByRole('region', { name: 'Số liệu của tháng' }).parentElement!.getAttribute('aria-busy')).toBe('true')
    expect(block('Số liệu của tháng').getByRole('heading').textContent).toBe('Tháng 11/2026 so với tháng 10/2026')
  })
})
