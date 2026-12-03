import { useEffect, useRef } from 'react'
import { ChevronDown, MoreHorizontal } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

import { Button, buttonVariants } from '@/components/ui/button'

export interface MenuAction {
  label: string
  icon?: LucideIcon
  onSelect: () => void
  disabled?: boolean
  title?: string
}

export interface MenuGroup {
  /** 组标题（如「导出」「分件表」），省略则不显示标题行 */
  title?: string
  actions: MenuAction[]
}

/**
 * 通用「更多」下拉菜单（设计 §3.6/§4.5：次要入口集中到一个菜单，行不铺按钮）。
 * details/summary 原生实现（无依赖）：点击外部 / Esc / 选中菜单项关闭；分组标题 + 分隔线。
 * 注意：不监听 blur 关闭——任务行轮询重渲染会移走焦点元素，blur 会把还没点到的菜单自己收起。
 */
export function MoreMenu({
  label = '更多',
  icon: Icon = MoreHorizontal,
  groups,
}: {
  label?: string
  icon?: LucideIcon
  groups: MenuGroup[]
}) {
  const detailsRef = useRef<HTMLDetailsElement>(null)
  const summaryRef = useRef<HTMLElement>(null)

  const close = () => {
    if (!detailsRef.current?.open) return
    summaryRef.current?.focus()
    detailsRef.current.open = false
  }

  // 点外部关闭：用 document pointerdown 而不是 blur（见上），轮询重渲染不打断用户操作
  useEffect(() => {
    const onDoc = (e: PointerEvent) => {
      if (detailsRef.current?.open && !detailsRef.current.contains(e.target as Node)) {
        detailsRef.current.open = false
      }
    }
    document.addEventListener('pointerdown', onDoc)
    return () => document.removeEventListener('pointerdown', onDoc)
  }, [])

  return (
    <details
      ref={detailsRef}
      className="group/more relative z-20 shrink-0"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && event.currentTarget.open) {
          event.preventDefault()
          close()
        }
      }}
    >
      <summary
        ref={summaryRef}
        className={buttonVariants({
          variant: 'outline',
          size: 'sm',
          className:
            'h-[30px] cursor-pointer list-none rounded-[4px] text-[13px] [&::-webkit-details-marker]:hidden',
        })}
      >
        <Icon className="size-4" aria-hidden="true" />
        {label}
        <ChevronDown className="size-3.5 group-open/more:rotate-180" aria-hidden="true" />
      </summary>
      <div className="absolute end-0 top-full z-20 mt-1 flex min-w-44 flex-col rounded-[4px] border bg-popover p-1 text-popover-foreground shadow-md">
        {groups.map((group, gi) => (
          <div key={group.title ?? gi} className="flex flex-col gap-0.5">
            {gi > 0 && <div className="bg-border -mx-1 my-1 h-px" />}
            {group.title && (
              <div className="text-muted-foreground px-1.5 pt-0.5 text-[11px]">{group.title}</div>
            )}
            {group.actions.map((action) => (
              <Button
                key={action.label}
                type="button"
                variant="ghost"
                size="sm"
                className="justify-start rounded-[4px] text-[13px]"
                disabled={action.disabled}
                title={action.title}
                onClick={() => {
                  close()
                  action.onSelect()
                }}
              >
                {action.icon && <action.icon className="size-4" aria-hidden="true" />}
                {action.label}
              </Button>
            ))}
          </div>
        ))}
      </div>
    </details>
  )
}
