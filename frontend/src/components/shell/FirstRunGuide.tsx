import { useState } from 'react'
import { FolderOpen, HelpCircle, X } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { friendlyError } from '@/lib/errors'

/** localStorage 键：点过「知道了」/关闭后不再出现（本机记住，换浏览器/清缓存会再出现） */
const DONE_KEY = 'ov.first_run_guide_done'

interface Props {
  /** 跳到「使用帮助」页（App 传入） */
  onOpenHelp?: () => void
}

/**
 * 首次使用引导：一行三步提示 + 帮助/打开输出目录入口。
 *
 * 设计约束：**不遮挡主操作**（占一行 24–40px，位于工具条下方），可整体关闭；
 * 关闭状态写 localStorage，之后不再出现。老用户可在帮助页重新查看三步上手。
 */
export function FirstRunGuide({ onOpenHelp }: Props) {
  const [hidden, setHidden] = useState(() => {
    try {
      return window.localStorage.getItem(DONE_KEY) === '1'
    } catch {
      return false
    }
  })

  if (hidden) return null

  const dismiss = () => {
    try {
      window.localStorage.setItem(DONE_KEY, '1')
    } catch {
      /* 隐私模式/配额满：只关掉本次，不影响主流程 */
    }
    setHidden(true)
  }

  return (
    <div
      className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b bg-muted/30 px-3 py-1 text-xs leading-relaxed text-muted-foreground sm:px-4"
      role="note"
      aria-label="首次使用引导"
    >
      <span className="min-w-0">选原图像文件夹和输出文件夹，核对清单后点「开始」。</span>
      <div className="ml-auto flex shrink-0 items-center gap-0.5">
        {onOpenHelp && (
          <Button size="xs" variant="ghost" className="h-6 rounded-[4px] px-1.5" onClick={onOpenHelp}>
            <HelpCircle className="size-3.5" />
            查看使用帮助
          </Button>
        )}
        <Button
          size="xs"
          variant="ghost"
          className="h-6 rounded-[4px] px-1.5"
          title="在资源管理器里打开当前输出根目录"
          onClick={() => {
            api.openOutputDir().catch((e) => toast.error(`打开输出文件夹失败：${friendlyError(e)}`))
          }}
        >
          <FolderOpen className="size-3.5" />
          打开输出文件夹
        </Button>
        <Button
          size="icon-xs"
          variant="ghost"
          className="ml-1"
          title="不再显示（之后可在「使用帮助」页查看）"
          aria-label="关闭首次使用引导"
          onClick={dismiss}
        >
          <X className="size-3.5" />
        </Button>
      </div>
    </div>
  )
}
