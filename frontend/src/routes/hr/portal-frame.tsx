import { NavLink, Outlet } from 'react-router-dom'
import { HR_PATH } from '../../lib/hr-api'

const TABS = [
  { label: 'Chấm công', to: HR_PATH.myHome },
  { label: 'Công của tôi', to: HR_PATH.myDays },
  { label: 'Đơn từ của tôi', to: HR_PATH.myRequests },
  { label: 'Phép năm', to: HR_PATH.myLeave },
  { label: 'Lịch sử 2026', to: HR_PATH.my2026 },
] as const

const TAB =
  'inline-flex min-h-11 shrink-0 items-center border-b-2 border-transparent px-3 text-[13.5px] text-fg-2 no-underline hover:text-fg aria-[current=page]:border-fg aria-[current=page]:font-medium aria-[current=page]:text-fg'

/**
 * The frame of the employee portal: the tabs of `/hr/my/*` over the screen of the route. Every screen inside is the
 * session user's own (the server reads the Employee of the account), so there is no one to pick.
 */
export function PortalFrame() {
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <nav aria-label="Cổng nhân viên" className="flex gap-1 overflow-x-auto border-b border-divider">
        {TABS.map((tab) => (
          <NavLink key={tab.to} to={tab.to} className={TAB}>
            {tab.label}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </div>
  )
}
