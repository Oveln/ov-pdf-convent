import { CircleCheck, Info, LoaderCircle, TriangleAlert } from 'lucide-react'

import { cn } from 'cn'

import { rangeText } from './format'
import type { VolumeCheck } from '@/lib/types'

interface Props {
  totalPages: number
  covered: number
  items: number
  volumes: number
  uncovered: [number, number][]
  overlaps: [number, number][]
  /** 是否已拿到服务端校验结果（否则为本地兜底统计） */
  serverBacked: boolean
  validating: boolean
  /** 有阻塞问题的行数（页号非法 / 档号重复等；题名为空不算，见 BLOCKING_ISSUE_CODES） */
  problemRows: number
  /** 页号模式（服务端返回；按案卷目录分卷 = 卷内页码，否则全局页码） */
  pageMode?: 'global' | 'volume'
  /** 逐卷对账明细（目录页数 vs 表引用页数） */
  volumeChecks?: VolumeCheck[]
  /** 服务端综合结论（serverBacked 时以此为准） */
  serverOk?: boolean
  className?: string
}

/** 分件表汇总条：共 N 页 · 已覆盖 M 页 · K 件 · V 卷 · 页号模式 · 空洞 / 重叠 / 逐卷对账 */
export function SheetSummary({
  totalPages,
  covered,
  items,
  volumes,
  uncovered,
  overlaps,
  serverBacked,
  validating,
  problemRows,
  pageMode,
  volumeChecks,
  serverOk,
  className,
}: Props) {
  const ok = serverBacked
    ? serverOk === true
    : uncovered.length === 0 && overlaps.length === 0 && problemRows === 0
  // 逐卷对账：页数不足（含目录缺失）是硬问题，卷尾多出页只提示
  const checks = volumeChecks ?? []
  const short = checks.filter((v) => v.used && !v.ok)
  const extra = checks.filter((v) => v.used && v.ok && v.extra_pages > 0)
  const shortTitle = short
    .map((v) =>
      v.missing
        ? `案卷 ${v.name}：根目录下没有同名目录（表里 ${v.rows} 行）`
        : `案卷 ${v.name}：目录只有 ${v.actual_pages} 页，分件表引用到第 ${v.required_pages} 页`,
    )
    .join('\n')
  const extraTitle = extra
    .map((v) =>
      v.required_pages > 0
        ? `案卷 ${v.name}：卷尾第 ${v.required_pages + 1}-${v.actual_pages} 页未纳入分件表（不参与切片）`
        : `目录 ${v.name}（${v.actual_pages} 页）没有出现在分件表中`,
    )
    .join('\n')
  return (
    <div
      className={cn(
        'text-muted-foreground flex h-6 shrink-0 items-center gap-2 border-b bg-card px-2 text-[11px]',
        className,
      )}
    >
      <span className="num">
        共 <b className="text-foreground">{totalPages}</b> 页
      </span>
      <span className="text-border">·</span>
      <span className="num">
        已覆盖 <b className={cn(covered >= totalPages ? 'text-emerald-600' : 'text-amber-600')}>{covered}</b> 页
      </span>
      <span className="text-border">·</span>
      <span className="num">
        <b className="text-foreground">{items}</b> 件
      </span>
      <span className="text-border">·</span>
      <span className="num">
        <b className="text-foreground">{volumes}</b> 卷
      </span>
      {pageMode && (
        <>
          <span className="text-border">·</span>
          <span
            className="inline-flex items-center gap-1"
            title={
              pageMode === 'volume'
                ? '页号按卷内页码填写（每卷从 1 起算），软件按案卷目录定位各卷并换算全局页号'
                : '整表页号连续递增，按全局页号理解（末条终止页 = 页流总页数）'
            }
          >
            页号模式 <b className="text-foreground">{pageMode === 'volume' ? '卷内页码' : '全局页码'}</b>
          </span>
        </>
      )}
      {uncovered.length > 0 && (
        <>
          <span className="text-border">·</span>
          <span className="text-amber-600 inline-flex items-center gap-1 truncate" title={rangeText(uncovered)}>
            <TriangleAlert className="size-4 shrink-0" />
            <span className="num truncate">空洞 {rangeText(uncovered)}</span>
          </span>
        </>
      )}
      {overlaps.length > 0 && (
        <>
          <span className="text-border">·</span>
          <span className="text-destructive inline-flex items-center gap-1 truncate" title={rangeText(overlaps)}>
            <TriangleAlert className="size-4 shrink-0" />
            <span className="num truncate">重叠 {rangeText(overlaps)}</span>
          </span>
        </>
      )}
      {short.length > 0 && (
        <>
          <span className="text-border">·</span>
          <span className="text-destructive inline-flex items-center gap-1 truncate" title={shortTitle}>
            <TriangleAlert className="size-4 shrink-0" />
            <span className="truncate">卷页数不足 {short.length} 卷</span>
          </span>
        </>
      )}
      {extra.length > 0 && (
        <>
          <span className="text-border">·</span>
          <span className="text-amber-600 inline-flex items-center gap-1 truncate" title={extraTitle}>
            <TriangleAlert className="size-4 shrink-0" />
            <span className="truncate">{extra.length} 卷有卷尾多出页</span>
          </span>
        </>
      )}
      <span className="ml-auto flex shrink-0 items-center gap-1">
        {validating ? (
          <span className="inline-flex items-center gap-1">
            <LoaderCircle className="size-4 animate-spin" />
            校验中
          </span>
        ) : ok && items > 0 ? (
          <span className="text-emerald-600 inline-flex items-center gap-1">
            <CircleCheck className="size-4" />
            校验通过
          </span>
        ) : items > 0 ? (
          <span className="text-amber-600 inline-flex items-center gap-1">
            <TriangleAlert className="size-4" />
            存在待处理问题{problemRows > 0 ? `（${problemRows} 行）` : ''}
          </span>
        ) : null}
        <span className="text-muted-foreground/70 inline-flex items-center gap-1" title="校验结果来源">
          <Info className="size-3.5" />
          {serverBacked ? '服务端校验' : '本地预统计'}
        </span>
      </span>
    </div>
  )
}
