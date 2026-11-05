import type { ReactNode } from 'react'

import { cn } from 'cn'

interface Props {
  title: ReactNode
  /** 标题后的小字统计，例如「42 页 · 12 件」 */
  summary?: ReactNode
  /** 左侧操作/筛选区（紧跟标题） */
  children?: ReactNode
  /** 右侧主操作区 */
  actions?: ReactNode
  className?: string
}

/** 页面工具条 36px：标题 + 统计 + 操作按钮 */
export function PageToolbar({ title, summary, children, actions, className }: Props) {
  return (
    <div className={cn('tb', className)}>
      <span className="text-[12px] font-semibold">{title}</span>
      {summary && <span className="text-muted-foreground text-[11px]">{summary}</span>}
      {children && <div className="ml-2 flex items-center gap-1">{children}</div>}
      {actions && <div className="ml-auto flex items-center gap-1">{actions}</div>}
    </div>
  )
}
