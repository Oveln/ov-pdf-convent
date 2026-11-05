import { CircleCheck, Info, LoaderCircle, TriangleAlert } from 'lucide-react'

import { cn } from 'cn'

import { rangeText } from './format'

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
  /** 有问题的行数（页号非法 / 档号重复 / 题名空） */
  problemRows: number
  className?: string
}

/** 分件表汇总条：共 N 页 · 已覆盖 M 页 · K 件 · V 卷 · 空洞 / 重叠 */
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
  className,
}: Props) {
  const ok = uncovered.length === 0 && overlaps.length === 0 && problemRows === 0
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
