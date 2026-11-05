import { cn } from 'cn'

import { NAV_ITEMS, type NavKey } from './nav'

interface Props {
  value: NavKey
  onChange: (k: NavKey) => void
}

/** 左侧图标导航条：52px 宽，图标 18px + 2 字标签，占满竖向空间 */
export function SideRail({ value, onChange }: Props) {
  return (
    <nav className="bg-sidebar text-sidebar-foreground border-sidebar-border flex w-[52px] shrink-0 flex-col border-r">
      {NAV_ITEMS.map((it) => {
        const Icon = it.icon
        const active = value === it.key
        return (
          <button
            key={it.key}
            type="button"
            title={it.hint}
            onClick={() => onChange(it.key)}
            className={cn(
              'relative flex h-[52px] w-full flex-col items-center justify-center gap-0.5 transition-colors',
              active
                ? 'bg-sidebar-accent text-sidebar-accent-foreground font-medium'
                : 'text-muted-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-foreground',
            )}
          >
            {active && <span className="bg-primary absolute inset-y-0 left-0 w-[2px]" />}
            <Icon size={18} strokeWidth={1.8} />
            <span className="text-[10px] leading-none">{it.label}</span>
          </button>
        )
      })}
      <div className="mt-auto flex h-8 items-center justify-center">
        <span className="text-muted-foreground/50 text-[9px] tracking-wider">OV</span>
      </div>
    </nav>
  )
}
