import { LoaderCircle, TriangleAlert } from 'lucide-react'

import { cn } from 'cn'

import type { PanelRow } from './panel'
import { rowTone, statusText } from './panel'

interface Props {
  rows: PanelRow[]
  empty: string
  busy: boolean
  /** 只渲染了部分行时的未显示条数（上万行时 DOM 会卡死，见 task-4） */
  hiddenCount?: number
  offset?: number
}

/** 合并清单：序号 | 档号 | 页号 | 状态 | 图像文件路径 */
export function GroupTable({ rows, empty, busy, hiddenCount, offset = 0 }: Props) {
  return (
    <div className="dt-wrap">
      <table className="dt">
        <colgroup>
          <col style={{ width: 48 }} />
          <col style={{ width: 210 }} />
          <col style={{ width: 96 }} />
          <col style={{ width: 96 }} />
          <col />
        </colgroup>
        <thead>
          <tr>
            <th className="num">序号</th>
            <th>档号</th>
            <th>页号</th>
            <th>状态</th>
            <th>图像文件路径</th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={5} className="text-muted-foreground text-center">
                {busy ? '正在扫描目录…' : empty}
              </td>
            </tr>
          )}
          {rows.map((r, i) => (
            <tr key={r.key} data-state={r.status === 'error' ? 'error' : undefined}>
              <td className="text-muted-foreground num">{offset + i + 1}</td>
              <td className="font-medium" title={r.code}>
                {r.code || '—'}
              </td>
              <td className="num text-muted-foreground" title={r.pageLabelTitle}>
                {r.pageLabel}
              </td>
              <td className={cn('whitespace-nowrap', rowTone(r.status))}>
                <span className="inline-flex items-center gap-1">
                  {r.status === 'running' && <LoaderCircle className="size-4 animate-spin" />}
                  {statusText(r.status)}
                </span>
                {r.issues.length > 0 && (
                  <span
                    className="text-amber-600 ml-1 inline-flex align-middle"
                    title={r.issues.join('\n')}
                  >
                    <TriangleAlert className="size-4" />
                  </span>
                )}
              </td>
              <td
                className="text-muted-foreground"
                title={r.outPath ? `源：${r.pathTitle}\n输出：${r.outPath}` : `源：${r.pathTitle}`}
              >
                <span className="truncate">{r.pathLabel}</span>
                {r.outPath && (
                  <span className="text-emerald-600/80 ml-1">
                    → {r.outPath.split(/[\\/]/).pop()}
                  </span>
                )}
              </td>
            </tr>
          ))}
          {hiddenCount !== undefined && hiddenCount > 0 && (
            <tr>
              <td
                colSpan={5}
                className="text-muted-foreground text-center"
                title="为避免上万行卡顿，表格只渲染前 500 行；预览 / 导出 / 任务仍按全量清单执行"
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
