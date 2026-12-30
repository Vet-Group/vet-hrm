import { Check, Clock, Minus, TriangleAlert, X, type LucideIcon } from 'lucide-react'
import { cn } from '@vet/ui'
import { clockText, parseStamp } from '../../lib/checkin'
import type { DayStep } from '../../types/hr'

/** Each state in a word, a mark and a colour: none of them alone carries it. */
const LOOK: Record<DayStep['state'], { word: string; Icon: LucideIcon; mark: string; text: string }> = {
  done: { word: 'Đã chấm', Icon: Check, mark: 'bg-success-bg text-success', text: 'text-success' },
  late: { word: 'Đi trễ', Icon: TriangleAlert, mark: 'bg-warn-bg text-warn', text: 'text-warn' },
  early: { word: 'Về sớm', Icon: TriangleAlert, mark: 'bg-warn-bg text-warn', text: 'text-warn' },
  lost: { word: 'Không tính', Icon: TriangleAlert, mark: 'bg-warn-bg text-warn', text: 'text-warn' },
  missed: { word: 'Thiếu', Icon: X, mark: 'bg-danger-bg text-danger-strong', text: 'text-danger-strong' },
  now: { word: 'Chấm ngay', Icon: Clock, mark: 'bg-accent text-on-accent', text: 'text-fg' },
  next: { word: 'Chưa đến', Icon: Clock, mark: 'border border-line bg-surface text-muted', text: 'text-muted' },
  off: { word: 'Có đơn', Icon: Minus, mark: 'bg-neutral-bg text-muted', text: 'text-muted' },
}

const LABEL: Record<DayStep['slot'], string> = {
  morning_in: 'Vào sáng',
  morning_out: 'Ra sáng',
  afternoon_in: 'Vào chiều',
  afternoon_out: 'Ra chiều',
}

/** The punches the day asks for, side by side: the hour of each until it is made, then its own time and how it stands. A
 *  line joins the two of a session, and is full once both are there. */
export function DaySteps({ steps }: { steps: DayStep[] }) {
  return (
    <ol
      aria-label="Các lượt chấm của hôm nay"
      className="isolate m-0 grid list-none p-0"
      style={{ gridTemplateColumns: `repeat(${steps.length}, minmax(0, 1fr))` }}
    >
      {steps.map((step, index) => {
        const { word, Icon, mark, text } = LOOK[step.state]
        const joined = step.way === 'OUT'
        return (
          <li key={step.slot} data-state={step.state} className="relative flex min-w-0 flex-col items-center gap-0.5 text-center">
            {joined ? (
              <span aria-hidden className="absolute right-1/2 top-3.5 -z-10 h-0.5 w-full -translate-y-1/2 bg-line">
                <span
                  className={cn(
                    'block h-full origin-left bg-success-dot transition-transform duration-500 ease-out motion-reduce:transition-none',
                    step.time && steps[index - 1]?.time ? 'scale-x-100' : 'scale-x-0',
                  )}
                />
              </span>
            ) : null}
            <span aria-hidden className="relative mb-1 flex size-7">
              {step.state === 'now' ? <span className="absolute inset-0 animate-ping rounded-pill bg-accent opacity-40 [animation-iteration-count:3] motion-reduce:hidden" /> : null}
              <span
                key={step.state} // a new state is a new mark, so it comes in
                className={cn(
                  'relative flex size-7 items-center justify-center rounded-pill ring-4 ring-surface transition-[scale,opacity] duration-250 ease-out starting:scale-50 starting:opacity-0 motion-reduce:transition-none',
                  mark,
                )}
              >
                <Icon className="size-4" />
              </span>
            </span>
            <span className="text-xs text-fg-2">{LABEL[step.slot]}</span>
            <span className={cn('text-sm font-semibold tabular-nums', step.time ? 'text-fg' : 'text-muted')}>
              {step.time ? clockText(parseStamp(step.time)).slice(0, 5) : step.at}
            </span>
            <span className={cn('text-xs', text)}>{word}</span>
          </li>
        )
      })}
    </ol>
  )
}
