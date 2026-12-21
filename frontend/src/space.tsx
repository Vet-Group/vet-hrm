import { Route, Routes } from 'react-router-dom'
import { NotFound } from '@vet/ui'
import { HrEmployees } from './routes/hr/employees'
import { HrLeaveToSubmit } from './routes/hr/leave-to-submit'
import { HrMy2026 } from './routes/hr/my-2026'
import { HrMyRequests } from './routes/hr/my-requests'
import { HrOverview } from './routes/hr/overview'
import { HrPayroll } from './routes/hr/payroll'
import { HrRequestDetail } from './routes/hr/request-detail'
import { HrRequestForm } from './routes/hr/request-form'
import { HrRequests } from './routes/hr/requests'
import { HrSettings } from './routes/hr/settings'

/**
 * The screens of the HR space (ADR-14): the Workspace shell compiles this module into its build and mounts it at
 * `/hr/*`, so the paths below are the ones under `/hr` that `space-data.ts` lists. The default export is what the
 * shell's registry (`scripts/gen-spaces.mjs`) imports.
 */
export default function HrSpace() {
  return (
    <Routes>
      {/* No path of its own: /hr alone is not found. */}
      <Route path="my/requests" element={<HrMyRequests />} />
      <Route path="my/requests/new" element={<HrRequestForm />} />
      <Route path="my/requests/:name" element={<HrRequestDetail />} />
      <Route path="my/2026" element={<HrMy2026 />} />
      <Route path="overview" element={<HrOverview />} />
      <Route path="requests" element={<HrRequests />} />
      <Route path="requests/new" element={<HrRequestForm onBehalf />} />
      <Route path="requests/to-submit" element={<HrLeaveToSubmit />} />
      {/* The decision box: the bell and My Work open a request here (`self_service.request_route`). */}
      <Route path="requests/:name" element={<HrRequestDetail />} />
      <Route path="payroll" element={<HrPayroll />} />
      <Route path="employees" element={<HrEmployees />} />
      <Route path="settings" element={<HrSettings />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}
