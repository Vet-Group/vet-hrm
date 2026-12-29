// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { createMemoryRouter, MemoryRouter, Route, RouterProvider, Routes } from 'react-router-dom'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { ConfirmState, IncomePayslip, MyIncome, MyLeave, MyRequestRow, MyRequests, MyWorkdayMonth, PortalCheckin, PortalHome } from '../../types/hr'
import { MyLeaveSpec, MyDaysSpec } from './portal.fixtures'
import { CheckinCard } from './checkin-card'
import { HrMyDays } from './my-days'
import { HrMyIncome } from './my-income'
import { HrMyLeave } from './my-leave'
import { HrMyRequests } from './my-requests'
import { HrPortalHome } from './portal-home'
import { PortalFrame } from './portal-frame'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useMyCalendar: vi.fn(() => ({ data: { employee: true, holidays: [], half_saturdays: [], mine: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useMyHome: vi.fn(),
  useMyDays: vi.fn(),
  useMyIncome: vi.fn(),
  useMyLeave: vi.fn(),
  useMyDirectLeaves: vi.fn(() => ({ data: { employee: true, year: 2026, leaves: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useMyPayslips: vi.fn(() => ({ data: { employee: true, year: 2026, erp_ready: true, months: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useMyRequests: vi.fn(),
}))

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))

const run = vi.fn()
const scrollIntoView = vi.fn() // jsdom has no layout, so no scrollIntoView
beforeEach(() => {
  run.mockReset()
  scrollIntoView.mockReset()
  Element.prototype.scrollIntoView = scrollIntoView
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  Reflect.deleteProperty(navigator, 'geolocation')
})

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

/** The device is at this position (a made-up office at 1, 100). */
function at(latitude: number, longitude: number) {
  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: {
      getCurrentPosition: (ok: (position: unknown) => void) => ok({ coords: { latitude, longitude, accuracy: 20 } }),
      watchPosition: (ok: (position: unknown) => void) => (ok({ coords: { latitude, longitude, accuracy: 20 } }), 1),
      clearWatch: () => {},
    },
  })
}

const FENCE = { lat: 1, lng: 100, radius_m: 200 }
const checkin = (over: Partial<PortalCheckin> = {}): PortalCheckin => ({ active: true, past_last_day: false, open: true, way: 'IN', no_credit: null, refresh_at: '2027-01-04 11:00:00', consent: true, punches: [], gap_seconds: 60, fence: FENCE, ...over })
const home = (over: Partial<PortalHome> = {}): PortalHome => ({
  employee: true,
  now: '2027-01-04 09:30:00',
  checkin: checkin(),
  cards: { workdays: { month: '2027-01', total: 3.5 }, leave_left: 5.5, requests_waiting: 0, payslip: { count: 0, latest: null } },
  ...over,
})
const card = (data: PortalHome) => render(<MemoryRouter><CheckinCard home={data} reload={() => {}} /></MemoryRouter>)
const reason = () => document.getElementById('punch-reason')?.textContent ?? ''
const button = () => screen.getByRole('button', { name: /Chấm công (vào|ra)/ })

describe('the frame of the portal', () => {
  const open = (path: string) =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="hr/my" element={<PortalFrame />}>
            <Route path="home" element={<h1>screen home</h1>} />
            <Route path="cong" element={<h1>screen cong</h1>} />
            <Route path="requests/new" element={<h1>screen new request</h1>} />
            <Route path="requests" element={<h1>screen requests</h1>} />
            <Route path="leave" element={<h1>screen leave</h1>} />
            <Route path="thu-nhap" element={<h1>screen thu nhap</h1>} />
            <Route path="2026" element={<h1>screen 2026</h1>} />
            <Route path="duyet" element={<h1>screen duyet</h1>} />
            <Route path="team" element={<h1>screen team</h1>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

  it.each([
    ['/hr/my/home', 'Chấm công'],
    // opened from the cards of the first tab
    ['/hr/my/duyet', 'Chấm công'],
    ['/hr/my/team', 'Chấm công'],
    ['/hr/my/cong', 'Công của tôi'],
    ['/hr/my/requests', 'Đơn từ của tôi'],
    ['/hr/my/requests/new', 'Đơn từ của tôi'],
    ['/hr/my/leave', 'Phép năm'],
    ['/hr/my/thu-nhap', 'Thu nhập'],
  ])('marks the tab of %s', (path, tab) => {
    open(path)
    const tabs = within(screen.getByRole('navigation', { name: 'Cổng nhân viên' })).getAllByRole('link')
    expect(tabs.map((link) => link.textContent)).toEqual(['Chấm công', 'Công của tôi', 'Đơn từ của tôi', 'Phép năm', 'Thu nhập'])
    expect(tabs.filter((link) => link.getAttribute('aria-current') === 'page').map((link) => link.textContent)).toEqual([tab])
  })

  describe('on a phone', () => {
    const strip = () => screen.getByRole('navigation', { name: 'Cổng nhân viên' })
    const scrollTo = vi.fn()
    let fonts: EventTarget
    let left = 0 // of the active tab inside a strip of 390 px; the tab is 80 px wide
    beforeEach(() => {
      left = 500
      fonts = new EventTarget()
      Object.assign(document, { fonts })
      scrollTo.mockReset()
      vi.spyOn(window, 'scrollTo').mockImplementation(scrollTo)
      vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(600)
      vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(390)
      vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
        return this.getAttribute('aria-current') === 'page' ? new DOMRect(left - strip().scrollLeft, 0, 80, 40) : new DOMRect(0, 0, 390, 40)
      })
    })
    afterEach(() => {
      Reflect.deleteProperty(document, 'fonts')
    })

    it('brings the active tab to the middle of the strip and fades the edge that has more tabs beyond it', () => {
      left = 155
      open('/hr/my/thu-nhap')
      expect(strip().scrollLeft).toBe(0)
      expect([strip().dataset.fadeStart, strip().dataset.fadeEnd]).toEqual(['false', 'true'])
      strip().scrollLeft = 210
      fireEvent.scroll(strip())
      expect([strip().dataset.fadeStart, strip().dataset.fadeEnd]).toEqual(['true', 'false'])
      cleanup()
      left = 500
      open('/hr/my/thu-nhap')
      expect(strip().scrollLeft).toBe(345)
    })

    it('does so again when the font comes after the tabs, once, and never moves the page', () => {
      open('/hr/my/thu-nhap')
      left = 560
      fonts.dispatchEvent(new Event('loadingdone'))
      expect(strip().scrollLeft).toBe(405)
      left = 600
      fonts.dispatchEvent(new Event('loadingdone'))
      expect(strip().scrollLeft).toBe(405)
      expect(scrollTo).not.toHaveBeenCalled()
      expect(scrollIntoView).not.toHaveBeenCalled()
    })

    it('leaves the strip where the person moved it when the font comes', () => {
      open('/hr/my/thu-nhap')
      strip().scrollLeft = 100
      left = 560
      fonts.dispatchEvent(new Event('loadingdone'))
      expect(strip().scrollLeft).toBe(100)
    })

    it('starts a screen opened by a link at its top', () => {
      open('/hr/my/home')
      expect(scrollTo).not.toHaveBeenCalled()
      fireEvent.click(screen.getByRole('link', { name: 'Thu nhập' }))
      expect(scrollTo.mock.calls).toEqual([[0, 0]])
      fireEvent.click(screen.getByRole('link', { name: 'Thu nhập' })) // the same screen again: a REPLACE, not another screen
      expect(scrollTo).toHaveBeenCalledTimes(1)
      expect(scrollIntoView).not.toHaveBeenCalled()
    })

    it('leaves the place alone on Back, and to a screen that goes to a place of its own', async () => {
      function ToItsDay() {
        useEffect(() => window.scrollTo(0, 700), [])
        return null
      }
      const children = [
        { path: 'home', element: null },
        { path: 'cong', element: <ToItsDay /> },
      ]
      const router = createMemoryRouter([{ path: 'hr/my', element: <PortalFrame />, children }], { initialEntries: ['/hr/my/home'] })
      render(<RouterProvider router={router} />)
      await act(() => router.navigate('/hr/my/cong'))
      expect(scrollTo.mock.calls).toEqual([[0, 0], [0, 700]])
      await act(() => router.navigate(-1))
      expect(router.state.location.pathname).toBe('/hr/my/home')
      expect(scrollTo).toHaveBeenCalledTimes(2)
    })
  })

  it('shows the tab strip on a phone only: the sidebar of the shell lists the same screens above it', () => {
    open('/hr/my/home')
    const classes = screen.getByRole('navigation', { name: 'Cổng nhân viên' }).className.split(' ')
    expect(classes).toContain('hidden')
    expect(classes).toContain('mobile:flex')
    expect(classes).not.toContain('flex')
  })

  it('fades nothing when every tab fits', () => {
    open('/hr/my/home')
    const strip = screen.getByRole('navigation', { name: 'Cổng nhân viên' })
    expect([strip.dataset.fadeStart, strip.dataset.fadeEnd]).toEqual(['false', 'false'])
  })

  it('has no one to pick: no employee list on any screen', () => {
    open('/hr/my/home')
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(screen.queryByRole('searchbox')).toBeNull()
  })
})

describe('the check-in card', () => {
  it('shows the server clock and punches in with the position and nothing else', async () => {
    at(1.0003, 100)
    run.mockResolvedValue({ time: '2027-01-04 09:30:05', log_type: 'IN', session: 'Sáng', verdict: 'late', location_ok: true, distance_m: 33 })
    card(home())
    expect(screen.getByLabelText('Giờ máy chủ').textContent).toBe('09:30:00')
    expect(screen.getByText('Thứ Hai, 04/01/2027')).toBeTruthy()
    await waitFor(() => expect((button() as HTMLButtonElement).disabled).toBe(false))
    expect(button().textContent).toBe('Chấm công vào')
    expect(button().className).toContain('h-16')
    fireEvent.click(button())
    await waitFor(() => expect(run).toHaveBeenCalledWith({ latitude: 1.0003, longitude: 100 }))
    expect(await screen.findByText('Đã chấm công vào lúc 09:30:05')).toBeTruthy()
    expect(screen.getByText(/Buổi sáng · Đi trễ · Vị trí hợp lệ/)).toBeTruthy()
  })

  it('draws a check for a punch in order only, and says the same with less motion', async () => {
    at(1.0003, 100)
    const punched = { time: '2027-01-04 07:20:05', log_type: 'IN', session: 'Sáng', verdict: 'on_time', location_ok: true, distance_m: 33 }
    run.mockResolvedValue(punched)
    card(home())
    await waitFor(() => expect((button() as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(button())
    const said = (await screen.findByText('Đã chấm công vào lúc 07:20:05')).closest('[role="status"]')!
    const mark = said.querySelector('[aria-hidden="true"] svg')!
    for (const moving of [mark, mark.parentElement!]) expect(moving.getAttribute('class')).toContain('motion-reduce:transition-none')
    cleanup()
    run.mockResolvedValue({ ...punched, location_ok: false, verdict: 'wrong_location' })
    card(home())
    await waitFor(() => expect((button() as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(button())
    expect((await screen.findByText('Đã chấm công vào lúc 07:20:05')).closest('[role="alert"]')).toBeTruthy()
  })

  it('punches from the office network without reading or sending a position', async () => {
    const read = vi.fn()
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { getCurrentPosition: read } })
    run.mockResolvedValue({ time: '2027-01-04 09:30:05', log_type: 'IN', session: 'Sáng', verdict: 'on_time', location_ok: true, distance_m: 0, office_network: true })
    card(home({ checkin: checkin({ office_network: true }) }))
    expect(screen.getByText('Đang ở mạng văn phòng')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Đọc lại vị trí' })).toBeNull()
    fireEvent.click(button())
    await waitFor(() => expect(run).toHaveBeenCalledWith({}))
    expect(await screen.findByText(/Qua mạng văn phòng/)).toBeTruthy()
    expect(read).not.toHaveBeenCalled()
  })

  it('asks the server again when a punch from the office network is refused', async () => {
    const reload = vi.fn()
    run.mockRejectedValue({ kind: 'validation', message: 'left the network' })
    render(<MemoryRouter><CheckinCard home={home({ checkin: checkin({ office_network: true }) })} reload={reload} /></MemoryRouter>)
    fireEvent.click(button())
    await waitFor(() => expect(reload).toHaveBeenCalledOnce())
  })

  it('labels the button with the way the server says the next punch is recorded as', async () => {
    at(1.0003, 100)
    card(home({ checkin: checkin({ way: 'OUT', punches: [{ time: '2027-01-04 07:20:00', log_type: 'IN', location_ok: true }] }) }))
    await waitFor(() => expect((button() as HTMLButtonElement).disabled).toBe(false))
    expect(button().textContent).toBe('Chấm công ra')
    cleanup()
    // After an in, the engine may still read the next punch as an in: the label follows the server, not the last punch.
    card(home({ checkin: checkin({ way: 'IN', punches: [{ time: '2027-01-04 07:20:00', log_type: 'IN', location_ok: true }] }) }))
    expect(button().textContent).toBe('Chấm công vào')
  })

  it('says plainly that the session earns nothing once the last arrival is past, and keeps the button label', async () => {
    at(1.0003, 100)
    card(home({ now: '2027-01-04 08:30:00', checkin: checkin({ no_credit: { session: 'Sáng', last_in: '08:00', out_from: '09:30' } }) }))
    await waitFor(() => expect((button() as HTMLButtonElement).disabled).toBe(false))
    expect(screen.getByText('Buổi sáng này không còn được tính công')).toBeTruthy()
    expect(screen.getByText(/Đã quá 08:00, hạn chấm công vào của buổi.*Từ 09:30 lần chấm được tính là chấm công ra/)).toBeTruthy()
    expect(button().textContent).toBe('Chấm công vào')
    cleanup()
    card(home())
    expect(screen.queryByText(/không còn được tính công/)).toBeNull()
  })

  it('tells a punch that fell in the no-credit window that it earns nothing', async () => {
    at(1.0003, 100)
    run.mockResolvedValue({ time: '2027-01-04 08:30:05', log_type: 'IN', session: 'Sáng', verdict: 'no_credit', location_ok: true, distance_m: 33 })
    card(home({ now: '2027-01-04 08:30:00', checkin: checkin({ no_credit: { session: 'Sáng', last_in: '08:00', out_from: '09:30' } }) }))
    await waitFor(() => expect((button() as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(button())
    expect(await screen.findByText(/Buổi sáng · Lần chấm này không tính công · Vị trí hợp lệ/)).toBeTruthy()
  })

  it('asks the server again once its clock passes the moment the way or the day changes', () => {
    vi.useFakeTimers()
    try {
      const reload = vi.fn()
      render(<MemoryRouter><CheckinCard home={home({ now: '2027-01-04 23:59:58', checkin: checkin({ refresh_at: '2027-01-05 00:00:00' }) })} reload={reload} /></MemoryRouter>)
      act(() => void vi.advanceTimersByTime(1000))
      expect(reload).not.toHaveBeenCalled()
      act(() => void vi.advanceTimersByTime(3000))
      expect(reload).toHaveBeenCalledTimes(1) // once, however long the page stays open
      expect(screen.getByLabelText('Giờ máy chủ').textContent).toBe('00:00:02')
    } finally {
      vi.useRealTimers()
    }
  })

  it('is disabled with the reason when the employee is not active', () => {
    at(1.0003, 100)
    card(home({ checkin: checkin({ active: false }) }))
    expect((button() as HTMLButtonElement).disabled).toBe(true)
    expect(reason()).toContain('không ở trạng thái đang làm')
  })

  it('is disabled with the reason on screen while the person has not agreed, and records the agreement', async () => {
    const read = vi.fn()
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { getCurrentPosition: read } })
    run.mockResolvedValue({ given: true })
    card(home({ checkin: checkin({ consent: false, notice: { version: 'v1', text: 'Thông báo vị trí' } }) }))
    expect(read).not.toHaveBeenCalled()
    expect((button() as HTMLButtonElement).disabled).toBe(true)
    expect(reason()).toContain('đồng ý thông báo về vị trí')
    expect(screen.getByText('Thông báo vị trí')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Tôi đã đọc và đồng ý' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ version: 'v1' }))
  })

  it('is disabled with the distance when the device is outside the office, and never sends the punch', async () => {
    at(1.01, 100)
    card(home())
    expect(await screen.findByText(/ngoài phạm vi 200 m của nơi chấm công/)).toBeTruthy()
    expect((button() as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getAllByText(/phạm vi/)).toHaveLength(1) // said once
    fireEvent.click(button())
    expect(run).not.toHaveBeenCalled()
  })

  /** A device whose reads the test answers by hand, in the order they were asked: the quick measure, or both fail. */
  const clearWatch = vi.fn()
  function device() {
    clearWatch.mockClear()
    const asked: { ok: (latitude: number) => void; fail: () => void }[] = []
    const getCurrentPosition = (ok: (found: unknown) => void, fail: (failure: unknown) => void) => {
      asked.push({ ok: (latitude) => ok({ coords: { latitude, longitude: 100, accuracy: 20 } }), fail: () => fail({ code: 3, PERMISSION_DENIED: 1 }) })
    }
    const watchPosition = (_ok: unknown, fail: (failure: unknown) => void) => {
      const read = asked.at(-1)!
      const quick = read.fail
      read.fail = () => {
        quick()
        fail({ code: 3, PERMISSION_DENIED: 1 })
      }
      return asked.length
    }
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { getCurrentPosition, watchPosition, clearWatch } })
    return asked
  }
  const show = (state: DocumentVisibilityState = 'visible') => {
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(state)
    act(() => void document.dispatchEvent(new Event('visibilitychange')))
  }
  const enabled = () => waitFor(() => expect((button() as HTMLButtonElement).disabled).toBe(false))

  it('asks the server and the device again when a person outside comes back to the page', async () => {
    const reload = vi.fn()
    at(1.01, 100)
    render(<MemoryRouter><CheckinCard home={home()} reload={reload} /></MemoryRouter>)
    expect(await screen.findByText(/ngoài phạm vi 200 m/)).toBeTruthy()
    at(1.0003, 100)
    show('hidden')
    expect(reload).not.toHaveBeenCalled()
    show()
    expect(reload).toHaveBeenCalledOnce() // the office network may be there now
    await enabled()
    show()
    expect(reload).toHaveBeenCalledOnce() // already inside: nothing to ask the server
  })

  it('asks the server and the device again on the button', async () => {
    const reload = vi.fn()
    at(1.01, 100)
    render(<MemoryRouter><CheckinCard home={home()} reload={reload} /></MemoryRouter>)
    expect(await screen.findByText(/ngoài phạm vi 200 m/)).toBeTruthy()
    at(1.0003, 100)
    fireEvent.click(screen.getByRole('button', { name: 'Đọc lại vị trí' }))
    expect(reload).toHaveBeenCalledOnce()
    await enabled()
  })

  it('keeps the position it has when a later read fails', async () => {
    const asked = device()
    card(home())
    act(() => asked[0]?.ok(1.0003))
    await enabled()
    show()
    await act(async () => asked[1]?.fail())
    expect((button() as HTMLButtonElement).disabled).toBe(false)
  })

  it('takes an older read that arrives while a newer one is still waiting', async () => {
    const asked = device()
    card(home())
    show()
    expect(asked).toHaveLength(2)
    await act(async () => asked[0]?.ok(1.0003))
    await enabled()
  })

  it('sends the position it has within 90 seconds, reads again after that, and says so when it cannot', async () => {
    const asked = device()
    const clock = vi.spyOn(performance, 'now')
    clock.mockReturnValue(0)
    run.mockResolvedValue({ time: '2027-01-04 09:30:05', log_type: 'IN', session: 'Sáng', verdict: 'on_time', location_ok: true, distance_m: 33 })
    card(home())
    await act(async () => asked[0]?.ok(1.0003))
    const press = (at: number) => {
      const event = new MouseEvent('click', { bubbles: true })
      Object.defineProperty(event, 'timeStamp', { value: at })
      fireEvent(button(), event)
    }
    press(89_000)
    await waitFor(() => expect(run).toHaveBeenCalledOnce())
    expect(asked).toHaveLength(1)
    press(91_000)
    await waitFor(() => expect(asked).toHaveLength(2))
    await act(async () => asked[1]?.fail())
    expect(run).toHaveBeenCalledOnce()
    expect(screen.getByText('Chưa chấm công')).toBeTruthy()
    expect(screen.queryByText(/Đã chấm công vào/)).toBeNull() // the answer of the earlier press
    fireEvent.click(screen.getByRole('button', { name: 'Đọc lại vị trí' }))
    expect(screen.queryByText('Chưa chấm công')).toBeNull()
  })

  it('sends one punch when the button is pressed again while the first press still reads the position', async () => {
    const asked = device()
    const clock = vi.spyOn(performance, 'now')
    clock.mockReturnValue(0)
    run.mockResolvedValue({ time: '2027-01-04 09:30:05', log_type: 'IN', session: 'Sáng', verdict: 'on_time', location_ok: true, distance_m: 33 })
    card(home())
    await act(async () => asked[0]?.ok(1.0003))
    clock.mockReturnValue(100_000)
    show() // the quiet read asks first, the press after it
    const press = () => {
      const event = new MouseEvent('click', { bubbles: true })
      Object.defineProperty(event, 'timeStamp', { value: 100_000 })
      fireEvent(button(), event)
    }
    press()
    await waitFor(() => expect(asked).toHaveLength(3))
    await act(async () => asked[1]?.ok(1.0003))
    await enabled()
    press()
    await act(async () => asked[2]?.ok(1.0003))
    await waitFor(() => expect(run).toHaveBeenCalledOnce())
    expect(asked).toHaveLength(3)
  })

  it('takes the press made on the office network while an earlier press still reads the position', async () => {
    const asked = device()
    const clock = vi.spyOn(performance, 'now')
    clock.mockReturnValue(0)
    run.mockResolvedValue({ time: '2027-01-04 09:30:05', log_type: 'IN', session: 'Sáng', verdict: 'on_time', location_ok: true, distance_m: 0, office_network: true })
    const at = (network: boolean) => <MemoryRouter><CheckinCard home={home({ checkin: checkin({ office_network: network }) })} reload={() => {}} /></MemoryRouter>
    const { rerender } = render(at(false))
    await act(async () => asked[0]?.ok(1.0003))
    const old = new MouseEvent('click', { bubbles: true })
    Object.defineProperty(old, 'timeStamp', { value: 100_000 })
    fireEvent(button(), old)
    await waitFor(() => expect(asked).toHaveLength(2))
    rerender(at(true))
    await enabled()
    fireEvent.click(button())
    await waitFor(() => expect(run).toHaveBeenCalledWith({}))
    await act(async () => asked[1]?.fail())
    expect(run).toHaveBeenCalledOnce()
    expect(screen.queryByText('Chưa chấm công')).toBeNull()
  })

  it.each([
    ['a refusal of the server, and loads the punches again', { kind: 'server', status: 417, title: 'Máy chủ từ chối', detail: 'Bạn vừa chấm công lúc 09:30:05.' }, 1],
    ['a server that is restarting, and keeps the card', { kind: 'server', status: 502, title: 'Máy chủ báo lỗi', detail: null }, 0],
    ['a lost answer, and keeps the card', { kind: 'offline', status: 0, title: 'Mất kết nối', detail: null }, 0],
  ])('sends the person to the punches of today after %s', async (_name, failure, reloads) => {
    at(1.0003, 100)
    run.mockRejectedValue(failure)
    const reload = vi.fn()
    render(<MemoryRouter><CheckinCard home={home()} reload={reload} /></MemoryRouter>)
    await enabled()
    fireEvent.click(button())
    expect(await screen.findByText(failure.title)).toBeTruthy()
    expect(screen.getByText(/Lượt chấm hôm nay/)).toBeTruthy()
    expect(screen.queryByText(/Chưa có gì được ghi/)).toBeNull() // the punch before it, or this one, may be saved
    expect(reload).toHaveBeenCalledTimes(reloads)
  })

  it('punches without a position once the server sees the office network', async () => {
    device()
    run.mockResolvedValue({ time: '2027-01-04 09:30:05', log_type: 'IN', session: 'Sáng', verdict: 'on_time', location_ok: true, distance_m: 0, office_network: true })
    const at = (network: boolean) => <MemoryRouter><CheckinCard home={home({ checkin: checkin({ office_network: network }) })} reload={() => {}} /></MemoryRouter>
    const { rerender } = render(at(false))
    expect((button() as HTMLButtonElement).disabled).toBe(true)
    rerender(at(true))
    await enabled()
    fireEvent.click(button())
    await waitFor(() => expect(run).toHaveBeenCalledWith({}))
  })

  it('says why when the device cannot say where it is, and when punching is not open', async () => {
    card(home())
    expect(await screen.findByText('Trình duyệt này không đọc được vị trí')).toBeTruthy()
    cleanup()
    card(home({ checkin: checkin({ open: false, fence: undefined }) }))
    expect(reason()).toContain('Chấm công chưa mở')
    expect((button() as HTMLButtonElement).disabled).toBe(true)
  })

  it('shows how to allow a blocked position, and reads again as soon as the browser says it is allowed', async () => {
    const permission = Object.assign(new EventTarget(), { state: 'denied' })
    Object.defineProperty(navigator, 'permissions', { configurable: true, value: { query: () => Promise.resolve(permission) } })
    const refused = (_ok: unknown, fail: (failure: unknown) => void) => (fail({ code: 1, PERMISSION_DENIED: 1 }), 1)
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { getCurrentPosition: refused, watchPosition: refused, clearWatch: () => {} } })
    try {
      card(home())
      expect(await screen.findByText('Trang này đang bị chặn vị trí')).toBeTruthy()
      expect(reason()).toContain('đang bị chặn vị trí')
      expect(screen.getAllByRole('listitem').map((step) => step.textContent)).toEqual([expect.stringContaining('chọn Cho phép'), 'Hoặc mở trang này trên điện thoại để chấm công.'])
      expect(screen.getByRole('link', { name: 'nộp đơn Giải trình công cho hôm nay' }).getAttribute('href')).toBe(`/hr/my/requests/new?${new URLSearchParams({ type: 'Giải trình công', day: '2027-01-04' })}`)
      at(1.0003, 100)
      permission.state = 'granted'
      act(() => void permission.dispatchEvent(new Event('change')))
      await enabled()
    } finally {
      Reflect.deleteProperty(navigator, 'permissions')
    }
  })

  it('reads nothing while the page is hidden, and stops GPS when it is hidden, left or on the office network', async () => {
    const asked = device()
    const at = (network: boolean) => <MemoryRouter><CheckinCard home={home({ checkin: checkin({ office_network: network }) })} reload={() => {}} /></MemoryRouter>
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    const { rerender, unmount } = render(at(false))
    expect(asked).toHaveLength(0)
    show()
    expect(asked).toHaveLength(1)
    show('hidden')
    expect(clearWatch).toHaveBeenCalledTimes(1)
    show()
    rerender(at(true))
    expect(clearWatch).toHaveBeenCalledTimes(2)
    rerender(at(false))
    expect(asked).toHaveLength(3)
    unmount()
    expect(clearWatch).toHaveBeenCalledTimes(3)
  })

  it.each([
    ['the page was hidden while it read the position', (asked: ReturnType<typeof device>) => { show('hidden'); show(); asked[2]?.ok(1.0003) }, 100_000],
    ['the position came long after it', (asked: ReturnType<typeof device>) => asked[1]?.ok(1.0003), 140_000],
  ])('says that a press punched nothing when %s', async (_why, happens, answeredAt) => {
    const asked = device()
    const clock = vi.spyOn(performance, 'now').mockReturnValue(0)
    card(home())
    await act(async () => asked[0]?.ok(1.0003))
    const press = new MouseEvent('click', { bubbles: true })
    Object.defineProperty(press, 'timeStamp', { value: 100_000 })
    fireEvent(button(), press)
    await waitFor(() => expect(asked).toHaveLength(2))
    clock.mockReturnValue(answeredAt)
    await act(async () => happens(asked))
    expect(await screen.findByText('Chưa chấm công')).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
    await enabled()
  })

  it.each([
    ['loads the page again on an iPhone', 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1', true],
    ['reads in the same page on Android', 'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Mobile Safari/537.36', false],
  ])('after a refusal, asking again %s', async (_what, userAgent, loads) => {
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(userAgent)
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { getCurrentPosition: (_ok: unknown, fail: (failure: unknown) => void) => fail({ code: 1, PERMISSION_DENIED: 1 }), watchPosition: () => 1, clearWatch: () => {} } })
    card(home())
    const again = await screen.findByText('Đọc lại vị trí')
    expect(again.closest('a')?.getAttribute('href') ?? null).toBe(loads ? window.location.pathname + window.location.search : null)
    expect(again.closest('button') === null).toBe(loads)
  })

  describe('a press that ended without a punch', () => {
    const NOTICE = 'Chưa chấm công'
    /** jsdom stamps an event with the date; a browser, like here, with the clock of `performance.now()`. */
    const pressAt = (at: number) => {
      const press = new MouseEvent('click', { bubbles: true })
      Object.defineProperty(press, 'timeStamp', { value: at })
      fireEvent(button(), press)
    }
    /** Presses with a position that is too old, so the press reads it again. */
    const pressLate = async (asked: ReturnType<typeof device>, reads: number) => {
      pressAt(performance.now() + 100_000)
      await waitFor(() => expect(asked).toHaveLength(reads))
    }
    /** What the next card says, and that the one after it says nothing any more. */
    const nextCard = () => {
      cleanup()
      card(home())
      const told = screen.queryByText(NOTICE) !== null
      cleanup()
      card(home())
      expect(screen.queryByText(NOTICE)).toBeNull()
      return told
    }

    it('is told to the next card when the person left the page', async () => {
      const asked = device()
      card(home())
      await act(async () => asked[0]?.ok(1.0003))
      await pressLate(asked, 2)
      cleanup()
      await act(async () => asked[1]?.ok(1.0003))
      expect(run).not.toHaveBeenCalled()
      expect(nextCard()).toBe(true)
    })

    it('is told after the hidden page was closed, but not twice when it was shown again', async () => {
      const asked = device()
      card(home())
      await act(async () => asked[0]?.ok(1.0003))
      await pressLate(asked, 2)
      await act(async () => show('hidden'))
      show()
      expect(screen.getByText(NOTICE)).toBeTruthy()
      expect(nextCard()).toBe(false)
      const later = device()
      cleanup()
      card(home())
      await act(async () => later[0]?.ok(1.0003))
      await pressLate(later, 2)
      await act(async () => show('hidden'))
      cleanup()
      show()
      expect(nextCard()).toBe(true)
    })

    it('says nothing when a later press did punch', async () => {
      run.mockResolvedValue({ log_type: 'IN', time: '2027-01-04 07:20:00', late_minutes: 0, office_network: false })
      const asked = device()
      card(home())
      await act(async () => asked[0]?.ok(1.0003))
      await act(async () => show())
      await waitFor(() => expect(asked).toHaveLength(2))
      await pressLate(asked, 3)
      await act(async () => asked[1]?.ok(1.0003))
      await enabled()
      await act(async () => pressAt(performance.now()))
      expect(run).toHaveBeenCalledTimes(1)
      await act(async () => asked[2]?.ok(1.0003))
      expect(nextCard()).toBe(false)
    })
  })

  it('stops the read that still waits for the person when the button asks again', async () => {
    Object.defineProperty(navigator, 'permissions', { configurable: true, value: { query: () => Promise.resolve(Object.assign(new EventTarget(), { state: 'prompt' })) } })
    vi.useFakeTimers()
    try {
      const asked = device()
      card(home())
      await act(() => vi.advanceTimersByTimeAsync(20_000))
      expect(clearWatch).not.toHaveBeenCalled()
      fireEvent.click(screen.getByRole('button', { name: 'Hỏi lại quyền vị trí' }))
      expect(asked).toHaveLength(2)
      expect(clearWatch).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
      Reflect.deleteProperty(navigator, 'permissions')
    }
  })

  it('says it is reading as soon as the person allows the position, not that the browser still asks', async () => {
    const permission = Object.assign(new EventTarget(), { state: 'prompt' })
    Object.defineProperty(navigator, 'permissions', { configurable: true, value: { query: () => Promise.resolve(permission) } })
    try {
      device()
      card(home())
      expect(await screen.findByText('Đang chờ quyền vị trí')).toBeTruthy()
      permission.state = 'granted'
      await act(async () => void permission.dispatchEvent(new Event('change')))
      expect(screen.getByText('Đang đọc vị trí…')).toBeTruthy()
    } finally {
      Reflect.deleteProperty(navigator, 'permissions')
    }
  })

  it('keeps the focus on the button while it reads again, whatever the server answers meanwhile', async () => {
    const asked = device()
    const at = (now: string) => <MemoryRouter><CheckinCard home={home({ now })} reload={() => {}} /></MemoryRouter>
    const { rerender } = render(at('2027-01-04 09:30:00'))
    await act(async () => asked[0]?.fail())
    const again = screen.getByRole('button', { name: 'Đọc lại vị trí' })
    again.focus()
    fireEvent.click(again)
    rerender(at('2027-01-04 09:30:03'))
    expect(screen.getByLabelText('Giờ máy chủ').textContent).toBe('09:30:03')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Đọc lại vị trí' }))
    expect(again.getAttribute('aria-disabled')).toBe('true')
    fireEvent.click(again)
    expect(asked).toHaveLength(2)
  })

  it('offers the browser inside Lark, and nowhere else', async () => {
    at(1.01, 100)
    card(home())
    await screen.findByText(/ngoài phạm vi/)
    expect(screen.queryByRole('link', { name: 'Mở bằng trình duyệt' })).toBeNull()
    cleanup()
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) Lark/7.40.0')
    card(home())
    expect((await screen.findByRole('link', { name: 'Mở bằng trình duyệt' })).getAttribute('href')).toContain('lk_mobile_jump_to_browser=true')
  })

  it('lights the button up when the person walks in with the page open', async () => {
    vi.useFakeTimers()
    try {
      at(1.01, 100)
      card(home())
      await act(() => vi.advanceTimersByTimeAsync(0))
      expect(reason()).toContain('ngoài phạm vi 200 m')
      at(1.0003, 100)
      await act(() => vi.advanceTimersByTimeAsync(60_000))
      expect((button() as HTMLButtonElement).disabled).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('says why for an account without an employee', () => {
    card(home({ employee: false, checkin: undefined }))
    expect(reason()).toContain('chưa gắn với hồ sơ nhân viên')
    expect((button() as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('the home', () => {
  it('opens the income screen from the payslip card', () => {
    vi.mocked(api.useMyHome).mockReturnValue(
      answer(home({ cards: { workdays: { month: '2027-01', total: null }, leave_left: 5.5, requests_waiting: 0, payslip: { count: 2, latest: '2027-01' } } })),
    )
    render(<MemoryRouter><HrPortalHome /></MemoryRouter>)
    const cards = within(screen.getByRole('list', { name: 'Tóm tắt' })).getAllByRole('link')
    expect(cards[3]!.getAttribute('href')).toBe('/hr/my/thu-nhap')
    expect(within(cards[0]!).getByText('—')).toBeTruthy()
  })

  it('says where the day stands from the hours of the rule, and nothing on a day without hours', () => {
    const shift = { morning: { start: '07:30', end: '11:30' }, afternoon: { start: '13:00', end: '16:30' } }
    card(home({ checkin: checkin({ shift }) }))
    expect(screen.getByText('Còn 7 giờ đến 16:30')).toBeTruthy()
    cleanup()
    card(home({ checkin: checkin({ shift: { ...shift, afternoon: null } }) }))
    expect(screen.getByText('Còn 2 giờ đến 11:30')).toBeTruthy()
    cleanup()
    card(home({ checkin: checkin({ shift: null }) }))
    expect(screen.queryByText(/^Còn .* đến/)).toBeNull()
  })

  it('has four cards, each count the rows of the screen it opens', () => {
    at(1.0003, 100)
    const punches = [
      { time: '2027-01-04 07:20:00', log_type: 'IN' as const, location_ok: true },
      { time: '2027-01-04 11:30:00', log_type: 'OUT' as const, location_ok: true, office_network: true },
    ]
    vi.mocked(api.useMyHome).mockReturnValue(
      answer(
        home({
          checkin: checkin({ punches }),
          cards: { workdays: { month: '2027-01', total: 3.5 }, leave_left: 5.5, requests_waiting: 3, payslip: { count: 4, latest: '2026-11' } },
        }),
      ),
    )
    render(<MemoryRouter><HrPortalHome /></MemoryRouter>)
    const cards = within(screen.getByRole('list', { name: 'Tóm tắt' })).getAllByRole('link')
    expect(cards.map((link) => link.getAttribute('href'))).toEqual([
      '/hr/my/cong?month=2027-01',
      '/hr/my/leave',
      '/hr/my/requests?status=Pending',
      '/hr/my/thu-nhap',
    ])
    expect(within(screen.getByRole('list', { name: 'Lượt chấm hôm nay' })).getAllByRole('listitem').map((row) => row.textContent)).toEqual([expect.stringMatching(/Vị trí hợp lệ$/), expect.stringMatching(/Qua mạng văn phòng$/)])
    expect(within(cards[2]!).getByText('3')).toBeTruthy()
    expect(cards[3]!.textContent).toBe('Phiếu lương11/2026tháng mới nhất')
  })

  it('has a card of the calendar of the team for a direct manager only', () => {
    const cards = { workdays: { month: '2027-01', total: 3.5 }, leave_left: 5.5, requests_waiting: 0, payslip: { count: 0, latest: null } }
    vi.mocked(api.useMyHome).mockReturnValue(answer(home({ cards: { ...cards, team: 6 } })))
    const { rerender } = render(<MemoryRouter><HrPortalHome /></MemoryRouter>)
    const card = screen.getByRole('link', { name: /Lịch nghỉ của nhóm/ })
    expect([card.getAttribute('href'), within(card).getByText('6')]).toEqual(['/hr/my/team', expect.anything()])
    vi.mocked(api.useMyHome).mockReturnValue(answer(home({ cards: { ...cards, team: 0 } })))
    rerender(<MemoryRouter><HrPortalHome /></MemoryRouter>)
    expect(screen.queryByRole('link', { name: /Lịch nghỉ/ })).toBeNull()
  })

  it('starts with the requests to decide when some wait, also for an account without an employee', () => {
    const cards = { workdays: { month: '2027-01', total: 3.5 }, leave_left: 5.5, requests_waiting: 0, payslip: { count: 0, latest: null } }
    const links = (data: PortalHome) => {
      cleanup()
      vi.mocked(api.useMyHome).mockReturnValue(answer(data))
      render(<MemoryRouter><HrPortalHome /></MemoryRouter>)
      return within(screen.getByRole('list', { name: 'Tóm tắt' })).getAllByRole('link')
    }
    const [first, ...others] = links(home({ to_decide: 3, cards }))
    expect([first!.getAttribute('href'), first!.textContent]).toEqual(['/hr/my/duyet', 'Chờ bạn duyệt3đơn'])
    expect(others).toHaveLength(4)
    expect(links(home({ to_decide: 0, cards }))).toHaveLength(4)
    const board: PortalHome = { employee: false, now: '2027-01-04 08:00:00', to_decide: 2 }
    expect(links(board).map((link) => link.getAttribute('href'))).toEqual(['/hr/my/duyet'])
    cleanup()
    vi.mocked(api.useMyHome).mockReturnValue(answer({ ...board, to_decide: 0 }))
    render(<MemoryRouter><HrPortalHome /></MemoryRouter>)
    expect(screen.queryByRole('list', { name: 'Tóm tắt' })).toBeNull()
  })

  it('shows a dash and the short text, not 0 days, on the leave card while ERP has no allocation', () => {
    vi.mocked(api.useMyHome).mockReturnValue(
      answer(home({ cards: { workdays: { month: '2027-01', total: 3.5 }, leave_left: null, requests_waiting: 0, payslip: { count: 0, latest: null } } })),
    )
    render(<MemoryRouter><HrPortalHome /></MemoryRouter>)
    const card = screen.getByRole('link', { name: /Phép năm còn/ })
    expect(within(card).getByText('—')).toBeTruthy()
    expect(within(card).getByText(api.LEAVE_NOT_OPENED)).toBeTruthy()
    expect(card.textContent).not.toContain('0')
  })

  it('keeps the card for an account without an active employee, its button disabled with the reason', () => {
    vi.mocked(api.useMyHome).mockReturnValue(answer<PortalHome>({ employee: false, now: '2027-01-04 09:30:00' }))
    render(<MemoryRouter><HrPortalHome /></MemoryRouter>)
    expect((button() as HTMLButtonElement).disabled).toBe(true)
    expect(reason()).toContain('chưa gắn với hồ sơ nhân viên đang làm')
    expect(screen.queryByRole('list', { name: 'Tóm tắt' })).toBeNull()
  })

  it('opens the requests list on the pending ones only, as many as the card counts', () => {
    const row = (name: string, status: string): MyRequestRow => ({ doctype: 'VET HR Request', name, label: 'Tăng ca', session: null, start: '2027-01-04 18:00:00', end: '2027-01-04 20:00:00', status, waiting_on: null, approver_name: null, creation: '2027-01-04 10:00:00' })
    // The server picks the status, so the list holds the pending rows only.
    const data: MyRequests = { employee: true, rows: [row('A', 'Pending'), row('C', 'Pending')] }
    vi.mocked(api.useMyRequests).mockReturnValue(answer(data))
    render(<MemoryRouter initialEntries={['/hr/my/requests?status=Pending']}><HrMyRequests /></MemoryRouter>)
    expect(vi.mocked(api.useMyRequests).mock.lastCall?.[0]).toBe('Pending')
    expect(within(screen.getByRole('list', { name: 'Đơn từ của tôi' })).getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByText(/Đang xem: Chờ duyệt \(2 đơn\)/)).toBeTruthy()
  })
})

describe('the workdays of a month', () => {
  it('shows the total, the lock, the Lark figure beside a month of 2026 and the flags of each day', () => {
    vi.mocked(api.useMyDays).mockReturnValue(answer<MyWorkdayMonth>(MyDaysSpec))
    render(<MemoryRouter initialEntries={['/hr/my/cong?month=2026-11']}><HrMyDays /></MemoryRouter>)
    expect(vi.mocked(api.useMyDays).mock.lastCall?.[0]).toBe('2026-11')
    expect(screen.getByText('21,5 công')).toBeTruthy()
    expect(screen.getByText('Đã chốt')).toBeTruthy()
    expect(screen.getByText('Lark ghi tháng này: 21 công')).toBeTruthy()
    expect(screen.getByRole('button', { name: /^03\/11\/2026, Thứ Ba: 1 công · Đi trễ · Có công đơn$/ })).toBeTruthy()
    expect(screen.getByRole('combobox', { name: 'Tháng' })).toBeTruthy()
  })

  it('says why a month has nothing and what to do', () => {
    vi.mocked(api.useMyDays).mockReturnValue(answer<MyWorkdayMonth>({ ...MyDaysSpec, found: false, totals: null, days: [], lark_total: null }))
    render(<MemoryRouter><HrMyDays /></MemoryRouter>)
    expect(screen.getByText(/ERP chưa có công của tháng 11\/2026/)).toBeTruthy()
  })
})

describe('the annual leave', () => {
  it('breaks the balance down and lists the ledger', () => {
    vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>(MyLeaveSpec))
    render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
    const balance = screen.getByRole('region', { name: 'Số dư phép năm' })
    for (const text of ['Tổng được cấp', 'Phép tồn từ năm trước', 'Dùng đến hết ngày 31/03/2027', 'Phép thâm niên', 'Phép tích luỹ hằng tháng', 'Đã dùng', 'Đang chờ duyệt', 'Còn lại', '4,5 ngày']) {
      expect(within(balance).getByText(text)).toBeTruthy()
    }
    expect(within(screen.getByRole('list', { name: 'Sổ phép' })).getAllByRole('listitem')).toHaveLength(2)
  })

  it('shows the balance of each other leave type, also while the annual leave is not opened', () => {
    for (const balance of [MyLeaveSpec.balance, null]) {
      vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>({ ...MyLeaveSpec, balance }))
      render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
      const [row] = within(screen.getByRole('list', { name: 'Loại phép khác' })).getAllByRole('listitem')
      expect(row!.textContent).toContain('Còn 2 / 3 ngày')
      expect(row!.textContent).toContain('Đã dùng 1 ngày · Chờ duyệt 0,5 ngày')
      cleanup()
    }
  })

  it.each([
    ['2027-01-04', /mở sau khi trả xong lương tháng 12\/2026/],
    ['2027-02-04', /báo HR xem lại hồ sơ/],
  ])('on %s says why the year has no annual leave, and sends to HR only after January', (day, text) => {
    vi.setSystemTime(new Date(`${day}T03:00:00Z`))
    vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>({ ...MyLeaveSpec, year: 2027, balance: null }))
    render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
    expect(screen.getByText(text)).toBeTruthy()
    vi.useRealTimers()
  })

  it('opens the request form on a leave request, and only for an account with an employee', () => {
    vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>(MyLeaveSpec))
    render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
    const link = new URL(screen.getByRole('link', { name: 'Xin nghỉ phép' }).getAttribute('href')!, 'http://x')
    expect(link.pathname).toBe('/hr/my/requests/new')
    expect(link.searchParams.get('type')).toBe('Nghỉ phép (≤ 3 ngày)')
    cleanup()
    vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>({ employee: false, year: 2027, years: [], balance: null, ledger: [], others: [] }))
    render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
    expect(screen.queryByRole('link', { name: 'Xin nghỉ phép' })).toBeNull()
  })

  it('shows the days the adjustments add or take, and no row when there are none', () => {
    const balance = () => within(screen.getByRole('region', { name: 'Số dư phép năm' }))
    for (const [adjusted, shown] of [[-0.5, /[-−]0,5 ngày/], [0.5, /\+0,5 ngày/]] as const) {
      vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>({ ...MyLeaveSpec, balance: { ...MyLeaveSpec.balance!, adjusted, left: 4.5 + adjusted } }))
      render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
      expect(balance().getByText('Điều chỉnh').parentElement!.textContent).toMatch(shown)
      cleanup()
    }
    vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>(MyLeaveSpec))
    render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
    expect(balance().queryByText('Điều chỉnh')).toBeNull()
  })

  it('shows an expired carry as expired', () => {
    vi.mocked(api.useMyLeave).mockReturnValue(answer<MyLeave>({ ...MyLeaveSpec, balance: { ...MyLeaveSpec.balance!, carry_expired: true, expired: 2 } }))
    render(<MemoryRouter><HrMyLeave /></MemoryRouter>)
    expect(screen.getByText('Đã hết hạn ngày 31/03/2027')).toBeTruthy()
    expect(screen.getByText('Đã hết hạn')).toBeTruthy()
  })
})

const MAY: ConfirmState = { confirmed_on: null, can_confirm: true, can_complain: true }
const OPEN_MONTH: MyWorkdayMonth = { ...MyDaysSpec, month: '2027-01', months: ['2027-01'], lark_total: null, confirm: MAY, totals: { ...MyDaysSpec.totals!, month: '2027-01', locked: false } }

describe('the confirmation of a workday month', () => {
  it('confirms the month and reloads', async () => {
    const reload = vi.fn()
    vi.mocked(api.useMyDays).mockReturnValue({ ...answer<MyWorkdayMonth>(OPEN_MONTH), reload })
    run.mockResolvedValue({ month: '2027-01', confirmed_on: '2027-02-03 08:00:00' })
    render(<MemoryRouter initialEntries={['/hr/my/cong?month=2027-01']}><HrMyDays /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Xác nhận công' }))
    const question = within(screen.getByRole('dialog', { name: 'Xác nhận công tháng 01/2027?' }))
    expect(question.getByText(/Sau khi xác nhận bạn không khiếu nại được nữa/)).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
    fireEvent.click(question.getByRole('button', { name: 'Xác nhận công' }))
    await waitFor(() => expect(reload).toHaveBeenCalled())
    expect(run).toHaveBeenCalledWith({ month: '2027-01' })
  })

  it('files a complaint with its text, and shows no button once the month is confirmed or cannot be', async () => {
    vi.mocked(api.useMyDays).mockReturnValue(answer<MyWorkdayMonth>(OPEN_MONTH))
    run.mockResolvedValue({ name: 'HR-GRIEV-2027-00001' })
    render(<MemoryRouter initialEntries={['/hr/my/cong?month=2027-01']}><HrMyDays /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Khiếu nại' }))
    fireEvent.change(await screen.findByRole('textbox', { name: 'Nội dung khiếu nại' }), { target: { value: 'Thiếu một ngày' } })
    fireEvent.click(screen.getByRole('button', { name: 'Gửi khiếu nại' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ kind: 'workday', month: '2027-01', text: 'Thiếu một ngày' }))
    await screen.findByText('Đã gửi khiếu nại, HR sẽ xem')
    cleanup()
    vi.mocked(api.useMyDays).mockReturnValue(answer<MyWorkdayMonth>({ ...OPEN_MONTH, confirm: { confirmed_on: '2027-02-03 08:00:00', can_confirm: false, can_complain: false } }))
    render(<MemoryRouter initialEntries={['/hr/my/cong?month=2027-01']}><HrMyDays /></MemoryRouter>)
    expect(screen.getByText(/Đã xác nhận lúc 03\/02\/2027/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Khiếu nại' })).toBeNull()
    cleanup()
    vi.mocked(api.useMyDays).mockReturnValue(answer<MyWorkdayMonth>({ ...OPEN_MONTH, confirm: { confirmed_on: null, can_confirm: false, can_complain: false } }))
    render(<MemoryRouter initialEntries={['/hr/my/cong?month=2027-01']}><HrMyDays /></MemoryRouter>)
    expect(screen.queryByRole('button', { name: /Xác nhận|Khiếu nại/ })).toBeNull()
  })
})

const SLIP: IncomePayslip = {
  month: '2027-01',
  from: '2027-01-01',
  to: '2027-01-31',
  payment_days: 20,
  gross: 12_000_000,
  deduction: 2_000_000,
  net: 10_000_000,
  earnings: [{ label: 'Lương theo công', amount: 12_000_000 }],
  deductions: [{ label: 'Bảo hiểm', amount: 2_000_000 }],
  memo: [],
  ...MAY,
}

describe('the payslips of 2027', () => {
  it('shows every group of lines of a published slip and confirms it', async () => {
    const reload = vi.fn()
    vi.mocked(api.useMyIncome).mockReturnValue({ ...answer<MyIncome>({ employee: true, slips: [SLIP] }), reload })
    run.mockResolvedValue({ month: '2027-01', confirmed_on: '2027-02-03 08:00:00' })
    render(<MemoryRouter><HrMyIncome /></MemoryRouter>)
    expect(screen.getByText('Chưa xác nhận')).toBeTruthy()
    expect(screen.getByText('Lương theo công')).toBeTruthy()
    expect(screen.getByText('Bảo hiểm')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Xác nhận phiếu lương' }))
    expect(run).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Xác nhận phiếu lương' }))
    await waitFor(() => expect(reload).toHaveBeenCalled())
    expect(run).toHaveBeenCalledWith({ month: '2027-01' })
  })

  it('says there is nothing while no month is published, and no confirm button for a confirmed slip', () => {
    vi.mocked(api.useMyIncome).mockReturnValue(answer<MyIncome>({ employee: true, slips: [] }))
    render(<MemoryRouter initialEntries={['/hr/my/thu-nhap?year=2027']}><HrMyIncome /></MemoryRouter>)
    expect(screen.getByText(/Chưa có phiếu lương nào được công bố/)).toBeTruthy()
    cleanup()
    vi.mocked(api.useMyIncome).mockReturnValue(answer<MyIncome>({ employee: true, slips: [{ ...SLIP, confirmed_on: '2027-02-03 08:00:00', can_confirm: false, can_complain: false }] }))
    render(<MemoryRouter><HrMyIncome /></MemoryRouter>)
    expect(screen.getByText(/Đã xác nhận lúc 03\/02\/2027/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Xác nhận|Khiếu nại/ })).toBeNull()
  })
})
