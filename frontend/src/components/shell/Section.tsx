import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import { cn } from 'cn'
interface Props {
  title: ReactNode; summary?: ReactNode; actions?: ReactNode; children: ReactNode
  className?: string; bodyClassName?: string; collapsible?: boolean; defaultOpen?: boolean
  open?: boolean; onOpenChange?: (value: boolean) => void
}
export function Section({ title, summary, actions, children, className, bodyClassName, collapsible = false, defaultOpen = true, open, onOpenChange }: Props) {
  const [innerOpen, setInnerOpen] = useState(defaultOpen)
  const contentId = useId()
  const isOpen = !collapsible || (open ?? innerOpen)
  const label = <><span className="sec-title">{title}</span>{summary && <span className="wb-section-summary">{summary}</span>}</>
  const toggle = () => { setInnerOpen(!isOpen); onOpenChange?.(!isOpen) }
  return (
    <section className={cn('wb-section flex min-h-0 flex-col', className)} data-state={collapsible ? (isOpen ? 'open' : 'closed') : undefined}>
      <div className="wb-section-header">
        {collapsible ? <button type="button" className="wb-section-toggle" aria-expanded={isOpen} aria-controls={isOpen ? contentId : undefined} onClick={toggle}>
          <ChevronRight aria-hidden="true" className={cn('size-3.5 shrink-0 transition-transform', isOpen && 'rotate-90')} />{label}
        </button> : <div className="wb-section-label">{label}</div>}
        {actions && <div className="wb-section-actions">{actions}</div>}
      </div>
      {isOpen && <div id={contentId} className={cn('flex min-h-0 flex-1 flex-col overflow-hidden', bodyClassName)}>{children}</div>}
    </section>
  )
}
