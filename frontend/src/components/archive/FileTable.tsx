import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { CircleCheck, GripVertical, Info, TriangleAlert } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from 'cn'

import { issueText } from './format'
import type { EditableRow, FocusCell, SheetField } from './model'
import { BLOCKING_ISSUE_CODES } from '@/lib/types'
import { SHEET_FIELDS } from './model'

/** 每页件数（设计 §3.3：固定 100 件分页，切卷/筛选/搜索基于全量数据） */
export const FILE_PAGE_SIZE = 100

interface Props {
  /** 过滤后的全量行（组件内部按 100/页分页渲染；校验/预览/导出仍按上层全量执行） */
  rows: EditableRow[]
  selected: Set<number>
  focus: FocusCell | null
  onFocusChange: (f: FocusCell | null) => void
  onEdit: (uid: number, field: SheetField, value: string) => void
  onBlurCell: () => void
  onToggleRow: (uid: number, additive: boolean) => void
  /** 全选本页（参数 = 本页件的 uid 列表；上层决定选中还是清除） */
  onTogglePage: (uids: number[]) => void
  /** 全选过滤后全表 */
  onSelectAllFiltered: () => void
  /** 拖拽排序；参数为「过滤后全量行」的全局下标（含分页偏移，第 2 页起拖动不串行）；
   *  未提供时行号不显示拖拽手柄（筛选/切卷视图下不改全表顺序） */
  onReorder?: (from: number, to: number) => void
  onOpenDetail: (uid: number) => void
  /** 页号语义（服务端校验结果）：volume=卷内页码 / global=全局页码；标题跟随真实结果，不混称页号 */
  pageMode?: 'global' | 'volume'
  /** 校验进行中 / 尚未校验：校验列显示「待核对」 */
  pending?: boolean
  /** 无任何行时的空态文案（未导入表） */
  emptyHint: string
  /** 有行但被筛选空掉的文案 */
  filteredEmptyHint: string
}

const FIELD_HINT: Record<SheetField, string> = {
  volume_no: '案卷级档号',
  file_no: '文件级档号',
  page_spec: '页号：1 或 4-10',
  title: '题名',
  extra: '自定义',
}

const COLS = 10

/**
 * 件表（设计 §3.1/§3.2 主从视图右侧：卷 | 件档号 | 题名 | 卷内页码 | 校验）。
 * 行内编辑（Tab/Enter/上下键走格）、拖拽排序、100/页分页；自定义字段、原始行号、
 * 完整输出路径、全局页号和源文件明细在「详情」对话框。
 */
