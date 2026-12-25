// @vitest-environment jsdom
import { useState } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/hr-api'
import type { MyCalendar } from '../../types/hr'
import { DayPicker } from './day-picker'

vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useMyCalendar: vi.fn() }))

const CALENDAR: MyCalendar = {
  employee: true,
  holidays: [{ date: '2027-01-01', label: 'Tết Dương lịch' }],
  half_saturdays: ['2027-01-09'],
  mine: [{ from: '2027-01-12', to: '2027-01-13', type: 'Nghỉ phép', session: null, state: 'waiting' }],
}
beforeEach(() => {
  vi.mocked(api.useMyCalendar).mockReturnValue({ data: CALENDAR, loading: false, error: null, offline: false, reload: () => {} } as ReturnType<typeof api.useMyCalendar>)
})
afterEach(cleanup)

const picked = vi.fn()
function Form({ range = true }: { range?: boolean }) {
  const [span, setSpan] = useState({ from: '2027-01-04', to: '' })
  return (
    <>
      <input aria-label="from" value={span.from} onChange={(event) => setSpan({ from: event.target.value, to: '' })} />
      <DayPicker {...span} range={range} onPick={(from, to) => { picked(from, to); setSpan({ from, to }) }} />
    </>
  )
}
const day = (date: string) => screen.getByRole('button', { name: new RegExp(`^${date}/2027`) })
const chosen = () => screen.getAllByRole('button', { pressed: true }).map((button) => button.getAttribute('aria-label')?.slice(0, 5))

describe('the calendar of a request', () => {
  it('says what a day is: a holiday by name, a half Saturday, a day already asked for', () => {
    render(<Form />)
    expect(day('01/01').getAttribute('aria-label')).toBe('01/01/2027, Thứ Sáu, Tết Dương lịch')
    expect(day('09/01').getAttribute('aria-label')).toBe('09/01/2027, Thứ Bảy, chỉ làm buổi sáng')
    expect(day('13/01').getAttribute('aria-label')).toBe('13/01/2027, Thứ Tư, đã có đơn Nghỉ phép, chờ duyệt')
    expect(screen.getByText('01/01 Tết Dương lịch')).toBeTruthy()
  })

  it('ends the range on a second, later day and starts over on the third', () => {
    render(<Form />)
    fireEvent.click(day('06/01'))
    expect(picked).toHaveBeenLastCalledWith('2027-01-04', '2027-01-06')
    expect(chosen()).toEqual(['04/01', '05/01', '06/01'])
    fireEvent.click(day('08/01'))
    expect(chosen()).toEqual(['08/01'])
    fireEvent.click(day('05/01')) // an earlier day is a new start, never a range backwards
    expect(chosen()).toEqual(['05/01'])
  })

  it('picks one day only where the request is one day', () => {
    render(<Form range={false} />)
    fireEvent.click(day('06/01'))
    expect(picked).toHaveBeenLastCalledWith('2027-01-06', '')
    expect(chosen()).toEqual(['06/01'])
  })

  it('asks for the month it shows, and follows a date typed in the field', () => {
    render(<Form />)
    fireEvent.click(screen.getByRole('button', { name: 'Tháng sau' }))
    expect(vi.mocked(api.useMyCalendar).mock.lastCall).toEqual(['2027-02-01', '2027-02-28'])
    fireEvent.change(screen.getByLabelText('from'), { target: { value: '2027-05-03' } })
    expect(vi.mocked(api.useMyCalendar).mock.lastCall).toEqual(['2027-05-01', '2027-05-31'])
    // A year still being typed, or one digit too long, moves nothing and breaks nothing.
    for (const value of ['0002-01-04', '20277-01-04']) {
      fireEvent.change(screen.getByLabelText('from'), { target: { value } })
      expect(vi.mocked(api.useMyCalendar).mock.lastCall).toEqual(['2027-05-01', '2027-05-31'])
    }
  })
})
