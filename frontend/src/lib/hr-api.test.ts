import { describe, expect, it } from 'vitest'
import { spanText } from './hr-api'

describe('when a request runs', () => {
  it('writes one time when it starts and ends at the same moment, with the session if there is one', () => {
    expect(spanText('2026-12-25 07:30:00', '2026-12-25 07:30:00', 'Sáng')).toBe('25/12/2026 07:30 · Sáng')
    expect(spanText('2026-12-25 15:00:00', '2026-12-25 15:00:00.000000')).toBe('25/12/2026 15:00')
  })

  it('writes both ends when they differ, and days alone for whole days', () => {
    expect(spanText('2026-12-25 07:30:00', '2026-12-25 11:30:00', 'Sáng')).toBe('25/12/2026 07:30 – 11:30 · Sáng')
    expect(spanText('2026-12-25 22:00:00', '2026-12-26 22:00:00')).toBe('25/12/2026 22:00 – 26/12/2026 22:00')
    expect(spanText('2026-12-25', '2026-12-25', 'Chiều')).toBe('25/12/2026 · Chiều')
  })
})
