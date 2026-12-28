// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import { useRequestPreview } from './hr-api'

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useQuery: vi.fn() }))

const answer = { employee: true, cong: 1 }
const leave = (day: string) => ({ request_type: 'Nghỉ phép', start_at: `${day} 00:00:00`, end_at: `${day} 23:59:59` })
/** The day the server was asked about last, or null when it is not asked. */
const asked = () => {
  const [, params, enabled] = vi.mocked(ui.useQuery).mock.lastCall!
  return enabled ? String(params?.start_at).slice(0, 10) : null
}
const preview = (day: string) => renderHook(({ on }) => useRequestPreview(on ? leave(on) : null), { initialProps: { on: day } })

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-12-28T10:00:00+07:00') })
  vi.mocked(ui.useQuery).mockReturnValue({ data: answer, loading: false, error: null, offline: false, reload: () => {} })
})
afterEach(() => vi.useRealTimers())
const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms))

it('asks once the dates have been still for a moment, and answers nothing for the dates before', () => {
  const { result, rerender } = preview('2027-01-04')
  wait(300)
  expect([asked(), result.current.loading]).toEqual(['2027-01-04', false])
  rerender({ on: '2027-01-05' })
  wait(200)
  rerender({ on: '2027-01-06' })
  wait(200)
  expect([asked(), result.current.loading]).toEqual(['2027-01-04', true])
  wait(100)
  expect([asked(), result.current.loading]).toEqual(['2027-01-06', false])
})

it('does not ask about a year still being typed, nor keep the answer to other dates', () => {
  const { result, rerender } = preview('2027-01-04')
  wait(300)
  for (const day of ['0002-01-04', '0202-01-04', '2029-01-04']) {
    rerender({ on: day })
    expect(result.current.data).toBeNull()
    wait(300)
    expect([asked(), result.current.data]).toEqual([null, null])
  }
  rerender({ on: '2025-12-31' })
  wait(300)
  expect(asked()).toBe('2025-12-31')
})
