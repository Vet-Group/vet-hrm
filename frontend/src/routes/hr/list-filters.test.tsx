// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ChipRow } from './list-filters'

afterEach(cleanup)

it('scrolls to the current chip when it changes or the counts move it, and leaves a scroll of the reader alone', () => {
  // Each chip is as wide as ten times its letters.
  const place = vi.spyOn(HTMLElement.prototype, 'offsetLeft', 'get').mockImplementation(function (this: HTMLElement) {
    let left = 0
    for (let before = this.previousElementSibling; before; before = before.previousElementSibling) left += 10 * before.textContent!.length
    return left
  })
  const row = (current: number, count = '') => (
    <ChipRow label="Mẫu">
      {['Mot', 'Hai', 'Ba'].map((name, index) => (
        <a key={name} href="/" aria-current={index === current ? 'page' : undefined}>
          {name + count}
        </a>
      ))}
    </ChipRow>
  )
  const { rerender } = render(row(2))
  const nav = screen.getByRole('navigation', { name: 'Mẫu' })
  expect(nav.scrollLeft).toBe(60 - 16)
  rerender(row(2, '12'))
  expect(nav.scrollLeft).toBe(100 - 16)
  nav.scrollLeft = 5
  rerender(row(2, '12'))
  expect(nav.scrollLeft).toBe(5)
  rerender(row(1, '12'))
  expect(nav.scrollLeft).toBe(50 - 16)
  place.mockRestore()
})
