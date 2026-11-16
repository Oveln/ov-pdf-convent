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
  /** 回车/失焦触发扫描（同目录未变化时跳过，避免失焦重复扫） */
  onSourceCommit: () => void
  /** 「扫描」按钮：强制重扫（含同目录，用于目录内容变化后刷新统计）；缺省回落到 onSourceCommit */
  onScan?: () => void
  onPickSource: () => void
  scanning: boolean
  /** 输出根目录（产物落在 <该目录>/<时间戳>_<任务号>/ 子目录里） */
  output: string
  /** 输出路径框标题（默认「输出根目录」） */
  outputLabel?: string
  onOutputChange: (v: string) => void
  onOutputCommit: () => void
  onPickOutput: () => void
  /** 桌面窗口（pywebview 可用） */
  desktop: boolean
}

/** 输出根目录的说明：实际落盘位置比路径行多一层 `<时间戳>_<任务号>` 子目录 */
const OUTPUT_TITLE =
  '输出根目录。每次运行会在该目录下新建 <时间戳>_<任务号> 子目录，产物落在 <该目录>/<时间戳>_<任务号>/ 里'

/** 路径行：原图像存储文件夹 / 输出根目录 */
export function FolderBar({
  source,
  sourceLabel = '原图像存储文件夹',
  sourceLocked,
  sourceHint,
  onSourceChange,
  onSourceCommit,
  onScan,
  onPickSource,
  scanning,
  output,
  outputLabel = '输出根目录',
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
        onClick={onScan ?? onSourceCommit}
        title={
          sourceLocked
            ? '浏览器模式已上传，无需扫描'
            : '扫描 / 重新扫描目录（目录里新添或删除了文件也点这里刷新统计）'
        }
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
        placeholder="例：C:\Users\你\Documents\OV-PDF输出"
        title={output ? `${output}\n${OUTPUT_TITLE}` : OUTPUT_TITLE}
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
        title={desktop ? `选择输出根目录（产物落在 <该目录>/<时间戳>_<任务号>/）` : '浏览器模式：直接输入服务端可写路径'}
      >
        <FolderOpen className="size-4" />
        选择
      </Button>
    </div>
  )
}
