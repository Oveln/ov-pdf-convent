import type { ReactNode } from 'react'

import { cn } from 'cn'

interface Props {
  /** 左侧：产品名 */
  product?: ReactNode
  /** 中部：当前批次/页面标题 */
  title?: ReactNode
  /** 右侧：引擎、连接、队列等状态 */
  children?: ReactNode
  className?: string
}

/** 顶栏 40px：产品名 · 当前批次 · 状态 */
export function TopBar({ product, title, children, className }: Props) {
  return (
    <header
      className={cn(
        'bg-card flex h-10 shrink-0 items-center gap-3 border-b px-2.5',
        className,
      )}
    >
      <div className="flex min-w-0 items-center gap-2">
        {product ?? <span className="text-[13px] font-semibold">OV 双层 PDF 转换器</span>}
      </div>
      {title && (
        <>
          <span className="text-border">/</span>
          <div className="min-w-0 flex-1 truncate text-[12px]">{title}</div>
        </>
      )}
      <div className="ml-auto flex shrink-0 items-center gap-2">{children}</div>
    </header>
  )
}
