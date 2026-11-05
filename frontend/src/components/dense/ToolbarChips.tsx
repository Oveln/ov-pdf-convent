import { cn } from 'cn'

export interface ChipItem<K extends string> {
  key: K
  label: string
  /** 右侧计数，例如「全部 12」 */
  count?: number
}

interface Props<K extends string> {
  items: ChipItem<K>[]
  value: K
  onChange: (key: K) => void
  className?: string
}

/** 工具条筛选 chips：22px 高、11px 字、选中用主色实心 */
export function ToolbarChips<K extends string>({ items, value, onChange, className }: Props<K>) {
  return (
    <div className={cn('flex items-center gap-0.5', className)}>
      {items.map((it) => {
        const on = it.key === value
        return (
          <button
            key={it.key}
            type="button"
            onClick={() => onChange(it.key)}
            className={cn(
              'inline-flex h-6 items-center gap-1 rounded-[3px] px-2 text-[11px] whitespace-nowrap transition-colors',
              on
                ? 'bg-primary text-primary-foreground font-medium'
                : 'text-muted-foreground hover:bg-muted hover:text-foreground',
            )}
          >
            {it.label}
            {it.count !== undefined && (
              <span className={cn('num text-[10px]', on ? 'text-primary-foreground/70' : 'text-muted-foreground/70')}>
                {it.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
