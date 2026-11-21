import type { ReactNode } from 'react'
import { cn } from 'cn'
interface Props { product?: ReactNode; title?: ReactNode; children?: ReactNode; className?: string }
export function TopBar({ title, children, className }: Props) {
  return (
    <header className={cn('wb-topbar', className)}>
      <div className="wb-breadcrumb"><span>工作台</span><span aria-hidden="true">/</span><strong>{title}</strong></div>
      <div className="wb-topbar-status">{children}</div>
    </header>
  )
}
