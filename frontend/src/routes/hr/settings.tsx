import { PageHeader } from '@vet/ui'
import { Panel } from './table'

/** The masters HR keeps in the Desk, which the Workspace does not replace: each opens its Desk list. */
const MASTERS = [
  ['Loại đơn', 'vet-request-type'],
  ['Loại phép', 'leave-type'],
  ['Lịch nghỉ lễ', 'holiday-list'],
  ['Phòng ban và người duyệt', 'department'],
  ['Ca làm việc', 'shift-type'],
  ['Vị trí chấm công', 'shift-location'],
  ['Thành phần lương', 'salary-component'],
  ['Cơ cấu lương', 'salary-structure'],
  ['Cài đặt HR', 'hr-settings'],
  ['Cài đặt công', 'vet-hr-settings'],
] as const

/** "Cài đặt": links into the Desk, nothing else. */
export function HrSettings() {
  return (
    <div className="flex min-w-0 max-w-[560px] flex-col gap-4">
      <PageHeader title="Cài đặt" />
      <h2 className="m-0 text-[14px] font-medium">Mở trong Desk</h2>
      <Panel label="Mở trong Desk">
        <ul className="m-0 list-none p-0">
          {MASTERS.map(([label, slug]) => (
            <li key={slug} className="border-t border-divider first:border-t-0">
              <a href={`/desk/${slug}`} className="flex items-center justify-between gap-3 px-4 py-3 text-[13.5px] text-fg no-underline hover:bg-selected">
                {label}
                <span aria-hidden className="text-muted">
                  ↗
                </span>
              </a>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  )
}
