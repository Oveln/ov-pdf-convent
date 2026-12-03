import { useEffect, useId, useState } from 'react'

import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import type { OutputFormat } from '@/lib/types'
import { OUTPUT_FORMAT_LABELS } from '@/lib/types'

/** 通用转换的全部参数（页面上只留方向单选；其余都收进本对话框，设计 §4） */
export interface ConvertOpt {
  dpi: string
  quality: string
  fmt: OutputFormat
  merge: boolean
  autoRotate: boolean
  rotateDeg: string
  keepStructure: boolean
  skipExisting: boolean
  overwrite: boolean
  /** 逐页出图方向是否打 zip；默认 false = 每个源文件一个同名文件夹 */
  zipOutput: boolean
}

const ROT_ITEMS = [
  { value: '0', label: '不转' },
  { value: '90', label: '顺转 90°' },
  { value: '180', label: '180°' },
  { value: '270', label: '顺转 270°' },
]

const FMT_ITEMS = [
  { value: 'searchable', label: OUTPUT_FORMAT_LABELS.searchable },
  { value: 'pdf', label: OUTPUT_FORMAT_LABELS.pdf },
]

/**
 * 「转换参数」对话框（设计 §4/§8）：DPI、格式、结构、转正、同名处理等多字段编辑都在这里；
 * 对话框内先改草稿，「应用」才生效并触发重新预览。
 */
export function ConvertParamsDialog({
  open,
  onClose,
  opt,
  isImage2pdf,
  isZipDir,
  onApply,
}: {
  open: boolean
  onClose: () => void
  opt: ConvertOpt
  /** 当前方向是否为「图像 → PDF」（决定格式 / 质量 / 合并项是否显示） */
  isImage2pdf: boolean
  /** 当前方向是否为逐页出图（决定「压缩成 ZIP」是否显示） */
  isZipDir: boolean
  onApply: (o: ConvertOpt) => void
}) {
  const fmtId = useId()
  const fmtLabelId = useId()
  const [draft, setDraft] = useState<ConvertOpt>(opt)
  useEffect(() => {
    if (open) setDraft(opt)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])
  if (!open) return null
  const sameName: 'skip' | 'overwrite' = draft.overwrite ? 'overwrite' : 'skip'
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="转换参数"
      width="min(520px, 94vw)"
      footer={
        <>
          <Button variant="outline" size="sm" onClick={onClose}>
            取消
          </Button>
          <Button size="sm" onClick={() => onApply(draft)}>
            应用
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-3 text-[13px]">
        <label className="flex items-center gap-2">
          <span className="w-24 shrink-0 font-medium">DPI</span>
          <Input
            type="number"
            min={72}
            max={600}
            value={draft.dpi}
            onChange={(e) => setDraft({ ...draft, dpi: e.target.value })}
            className="h-7 w-24 rounded-[4px] px-2 py-0 text-[13px] md:text-[13px]"
            title="出图像 / 栅格化 PDF 的分辨率；设 300 兼顾清晰与速度"
          />
        </label>

        {isImage2pdf && (
          <>
            <div className="flex items-center gap-2">
              <label id={fmtLabelId} htmlFor={fmtId} className="w-24 shrink-0 font-medium">
                输出格式
              </label>
              <Select
                items={FMT_ITEMS}
                value={draft.fmt}
                onValueChange={(v) => {
                  if (v === 'searchable' || v === 'pdf') setDraft({ ...draft, fmt: v })
                }}
              >
                <SelectTrigger
                  id={fmtId}
                  aria-labelledby={fmtLabelId}
                  size="sm"
                  className="w-52 text-[13px] data-[size=sm]:rounded-[4px]"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {FMT_ITEMS.map((it) => (
                    <SelectItem key={it.value} value={it.value}>
                      {it.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <label className="flex items-center gap-2" title="JPEG 压缩质量（图像层）">
              <span className="w-24 shrink-0 font-medium">质量</span>
              <Input
                type="number"
                min={50}
                max={95}
                value={draft.quality}
                onChange={(e) => setDraft({ ...draft, quality: e.target.value })}
                className="h-7 w-24 rounded-[4px] px-2 py-0 text-[13px] md:text-[13px]"
              />
            </label>
            <label className="flex items-center gap-1" title="整批合成一份 PDF，名字取源文件夹名">
              <input
                type="checkbox"
                className="size-4 accent-primary"
                checked={draft.merge}
                onChange={(e) => setDraft({ ...draft, merge: e.target.checked })}
              />
              合并为一个 PDF
            </label>
          </>
        )}

        <label
          className="flex items-center gap-1"
          title="保留源目录层级：输出/<相对目录>/<原文件名>.<新扩展>；取消则全部平铺到输出根"
        >
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={draft.keepStructure}
            onChange={(e) => setDraft({ ...draft, keepStructure: e.target.checked })}
          />
          保持文件夹结构
        </label>

        <label
          className="flex items-center gap-1"
          title="按 EXIF 方向标签与文字方向自动把侧躺 90/270 的图转正；关掉则保持源方向"
        >
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={draft.autoRotate}
            onChange={(e) => setDraft({ ...draft, autoRotate: e.target.checked })}
          />
          自动转正
        </label>

        <div className="flex items-center gap-2">
          <span
            className="w-24 shrink-0 font-medium"
            title="人工兜底：整批先顺时针再转这个角度（自动转正之前生效），用于 180° 倒置等自动判不出的情况"
          >
            手动旋转
          </span>
          <Select
            items={ROT_ITEMS}
            value={draft.rotateDeg}
            onValueChange={(v) => {
              if (v) setDraft({ ...draft, rotateDeg: v })
            }}
          >
            <SelectTrigger
              size="sm"
              className="w-40 text-[13px] data-[size=sm]:rounded-[4px]"
              aria-label="手动旋转方向"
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
        </div>

        {isZipDir && (
          <label
            className="flex items-center gap-1"
            title="逐页出图（PDF→PNG/JPG、TIFF→PNG）：不勾选时每个源文件单独建一个同名文件夹；勾选后多页源打成一个 <原名>.png.zip，单页源仍是一张图"
          >
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={draft.zipOutput}
              onChange={(e) => setDraft({ ...draft, zipOutput: e.target.checked })}
            />
            压缩成 ZIP
          </label>
        )}

        <fieldset className="flex items-center gap-3">
          <legend className="w-24 shrink-0 font-medium text-left">同名处理</legend>
          <label className="flex items-center gap-1" title="输出文件已存在则跳过（状态=跳过，不算失败）">
            <input
              type="radio"
              name="convert-same-name"
              className="size-4 accent-primary"
              checked={sameName === 'skip'}
              onChange={() => setDraft({ ...draft, skipExisting: true, overwrite: false })}
            />
            跳过
          </label>
          <label className="flex items-center gap-1" title="输出文件已存在则覆盖">
            <input
              type="radio"
              name="convert-same-name"
              className="size-4 accent-primary"
              checked={sameName === 'overwrite'}
              onChange={() => setDraft({ ...draft, skipExisting: false, overwrite: true })}
            />
            覆盖
          </label>
        </fieldset>
      </div>
    </Modal>
  )
}
