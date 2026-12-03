import { useState, type ReactNode } from 'react'

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Modal } from '@/components/ui/modal'
import { OrientationGroup, SameNameGroup } from '@/components/dense/param-groups'
import {
  orientationFrom,
  orientationPatch,
  sameNameFrom,
  sameNamePatch,
} from '@/lib/orientation'
import type { MergeOptions, SheetColumns } from '@/lib/types'
import { OUTPUT_FORMAT_LABELS } from '@/lib/types'
import { Button } from '@/components/ui/button'

/** 分件页/直接合并页的合并参数对话框承载的全部选项（设计 §3.6）：
 *  所有合并选项收进这一个对话框，页面常驻区只留参数摘要与「参数」入口。 */
export interface SplitExtra {
  columns: SheetColumns
  pageSep: string
  layout: 'by_volume' | 'flat'
  namePattern: string
  mergeVolume: boolean
  exportCatalog: boolean
}

interface Props {
  opt: MergeOptions
  extra: SplitExtra
  /** direct = 文件夹名为准（命名组显示 结构/前缀/连接符）；split = 表格为准 */
  mode: 'direct' | 'split'
  /** 应用：把草稿写回页面状态（会更新草稿版本号）；取消 / 关闭直接丢弃草稿 */
  onApply: (opt: MergeOptions, extra: SplitExtra) => void
  onClose: () => void
}

const FORMAT_TITLE =
  '产物格式：双层PDF = 图像层 + 不可见文本层（可搜索，做 OCR）；普通PDF / 多页TIF 不做 OCR，速度快，没有文本层'

// base-ui 的 Select.Value 靠 items 才能把值解析成标签（否则直接显示 searchable/tif 这种原始值）
const FORMAT_ITEMS = [
  { value: 'searchable', label: OUTPUT_FORMAT_LABELS.searchable },
  { value: 'pdf', label: OUTPUT_FORMAT_LABELS.pdf },
  { value: 'tif', label: OUTPUT_FORMAT_LABELS.tif },
]

const LAYOUT_ITEMS: { value: SplitExtra['layout']; label: string }[] = [
  { value: 'by_volume', label: '按案卷分目录' },
  { value: 'flat', label: '平铺' },
]

/** 参数分组块：小标题 + 内容 */
function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="rounded-[5px] border px-2.5 py-2">
      <div className="text-muted-foreground mb-1.5 text-[11px] font-medium tracking-wide">
        {title}
      </div>
      {children}
    </div>
  )
}

function Check({
  checked,
  label,
  title,
  onChange,
}: {
  checked: boolean
  label: string
  title: string
  onChange: (v: boolean) => void
}) {
  return (
    <label className="flex shrink-0 cursor-pointer items-center gap-1" title={title}>
      <input
        type="checkbox"
        className="accent-primary size-4"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      {label}
    </label>
  )
}