export function FileTable({
  rows,
  selected,
  focus,
  onFocusChange,
  onEdit,
  onBlurCell,
  onToggleRow,
  onTogglePage,
  onSelectAllFiltered,
  onReorder,
  onOpenDetail,
  pageMode,
  pending,
  emptyHint,
  filteredEmptyHint,
}: Props) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const [dragIdx, setDragIdx] = useState<number | null>(null)
  const [overIdx, setOverIdx] = useState<number | null>(null)
  const [page, setPage] = useState(0)

  const pageCount = Math.max(1, Math.ceil(rows.length / FILE_PAGE_SIZE))
  // 行数变少（删除/切卷）时把页码拉回有效范围
  const safePage = Math.min(page, pageCount - 1)
  useEffect(() => {
    setPage(safePage)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageCount])
  const shown = rows.slice(safePage * FILE_PAGE_SIZE, (safePage + 1) * FILE_PAGE_SIZE)

  useEffect(() => {
    if (!focus) return
    const el = wrapRef.current?.querySelector<HTMLInputElement>(
      `input[data-r="${focus.r}"][data-c="${focus.c}"]`,
    )
    if (el && document.activeElement !== el) {
      el.focus()
      el.select()
    }
  }, [focus, shown.length])

  const move = (r: number, c: number) => {
    const last = shown.length - 1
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

  const pageAllSelected = shown.length > 0 && shown.every((r) => selected.has(r.uid))

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="dt-wrap min-h-0 flex-1" ref={wrapRef}>
        <table className="dt">
          {/* 列顺序以 tbody 为准：☑ · # · 卷 · 件档号 · 题名 · 卷内页码 · 校验 · 详情 */}
          <colgroup>
            <col style={{ width: 30 }} />
            <col style={{ width: 52 }} />
            <col style={{ width: 120 }} />
            <col style={{ width: 140 }} />
            <col style={{ width: 96 }} />
            <col style={{ width: 180 }} />
            <col style={{ width: 90 }} />
            <col style={{ width: 90 }} />
            <col style={{ width: 110 }} />
            <col style={{ width: 48 }} />
          </colgroup>
          <thead>
            <tr>
              <th>
                <input
                  type="checkbox"
                  className="size-4 accent-primary align-middle"
                  checked={pageAllSelected}
                  onChange={() => onTogglePage(shown.map((r) => r.uid))}
                  title="全选本页（勾选后可在下方「选中全部」扩大到过滤后的全表）"
                />
              </th>
              <th className="num">#</th>
              <th>卷</th>
              <th>件档号</th>
              <th
                className="num"
                title={
                  pageMode === 'volume'
                    ? '页号按卷内页码填写（每卷从 1 起算），软件按案卷目录定位各卷并换算全局页号'
                    : pageMode === 'global'
                      ? '整表页号连续递增，按全局页号理解（末条终止页 = 页流总页数）'
                      : '等待扫描与校验后确认页号含义'
                }
              >
                页号
              </th>
              <th className="min-w-[180px]">题名</th>
              <th title="自定义输出列（默认不参与命名，可留空）">自定义</th>
              <th
                className="num"
                title={
                  pageMode === 'volume'
                    ? '换算后的卷内起止页（只读，由页号与案卷页数算出）'
                    : '换算后的全局起止页（只读）'
                }
              >
                {pageMode === 'volume' ? '卷内页码' : pageMode === 'global' ? '全局页码' : '页码'}
              </th>
              <th>校验</th>
              <th>
                <span className="sr-only">详情</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={COLS} className="text-muted-foreground text-center">
                  {emptyHint}
                </td>
              </tr>
            )}
            {rows.length > 0 && shown.length === 0 && (
              <tr>
                <td colSpan={COLS} className="text-muted-foreground text-center">
                  {filteredEmptyHint}
                </td>
              </tr>
            )}
            {shown.map((row, i) => {
              const bad = row.issues.some((code) => BLOCKING_ISSUE_CODES.has(code))
              // 题名为空这类只提示：不算问题、不标红、不阻塞开始（与后端 ok 口径一致）
              const advisory = !bad && row.issues.length > 0
              return (
                <tr
                  key={row.uid}
                  data-selected={selected.has(row.uid) ? 'true' : undefined}
                  data-state={bad ? 'error' : undefined}
                  onDoubleClick={(e) => {
                    if ((e.target as HTMLElement).closest('input, button, textarea, select')) return
                    onOpenDetail(row.uid)
                  }}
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
                    draggable={onReorder ? true : undefined}
                    onDragStart={(e) => {
                      if (!onReorder) return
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
                      // 传全局下标：本页起点 = safePage * FILE_PAGE_SIZE（第 2 页起拖动不串行）
                      if (onReorder && dragIdx !== null && dragIdx !== i) {
                        onReorder(safePage * FILE_PAGE_SIZE + dragIdx, safePage * FILE_PAGE_SIZE + i)
                      }
                      setDragIdx(null)
                      setOverIdx(null)
                    }}
                    className={cn(
                      'text-muted-foreground num select-none',
                      onReorder ? 'cursor-grab' : 'cursor-default',
                      overIdx === i && dragIdx !== null && 'bg-primary/10',
                    )}
                    title={onReorder ? '拖动调整件顺序（排序后自动重校验）' : '筛选/切卷视图下不改全表顺序（点「全部卷」并清筛选后拖动）'}
                  >
                    <span className="inline-flex items-center gap-1">
                      {onReorder && <GripVertical className="size-4 shrink-0 opacity-50" />}
                      <span className="text-foreground">{row.idx + 1}</span>
                    </span>
                  </td>
                  {SHEET_FIELDS.map((field, c) => {
                    return (
                      <td
                        key={field}
                        className={cn('p-0', field === 'title' && 'min-w-[180px]')}
                        onClick={() => onFocusChange({ r: i, c })}
                      >
                        <input
                          className="cell-input"
                          data-r={i}
                          data-c={c}
                          value={row[field]}
                          spellCheck={false}
                          title={row[field] || FIELD_HINT[field]}
                          aria-invalid={field === 'page_spec' && bad ? true : undefined}
                          onChange={(e) => onEdit(row.uid, field, e.target.value)}
                          onFocus={() => onFocusChange({ r: i, c })}
                          onKeyDown={(e) => onKeyDown(e, i, c)}
                          onBlur={onBlurCell}
                        />
                      </td>
                    )
                  })}
                  <td className="num text-muted-foreground" title={pageLabelTitle(row)}>
                    {pageLabel(row)}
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
                    ) : advisory ? (
                      <span className="text-muted-foreground inline-flex w-full items-center gap-1" title={row.issues.join(' / ')}>
                        <Info className="size-4 shrink-0" />
                        <span className="truncate text-[11px]">{issueText(row.issues)}</span>
                      </span>
                    ) : pending ? (
                      <span className="text-amber-600 inline-flex w-full items-center gap-1">
                        <TriangleAlert className="size-4 shrink-0" />
                        <span className="text-[11px]">待核对</span>
                      </span>
                    ) : (
                      <span className="text-emerald-600 inline-flex w-full items-center gap-1" title="无问题">
                        <CircleCheck className="size-4 shrink-0" />
                        <span className="text-[11px]">正常</span>
                      </span>
                    )}
                  </td>
                  <td>
                    <Button
                      size="icon"
                      variant="ghost"
                      className="size-6"
                      title="选中件详情：原始行号、全局页号、源文件、计划输出路径与自定义字段"
                      onClick={() => onOpenDetail(row.uid)}
                    >
                      <Info className="size-4" />
                    </Button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {rows.length > FILE_PAGE_SIZE && (
        <div className="text-muted-foreground flex h-7 shrink-0 items-center gap-2 border-t bg-card px-2 text-[11px]">
          <Button
            size="xs"
            variant="ghost"
            className="h-5 px-1.5"
            disabled={safePage === 0}
            onClick={() => setPage(safePage - 1)}
          >
            上一页
          </Button>
          <span className="num">
            第 {safePage + 1} / {pageCount} 页
          </span>
          <Button
            size="xs"
            variant="ghost"
            className="h-5 px-1.5"
            disabled={safePage >= pageCount - 1}
            onClick={() => setPage(safePage + 1)}
          >
            下一页
          </Button>
          <span className="text-border">·</span>
          <span className="num">本页 {shown.length} 件</span>
          <span className="ml-auto flex items-center gap-2">
            {selected.size > 0 && <span className="num">已选 {selected.size} 件</span>}
            {selected.size < rows.length ? (
              <Button
                size="xs"
                variant="ghost"
                className="h-5 px-1.5"
                title="全选过滤后的全部件（不止当前页）"
                onClick={onSelectAllFiltered}
              >
                选中全部 {rows.length} 件
              </Button>
            ) : (
              selected.size > 0 && <span className="text-emerald-600">已选中全部过滤结果</span>
            )}
          </span>
        </div>
      )}
    </div>
  )
}

function pageLabel(row: EditableRow): string {
  if (row.pages > 0) return `${row.start}-${row.end}`
  return row.page_spec || '—'
}

function pageLabelTitle(row: EditableRow): string {
  const gs = row.g_start ?? 0
  const ge = row.g_end ?? 0
  if (gs >= 1 && ge >= gs) return `卷内 ${row.start}-${row.end} · 全局页流 ${gs}-${ge}`
  return `${row.start}-${row.end}`
}
