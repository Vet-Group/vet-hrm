// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import { useHrPresence } from './hr-api'

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useQuery: vi.fn() }))

const reload = vi.fn()
beforeEach(() => {
  vi.useFakeTimers()
  vi.mocked(ui.useQuery).mockReturnValue({ data: null, loading: false, error: null, offline: false, reload })
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})
const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms))

it('reads who is at work each minute, not in a hidden tab, and stops with the page', () => {
  const { unmount } = renderHook(() => useHrPresence())
  wait(59_000)
  expect(reload).toHaveBeenCalledTimes(0)
  wait(1_000)
  expect(reload).toHaveBeenCalledTimes(1)
  const seen = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  wait(180_000)
  expect(reload).toHaveBeenCalledTimes(1)
  seen.mockReturnValue('visible')
  wait(60_000)
  expect(reload).toHaveBeenCalledTimes(2)
  unmount()
  wait(120_000)
  expect(reload).toHaveBeenCalledTimes(2)
})
