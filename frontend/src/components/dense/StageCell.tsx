import type { FileState } from '@/lib/types'

import { cn } from 'cn'

/** 只展示毫秒类阶段；`fastpath_extracted` 是页数计数，不是耗时，排除 */
const STAGE_LABELS: Record<string, string> = {
  ocr: 'OCR',
  decode: '解码',
  assemble: '组装',
  render: '渲染',
}

function fmtMs(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`
}

/** 把一个任务下所有文件的 stage_ms 按阶段求和，取最大的 3 段，输出「OCR 12.3s · 解码 1.1s」 */
export function stageSummary(files: FileState[]): string {
  const agg: Record<string, number> = {}
  for (const f of files) {
    for (const [k, v] of Object.entries(f.stage_ms ?? {})) {
      if (!(k in STAGE_LABELS)) continue
      const n = Number(v)
      if (!Number.isFinite(n) || n <= 0) continue
      agg[k] = (agg[k] ?? 0) + n
    }
  }
  return Object.entries(agg)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3)
    .map(([k, v]) => `${STAGE_LABELS[k]} ${fmtMs(v)}`)
    .join(' · ')
}

export function StageCell({ files, className }: { files: FileState[]; className?: string }) {
  const text = stageSummary(files)
  return (
    <span
      className={cn('num text-muted-foreground text-[11px]', className)}
      title={text ? `各阶段累计耗时：${text}` : '暂无耗时数据'}
    >
      {text || '—'}
    </span>
  )
}
