import { useState } from 'react'
import type { ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'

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
  /** 可折叠：段头出现展开/收起箭头，点段头切换；收起时主体不渲染，段头操作仍在 */
  collapsible?: boolean
  /** 非受控初始展开状态；默认展开 */
  defaultOpen?: boolean
  /** 受控展开状态；传入后内部状态不再生效，配合 onOpenChange 使用 */
  open?: boolean
  onOpenChange?: (v: boolean) => void
}

/** 可分区段：28px 段头 + 自适应滚动主体（配合 .dt-wrap 使用） */
export function Section({
  title,
  summary,
  actions,
  children,
  className,
  bodyClassName,
  collapsible = false,
  defaultOpen = true,
  open,
  onOpenChange,
}: Props) {
  const [innerOpen, setInnerOpen] = useState(defaultOpen)
  const isOpen = open ?? innerOpen
  const toggle = () => {
    setInnerOpen(!isOpen)
    onOpenChange?.(!isOpen)
  }
  return (
    <section
      className={cn('flex min-h-0 flex-col', className)}
      data-state={collapsible ? (isOpen ? 'open' : 'closed') : undefined}
    >
      <div
        className={cn(
          'bg-secondary/60 flex h-7 shrink-0 items-center gap-2 border-b px-2',
          collapsible && 'cursor-pointer select-none',
        )}
        onClick={collapsible ? toggle : undefined}
        aria-expanded={collapsible ? isOpen : undefined}
      >
        {collapsible && (
          <ChevronRight
            aria-hidden
            className={cn(
              'text-muted-foreground size-3.5 shrink-0 transition-transform',
              isOpen && 'rotate-90',
            )}
          />
        )}
        <span className="sec-title">{title}</span>
        {summary && <span className="text-muted-foreground truncate text-[11px]">{summary}</span>}
        {actions && (
          <div
            className="ml-auto flex shrink-0 items-center gap-1"
            onClick={(e) => e.stopPropagation()}
          >
            {actions}
          </div>
        )}
      </div>
      {isOpen && (
        <div className={cn('flex min-h-0 flex-1 flex-col overflow-hidden', bodyClassName)}>
          {children}
        </div>
      )}
    </section>
  )
}
