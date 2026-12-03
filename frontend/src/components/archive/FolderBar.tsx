import { useId } from 'react'
import { FolderOpen, LoaderCircle, Search } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

interface Props {
  /** 原图像存储文件夹 */
  source: string
  /** 源路径框标题（默认「原图像存储文件夹」） */
  sourceLabel?: string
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
}: Props) {
  const sourceId = useId()
  const outputId = useId()
  const hintId = useId()

  return (
    <div role="group" aria-label="源与输出路径" className="grid shrink-0 gap-2 border-b bg-card px-3 py-3 text-[13px] sm:px-4">
      <div className={ROW}>
        <label htmlFor={sourceId} className={LABEL}>{sourceLabel}</label>
        <Input
          id={sourceId}
          className={INPUT}
          value={source}
          spellCheck={false}
          placeholder="D:\扫描件\2024批次"
          title={source || '本机绝对路径'}
          aria-describedby={sourceHint ? hintId : undefined}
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
        {/* 设计 §3.2/§4.2：提交路径即自动扫描，常驻「扫描」按钮移除；强制重扫收进「更多」菜单 */}
        {onScan && (
          <Button
            size="sm"
            variant="ghost"
            className={ACTION}
            disabled={scanning || !source.trim()}
            onClick={onScan}
            title="扫描 / 重新扫描目录（目录里新添或删除了文件也点这里刷新统计）"
          >
            {scanning ? <LoaderCircle className="size-4 animate-spin" /> : <Search className="size-4" />}
            扫描
          </Button>
        )}
        {sourceHint && (
          <div id={hintId} className="col-span-full flex flex-wrap gap-x-2 text-xs text-muted-foreground sm:[grid-column:2/-1]">
            <span className="num" role="status">{sourceHint}</span>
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
          title="选择输出根目录（产物落在 <该目录>/<时间戳>_<任务号>/）"
        >
          <FolderOpen className="size-4" />
          选择
        </Button>
      </div>
    </div>
  )
}
