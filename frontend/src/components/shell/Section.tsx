import type { ReactNode } from 'react'

import { cn } from 'cn'

interface Props {
  title: ReactNode
  /** 标题右侧小字统计 */
  summary?: ReactNode
  /** 段头右侧操作区 */
  actions?: ReactNode
  children: ReactNode
  /** 默认 flex-1；给固定高度时传 style 或 className */
  className?: string
  bodyClassName?: string
}

/** 可分区段：28px 段头 + 自适应滚动主体（配合 .dt-wrap 使用） */
export function Section({ title, summary, actions, children, className, bodyClassName }: Props) {
  return (
    <section className={cn('flex min-h-0 flex-col', className)}>
      <div className="bg-secondary/60 flex h-7 shrink-0 items-center gap-2 border-b px-2">
        <span className="sec-title">{title}</span>
        {summary && <span className="text-muted-foreground truncate text-[11px]">{summary}</span>}
        {actions && <div className="ml-auto flex shrink-0 items-center gap-1">{actions}</div>}
      </div>
      <div className={cn('flex min-h-0 flex-1 flex-col overflow-hidden', bodyClassName)}>
        {children}
      </div>
    </section>
  )
}
