import type { ReactNode } from 'react'
import { SideRail } from './SideRail'
import { StatusBar } from './StatusBar'
import { TopBar } from './TopBar'
import type { NavKey } from './nav'

interface Props {
  nav: NavKey; onNav: (key: NavKey) => void; product?: ReactNode; title?: ReactNode
  topRight?: ReactNode; statusLeft?: ReactNode; statusRight?: ReactNode; children: ReactNode
}

export function AppShell({ nav, onNav, product, title, topRight, statusLeft, statusRight, children }: Props) {
  return (
    <div className="wb-app">
      <SideRail value={nav} onChange={onNav} product={product} />
      <div className="wb-main-column">
        <TopBar title={title}>{topRight}</TopBar>
        <main className="wb-main" id="workspace">{children}</main>
        <StatusBar left={statusLeft} right={statusRight} />
      </div>
    </div>
  )
}
