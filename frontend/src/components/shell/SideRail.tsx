import type { ReactNode } from 'react'
import { cn } from 'cn'
import { NAV_ITEMS, type NavKey } from './nav'

interface Props { value: NavKey; onChange: (key: NavKey) => void; product?: ReactNode }

export function SideRail({ value, onChange, product }: Props) {
  const activeKey = value === 'results' ? 'tasks' : value
  return (
    <aside className="wb-sidebar" data-testid="app-sidebar">
      <div className="wb-brand">
        <span className="wb-brand-mark" aria-hidden="true">OV</span>
        <div>{product ?? <><strong>OV 双层 PDF</strong><small>档案数字化工作台</small></>}</div>
      </div>
      <nav aria-label="功能导航" className="wb-navigation">
        <span className="wb-nav-caption">文档处理</span>
        {NAV_ITEMS.map((item, index) => {
          const Icon = item.icon
          const active = item.key === activeKey
          return (
            <div key={item.key} className={index === 3 ? 'wb-nav-utilities' : undefined}>
              {index === 3 && <span className="wb-nav-caption">工作台</span>}
              <button type="button" title={item.hint} data-nav={item.key}
                aria-current={active ? 'page' : undefined}
                onClick={() => onChange(item.key)}
                className={cn('wb-nav-item', active && 'is-active')}>
                {active && <span className="bg-primary wb-nav-indicator" />}
                <Icon size={17} strokeWidth={1.7} aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            </div>
          )
        })}
      </nav>
      <div className="wb-sidebar-note"><span className="wb-local-dot" />本地文档工具<span className="wb-sidebar-note-sub">文件在本机处理</span></div>
    </aside>
  )
}
