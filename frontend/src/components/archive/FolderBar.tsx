import { useId } from 'react'
import { FolderOpen, LoaderCircle, Search } from 'lucide-react'
import { cn } from 'cn'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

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
  /** 桌面窗口（原生选择器可用） */
  desktop: boolean
}

/** 输出根目录的说明：实际落盘位置比路径行多一层 `<时间戳>_<任务号>` 子目录 */
const OUTPUT_TITLE =
  '输出根目录。每次运行会在该目录下新建 <时间戳>_<任务号> 子目录，产物落在 <该目录>/<时间戳>_<任务号>/ 里'

const ROW = 'grid min-w-0 grid-cols-[minmax(0,1fr)_auto_4.5rem] items-center gap-x-2 gap-y-1 sm:grid-cols-[8em_minmax(0,1fr)_auto_4.5rem]'
const LABEL = 'col-span-full font-medium sm:col-span-1'
const INPUT = 'h-7 rounded-[4px] bg-background px-2 py-0 text-[13px] md:text-[13px]'
const ACTION = 'h-7 rounded-[4px] text-[13px]'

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
  const sourceId = useId()
  const outputId = useId()
  const hintId = useId()
  const showHint = Boolean(sourceHint) || !desktop

  return (
    <div role="group" aria-label="源与输出路径" className="grid shrink-0 gap-2 border-b bg-card px-3 py-3 text-[13px] sm:px-4">
      <div className={ROW}>
        <label htmlFor={sourceId} className={LABEL}>{sourceLabel}</label>
        <Input
          id={sourceId}
          className={cn(INPUT, sourceLocked && 'opacity-70')}
          value={source}
          readOnly={sourceLocked}
          spellCheck={false}
          placeholder="D:\扫描件\2024批次"
          title={source || '本机绝对路径'}
          aria-describedby={showHint ? hintId : undefined}
          onChange={(e) => onSourceChange(e.target.value)}
          onBlur={onSourceCommit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') onSourceCommit()
          }}
        />
        <Button
          size="sm"
          variant="outline"
          className={ACTION}
          aria-label={`选择${sourceLabel}`}
          onClick={onPickSource}
        >
          <FolderOpen className="size-4" />
          选择
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className={ACTION}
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
        {showHint && (
          <div id={hintId} className="col-span-full flex flex-wrap gap-x-2 text-xs text-muted-foreground sm:[grid-column:2/-1]">
            {sourceHint && <span className="num" role="status">{sourceHint}</span>}
            {!desktop && <span title="浏览器模式：选择源目录会上传文件夹">浏览器模式</span>}
          </div>
        )}
      </div>
      <div className={ROW}>
        <label htmlFor={outputId} className={LABEL}>{outputLabel}</label>
        <Input
          id={outputId}
          className={INPUT}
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
          size="sm"
          variant="outline"
          className={ACTION}
          aria-label={`选择${outputLabel}`}
          onClick={onPickOutput}
          title={desktop ? '选择输出根目录（产物落在 <该目录>/<时间戳>_<任务号>/）' : '浏览器模式：直接输入服务端可写路径'}
        >
          <FolderOpen className="size-4" />
          选择
        </Button>
      </div>
    </div>
  )
}
