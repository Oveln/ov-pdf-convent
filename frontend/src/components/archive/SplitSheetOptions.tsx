import { FileSpreadsheet } from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import type { SheetColumns } from '@/lib/types'

/** 分件合并 tab 专属选项（Excel / 列位置 / 分隔符 / 输出选项） */
export interface SplitExtra {
  excelPath: string
  columns: SheetColumns
  pageSep: string
  layout: 'by_volume' | 'flat'
  namePattern: string
  mergeVolume: boolean
  exportCatalog: boolean
}

interface Props {
  value: SplitExtra
  onChange: (patch: Partial<SplitExtra>) => void
  onPickExcel: () => void
  desktop: boolean
}

// base-ui 的 Select.Value 靠 items 才能把值解析成标签（否则直接显示 by_volume 这种英文枚举）
const LAYOUT_ITEMS: { value: SplitExtra['layout']; label: string }[] = [
  { value: 'by_volume', label: '按案卷分目录' },
  { value: 'flat', label: '平铺' },
]

interface NumProps {
  label: string
  title: string
  value: number
  onChange: (v: number) => void
}

function Num({ label, title, value, onChange }: NumProps) {
  return (
    <label className="flex shrink-0 items-center gap-1" title={title}>
      <span className="text-muted-foreground text-[11px]">{label}</span>
      <input
        type="number"
        min={0}
        max={99}
        className="cell-input num w-9 shrink-0 text-center"
        value={value}
        onChange={(e) => {
          const n = Number(e.target.value)
          onChange(Number.isFinite(n) ? Math.max(0, Math.min(99, Math.trunc(n))) : 0)
        }}
      />
    </label>
  )
}

export function SplitSheetOptions({ value, onChange, onPickExcel, desktop }: Props) {
  const col = value.columns
  const setCol = (patch: Partial<SheetColumns>) => onChange({ columns: { ...col, ...patch } })

  return (
    <div className="flex shrink-0 flex-col border-b bg-card text-[12px]">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-2 py-1">
        <span className="sec-title w-[92px] shrink-0">Excel分件表</span>
        <input
          className="cell-input w-80 shrink-0 font-mono text-[11px]"
          value={value.excelPath}
          spellCheck={false}
          placeholder="D:\\档案\\分件表.xlsx"
          title={value.excelPath || '分件表 xlsx 的绝对路径（桌面模式由服务端解析）'}
          onChange={(e) => onChange({ excelPath: e.target.value })}
        />
        <Button size="xs" variant="outline" className="shrink-0" onClick={onPickExcel}>
          <FileSpreadsheet className="size-4" />
          选择
        </Button>
        {!desktop && (
          <span className="text-muted-foreground text-[11px]">浏览器模式：选择会直接解析到下方分件表</span>
        )}

        <span className="bg-border mx-1 h-4 w-px" />

        <Num label="案卷级档号" title="第几列（1 基）；默认按模板列位；0 = 自动识别表头" value={col.volume_no} onChange={(v) => setCol({ volume_no: v })} />
        <Num label="文件级档号" title="第几列（1 基）；默认按模板列位；0 = 自动识别表头" value={col.file_no} onChange={(v) => setCol({ file_no: v })} />
        <Num label="页号" title="第几列（1 基）；默认按模板列位；0 = 自动识别表头" value={col.page_spec} onChange={(v) => setCol({ page_spec: v })} />
        <Num label="题名" title="第几列（1 基）；默认按模板列位；0 = 自动识别表头" value={col.title} onChange={(v) => setCol({ title: v })} />
        <Num label="自定义" title="第几列（1 基）；默认按模板列位；0 = 自动识别表头" value={col.extra} onChange={(v) => setCol({ extra: v })} />

        <label className="flex shrink-0 items-center gap-1" title="最后一页需要终止页号时的区间分隔符，例如 4-10 的 -">
          <span className="text-muted-foreground text-[11px]">终止页号分隔符</span>
          <input
            className="cell-input num w-8 shrink-0 text-center"
            value={value.pageSep}
            maxLength={2}
            spellCheck={false}
            onChange={(e) => onChange({ pageSep: e.target.value })}
          />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t px-2 py-1">
        <span className="sec-title shrink-0">布局</span>
        <Select
          items={LAYOUT_ITEMS}
          value={value.layout}
          onValueChange={(v) => {
            if (v === 'by_volume' || v === 'flat') onChange({ layout: v })
          }}
        >
          <SelectTrigger size="sm" className="h-6 w-24 shrink-0 text-[11px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {LAYOUT_ITEMS.map((it) => (
              <SelectItem key={it.value} value={it.value}>
                {it.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <span className="sec-title shrink-0">命名</span>
        <input
          className="cell-input w-44 shrink-0 font-mono text-[11px]"
          value={value.namePattern}
          spellCheck={false}
          onChange={(e) => onChange({ namePattern: e.target.value })}
          title="支持占位：{volume_no} {file_no} {title} {extra} {idx}"
        />

        <label className="flex shrink-0 items-center gap-1" title="每卷额外产出一份带件级书签的案卷 PDF">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={value.mergeVolume}
            onChange={(e) => onChange({ mergeVolume: e.target.checked })}
          />
          每卷合并
        </label>
        <label className="flex shrink-0 items-center gap-1" title="额外产出 _卷内目录.xlsx 与 _分件清单.xlsx">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={value.exportCatalog}
            onChange={(e) => onChange({ exportCatalog: e.target.checked })}
          />
          导出目录
        </label>
      </div>
    </div>
  )
}
