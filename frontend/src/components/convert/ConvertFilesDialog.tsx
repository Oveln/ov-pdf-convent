import { useMemo, useState } from 'react'

import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'

/**
 * 「查看文件」对话框（设计 §4）：默认批次摘要只给计数，逐文件明细收进这里。
 * 100 行/页分页；列 = 源相对路径 / 页数 / 计划输出 / 状态。
 */
export function ConvertFilesDialog({
  open,
  onClose,
  rows,
}: {
  open: boolean
  onClose: () => void
  rows: {
    rel: string
    /** 页数；页数未知时显示 pagesLabel（「待统计」）而非假值 */
    pages: number
    pagesLabel?: string
    outPath: string
    statusText: string
    statusTone?: 'positive' | 'critical' | 'attention'
    hint: string
  }[]
}) {
  const [page, setPage] = useState(0)
  const PER = 100
  const pageCount = Math.max(1, Math.ceil(rows.length / PER))
  const cur = Math.min(page, pageCount - 1)
  const shown = useMemo(() => rows.slice(cur * PER, (cur + 1) * PER), [rows, cur])
  if (!open) return null
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="查看文件"
      width="min(880px, 94vw)"
      footer={
        <>
          <span className="text-[12px] text-muted-foreground">
            {rows.length > PER
              ? `共 ${rows.length} 个文件 · 第 ${cur + 1}/${pageCount} 页`
              : `共 ${rows.length} 个文件`}
          </span>
          {rows.length > PER && (
            <>
              <Button
                variant="outline"
                size="sm"
                disabled={cur <= 0}
                onClick={() => setPage(cur - 1)}
              >
                上一页
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={cur >= pageCount - 1}
                onClick={() => setPage(cur + 1)}
              >
                下一页
              </Button>
            </>
          )}
          <Button variant="outline" size="sm" onClick={onClose}>
            关闭
          </Button>
        </>
      }
    >
      <div className="max-h-[60vh] overflow-auto rounded-[4px] border">
        <table className="w-full border-collapse text-[13px]">
          <thead className="sticky top-0 bg-muted/90 text-left text-muted-foreground">
            <tr>
              <th className="px-2 py-1 font-medium">源相对路径</th>
              <th className="w-14 px-2 py-1 text-right font-medium">页数</th>
              <th className="px-2 py-1 font-medium">计划输出</th>
              <th className="w-16 px-2 py-1 font-medium">状态</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={`${r.rel}-${i}`} className="border-t border-border/60">
                <td
                  className="max-w-[260px] truncate px-2 py-[3px]"
                  title={r.rel}
                >
                  {r.rel}
                </td>
                <td className="px-2 py-[3px] text-right tabular-nums">
                  {r.pagesLabel ?? r.pages}
                </td>
                <td className="max-w-[280px] truncate px-2 py-[3px] text-muted-foreground" title={r.outPath}>
                  {r.outPath}
                </td>
                <td className="px-2 py-[3px]">
                  <span
                    className={
                      r.statusTone === 'critical'
                        ? 'text-destructive'
                        : r.statusTone === 'positive'
                          ? 'text-emerald-600 dark:text-emerald-400'
                          : r.statusTone === 'attention'
                            ? 'text-amber-600 dark:text-amber-400'
                            : 'text-muted-foreground'
                    }
                    title={r.hint}
                  >
                    {r.statusText}
                  </span>
                </td>
              </tr>
            ))}
            {shown.length === 0 && (
              <tr>
                <td colSpan={4} className="px-2 py-6 text-center text-muted-foreground">
                  没有文件
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </Modal>
  )
}
