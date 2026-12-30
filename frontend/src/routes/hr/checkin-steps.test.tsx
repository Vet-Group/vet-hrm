// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import { PORTAL_METHOD } from '../../lib/hr-api'
import type { DaySlot, DayStep, PortalCheckin } from '../../types/hr'
import { CheckinCard } from './checkin-card'
import { MissedPunches } from './missed-punches'

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))

const run = vi.fn()
const reload = vi.fn()
beforeEach(() => {
  run.mockReset().mockResolvedValue({ quiet: true })
  reload.mockReset()
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  Reflect.deleteProperty(navigator, 'serviceWorker')
})

/** This browser: notifications granted and subscribed, not asked yet, or blocked. */
function device(permission: NotificationPermission, subscribed = permission === 'granted') {
  vi.stubGlobal('Notification', { permission })
  vi.stubGlobal('PushManager', class {})
  const worker = { pushManager: { getSubscription: async () => (subscribed ? {} : null) } }
  Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: { getRegistration: async () => worker } })
}

const DAY = '2027-01-04'
const HOURS: Record<DaySlot, [string, 'IN' | 'OUT', string, string]> = {
  morning_in: ['Sáng', 'IN', '07:30', '08:00'],
  morning_out: ['Sáng', 'OUT', '11:30', '12:29'],
  afternoon_in: ['Chiều', 'IN', '13:00', '13:30'],
  afternoon_out: ['Chiều', 'OUT', '16:30', '23:59'],
}
/** The day by its states, each with the time of its punch after a space: "late 07:41". */
const day = (...states: string[]): DayStep[] =>
  (Object.keys(HOURS) as DaySlot[]).slice(0, states.length).map((slot, index) => {
    const [session, way, at, until] = HOURS[slot]
    const [state, time] = states[index]!.split(' ')
    return { slot, session, way, at, until, state: state as DayStep['state'], time: time ? `${DAY} ${time}:00` : null }
  })

function show(clock: string, steps: DayStep[], over: Partial<PortalCheckin> = {}) {
  const checkin: PortalCheckin = {
    active: true, past_last_day: false, open: true, way: 'IN', no_credit: null, refresh_at: `${DAY} 23:59:00`, consent: true, punches: [],
    gap_seconds: 60, office_network: true, fence: { lat: 1, lng: 100, radius_m: 200 }, steps, reminders: { quiet: false }, ...over,
  }
  const home = {
    employee: true, now: `${DAY} ${clock}:00`, checkin,
    cards: { workdays: { month: '2027-01', total: 0 }, leave_left: 0, requests_waiting: 0, payslip: { count: 0, latest: null } },
  }
  return render(<MemoryRouter><CheckinCard home={home} reload={reload} /></MemoryRouter>)
}
const strip = () => within(screen.getByRole('list', { name: 'Các lượt chấm của hôm nay' })).getAllByRole('listitem').map((item) => item.textContent)

