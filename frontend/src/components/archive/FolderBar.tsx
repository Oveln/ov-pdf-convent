import { FolderOpen, LoaderCircle, Search } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from 'cn'

interface Props {
  /** 原图像存储文件夹 */
  source: string
  /** 源路径框标题（默认「原图像存储文件夹」） */
  sourceLabel?: string
  /** intake（浏览器上传）模式下路径框只读 */
  sourceLocked: boolean
  sourceHint: string
  onSourceChange: (v: string) => void
  /** 回车/失焦触发扫描 */
  onSourceCommit: () => void
  onPickSource: () => void
  scanning: boolean
  /** 合并后存储文件夹 */
  output: string
  /** 输出路径框标题（默认「合并后存储文件夹」） */
  outputLabel?: string
  onOutputChange: (v: string) => void
  onOutputCommit: () => void
  onPickOutput: () => void
  /** 桌面窗口（pywebview 可用） */
  desktop: boolean
}

/** 路径行：原图像存储文件夹 / 合并后存储文件夹（对齐参考软件） */
export function FolderBar({
  source,
  sourceLabel = '原图像存储文件夹',
  sourceLocked,
  sourceHint,
  onSourceChange,
  onSourceCommit,
  onPickSource,
  scanning,
  output,
  outputLabel = '合并后存储文件夹',
  onOutputChange,
  onOutputCommit,
  onPickOutput,
  desktop,
}: Props) {
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b bg-card px-2 py-1">
      <span className="sec-title w-[92px] shrink-0">{sourceLabel}</span>
      <input
        className={cn('cell-input w-96 shrink-0 font-mono text-[11px]', sourceLocked && 'opacity-70')}
        value={source}
        readOnly={sourceLocked}
        spellCheck={false}
        placeholder="D:\\扫描件\\2024批次"
        title={source || '本机绝对路径'}
        onChange={(e) => onSourceChange(e.target.value)}
        onBlur={onSourceCommit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onSourceCommit()
        }}
      />
      <Button size="xs" variant="outline" className="shrink-0" onClick={onPickSource}>
        <FolderOpen className="size-4" />
        选择
      </Button>
      <Button
        size="xs"
        variant="ghost"
        className="shrink-0"
        disabled={scanning || !source.trim() || sourceLocked}
        onClick={onSourceCommit}
        title={sourceLocked ? '浏览器模式已上传，无需扫描' : '扫描目录，统计文件与页数'}
      >
        {scanning ? <LoaderCircle className="size-4 animate-spin" /> : <Search className="size-4" />}
        扫描
      </Button>
      {sourceHint && (
        <span className="text-muted-foreground num max-w-[28ch] truncate text-[11px]" title={sourceHint}>
          {sourceHint}
        </span>
      )}
      {!desktop && (
        <span className="text-amber-600 text-[11px]" title="未检测到 pywebview：选择按钮退化为上传文件夹">
          浏览器模式
        </span>
      )}

      <span className="bg-border mx-1 h-4 w-px" />

      <span className="sec-title w-[92px] shrink-0">{outputLabel}</span>
      <input
        className="cell-input w-80 shrink-0 font-mono text-[11px]"
        value={output}
        spellCheck={false}
        placeholder="D:\\输出"
        title={output || '输出文件的落盘根目录'}
        onChange={(e) => onOutputChange(e.target.value)}
        onBlur={onOutputCommit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onOutputCommit()
        }}
      />
      <Button
        size="xs"
        variant="outline"
        className="shrink-0"
        onClick={onPickOutput}
        title={desktop ? '选择输出目录' : '浏览器模式：直接输入服务端可写路径'}
      >
        <FolderOpen className="size-4" />
        选择
      </Button>
    </div>
  )
}
