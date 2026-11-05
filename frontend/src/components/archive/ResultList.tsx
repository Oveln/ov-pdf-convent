import { FolderOpen, Eye } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { STATUS_LABELS } from '@/lib/types'
import type { TaskSummary } from '@/lib/types'
import { cn } from 'cn'

import { statusTone } from './format'

interface Props {
  task: TaskSummary | null
  onOpenResults: (taskId?: string) => void
}

/** 本次结果：任务下逐件的输出清单 */
export function ResultList({ task, onOpenResults }: Props) {
  const files = task?.files ?? []

  return (
    <div className="dt-wrap">
      <table className="dt">
        <colgroup>
          <col style={{ width: 44 }} />
          <col style={{ width: 220 }} />
          <col style={{ width: 64 }} />
          <col />
          <col style={{ width: 84 }} />
          <col style={{ width: 116 }} />
        </colgroup>
        <thead>
          <tr>
            <th className="num">#</th>
            <th>件</th>
            <th className="num">页数</th>
            <th>输出文件</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {files.length === 0 && (
            <tr>
              <td colSpan={6} className="text-muted-foreground text-center">
                还没有分件合并结果
              </td>
            </tr>
          )}
          {files.map((f, i) => (
            <tr key={`${f.name}-${i}`} data-state={f.status === 'error' ? 'error' : undefined}>
              <td className="text-muted-foreground num">{i + 1}</td>
              <td title={f.name} className="font-medium">
                {f.name}
              </td>
              <td className="num text-muted-foreground">
                {f.pages_done}/{f.pages}
              </td>
              <td
                title={f.outputs.length ? f.outputs.join('\n') : f.error || '—'}
                className={cn('text-muted-foreground', f.error && 'text-destructive')}
              >
                {f.error ? f.error : f.outputs.length ? f.outputs.join('、') : '—'}
              </td>
              <td className={statusTone(f.status)}>
                {STATUS_LABELS[f.status] ?? f.status}
              </td>
              <td>
                <div className="flex items-center gap-0.5">
                  <Button
                    size="icon-xs"
                    variant="ghost"
                    title="打开所在文件夹"
                    disabled={!task}
                    onClick={() => {
                      if (!task) return
                      api.openFolder(task.id).catch(() => toast.error('打开文件夹失败'))
                    }}
                  >
                    <FolderOpen className="size-4" />
                  </Button>
                  <Button
                    size="icon-xs"
                    variant="ghost"
                    title="在「结果」页预览"
                    disabled={!task || f.outputs.length === 0}
                    onClick={() => task && onOpenResults(task.id)}
                  >
                    <Eye className="size-4" />
                  </Button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
