import { CircleCheck, TriangleAlert } from 'lucide-react'

import { cn } from 'cn'

/** 卷索引条目（SplitPage 派生，VolumeIndex 只管展示与选择） */
export interface VolumeEntry {
  /** 选项值：'all' = 全部卷，其余 = 案卷级档号（连续卷段的档号） */
  value: string
  /** 案卷级档号（「全部卷」行没有） */
  code?: string
  /** 本卷件数 */
  count: number
  /** 本卷页数合计（表里行的页数和；待核对时 undefined） */
  pages?: number
  /** 本卷有问题的行数 */
  bad?: number
  /** 服务端逐卷对账结果：true=通过 / false=页数不足或目录缺失 / undefined=待核对 */
  checked?: boolean
}

/**
 * 左侧卷索引（设计 §3.1：卷作轻量索引，件作唯一主表）。
 * 选中只筛选右侧，不改变业务归属或页序；无法确认对账时标「待核对」，
 * 不凭名称相似度静默绑定目录。
 */
export function VolumeIndex({
  entries,
  value,
  onChange,
  waiting,
}: {
  entries: VolumeEntry[]
  value: string
  onChange: (v: string) => void
  /** 扫描未返回 / 无数据时显示待扫描提示，不渲染空表 */
  waiting?: boolean
}) {
  return (
    <nav
      data-testid="volume-index"
      aria-label="卷索引"
      className="w-40 shrink-0 overflow-y-auto border-r bg-card/50 py-1"
    >
      {entries.map((e) => {
        const active = value === e.value
        return (
          <button
            key={e.value}
            type="button"
            aria-current={active ? 'true' : undefined}
            onClick={() => onChange(e.value)}
            title={
              e.value === 'all'
                ? '显示全部卷（按导入行序）'
                : `只看 ${e.code}（${e.count} 件）——不改变页序与归属`
            }
            className={cn(
              'flex w-full flex-col gap-0 border-l-2 px-2 py-1 text-left text-[12px] transition-colors',
              active
                ? 'border-l-primary bg-primary/5 font-medium'
                : 'border-l-transparent hover:bg-muted/50',
            )}
          >
            <span className="flex w-full items-center gap-1">
              <span className="min-w-0 flex-1 truncate">{e.value === 'all' ? '全部卷' : e.code}</span>
              {e.checked === true && (
                <CircleCheck className="size-3.5 shrink-0 text-emerald-600" aria-label="对账通过" />
              )}
              {e.checked === false && (
                <TriangleAlert
                  className="size-3.5 shrink-0 text-red-600"
                  aria-label="卷页数不足或目录缺失"
                />
              )}
            </span>
            <span className="text-muted-foreground flex w-full items-center gap-1 text-[11px]">
              <span className="num">{e.count} 件</span>
              {e.pages !== undefined && (
                <span className="num">
                  · {e.pages} 页
                </span>
              )}
              {e.checked === undefined && e.value !== 'all' && (
                <span className="text-amber-600">待核对</span>
              )}
              {!!e.bad && e.bad > 0 && (
                <span className="text-amber-600 num">· {e.bad} 问题</span>
              )}
            </span>
          </button>
        )
      })}
      {waiting && (
        <div className="text-muted-foreground px-2 py-2 text-[11px] leading-relaxed">
          扫描未返回：目录与页数补齐后这里显示各卷索引
        </div>
      )}
    </nav>
  )
}
