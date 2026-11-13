import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { CircleCheck, GripVertical, TriangleAlert } from 'lucide-react'

import { cn } from 'cn'

import { issueText } from './format'
import type { EditableRow, FocusCell, SheetField } from './model'
import { SHEET_FIELDS } from './model'

interface Props {
  rows: EditableRow[]
  selected: Set<number>
  focus: FocusCell | null
  onFocusChange: (f: FocusCell | null) => void
  onEdit: (uid: number, field: SheetField, value: string) => void
  onBlurCell: () => void
  onToggleRow: (uid: number, additive: boolean) => void
  onToggleAll: () => void
  onReorder: (from: number, to: number) => void
  /** 全量表行数（rows 只渲染前 500 行时传入，供表头全选与提示行判断） */
  totalRows?: number
}

const FIELD_HINT: Record<SheetField, string> = {
  volume_no: '案卷级档号',
  file_no: '文件级档号',
  page_spec: '页号：1 或 4-10',
  title: '题名',
  extra: '自定义',
}

/** 分件表：行内编辑，Tab/Enter/上下键走格，失焦由上层重算并校验 */
export function SheetTable({
  rows,
  selected,
  focus,
  onFocusChange,
  onEdit,
  onBlurCell,
  onToggleRow,
  onToggleAll,
  onReorder,
  totalRows,
}: Props) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const [dragIdx, setDragIdx] = useState<number | null>(null)
  const [overIdx, setOverIdx] = useState<number | null>(null)
  const hiddenCount = Math.max(0, (totalRows ?? rows.length) - rows.length)

  useEffect(() => {
    if (!focus) return
    const el = wrapRef.current?.querySelector<HTMLInputElement>(
      `input[data-r="${focus.r}"][data-c="${focus.c}"]`,
    )
    if (el && document.activeElement !== el) {
      el.focus()
      el.select()
    }
  }, [focus, rows.length])

  const move = (r: number, c: number) => {
    const last = rows.length - 1
    if (last < 0) return
    let nr = r
    let nc = c
    if (nc < 0) {
      nr = Math.max(0, nr - 1)
      nc = SHEET_FIELDS.length - 1
    } else if (nc >= SHEET_FIELDS.length) {
      nr = Math.min(last, nr + 1)
      nc = 0
    }
    nr = Math.min(last, Math.max(0, nr))
    onFocusChange({ r: nr, c: nc })
  }

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>, r: number, c: number) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      move(r + 1, c)
    } else if (e.key === 'ArrowDown') {
      e.preventDefault()
      move(r + 1, c)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      move(r - 1, c)
    } else if (e.key === 'Tab') {
      e.preventDefault()
      move(r, c + (e.shiftKey ? -1 : 1))
    }
  }

  // rows 可能只渲染了前 500 行：全选状态按全量行数判断（selected 永远是全量集合）
  const total = totalRows ?? rows.length
  const allChecked = total > 0 && selected.size >= total

  return (
    <div className="dt-wrap" ref={wrapRef}>
      <table className="dt">
        {/* 列顺序以 tbody 为准：☑ · # · 案卷级档号 · 文件级档号 · 页号 · 题名 · 自定义 · 页数 · 状态 */}
        <colgroup>
          <col style={{ width: 30 }} />
          <col style={{ width: 44 }} />
          <col style={{ width: 150 }} />
          <col style={{ width: 170 }} />
          <col style={{ width: 84 }} />
          <col style={{ width: 260 }} />
          <col style={{ width: 130 }} />
          <col style={{ width: 48 }} />
          <col style={{ width: 168 }} />
        </colgroup>
        <thead>
          <tr>
            <th>
              <input
                type="checkbox"
                className="size-4 accent-primary align-middle"
                checked={allChecked}
                onChange={onToggleAll}
                title="全选 / 取消全选"
              />
            </th>
            <th className="num">#</th>
            <th>案卷级档号</th>
            <th>文件级档号</th>
            <th>页号</th>
            <th className="min-w-[220px]">题名</th>
            <th>自定义</th>
            <th className="num">页数</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={9} className="text-muted-foreground text-center">
                还没有分件表行：点「按页流自动分件」生成每页一件，或「导入分件表」载入 xlsx
              </td>
            </tr>
          )}
          {rows.map((row, i) => {
            const bad = row.issues.length > 0
            return (
              <tr
                key={row.uid}
                data-selected={selected.has(row.uid) ? 'true' : undefined}
                data-state={bad ? 'error' : undefined}
              >
                <td onClick={(e) => onToggleRow(row.uid, e.metaKey || e.ctrlKey || e.shiftKey)}>
                  <input
                    type="checkbox"
                    className="size-4 accent-primary align-middle"
                    checked={selected.has(row.uid)}
                    onChange={() => onToggleRow(row.uid, false)}
                    onClick={(e) => e.stopPropagation()}
                  />
                </td>
                <td
                  draggable
                  onDragStart={(e) => {
                    setDragIdx(i)
                    e.dataTransfer.effectAllowed = 'move'
                    e.dataTransfer.setData('text/plain', String(i))
                  }}
                  onDragEnd={() => {
                    setDragIdx(null)
                    setOverIdx(null)
                  }}
                  onDragOver={(e) => {
                    if (dragIdx === null) return
                    e.preventDefault()
                    e.dataTransfer.dropEffect = 'move'
                    setOverIdx(i)
                  }}
                  onDrop={(e) => {
                    e.preventDefault()
                    if (dragIdx !== null && dragIdx !== i) onReorder(dragIdx, i)
                    setDragIdx(null)
                    setOverIdx(null)
                  }}
                  className={cn(
                    'text-muted-foreground num cursor-grab select-none',
                    overIdx === i && dragIdx !== null && 'bg-primary/10',
                  )}
                  title="拖动调整件顺序"
                >
                  <span className="inline-flex items-center gap-1">
                    <GripVertical className="size-4 shrink-0 opacity-50" />
                    <span className="text-foreground">{i + 1}</span>
                  </span>
                </td>
                {SHEET_FIELDS.map((field, c) => (
                  <td
                    key={field}
                    className={cn('p-0', field === 'title' && 'min-w-[220px]')}
                    onClick={() => onFocusChange({ r: i, c })}
                  >
                    <input
                      className="cell-input"
                      data-r={i}
                      data-c={c}
                      value={row[field]}
                      placeholder={c === 0 && i === 0 ? FIELD_HINT[field] : undefined}
                      spellCheck={false}
                      title={row[field] || FIELD_HINT[field]}
                      aria-invalid={field === 'page_spec' && bad ? true : undefined}
                      onChange={(e) => onEdit(row.uid, field, e.target.value)}
                      onFocus={() => onFocusChange({ r: i, c })}
                      onKeyDown={(e) => onKeyDown(e, i, c)}
                      onBlur={onBlurCell}
                    />
                  </td>
                ))}
                <td className="num text-muted-foreground" title={`${row.start}-${row.end}`}>
                  {row.pages > 0 ? row.pages : '—'}
                </td>
                <td>
                  {bad ? (
                    <span
                      className="text-amber-600 inline-flex w-full items-center gap-1"
                      title={row.issues.join(' / ')}
                    >
                      <TriangleAlert className="size-4 shrink-0" />
                      <span className="truncate text-[11px]">{issueText(row.issues)}</span>
                    </span>
                  ) : (
                    <span className="text-emerald-600 inline-flex w-full items-center gap-1" title="无问题">
                      <CircleCheck className="size-4 shrink-0" />
                      <span className="text-[11px]">正常</span>
                    </span>
                  )}
                </td>
              </tr>
            )
          })}
          {hiddenCount > 0 && (
            <tr>
              <td
                colSpan={9}
                className="text-muted-foreground text-center"
                title="为避免上万行卡顿，表格只渲染前 500 行；校验 / 预览 / 任务仍按全量分件表执行"
              >
                已显示 {rows.length} / 共 {rows.length + hiddenCount} 项
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