describe('the punches of the day on the check-in card', () => {
  it('shows each with its hour, or the time it was made, and a word for how it stands', () => {
    device('default')
    show('13:10', day('done 07:24', 'missed', 'now', 'next'))
    expect(strip()).toEqual(['Vào sáng07:24Đã chấm', 'Ra sáng11:30Thiếu', 'Vào chiều13:00Chấm ngay', 'Ra chiều16:30Chưa đến'])
  })

  it.each([
    ['07:20', ['now', 'next', 'next', 'next'], 'Chấm vào ca sáng trước 07:30'],
    ['07:41', ['now', 'next', 'next', 'next'], 'Đã quá 07:30, chấm vào ca sáng chậm nhất 08:00'],
    ['09:00', ['done 07:24', 'next', 'next', 'next'], 'Lượt tiếp theo: ra ca sáng, 11:30'],
    ['16:31', ['done 07:24', 'done 11:31', 'done 12:58', 'now'], 'Đến giờ chấm ra ca chiều'],
    ['17:00', ['done 07:24', 'done 11:31', 'done 12:58', 'done 16:32'], 'Hôm nay bạn đã chấm đủ'],
    ['17:00', ['done 07:24', 'done 11:31', 'missed', 'done 16:32'], 'Hôm nay không còn lượt chấm nào'],
    ['09:00', ['off', 'off', 'off', 'off'], 'Hôm nay bạn có đơn, không cần chấm công'],
  ])('says at %s what comes now', (clock, states, line) => {
    device('default')
    show(clock, day(...states))
    expect(screen.getByText(line)).toBeTruthy()
  })

  it('keeps the button, but no longer as the call of the card, once the day asks for nothing more', () => {
    device('default')
    const look = () => screen.getByRole('button', { name: 'Chấm công vào' }).className
    show('07:20', day('now', 'next', 'next', 'next'))
    const calling = look()
    cleanup()
    show('17:00', day('done 07:24', 'done 11:31', 'done 12:58', 'done 16:32'))
    expect(look()).not.toBe(calling)
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Chấm công vào' }).disabled).toBe(false)
  })

  it('opens the two requests that settle a missing punch, the explanation on its day and half', () => {
    const links = (slots: DaySlot[]) => {
      cleanup()
      render(<MemoryRouter><MissedPunches day="2026-12-31" slots={slots} /></MemoryRouter>)
      return new URL(screen.getByRole<HTMLAnchorElement>('link', { name: 'Gửi Giải trình công' }).href).searchParams
    }
    expect(Object.fromEntries(links(['afternoon_out']))).toMatchObject({ type: 'Giải trình công', day: '2026-12-31', session: 'Chiều' })
    expect(links(['morning_in', 'afternoon_out']).get('session')).toBe('Cả ngày')
    expect(screen.getByRole('link', { name: 'Gửi đơn xin nghỉ' })).toBeTruthy()
    expect(screen.getByText('Thứ Năm, 31/12/2026 còn thiếu lượt chấm công')).toBeTruthy()
    cleanup()
    expect(render(<MemoryRouter><MissedPunches day="2026-12-31" slots={[]} /></MemoryRouter>).container.textContent).toBe('')
  })
})

describe('the reminders on the check-in card', () => {
  const row = () => screen.findByRole('region', { name: 'Nhắc chấm công' })
  const waiting = day('now', 'next', 'next', 'next')

  it('offers a device without them the sheet of the Workspace, also when the browser blocks them', async () => {
    device('default')
    show('07:20', waiting)
    expect(within(await row()).getByRole<HTMLAnchorElement>('link', { name: 'Bật nhắc' }).href).toContain('?push_setup=1')
    cleanup()
    device('denied')
    show('07:20', waiting)
    expect(within(await row()).getByRole('link', { name: 'Cách mở lại' })).toBeTruthy()
  })

  it('turns from the offer to the switch when the sheet has turned them on', async () => {
    device('default')
    show('07:20', waiting)
    await row()
    device('granted')
    act(() => void window.dispatchEvent(new Event('vet:push-changed')))
    expect(await screen.findByRole('button', { name: 'Tắt hôm nay' })).toBeTruthy()
  })

  it('stops them for today and starts them again', async () => {
    device('granted')
    show('07:20', waiting)
    fireEvent.click(await screen.findByRole('button', { name: 'Tắt hôm nay' }))
    await waitFor(() => expect(reload).toHaveBeenCalled())
    expect(vi.mocked(ui.useMutation)).toHaveBeenCalledWith(PORTAL_METHOD.reminders)
    expect(run).toHaveBeenLastCalledWith({ quiet: true })
    cleanup()
    show('07:20', waiting, { reminders: { quiet: true } })
    fireEvent.click(await screen.findByRole('button', { name: 'Nhắc lại' }))
    expect(run).toHaveBeenLastCalledWith({ quiet: false })
  })

  it('says why when the server refuses, and keeps the switch', async () => {
    device('granted')
    run.mockRejectedValue({ kind: 'server', status: 500, title: 'Lỗi', message: 'Máy chủ đang bận.' })
    show('07:20', waiting)
    fireEvent.click(await screen.findByRole('button', { name: 'Tắt hôm nay' }))
    await waitFor(() => expect(screen.getByRole('region', { name: 'Nhắc chấm công' }).textContent).toMatch(/Máy chủ đang bận|Lỗi/))
    expect(reload).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Tắt hôm nay' })).toBeTruthy()
  })

  it('has nothing to say while nobody is reminded, or once a device that has them waits for nothing today', async () => {
    device('granted')
    show('07:20', waiting, { reminders: null })
    await act(async () => {})
    expect(screen.queryByRole('region', { name: 'Nhắc chấm công' })).toBeNull()
    cleanup()
    show('17:00', day('done 07:24', 'done 11:31', 'done 12:58', 'done 16:32'))
    await act(async () => {})
    expect(screen.queryByRole('region', { name: 'Nhắc chấm công' })).toBeNull()
  })
})
