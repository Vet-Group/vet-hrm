// @vitest-environment jsdom
import { createRequire } from 'node:module'
import { cleanup, render, screen } from '@testing-library/react'
import React from 'react'
import ReactDom from 'react-dom'
import { afterEach, describe, expect, it } from 'vitest'
import { Badge } from '@vet/ui'
import { erpFrontend } from '../scripts/erp-dir.js'

afterEach(cleanup)

// Two copies of React make every hook fail ("Invalid hook call"), whichever file loaded the other copy: the tests, a
// library of this app or the shared package. They all have to be the install of the erp checkout.
describe('one React for the tests, this app and @vet/ui', () => {
  it('is the install of the erp checkout that the tests load', () => {
    const fromErp = createRequire(`${erpFrontend()}/package.json`)
    expect(fromErp('react')).toBe(React)
    expect(fromErp('react-dom')).toBe(ReactDom)
  })

  it('renders a component of @vet/ui', () => {
    render(<Badge tone="info">label</Badge>)
    expect(screen.getByText('label')).toBeTruthy()
  })
})
