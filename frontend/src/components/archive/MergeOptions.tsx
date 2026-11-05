import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import type { MergeOptions } from '@/lib/types'
import { OUTPUT_FORMAT_LABELS } from '@/lib/types'

interface Props {
  value: MergeOptions
  onChange: (patch: Partial<MergeOptions>) => void
  /**
   * direct = 文件夹名为准（显示 结构 / 前缀 / 连接符）；
   * split = 表格为准（目录看「布局」、名字看「命名模板」，这三项不适用）
   */
  mode?: 'direct' | 'split'
}

interface OptProps {
  checked: boolean
  label: string
  title: string
  onChange: (v: boolean) => void
}

function Opt({ checked, label, title, onChange }: OptProps) {
  return (
    <label className="flex shrink-0 items-center gap-1" title={title}>
      <input
        type="checkbox"
        className="size-4 accent-primary"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      {label}
    </label>
  )
}

const FORMAT_TITLE =
  '产物格式：双层PDF = 图像层 + 不可见文本层（可搜索，做 OCR）；普通PDF / 多页TIF 不做 OCR，速度快，没有文本层'

//: 人工兜底的整批旋转角度（在自动转正之前生效）
const ROT_ITEMS = [
  { value: '0', label: '方向：不转' },
  { value: '90', label: '方向：顺转 90°' },
  { value: '180', label: '方向：180°' },
  { value: '270', label: '方向：顺转 270°' },
]

// base-ui 的 Select.Value 靠 items 才能把值解析成标签（否则直接显示 searchable/tif 这种原始值）
const FORMAT_ITEMS = [
  { value: 'searchable', label: OUTPUT_FORMAT_LABELS.searchable },
  { value: 'pdf', label: OUTPUT_FORMAT_LABELS.pdf },
  { value: 'tif', label: OUTPUT_FORMAT_LABELS.tif },
]

/**
 * 选项行：输出格式 + 跳过合并文件 / 合并覆盖 / 生成元数据；
 * direct 模式额外显示 保持文件夹结构 / 加文件夹名为前缀 / 连接符（split 以表格为准，不显示）。
 */
export function MergeOptionsBar({ value, onChange, mode = 'direct' }: Props) {
  const direct = mode === 'direct'
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b bg-card px-2 py-1 text-[12px]">
      <span className="sec-title shrink-0" title={FORMAT_TITLE}>
        输出格式
      </span>
      <Select
        items={FORMAT_ITEMS}
        value={value.output_format}
        onValueChange={(v) => {
          if (v === 'searchable' || v === 'pdf' || v === 'tif') {
            onChange({ output_format: v })
          }
        }}
      >
        <SelectTrigger size="sm" className="h-6 w-40 shrink-0 text-[11px]" title={FORMAT_TITLE}>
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

      {direct && (
        <>
          <span className="bg-border h-4 w-px" />

          <Opt
            checked={value.keep_structure}
            label="保持文件夹结构"
            title="保留父级目录，末层文件夹名直接作为文件名（不再套一层同名目录）"
            onChange={(v) => onChange({ keep_structure: v })}
          />
          <Opt
            checked={value.prefix_folders}
            label="加文件夹名为前缀"
            title="多层级目录名用连接符拼成输出文件名前缀；落盘位置仍是父级相对路径"
            onChange={(v) => onChange({ prefix_folders: v })}
          />
          <label className="flex shrink-0 items-center gap-1" title="多层级文件夹名前缀的连接符">
            连接符
            <input
              className="cell-input num w-8 shrink-0 text-center"
              value={value.connect_char}
              maxLength={3}
              spellCheck={false}
              onChange={(e) => onChange({ connect_char: e.target.value })}
            />
          </label>
        </>
      )}
      <span className="bg-border h-4 w-px" />
      <Opt
        checked={value.auto_rotate !== false}
        label="自动转正"
        title="按 EXIF 方向标签与文字方向，自动把侧躺 90/270 的页面转正（产物页面跟着正过来）；关掉则保持源方向"
        onChange={(v) => onChange({ auto_rotate: v })}
      />
      <Select
        items={ROT_ITEMS}
        value={String(value.rotate_deg ?? 0)}
        onValueChange={(v) => onChange({ rotate_deg: Number(v) || 0 })}
      >
        <SelectTrigger
          size="sm"
          className="h-6 w-[112px] shrink-0 text-[11px]"
          title="人工兜底：整批先顺时针再转这个角度（自动转正之前生效），用于 180° 倒置等自动判不出的情况"
        >
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {ROT_ITEMS.map((it) => (
            <SelectItem key={it.value} value={it.value}>
              {it.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      <span className="bg-border h-4 w-px" />
      <Opt
        checked={value.skip_existing}
        label="跳过合并文件"
        title="输出已存在则整组跳过（状态=跳过）"
        onChange={(v) => onChange({ skip_existing: v })}
      />
      <Opt
        checked={value.overwrite}
        label="合并覆盖"
        title="输出已存在则覆盖；两者都不选时自动加 _2 后缀"
        onChange={(v) => onChange({ overwrite: v })}
      />
      <Opt
        checked={value.export_meta}
        label="生成元数据"
        title="每个分组目录额外产出一份 _元数据.xlsx"
        onChange={(v) => onChange({ export_meta: v })}
      />
    </div>
  )
}
