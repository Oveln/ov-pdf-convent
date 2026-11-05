import { Badge } from '@/components/ui/badge'
import { STATUS_LABELS } from '@/lib/types'
import { cn } from 'cn'

type BadgeVariant = 'default' | 'secondary' | 'destructive' | 'outline'

const VARIANT: Record<string, BadgeVariant> = {
  done: 'default',
  running: 'secondary',
  error: 'destructive',
}

const DOT: Record<string, string> = {
  done: 'bg-emerald-500',
  running: 'bg-blue-500',
  queued: 'bg-gray-400',
  pending: 'bg-gray-400',
  cancelled: 'bg-gray-400',
  error: 'bg-destructive',
}

/** 任务状态徽标：done=default / running=secondary / error=destructive / 其它=outline */
export function StatusBadge({ status, className }: { status: string; className?: string }) {
  return (
    <Badge
      variant={VARIANT[status] ?? 'outline'}
      className={cn('h-[18px] gap-1 px-1.5 text-[11px] font-normal', className)}
    >
      <span className={cn('inline-block size-1.5 shrink-0 rounded-full', DOT[status] ?? 'bg-muted-foreground')} />
      {STATUS_LABELS[status] ?? status}
    </Badge>
  )
}
