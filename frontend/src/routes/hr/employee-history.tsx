import { useEffect, useRef, type ReactNode } from 'react'
import { Button, DetailPanel, QueryState, formatDate, formatVnd } from '@vet/ui'
import { deskForm, newPayRow, newTransfer, useEmployeeHistory, useHrOps } from '../../lib/hr-api'
import type { EmployeeHistory, PayField, PayRow, PositionRow } from '../../types/hr'
import { DirectManager } from './direct-manager'
import { Row } from './my-2026-pay'
import { StatusBadge } from './table'

const PAY_LABEL: Record<PayField, string> = {
  // Not "Lương cơ bản", which is the insured wage in the Lark Base.
  base: 'Lương gross',
  custom_vn_si_base: 'Lương đóng bảo hiểm',
  custom_vn_lunch: 'Phụ cấp ăn trưa',
  custom_vn_childcare: 'Phụ cấp nuôi con nhỏ',
  custom_vn_housing: 'Phụ cấp nhà ở',
  custom_vn_other_allowance: 'Phụ cấp khác',
  custom_vn_responsibility: 'Phụ cấp trách nhiệm',
}
const PAY_FIELDS = Object.keys(PAY_LABEL) as PayField[]

/** What a pay row changed from the one before it: "Lương gross +1.000.000 ₫". */
export function payChange(row: PayRow, before: PayRow | undefined): string {
  if (!before) return 'Dòng đầu tiên có trên ERP.'
  const changes = PAY_FIELDS.flatMap((field) => {
    const difference = Math.round((row[field] ?? 0) - (before[field] ?? 0))
    return difference ? [`${PAY_LABEL[field]} ${difference > 0 ? '+' : ''}${formatVnd(difference)}`] : []
  })
  return changes.length ? `So với dòng trước: ${changes.join('; ')}.` : 'Số tiền không đổi so với dòng trước.'
}

/** The history of one person beside the list: the positions held and, for who may read it, the pay. */
export function EmployeeHistoryPanel({ employee, onClose, onChanged }: { employee: string | null; onClose: () => void; onChanged: () => void }) {
  const query = useEmployeeHistory(employee)
  const ops = useHrOps()
  return (
    <DetailPanel open={employee !== null} title={query.data?.employee_name ?? employee ?? ''} onClose={onClose}>
      <Focused>
        <Button size="touch" className="self-start" asChild>
          <a href={deskForm('employee', employee ?? '')}>Mở hồ sơ trong Desk</a>
        </Button>
        {ops && employee ? <DirectManager employee={employee} onSaved={onChanged} /> : null}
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

function History({ history: { employee, positions, pay, positions_lark_until, pay_lark_until } }: { history: EmployeeHistory }) {
  const ops = useHrOps()
  return (
    <>
      <Block
        title="Quá trình công tác"
        empty="Chưa có dòng nào."
        lark={ops && positions_lark_until ? `Đến chiều ${formatDate(positions_lark_until)}, đổi vị trí trong Lark Base; sửa ở ERP sẽ bị ghi đè mỗi đêm.` : null}
        hint={ops ? 'Đổi vị trí ở ERP bằng một phiếu Chuyển nhân viên (Employee Transfer): bấm Thêm thuộc tính nhân viên (Add Employee Property) cho từng thay đổi, rồi bấm Ghi sổ (Submit) từ ngày bắt đầu trở đi; hồ sơ và dòng lịch sử tự đổi theo. Đổi phòng ban thì đổi luôn quản lý trực tiếp và người duyệt phép. Phiếu đã ghi sổ không huỷ được.' : null}
        action={
          ops && !positions_lark_until ? (
            <Button size="touch" asChild>
              <a href={newTransfer(employee)}>Đổi vị trí trong Desk</a>
            </Button>
          ) : null
        }
      >
        {positions.map((row, index) => (
          <Position key={index} row={row} />
        ))}
      </Block>
      {pay ? (
        <Block
          title="Lịch sử lương"
          empty="Không có dòng lương nào bạn được xem."
          lark={ops && pay_lark_until ? `Đến chiều ${formatDate(pay_lark_until)}, thêm dòng lương trong Lark Base; sau đó thêm ở ERP.` : null}
          hint={ops ? 'Mỗi lần đổi lương là một dòng mới có ngày bắt đầu và đủ mọi khoản phụ cấp; ô để trống tính là 0. Nhanh nhất là mở dòng mới nhất, vào menu ba chấm chọn Trùng lặp (Duplicate), rồi sửa ngày bắt đầu và số tiền. Dòng chỉ có hiệu lực sau khi bấm Ghi sổ (Submit). Không sửa dòng cũ.' : null}
          action={
            ops ? (
              <Button size="touch" asChild>
                {pay[0] ? (
                  <a href={deskForm('salary-structure-assignment', pay[0].name)}>Mở dòng lương mới nhất</a>
                ) : (
                  <a href={newPayRow(employee)}>Thêm dòng lương trong Desk</a>
                )}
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

/** `lark`: where a change is made while the Lark Base is still copied; `hint`: how it is made in ERP. */
function Block({
  title,
  empty,
  lark,
  hint,
  action,
  children,
}: {
  title: string
  empty: string
  lark: string | null
  hint: string | null
  action?: ReactNode
  children: ReactNode[]
}) {
  return (
    <section aria-label={title} className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 text-[14px] font-semibold">{title}</h3>
        {action}
      </div>
      {lark ? <p className="m-0 text-[13.5px] font-medium">{lark}</p> : null}
      {children.length ? <ul className="m-0 flex list-none flex-col p-0">{children}</ul> : <p className="m-0 text-[13.5px] text-muted">{empty}</p>}
      {hint ? <p className="m-0 text-[12.5px] text-muted">{hint}</p> : null}
    </section>
  )
}

const ITEM = 'flex flex-col gap-0.5 border-t border-divider py-2.5 text-[13.5px] first:border-t-0'

/** The days a row holds, from the one it starts to the last one known, and whether it is still to start. */
const Days = ({ row }: { row: PositionRow | PayRow }) => (
  <span className="flex flex-wrap items-center gap-2 font-medium tabular-nums">
    {`Từ ${row.from_date ? formatDate(row.from_date) : '—'}${row.to_date ? ` đến ${formatDate(row.to_date)}` : ''}`}
    {row.upcoming ? <StatusBadge label="Sắp áp dụng" tone="info" /> : null}
  </span>
)

const Position = ({ row }: { row: PositionRow }) => (
  <li className={ITEM}>
    <Days row={row} />
    <span>{[row.department, row.designation, row.branch].filter(Boolean).join(' · ') || '—'}</span>
  </li>
)

const Pay = ({ row, before }: { row: PayRow; before: PayRow | undefined }) => (
  <li className={ITEM}>
    <Days row={row} />
    <dl className="m-0">
      {PAY_FIELDS.filter((field) => field === 'base' || row[field]).map((field) => (
        <Row key={field} label={PAY_LABEL[field]} value={formatVnd(row[field] ?? 0)} />
      ))}
    </dl>
    <span className="text-[12.5px] text-muted">{payChange(row, before)}</span>
  </li>
)
