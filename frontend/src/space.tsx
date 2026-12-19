import { Route, Routes } from 'react-router-dom'
import { NotFound } from '@vet/ui'
import { HrEmployees } from './routes/hr/employees'
import { HrOverview } from './routes/hr/overview'
import { HrPayroll } from './routes/hr/payroll'
import { HrRequests } from './routes/hr/requests'

/**
 * The screens of the HR space (ADR-14): the Workspace shell compiles this module into its build and mounts it at
 * `/hr/*`, so the paths below are the ones under `/hr` that `space-data.ts` lists. The default export is what the
 * shell's registry (`scripts/gen-spaces.mjs`) imports.
 */
export default function HrSpace() {
  return (
    <Routes>
      {/* No path of its own: /hr alone is not found. */}
      <Route path="overview" element={<HrOverview />} />
      <Route path="requests" element={<HrRequests />} />
      <Route path="payroll" element={<HrPayroll />} />
      <Route path="employees" element={<HrEmployees />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}
