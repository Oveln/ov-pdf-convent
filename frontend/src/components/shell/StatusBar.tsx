import type { ReactNode } from 'react'
import { cn } from 'cn'
interface Props { left?: ReactNode; right?: ReactNode; className?: string }
export function StatusBar({ left, right, className }: Props) {
  return (
    <footer data-testid="app-statusbar" className={cn('wb-statusbar', className)}>
      <div className="wb-status-left">{left}</div><div className="wb-status-right">{right}</div>
    </footer>
  )
}
