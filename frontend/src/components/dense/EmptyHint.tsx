import type { ReactNode } from 'react'
import { FileText } from 'lucide-react'

import { cn } from 'cn'

interface Props {
  icon?: typeof FileText
  title: string
  hint?: string
  className?: string
  children?: ReactNode
}

/** 列表空态：一行说明 + 可选提示，不做大卡片留白 */
export function EmptyHint({ icon: Icon = FileText, title, hint, className, children }: Props) {
  return (
    <div className={cn('flex flex-col items-center justify-center gap-1 text-center', className)}>
      <Icon className="text-muted-foreground/50 size-4" strokeWidth={1.6} />
      <div className="text-muted-foreground text-[12px]">{title}</div>
      {hint && <div className="text-muted-foreground/70 text-[11px]">{hint}</div>}
      {children}
    </div>
  )
}
