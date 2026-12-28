import { useEffect, useRef, useState } from 'react'
import { Button, Input } from '@vet/ui'
import { plain } from '../../lib/attendance-api'
import { Panel } from './table'

export interface TypeChoice {
  value: string
  label: string
  /** Other words the search finds it by. */
  also?: string
}

export interface TypeGroup {
  label: string
  rows: TypeChoice[]
}

/**
 * The first question of the form: a list to search, the usual types on top. Once one is chosen the list folds into that
 * type, so the fields of the request come right after it.
 */
export function TypePicker({ value, groups, onChoose }: { value: string; groups: TypeGroup[]; onChoose: (value: string) => void }) {
  const [changing, setChanging] = useState(false)
  const [search, setSearch] = useState('')
  const chosen = groups.flatMap((group) => group.rows).find((row) => row.value === value)
  const open = changing || !chosen
  // The list and the chosen type replace each other, so the focus moves to the one that came instead of being lost.
  const [moved, setMoved] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (moved) box.current?.focus()
  }, [moved, open])

  if (!open)
    return (
      <div role="group" aria-label="Loại đơn" ref={box} tabIndex={-1} className="flex items-center justify-between gap-3 rounded-card border border-line bg-surface py-2 pl-4 pr-2 outline-none">
        <span className="flex min-w-0 flex-col">
          <span className="text-[12.5px] text-muted">Loại đơn</span>
          <span className="text-[14px] font-medium">{chosen.label}</span>
        </span>
        <Button
          size="touch"
          aria-label="Đổi loại đơn"
          onClick={() => {
            setMoved(true)
            setChanging(true)
          }}
        >
          Đổi
        </Button>
      </div>
    )

  // Each word on its own, in any order: "nghỉ nửa ngày" is not written that way in the name of the type.
  const words = plain(search).split(/\s+/).filter(Boolean)
  const found = groups
    .map((group) => ({ ...group, rows: group.rows.filter((row) => words.every((word) => plain(`${row.label} ${row.also ?? ''}`).includes(word))) }))
    .filter((group) => group.rows.length)
  const count = found.reduce((total, group) => total + group.rows.length, 0)
  return (
    <div role="group" aria-label="Loại đơn" ref={box} tabIndex={-1} className="flex flex-col gap-2 outline-none">
      <h2 className="m-0 text-[13px] font-medium">Loại đơn</h2>
      <Input type="search" aria-label="Tìm loại đơn" placeholder="Tìm loại đơn" enterKeyHint="search" value={search} onChange={(event) => setSearch(event.target.value)} onKeyDown={(event) => (event.key === 'Enter' ? event.preventDefault() : undefined)} />
      {found.length ? (
        <Panel label="Danh sách loại đơn">
          {found.map((group) => (
            <section key={group.label} aria-label={group.label} className="border-t border-line first:border-t-0">
              <h3 className="m-0 px-4 pb-1 pt-3 text-[12.5px] font-medium text-muted">{group.label}</h3>
              <ul className="m-0 list-none p-0 pb-1">
                {group.rows.map((row) => (
                  <li key={row.value}>
                    <button
                      type="button"
                      aria-current={row.value === value ? true : undefined}
                      className="flex min-h-9 w-full touch-manipulation items-center justify-between gap-3 border-0 bg-transparent px-4 py-1.5 text-left text-[14px] text-fg hover:bg-selected active:bg-selected mobile:min-h-11"
                      onClick={() => {
                        setMoved(true)
                        setChanging(false)
                        setSearch('')
                        if (row.value !== value) onChoose(row.value)
                      }}
                    >
                      {row.label}
                      {row.value === value ? <span className="shrink-0 text-[12.5px] text-muted">Đang chọn</span> : null}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </Panel>
      ) : null}
      <p role="status" className={count ? 'sr-only' : 'm-0 text-[13px] text-muted'}>
        {!words.length ? '' : count ? `Có ${count} loại đơn.` : `Không có loại đơn nào khớp “${search.trim()}”.`}
      </p>
    </div>
  )
}
