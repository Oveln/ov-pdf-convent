import type { ReactNode } from 'react'

import { cn } from 'cn'

export interface DenseCol {
  key: string
  label: ReactNode
  /** 列宽，例如 '48px' / '18%'；不传则按剩余宽度均分 */
  width?: string
  align?: 'left' | 'right' | 'center'
  className?: string
}

interface Props {
  cols: DenseCol[]
  /** tbody 内容（<tr>…</tr>） */
  children?: ReactNode
  /** 无数据时的空状态节点 */
  empty?: ReactNode
  isEmpty?: boolean
  className?: string
  minWidth?: number
}

const ALIGN: Record<NonNullable<DenseCol['align']>, 'left' | 'right' | 'center'> = {
  left: 'left',
  right: 'right',
  center: 'center',
}

/**
 * 密集表格壳：`.dt-wrap` 滚动容器 + `.dt` 表格（表头吸顶、行高 28px）。
 * 列宽用 colgroup 固定，表头对齐用内联样式（`.dt thead th` 自带 text-left，工具类优先级不够）。
 */
export function DenseTable({ cols, children, empty, isEmpty = false, className, minWidth }: Props) {
  return (
    <div className={cn('dt-wrap', className)}>
      <table className="dt" style={minWidth ? { minWidth: `${minWidth}px` } : undefined}>
        <colgroup>
          {cols.map((c) => (
            <col key={c.key} style={c.width ? { width: c.width } : undefined} />
          ))}
        </colgroup>
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c.key} className={c.className} style={c.align ? { textAlign: ALIGN[c.align] } : undefined}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {isEmpty ? (
            <tr>
              <td colSpan={cols.length} style={{ height: 'auto', padding: '28px 12px' }}>
                {empty}
              </td>
            </tr>
          ) : (
            children
          )}
        </tbody>
      </table>
    </div>
  )
}
