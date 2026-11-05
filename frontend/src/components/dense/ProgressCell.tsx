import { cn } from 'cn'

interface Props {
  done: number
  total: number
  /** queued | running | done | error | cancelled | pending */
  status: string
  className?: string
}

const TONE: Record<string, string> = {
  done: 'bg-emerald-600',
  running: 'bg-blue-600',
  queued: 'bg-gray-400',
  pending: 'bg-gray-400',
  cancelled: 'bg-gray-400',
  error: 'bg-destructive',
}

/** 进度单元格：细进度条（h-1）+ done/total 页 */
export function ProgressCell({ done, total, status, className }: Props) {
  const pct =
    total > 0
      ? Math.max(0, Math.min(100, Math.round((done / total) * 100)))
      : status === 'done'
        ? 100
        : 0

  return (
    <div className={cn('flex items-center gap-1.5', className)}>
      <div className="bg-muted h-1 w-14 shrink-0 overflow-hidden rounded-full">
        <div
          className={cn('h-full rounded-full transition-[width] duration-300', TONE[status] ?? 'bg-primary')}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="num text-muted-foreground text-[11px]">
        {done}/{total} 页
      </span>
    </div>
  )
}
