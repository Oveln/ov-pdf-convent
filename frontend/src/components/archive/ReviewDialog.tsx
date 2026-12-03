import { useState } from 'react'
import { CircleCheck, TriangleAlert } from 'lucide-react'

import { Modal } from '@/components/ui/modal'
import { cn } from 'cn'

import type { PreviewGroup } from '@/lib/types'
import { issueText } from './format'

/** 一行试算计划：卷 / 件档号 / 页范围 / 计划路径 / 新建·跳过·覆盖 / 问题 */
export interface ReviewRow {
  group: string
  code: string
  pageLabel: string
  outPath: string
  /** 计划产物状态：new=新建 skip=跳过 overwrite=覆盖 */
  status: 'new' | 'skip' | 'overwrite'
  issues: string[]
}

/** 服务端校验返回的阻塞问题（validation ok=false） */
export interface ReviewBlocker {
  message: string
}

/**
 * 「核对输出」对话框（设计 §3.5）：来源 / 表 / 参数版本号 + 试算计划表，
 * 问题行排前、底部只放「关闭」；不承担确认或提交职责。
 */
export function ReviewDialog({
  open,
  onClose,
  titles,
  stats,
  groups,
  ready,
  invalid,
  blockers,
  pending,
  onRecheck,
}: {
  open: boolean
  onClose: () => void
  titles: string
  /** 试算统计：预计件数 / 页数 / 跳过 / 覆盖 */
  stats: { items: number; pages: number; skipped: number; overwrite: number }
  groups: ReviewRow[]
  /** 试算已通过（可以开始合并） */
  ready?: boolean
  /** 输入已变化，本次结果过期 */
  invalid?: boolean
  /** 服务端校验返回的阻塞问题 */
  blockers: ReviewBlocker[]
  /** 试算进行中 */
  pending?: boolean
  /** 重新核对（输入失效后可用） */
  onRecheck?: () => void
}) {
  const [showAll, setShowAll] = useState(false)

  const problems = groups.filter((g) => g.issues.length > 0)
  const okRows = groups.filter((g) => g.issues.length === 0)
  const ordered = [...problems, ...okRows]
  const shown = showAll ? ordered : ordered.slice(0, 100)

  return (
    <Modal open={open} onClose={onClose} title="核对输出" width="min(920px,94vw)">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px]" data-testid="review-head">
        <span className="min-w-0 truncate" title={titles}>
          {titles}
        </span>
        <span className="text-border">·</span>
        <span className="num">
          预计 {stats.items} 件 / {stats.pages} 页
        </span>
        {stats.skipped > 0 && <span className="num text-amber-600">跳过 {stats.skipped} 件</span>}
        {stats.overwrite > 0 && <span className="num text-amber-600">覆盖 {stats.overwrite} 件</span>}
        {problems.length > 0 && (
          <span className="num text-amber-600">{problems.length} 件有问题</span>
        )}
        {blockers.length > 0 && <span className="text-red-600">{blockers.length} 项阻塞错误</span>}
        {ready && <span className="text-emerald-600 inline-flex items-center gap-1"><CircleCheck className="size-4" />试算通过</span>}
      </div>
      {invalid && (
        <div className="wb-engine-notice border-amber-300 bg-amber-50 text-amber-700">
          {pending
            ? '输入已变化，正在重新核对……结果出来前不要开始合并。'
            : '上次核对后，来源、分件表或参数已变化。'}
          {onRecheck && !pending && (
            <button
              type="button"
              className="ml-2 underline underline-offset-2"
              onClick={onRecheck}
            >
              重新核对
            </button>
          )}
        </div>
      )}
      {blockers.length > 0 && (
        <ul className="text-[12px] text-red-600">
          {blockers.map((b, i) => (
            <li key={i} className="list-inside list-disc">
              {b.message}
            </li>
          ))}
        </ul>
      )}
      {pending && (
        <div className="text-muted-foreground flex items-center gap-2 text-[12px]">
          <span className="spinner size-3" /> 正在向服务端请求试算计划……
        </div>
      )}
      <div className="dt-wrap max-h-[52vh] overflow-y-auto">
        <table className="dt">
          <thead>
            <tr>
              <th style={{ width: 40 }} className="num">#</th>
              <th style={{ width: 120 }}>卷</th>
              <th style={{ width: 150 }}>件档号</th>
              <th style={{ width: 90 }} className="num">页范围</th>
              <th className="min-w-[240px]">计划输出（试算路径）</th>
              <th style={{ width: 64 }}>状态</th>
              <th style={{ width: 130 }}>问题</th>
            </tr>
          </thead>
          <tbody>
            {groups.length === 0 && !pending && (
              <tr>
                <td colSpan={7} className="text-muted-foreground text-center">
                  {invalid
                    ? '输入已变化：点「重新核对」生成新的试算计划。'
                    : '没有可预览的件行：先导入分件表或生成件行。'}
                </td>
              </tr>
            )}
            {shown.map((g, i) => (
              <tr key={i} data-state={g.issues.length > 0 ? 'error' : undefined}>
                <td className="num text-muted-foreground">{i + 1}</td>
                <td className="truncate" title={g.group}>
                  {g.group}
                </td>
                <td className="mono truncate" title={g.code}>
                  {g.code}
                </td>
                <td className="num">{g.pageLabel}</td>
                <td className="mono">
                  <span className="block truncate" title={`${g.outPath}（试算，未写入）`}>
                    {g.outPath}
                  </span>
                </td>
                <td
                  className={cn(
                    g.status === 'skip' && 'text-amber-600',
                    g.status === 'overwrite' && 'text-amber-600',
                  )}
                >
                  {g.status === 'new' ? '新建' : g.status === 'skip' ? '跳过' : '覆盖'}
                </td>
                <td>
                  {g.issues.length > 0 ? (
                    <span className="text-amber-600 truncate text-[11px]" title={g.issues.join(' / ')}>
                      {issueText(g.issues)}
                    </span>
                  ) : (
                    <span className="text-emerald-600">正常</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {ordered.length > 100 && (
          <div className="text-muted-foreground px-2 py-1.5 text-[11px]">
            已显示前 100 件 / 共 {ordered.length} 件（问题在前）。
            <button type="button" className="ml-2 underline underline-offset-2" onClick={() => setShowAll(true)}>
              显示全部
            </button>
          </div>
        )}
      </div>
      <p className="text-muted-foreground text-[11px] leading-relaxed">
        以上路径为试算结果，还没有写入磁盘。核对通过后点主界面的「开始合并」才会执行。
      </p>
    </Modal>
  )
}
