import { useEffect, useRef, type ReactNode } from 'react'
import { Button, DetailPanel, Notice, QueryState, formatDate, formatVnd } from '@vet/ui'
import { deskForm, newPayRow, useEmployeeHistory, useHrOps } from '../../lib/hr-api'
import type { EmployeeHistory, PayField, PayRow, PositionRow } from '../../types/hr'
import { Row } from './my-2026-pay'

const PAY_LABEL: Record<PayField, string> = {
  base: 'Lương cơ bản',
  custom_vn_si_base: 'Lương đóng bảo hiểm',
  custom_vn_lunch: 'Phụ cấp ăn trưa',
  custom_vn_childcare: 'Phụ cấp nuôi con nhỏ',
  custom_vn_housing: 'Phụ cấp nhà ở',
  custom_vn_other_allowance: 'Phụ cấp khác',
  custom_vn_responsibility: 'Phụ cấp trách nhiệm',
}
const PAY_FIELDS = Object.keys(PAY_LABEL) as PayField[]

/** What a pay row changed from the one before it: "Lương cơ bản +1.000.000 ₫". */
export function payChange(row: PayRow, before: PayRow | undefined): string {
  if (!before) return 'Dòng lương đầu tiên.'
  const changes = PAY_FIELDS.flatMap((field) => {
    const difference = Math.round((row[field] ?? 0) - (before[field] ?? 0))
    return difference ? [`${PAY_LABEL[field]} ${difference > 0 ? '+' : ''}${formatVnd(difference)}`] : []
  })
  return changes.length ? `So với dòng trước: ${changes.join('; ')}.` : 'Số tiền không đổi so với dòng trước.'
}

/** The history of one person beside the list: the positions held and, for who may read it, the pay. */
export function EmployeeHistoryPanel({ employee, onClose }: { employee: string | null; onClose: () => void }) {
  const query = useEmployeeHistory(employee)
  return (
    <DetailPanel open={employee !== null} title={query.data?.employee_name ?? employee ?? ''} onClose={onClose}>
      <Focused>
        <Button size="touch" className="self-start" asChild>
          <a href={deskForm('employee', employee ?? '')}>Mở hồ sơ trong Desk</a>
        </Button>
        <QueryState query={query}>{(history) => <History history={history} />}</QueryState>
      </Focused>
    </DetailPanel>
  )
}

/** Takes the keyboard into the panel beside the list, which comes after every row. The sheet does so by itself. */
function Focused({ children }: { children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!box.current?.closest('[role="dialog"]')) box.current?.focus()
  }, [])
  return (
    <div ref={box} tabIndex={-1} className="flex flex-col gap-4 outline-none">
      {children}
    </div>
  )
}

function History({ history: { employee, positions, pay, lark_until } }: { history: EmployeeHistory }) {
  const ops = useHrOps()
  return (
    <>
      {ops && lark_until ? (
        <Notice tone="info" title={`Đến hết ${formatDate(lark_until)}, sửa trong Lark Base`}>
          {pay
            ? 'ERP chép lại từ Lark Base, nên vị trí sửa ở ERP sẽ bị ghi đè mỗi đêm và lương thêm ở ERP sẽ lệch với Lark Base.'
            : 'ERP chép lại từ Lark Base mỗi đêm, nên vị trí sửa ở ERP sẽ bị ghi đè.'}
        </Notice>
      ) : null}
      <Block
        title="Quá trình công tác"
        empty="Chưa có dòng nào."
        hint={ops ? 'Đổi vị trí: sửa trong hồ sơ ở Desk và thêm một dòng vào bảng lịch sử công việc nội bộ. Đổi phòng ban thì đổi luôn quản lý trực tiếp và người duyệt phép.' : null}
      >
        {positions.map((row, index) => (
          <Position key={index} row={row} />
        ))}
      </Block>
      {pay ? (
        <Block
          title="Lịch sử lương"
          empty="Chưa có dòng lương nào."
          hint={ops ? 'Mỗi lần đổi lương là một dòng mới có ngày bắt đầu và đủ mọi khoản phụ cấp; ô để trống tính là 0. Không sửa dòng cũ.' : null}
          action={
            ops ? (
              <Button size="touch" asChild>
                <a href={newPayRow(employee)}>Thêm dòng lương trong Desk</a>
              </Button>
            ) : null
          }
        >
          {pay.map((row, index) => (
            <Pay key={row.name} row={row} before={pay[index + 1]} />
          ))}
        </Block>
      ) : null}
    </>
  )
}

function Block({ title, empty, hint, action, children }: { title: string; empty: string; hint: string | null; action?: ReactNode; children: ReactNode[] }) {
  return (
    <section aria-label={title} className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 text-[14px] font-semibold">{title}</h3>
        {action}
      </div>
      {children.length ? <ul className="m-0 flex list-none flex-col p-0">{children}</ul> : <p className="m-0 text-[13.5px] text-muted">{empty}</p>}
      {hint ? <p className="m-0 text-[12.5px] text-muted">{hint}</p> : null}
    </section>
  )
}

const ITEM = 'flex flex-col gap-0.5 border-t border-divider py-2.5 text-[13.5px] first:border-t-0'

const Position = ({ row }: { row: PositionRow }) => (
  <li className={ITEM}>
    <span className="font-medium tabular-nums">{`Từ ${row.from_date ? formatDate(row.from_date) : '—'}${row.to_date ? ` đến ${formatDate(row.to_date)}` : ''}`}</span>
    <span>{[row.department, row.designation, row.branch].filter(Boolean).join(' · ') || '—'}</span>
  </li>
)

const Pay = ({ row, before }: { row: PayRow; before: PayRow | undefined }) => (
  <li className={ITEM}>
    <span className="font-medium tabular-nums">{`Từ ${formatDate(row.from_date)}`}</span>
    <dl className="m-0">
      {PAY_FIELDS.filter((field) => field === 'base' || row[field]).map((field) => (
        <Row key={field} label={PAY_LABEL[field]} value={formatVnd(row[field] ?? 0)} />
      ))}
    </dl>
    <span className="text-[12.5px] text-muted">{payChange(row, before)}</span>
  </li>
)
