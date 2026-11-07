import { useMemo, useState } from 'react'
import { ChevronDown, ChevronsRight, FileStack, FileText, FolderTree } from 'lucide-react'

import type { FileState, TaskSummary } from '@/lib/types'
import { TARGET_LABELS } from '@/lib/types'
import { cn } from 'cn'

import { statusTone } from './format'
import { volumeOf } from './model'

export interface TreeSelection {
  taskId: string
  file: string
}

interface Props {
  tasks: TaskSummary[]
  selected: TreeSelection | null
  onSelect: (taskId: string, file: string) => void
}

interface VolumeNode {
  volume: string
  files: FileState[]
}

interface TaskNode {
  task: TaskSummary
  volumes: VolumeNode[]
  count: number
}

/** 平铺 / 无法从档号拆出案卷时的二级分组名 */
const NO_VOLUME = '未分卷'

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

/**
 * 批次名：`11-06 06:31 · 分件合并 · 2 件`。
 * 12 位任务 id 不占显示位（只放 title），否则同一批任务在树里长得一模一样、也读不出时间。
 */
function batchLabel(task: TaskSummary, count: number): string {
  const target = TARGET_LABELS[task.target] ?? task.target
  const d = new Date((Number(task.created) || 0) * 1000)
  const stamp = Number.isFinite(d.getTime()) && task.created
    ? `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
    : '时间未知'
  return `${stamp} · ${target} · ${count} 件`
}

/** 结果树：批次（任务）→ 案卷（档号前缀）→ 文件（件的输出），默认全展开 */
export function FileTree({ tasks, selected, onSelect }: Props) {
  const nodes = useMemo<TaskNode[]>(() => {
    const out: TaskNode[] = []
    for (const task of tasks) {
      const files = task.files.filter((f) => f.outputs.length > 0)
      if (files.length === 0) continue
      const map = new Map<string, FileState[]>()
      for (const f of files) {
        const vol = volumeOf(f.name) || NO_VOLUME
        const list = map.get(vol)
        if (list) list.push(f)
        else map.set(vol, [f])
      }
      out.push({
        task,
        count: files.length,
        volumes: [...map].map(([volume, fs]) => ({ volume, files: fs })),
      })
    }
    return out
  }, [tasks])

  const [closedTasks, setClosedTasks] = useState<Set<string>>(new Set())
  const [closedVolumes, setClosedVolumes] = useState<Set<string>>(new Set())

  const toggle = (set: Set<string>, key: string) => {
    const next = new Set(set)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    return next
  }

  if (nodes.length === 0) {
    return (
      <div className="text-muted-foreground flex flex-1 items-center justify-center px-4 text-center text-[11px]">
        暂无输出文件：先跑一个分件合并或转换任务
      </div>
    )
  }

  return (
    <div className="min-h-0 flex-1 overflow-auto py-0.5">
      {nodes.map((node) => {
        const opened = !closedTasks.has(node.task.id)
        return (
          <div key={node.task.id}>
            <div
              className="hover:bg-accent/70 flex h-7 cursor-pointer items-center gap-1 px-1"
              onClick={() => setClosedTasks((prev) => toggle(prev, node.task.id))}
              title={`${node.task.id} · ${TARGET_LABELS[node.task.target] ?? node.task.target}`}
            >
              {opened ? (
                <ChevronDown className="size-4 shrink-0" />
              ) : (
                <ChevronsRight className="size-4 shrink-0" />
              )}
              <FileStack className={cn('size-4 shrink-0', statusTone(node.task.status))} />
              <span className="truncate font-medium">{batchLabel(node.task, node.count)}</span>
            </div>
            {opened &&
              node.volumes.map((vol) => {
                const vkey = `${node.task.id}/${vol.volume}`
                const vopened = !closedVolumes.has(vkey)
                return (
                  <div key={vkey}>
                    <div
                      className="hover:bg-accent/70 flex h-7 cursor-pointer items-center gap-1 pl-4"
                      onClick={() => setClosedVolumes((prev) => toggle(prev, vkey))}
                      title={vol.volume}
                    >
                      {vopened ? (
                        <ChevronDown className="size-4 shrink-0" />
                      ) : (
                        <ChevronsRight className="size-4 shrink-0" />
                      )}
                      <FolderTree className="text-muted-foreground size-4 shrink-0" />
                      <span className="truncate">{vol.volume}</span>
                      <span className="text-muted-foreground num ml-auto shrink-0 pr-1 text-[11px]">
                        {vol.files.length}
                      </span>
                    </div>
                    {vopened &&
                      vol.files.map((f) => {
                        const out = f.outputs[0]
                        const active = selected?.taskId === node.task.id && selected.file === out
                        return (
                          <div
                            key={`${node.task.id}/${f.name}`}
                            data-selected={active ? 'true' : undefined}
                            className={cn(
                              'hover:bg-accent/70 flex h-7 cursor-pointer items-center gap-1 pl-9',
                              active && 'bg-primary/10',
                            )}
                            onClick={() => onSelect(node.task.id, out)}
                            title={f.outputs.join('\n')}
                          >
                            <FileText className={cn('size-4 shrink-0', statusTone(f.status))} />
                            <span className="truncate">{f.name}</span>
                            <span className="text-muted-foreground num ml-auto shrink-0 pr-1 text-[11px]">
                              {f.pages} 页
                            </span>
                          </div>
                        )
                      })}
                  </div>
                )
              })}
          </div>
        )
      })}
    </div>
  )
}
