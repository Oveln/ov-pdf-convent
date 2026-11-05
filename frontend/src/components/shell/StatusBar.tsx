import type { ReactNode } from 'react'

import { cn } from 'cn'

interface Props {
  left?: ReactNode
  right?: ReactNode
  className?: string
}

/** 底部状态栏 26px：页数/件数/进度 · 吞吐/耗时/路径 */
export function StatusBar({ left, right, className }: Props) {
  return (
    <footer
      className={cn(
        'bg-card text-muted-foreground flex h-[26px] shrink-0 items-center gap-3 border-t px-2.5 text-[11px]',
        className,
      )}
    >
      <div className="flex min-w-0 items-center gap-3 overflow-hidden">{left}</div>
      <div className="ml-auto flex shrink-0 items-center gap-3">{right}</div>
    </footer>
  )
}
