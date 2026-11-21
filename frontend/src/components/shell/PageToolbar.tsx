import type { ReactNode } from 'react'
import { cn } from 'cn'
interface Props { title: ReactNode; summary?: ReactNode; children?: ReactNode; actions?: ReactNode; className?: string }
export function PageToolbar({ title, summary, children, actions, className }: Props) {
  return (
    <div className={cn('wb-page-toolbar', className)}>
      <div className="wb-toolbar-main">
        <div className="wb-toolbar-heading"><h1>{title}</h1>{summary && <p>{summary}</p>}</div>
        {actions && <div className="wb-toolbar-actions">{actions}</div>}
      </div>
      {children && <div className="wb-toolbar-options">{children}</div>}
    </div>
  )
}