function Num({
  label,
  title,
  value,
  onChange,
}: {
  label: string
  title: string
  value: number
  onChange: (v: number) => void
}) {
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

/**
 * 合并参数对话框（草稿式）：打开时拷贝一份当前参数编辑，「应用」才写回页面状态，
 * 取消 / Esc / 点遮罩全部丢弃草稿 —— 不产生半套参数。
 * DPI / JPEG 质量沿用设置页默认值（只读展示），不在本批单独调。
 */
export function MergeParamsDialog({ opt, extra, mode, onApply, onClose }: Props) {
  // 草稿：只在挂载时取一次当前值；本组件仅在 open 时挂载
  const [draft, setDraft] = useState<MergeOptions>(() => ({ ...opt }))
  const [draftExtra, setDraftExtra] = useState<SplitExtra>(() => ({ ...extra, columns: { ...extra.columns } }))
  const patch = (p: Partial<MergeOptions>) => setDraft((d) => ({ ...d, ...p }))
  const patchExtra = (p: Partial<SplitExtra>) => setDraftExtra((d) => ({ ...d, ...p }))
  const direct = mode === 'direct'

  const col = draftExtra.columns
  const setCol = (p: Partial<SheetColumns>) => patchExtra({ columns: { ...col, ...p } })

  return (
    <Modal
      open
      onClose={onClose}
      title="合并参数"
      width="min(620px, 94vw)"
      footer={
        <>
          <Button size="sm" variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button size="sm" onClick={() => onApply(draft, draftExtra)}>
            应用
          </Button>
        </>
      }
    >
      <Group title="输出">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <label className="flex items-center gap-1.5" title={FORMAT_TITLE}>
            <span className="text-muted-foreground text-[11px]">输出格式</span>
            <Select
              items={FORMAT_ITEMS}
              value={draft.output_format}
              onValueChange={(v) => {
                if (v === 'searchable' || v === 'pdf' || v === 'tif') patch({ output_format: v })
              }}
            >
              <SelectTrigger size="sm" className="h-6 w-40 text-[11px]" title={FORMAT_TITLE}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {FORMAT_ITEMS.map((it) => (
                  <SelectItem key={it.value} value={it.value}>
                    {it.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </label>
          <span className="text-muted-foreground text-[11px]" title="在设置页修改默认值，本批沿用">
            本批沿用设置页默认：{draft.dpi} DPI · JPEG 质量 {draft.jpeg_quality}
          </span>
        </div>
      </Group>

      {direct && (
        <Group title="命名">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <Check
              checked={draft.keep_structure}
              label="保持文件夹结构"
              title="保留父级目录，末层文件夹名直接作为文件名（不再套一层同名目录）"
              onChange={(v) => patch({ keep_structure: v })}
            />
            <Check
              checked={draft.prefix_folders}
              label="加文件夹名为前缀"
              title="多层级目录名用连接符拼成输出文件名前缀；落盘位置仍是父级相对路径"
              onChange={(v) => patch({ prefix_folders: v })}
            />
            <label className="flex shrink-0 items-center gap-1" title="多层级文件夹名前缀的连接符">
              <span className="text-muted-foreground text-[11px]">连接符</span>
              <input
                className="cell-input num w-8 shrink-0 text-center"
                value={draft.connect_char}
                maxLength={3}
                spellCheck={false}
                onChange={(e) => patch({ connect_char: e.target.value })}
              />
            </label>
          </div>
        </Group>
      )}

      <Group title="页面方向">
        <OrientationGroup
          value={orientationFrom(draft.auto_rotate, draft.rotate_deg)}
          onChange={(c) => patch(orientationPatch(c))}
        />
      </Group>

      <Group title="同名处理">
        <SameNameGroup
          value={sameNameFrom(draft.skip_existing, draft.overwrite)}
          onChange={(c) => patch(sameNamePatch(c))}
        />
      </Group>

      <Group title="附加产物">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <Check
            checked={draft.export_meta}
            label="生成元数据"
            title="每个分组目录额外产出一份 _元数据.xlsx"
            onChange={(v) => patch({ export_meta: v })}
          />
          {!direct && (
            <>
              <Check
                checked={draftExtra.mergeVolume}
                label="每卷合并"
                title="每卷额外产出一份带件级书签的案卷 PDF"
                onChange={(v) => patchExtra({ mergeVolume: v })}
              />
              <Check
                checked={draftExtra.exportCatalog}
                label="导出目录"
                title="额外产出 _卷内目录.xlsx 与 _分件清单.xlsx"
                onChange={(v) => patchExtra({ exportCatalog: v })}
              />
            </>
          )}
        </div>
      </Group>

      {!direct && (
        <>
          <Group title="分件表字段">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <Num
                label="案卷级档号"
                title="第几列（1 基）；默认按模板列位；0 = 自动识别表头"
                value={col.volume_no}
                onChange={(v) => setCol({ volume_no: v })}
              />
              <Num
                label="文件级档号"
                title="第几列（1 基）；默认按模板列位；0 = 自动识别表头"
                value={col.file_no}
                onChange={(v) => setCol({ file_no: v })}
              />
              <Num
                label="页号"
                title="第几列（1 基）；默认按模板列位；0 = 自动识别表头"
                value={col.page_spec}
                onChange={(v) => setCol({ page_spec: v })}
              />
              <Num
                label="题名"
                title="第几列（1 基）；默认按模板列位；0 = 自动识别表头"
                value={col.title}
                onChange={(v) => setCol({ title: v })}
              />
              <Num
                label="自定义"
                title="第几列（1 基）；默认按模板列位；0 = 自动识别表头"
                value={col.extra}
                onChange={(v) => setCol({ extra: v })}
              />
              <label
                className="flex shrink-0 items-center gap-1"
                title="最后一页需要终止页号时的区间分隔符，例如 4-10 的 -"
              >
                <span className="text-muted-foreground text-[11px]">终止页号分隔符</span>
                <input
                  className="cell-input num w-8 shrink-0 text-center"
                  value={draftExtra.pageSep}
                  maxLength={2}
                  spellCheck={false}
                  onChange={(e) => patchExtra({ pageSep: e.target.value })}
                />
              </label>
            </div>
          </Group>

          <Group title="分件输出">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <label className="flex items-center gap-1.5">
                <span className="text-muted-foreground text-[11px]">布局</span>
                <Select
                  items={LAYOUT_ITEMS}
                  value={draftExtra.layout}
                  onValueChange={(v) => {
                    if (v === 'by_volume' || v === 'flat') patchExtra({ layout: v })
                  }}
                >
                  <SelectTrigger size="sm" className="h-6 w-28 text-[11px]">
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
              </label>
              <label className="flex items-center gap-1.5">
                <span className="text-muted-foreground text-[11px]">命名</span>
                <input
                  className="cell-input w-44 font-mono text-[11px]"
                  value={draftExtra.namePattern}
                  spellCheck={false}
                  onChange={(e) => patchExtra({ namePattern: e.target.value })}
                  title="支持占位：{volume_no} {file_no} {title} {extra} {idx}"
                />
              </label>
            </div>
          </Group>
        </>
      )}
    </Modal>
  )
}
