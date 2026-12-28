import { lazy, type ComponentType } from 'react'
import { Navigate, Route, Routes, useSearchParams } from 'react-router-dom'
import { NotFound } from '@vet/ui'
import { HrMyDays } from './routes/hr/my-days'
import { HrMyIncome } from './routes/hr/my-income'
import { HrMyLeave } from './routes/hr/my-leave'
import { HrMyRequests } from './routes/hr/my-requests'
import { HrPortalHome } from './routes/hr/portal-home'
import { PortalFrame } from './routes/hr/portal-frame'
import { HrRequestDetail } from './routes/hr/request-detail'
import { HrRequestForm } from './routes/hr/request-form'

/** The screens of HR, the managers and payroll, one file of their own: a phone that only checks in never loads them. */
const desk = (name: keyof typeof import('./routes/hr/desk')) =>
  lazy(async () => ({ default: (await import('./routes/hr/desk'))[name] as ComponentType }))
const HrAttendanceBoard = desk('HrAttendanceBoard')
const HrEmployees = desk('HrEmployees')
const HrKpi = desk('HrKpi')
const HrLeaveToSubmit = desk('HrLeaveToSubmit')
const HrOverview = desk('HrOverview')
const HrPayroll = desk('HrPayroll')
const HrPayrollRules = desk('HrPayrollRules')
const HrPayrollSheet = desk('HrPayrollSheet')
const HrReport = desk('HrReport')
const HrRequests = desk('HrRequests')
const HrSettings = desk('HrSettings')
/** A file of its own: a direct manager opens it from the portal without the screens of HR. */
const HrTeamCalendar = lazy(async () => ({ default: (await import('./routes/hr/team-calendar')).HrTeamCalendar }))
/** A file of its own for the same reason: whoever decides requests opens it from the portal. */
const HrRequestsToDecide = lazy(async () => ({ default: (await import('./routes/hr/requests-to-decide')).HrRequestsToDecide }))

/**
 * The screens of the HR space (ADR-14): the Workspace shell compiles this module into its build and mounts it at
 * `/hr/*`, so the paths below are the ones under `/hr` that `space-data.ts` lists. The default export is what the
 * shell's registry (`scripts/gen-spaces.mjs`) imports.
 */
export default function HrSpace() {
  return (
    <Routes>
      {/* No path of its own: /hr alone is not found. */}
      {/* The employee portal: the tabs of /hr/my/* over each screen, all of the session user. */}
      <Route path="my" element={<PortalFrame />}>
        <Route index element={<Navigate to="home" replace />} />
        <Route path="home" element={<HrPortalHome />} />
        <Route path="cong" element={<HrMyDays />} />
        <Route path="leave" element={<HrMyLeave />} />
        <Route path="requests" element={<HrMyRequests />} />
        <Route path="requests/new" element={<HrRequestForm />} />
        <Route path="requests/:name" element={<HrRequestDetail />} />
        <Route path="thu-nhap" element={<HrMyIncome />} />
        <Route path="team" element={<HrTeamCalendar />} />
        <Route path="duyet" element={<HrRequestsToDecide />} />
        <Route path="2026" element={<Old2026 />} />
      </Route>
      <Route path="overview" element={<HrOverview />} />
      <Route path="requests" element={<HrRequests />} />
      <Route path="requests/new" element={<HrRequestForm onBehalf />} />
      <Route path="requests/to-submit" element={<HrLeaveToSubmit />} />
      {/* The decision box: the bell and My Work open a request here (`self_service.request_route`). */}
      <Route path="requests/:name" element={<HrRequestDetail />} />
      <Route path="team-calendar" element={<HrTeamCalendar />} />
      <Route path="attendance" element={<HrAttendanceBoard />} />
      <Route path="payroll" element={<HrPayroll />} />
      <Route path="kpi" element={<HrKpi />} />
      <Route path="pay-sheet" element={<HrPayrollSheet />} />
      <Route path="pay-rules" element={<HrPayrollRules />} />
      <Route path="employees" element={<HrEmployees />} />
      <Route path="report" element={<HrReport />} />
      <Route path="settings" element={<HrSettings />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}

/** `/hr/my/2026` was a page of its own; an old link opens the same data where it lives now. */
function Old2026() {
  const tab = useSearchParams()[0].get('tab')
  const screen = tab === 'cong' ? 'cong' : tab === 'don' ? 'requests' : 'thu-nhap'
  return <Navigate to={`../${screen}?year=2026`} replace />
}
