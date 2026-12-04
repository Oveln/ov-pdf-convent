import { useEffect, useMemo, useRef, useState } from 'react'
import { FolderOpen, FolderTree } from 'lucide-react'
import { toast } from 'sonner'

import { FileTree } from '@/components/archive/FileTree'
import type { TreeSelection } from '@/components/archive/FileTree'
import { EmptyHint } from '@/components/dense/EmptyHint'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import type { TaskSummary } from '@/lib/types'
import { PreviewPane } from '@/pages/PreviewPage'

/** 结果页：左树（批次 → 案卷 → 文件）+ 右预览（页面图 + 文本层框） */
export interface ResultsPageProps {
  tasks: TaskSummary[]
  focusTaskId?: string
}

export function ResultsPage({ tasks, focusTaskId }: ResultsPageProps) {
  const [sel, setSel] = useState<TreeSelection | null>(null)
  const [page, setPage] = useState(0)
  const applied = useRef<string | undefined>(undefined)

  const previewable = useMemo(
    () => tasks.filter((t) => t.files.some((f) => f.outputs.length > 0)),
    [tasks],
  )

  // 默认选中第一个可预览文件
  useEffect(() => {
    if (sel) return
    const t = previewable[0]
    const f = t?.files.find((x) => x.outputs.length > 0)
    if (t && f) {
      setSel({ taskId: t.id, file: f.outputs[0] })
      setPage(0)
    }
  }, [previewable, sel])

  // focusTaskId 变化 → 自动选中该批次第一个输出（同一 id 只处理一次）
  useEffect(() => {
    if (!focusTaskId || applied.current === focusTaskId) return
    const t = tasks.find((x) => x.id === focusTaskId)
    const f = t?.files.find((x) => x.outputs.length > 0)
    if (!t || !f) return
    applied.current = focusTaskId
    setSel({ taskId: t.id, file: f.outputs[0] })
    setPage(0)
  }, [focusTaskId, tasks])

  // 选中项被清理/文件消失 → 回到默认
  useEffect(() => {
    if (!sel) return
    const t = tasks.find((x) => x.id === sel.taskId)
    if (!t || !t.files.some((f) => f.outputs.includes(sel.file))) {
      applied.current = focusTaskId
      setSel(null)
      setPage(0)
    }
  }, [tasks, sel, focusTaskId])

  const pageCount = useMemo(() => {
    if (!sel) return 1
    const t = tasks.find((x) => x.id === sel.taskId)
    const f = t?.files.find((x) => x.outputs.includes(sel.file))
    return Math.max(1, f?.pages ?? 1)
  }, [sel, tasks])

  const select = (taskId: string, file: string) => {
    setSel({ taskId, file })
    setPage(0)
  }

  return (
    <div className="wb-results-page flex min-h-0 flex-1">
      <aside className="wb-result-tree flex shrink-0 flex-col border-r">
        <PageToolbar
          title="输出文件"
          summary={`${previewable.length} 批`}
          actions={
            <Button
              size="xs"
              variant="ghost"
              disabled={!sel}
              onClick={() => {
                if (!sel) return
                api.openFolder(sel.taskId).catch(() => toast.error('没有打开输出文件夹：请确认输出目录仍存在后重试。'))
              }}
            >
              <FolderOpen className="size-4" />
              打开
            </Button>
          }
        />
        <FileTree tasks={tasks} selected={sel} onSelect={select} />
      </aside>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {sel ? (
          <PreviewPane
            taskId={sel.taskId}
            file={sel.file}
            page={page}
            pageCount={pageCount}
            onPageChange={setPage}
            taskActive={tasks.find((t) => t.id === sel.taskId && (t.status === 'running' || t.status === 'queued')) !== undefined}
          />
        ) : previewable.length > 0 ? (
          <div className="text-muted-foreground flex flex-1 flex-col items-center justify-center gap-2">
            <FolderTree className="size-4 shrink-0" />
            <span className="text-[12px]">左侧选择一个输出文件进行预览</span>
            <span className="text-muted-foreground/70 text-[11px]">
              绿框 = 识别可靠；红框 = 建议人工复核（可对照 PDF 原文）
            </span>
          </div>
        ) : (
          <EmptyHint
            icon={FolderTree}
            title="还没有可预览的结果"
            hint="先在「分件合并」或「通用转换」页提交任务；完成后这里显示页面图与文本层，也能下载或打包。"
          />
        )}
      </div>
    </div>
  )
}
