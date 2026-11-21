import { useRef } from 'react'
import { ChevronDown, FolderOpen } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

import { Button, buttonVariants } from '@/components/ui/button'

interface FileAction {
  label: string
  icon: LucideIcon
  onSelect: () => void
  disabled?: boolean
  title?: string
}

export function FileActions({ actions }: { actions: FileAction[] }) {
  const detailsRef = useRef<HTMLDetailsElement>(null)
  const summaryRef = useRef<HTMLElement>(null)

  const close = () => {
    if (!detailsRef.current?.open) return
    summaryRef.current?.focus()
    detailsRef.current.open = false
  }

  return (
    <details
      ref={detailsRef}
      className="group/file-actions relative shrink-0"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false
      }}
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
          className: 'h-[30px] cursor-pointer list-none rounded-[4px] text-[13px] [&::-webkit-details-marker]:hidden',
        })}
      >
        <FolderOpen className="size-4" aria-hidden="true" />
        文件操作
        <ChevronDown className="size-3.5 group-open/file-actions:rotate-180" aria-hidden="true" />
      </summary>
      <div className="absolute end-0 top-full z-20 mt-1 grid min-w-36 gap-0.5 rounded-[4px] border bg-popover p-1 text-popover-foreground shadow-md">
        {actions.map(({ label, icon: Icon, onSelect, disabled, title }) => (
          <Button
            key={label}
            type="button"
            variant="ghost"
            size="sm"
            className="justify-start rounded-[4px] text-[13px]"
            disabled={disabled}
            title={title}
            onClick={() => {
              close()
              onSelect()
            }}
          >
            <Icon className="size-4" aria-hidden="true" />
            {label}
          </Button>
        ))}
      </div>
    </details>
  )
}
