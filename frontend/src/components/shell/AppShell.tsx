import type { ReactNode } from 'react'

import { SideRail } from './SideRail'
import { StatusBar } from './StatusBar'
import { TopBar } from './TopBar'
import type { NavKey } from './nav'

interface Props {
  nav: NavKey
  onNav: (k: NavKey) => void
  product?: ReactNode
  title?: ReactNode
  topRight?: ReactNode
  statusLeft?: ReactNode
  statusRight?: ReactNode
  children: ReactNode
}

/** 应用骨架：顶栏 40 + 侧栏 52 + 主区（占满）+ 状态栏 26，整体 100vh 不滚动 */
export function AppShell({
  nav,
  onNav,
  product,
  title,
  topRight,
  statusLeft,
  statusRight,
  children,
}: Props) {
  return (
    <div className="flex h-screen w-full flex-col overflow-hidden">
      <TopBar product={product} title={title}>
        {topRight}
      </TopBar>
      <div className="flex min-h-0 flex-1">
        <SideRail value={nav} onChange={onNav} />
        <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {children}
        </main>
      </div>
      <StatusBar left={statusLeft} right={statusRight} />
    </div>
  )
}
