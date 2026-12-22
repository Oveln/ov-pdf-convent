import { useMemo, useState } from 'react'
import {
  ChevronDown,
  ChevronUp,
  FileText,
  FolderOpen,
  RefreshCw,
  Search,
} from 'lucide-react'
import { toast } from 'sonner'

import { stepFailed } from '@/lib/errors'
import { DenseTable, type DenseCol } from '@/components/dense/DenseTable'
import { EmptyHint } from '@/components/dense/EmptyHint'
import { ProgressCell } from '@/components/dense/ProgressCell'
import { StageCell } from '@/components/dense/StageCell'
import { StatusBadge } from '@/components/dense/StatusBadge'
import { ToolbarChips, type ChipItem } from '@/components/dense/ToolbarChips'
import { MoreMenu } from '@/components/shell/more-menu'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import type { TaskSummary } from '@/lib/types'

type FilterKey = 'all' | 'active' | 'done' | 'error'

/** 历史折叠：默认只显示最近 20 条已结束任务 */
const HISTORY_PAGE = 20
/** 输出摘要列每行最多铺几条，其余折叠为 +N */
const FILE_ROWS = 4

const TYPE_SHORT: Record<string, string> = {
  split_merge: '分件合并',
  direct_merge: '直接合并',
  image2pdf: '图像 → PDF',
  pdf2png: 'PDF → PNG',
  pdf2jpg: 'PDF → JPG',
  pdf2tiff: 'PDF → TIFF',
  tiff2png: 'TIFF → PNG',
  png2tiff: 'PNG → TIFF',
}

const COLS: DenseCol[] = [
  { key: 'sel', label: '', width: '36px' },
  { key: 'type', label: '类型', width: '170px' },
  { key: 'status', label: '状态', width: '88px' },
  { key: 'progress', label: '进度', width: '132px' },
  { key: 'files', label: '输出摘要' },
  { key: 'stage', label: '耗时分布', width: '140px' },
  { key: 'more', label: '', width: '44px', align: 'right' },
]

const isActive = (t: TaskSummary) => t.status === 'queued' || t.status === 'running'
const hasOutput = (t: TaskSummary) => t.files.some((f) => f.outputs.length > 0)

export interface TasksPageProps {
  tasks: TaskSummary[]
  /** 任务列表读取失败（App 轮询 /api/tasks 报错时置位）：显示重试，不冒充空队列 */
  loadError?: boolean
  onRetry?: () => void
  onPreview: (taskId: string) => void
  onPurged: (ids: string[]) => void
  onGoResults: (taskId: string) => void
}

/** 任务中心（设计 §5）：按批次一行；选中有产物任务时唯一主操作「打开本批输出」；
 *  停止 / 移除 / 打包 / 导出收进行内「更多」菜单；空态 0 操作按钮。 */
export function TasksPage({
  tasks,
  loadError,
  onRetry,
  onPreview,
  onPurged,
  onGoResults,
}: TasksPageProps) {
  const [filter, setFilter] = useState<FilterKey>('all')
  const [q, setQ] = useState('')
  const [showAll, setShowAll] = useState(false)
  /** 单选批次（点击行选中）；底部唯一主操作作用于它 */
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [stopId, setStopId] = useState<string | null>(null)
  const [removeId, setRemoveId] = useState<string | null>(null)
  const [purgeConfirm, setPurgeConfirm] = useState(false)
  const [purgeFiles, setPurgeFiles] = useState(false)
  const [busy, setBusy] = useState(false)

  const activeCount = useMemo(() => tasks.filter(isActive).length, [tasks])
  const finishedCount = tasks.length - activeCount
  const errorCount = useMemo(
    () => tasks.filter((t) => t.status === 'error').length,
    [tasks],
  )
  const totalPages = useMemo(() => tasks.reduce((s, t) => s + t.pages_total, 0), [tasks])

  // 失败筛选由状态派生：失败任务清零后「失败」chip 消失，回落到「全部」。
  // 渲染期派生，不用 effect 写 setFilter（避免 set-state-in-effect）。
  const effectiveFilter: FilterKey = filter === 'error' && errorCount === 0 ? 'all' : filter

  // 失败筛选由状态派生（errorCount>0 才出现，设计 §5）
  const filtered = useMemo(() => {
    const kw = q.trim().toLowerCase()
    return tasks.filter((t) => {
      if (effectiveFilter === 'active' && !isActive(t)) return false
      if (effectiveFilter === 'done' && isActive(t)) return false
      if (effectiveFilter === 'error' && t.status !== 'error') return false
      if (!kw) return true
      if (t.id.toLowerCase().includes(kw)) return true
      return t.files.some((f) => f.name.toLowerCase().includes(kw))
    })
  }, [tasks, effectiveFilter, q])

  const activeList = filtered.filter(isActive)
  const finishedList = filtered.filter((t) => !isActive(t))
  const shownFinished = showAll ? finishedList : finishedList.slice(0, HISTORY_PAGE)
  const rows = [...activeList, ...shownFinished]
  const hiddenCount = filtered.length - rows.length

  // 选中项仍存在时才有效（被移除/清理后自动落空）
  const selected = useMemo(
    () => (selectedId ? (tasks.find((t) => t.id === selectedId) ?? null) : null),
    [tasks, selectedId],
  )
  const selectedHasOutput = selected ? selected.status !== 'cancelled' && hasOutput(selected) : false

  const chips: ChipItem<FilterKey>[] = [
    { key: 'all', label: '全部', count: tasks.length },
    { key: 'active', label: '进行中', count: activeCount },
    { key: 'done', label: '已结束', count: finishedCount },
    ...(errorCount > 0 ? [{ key: 'error' as FilterKey, label: '失败', count: errorCount }] : []),
  ]


  /* ---------------- 行内动作（全部走确认对话框，不用双击确认，设计 §8） ---------------- */
  const stopTask = async (id: string) => {
    setStopId(null)
    toast.info('停止请求已提交：以服务端实际结束状态为准')
    try {
      await api.cancel(id)
    } catch (e) {
      toast.error(stepFailed(`任务 ${id}`, '停止', e))
    }
  }

  const removeTask = async (id: string) => {
    setRemoveId(null)
    try {
      await api.deleteTask(id, false)
      onPurged([id])
      if (selectedId === id) setSelectedId(null)
      toast.success('已从列表移除（输出文件保留）')
    } catch (e) {
      toast.error(stepFailed(`任务 ${id}`, '从列表移除', e))
    }
  }

  const openFolder = async (id: string) => {
    try {
      await api.openFolder(id)
    } catch {
      toast.error('没有打开输出文件夹：请确认输出目录仍存在（可能被移动或已清理）后重试。')
    }
  }

  const exportList = async (id: string) => {
    try {
      await api.exportTask(id)
      toast.success('已导出任务清单')
    } catch (e) {
      toast.error(stepFailed('任务清单', '导出', e))
    }
  }

  const downloadLog = async (id: string) => {
    try {
      const text = await api.taskLog(id)
      const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${id}.log`
      a.click()
      URL.revokeObjectURL(url)
      toast.success('已导出运行日志')
    } catch (e) {
      toast.error(stepFailed('运行日志', '导出', e))
    }
  }

  const doPurge = async () => {
    setBusy(true)
    try {
      const r = await api.purgeTasks(purgeFiles)
      onPurged(r.removed)
      setPurgeConfirm(false)
      setPurgeFiles(false)
      setSelectedId(null)
      toast.success(`已清理 ${r.count} 条已结束记录${purgeFiles ? '（含输出文件）' : ''}`)
    } catch (e) {
      toast.error(stepFailed('已结束的任务', '清理', e))
    } finally {
      setBusy(false)
    }
  }

  const stopTaskById = stopId ? (tasks.find((t) => t.id === stopId) ?? null) : null
  const removeTaskById = removeId ? (tasks.find((t) => t.id === removeId) ?? null) : null

  /** 空态 = 队列确实为空（读取失败时不冒充空队列，设计 §5） */
  const emptyQueue = !loadError && tasks.length === 0

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageToolbar
        title="任务中心"
        summary={
          loadError
            ? '任务列表读取失败'
            : emptyQueue
              ? '还没有任务'
              : `共 ${tasks.length} 条 · ${activeCount} 进行中${errorCount > 0 ? ` · ${errorCount} 失败` : ''}`
        }
        // 空态 0 操作按钮：筛选 / 搜索 / 清理全部隐藏（设计 §5）
        actions={
          !emptyQueue && !loadError ? (
            <div className="flex items-center gap-2">
              <ToolbarChips items={chips} value={effectiveFilter} onChange={setFilter} />
              <div className="relative shrink-0">
                <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-1.5 size-3 -translate-y-1/2" />
                <Input
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  placeholder="搜索任务 id / 文件名"
                  className="h-7 w-44 rounded-[3px] py-0 pl-6 text-[12px] md:text-[12px]"
                />
              </div>
              <Button
                size="xs"
                variant="outline"
                className="h-7"
                disabled={busy || finishedCount === 0}
                onClick={() => setPurgeConfirm(true)}
              >
                清理已结束({finishedCount})
              </Button>
            </div>
          ) : undefined
        }
      >
        {loadError && (
          <div className="flex items-center gap-2 text-[12px]">
            <span className="text-destructive">
              任务列表读取失败：后端可能没有响应。列表内容可能不是最新的。
            </span>
            <Button size="xs" variant="outline" className="h-6" onClick={onRetry}>
              <RefreshCw className="size-3" />
              重试
            </Button>
          </div>
        )}
      </PageToolbar>

      <DenseTable
        cols={COLS}
        className="wb-task-table"
        minWidth={1000}
        isEmpty={rows.length === 0}
        empty={
          loadError ? (
            <EmptyHint
              icon={RefreshCw}
              title="任务列表读取失败"
              hint="点上方「重试」再拉一次；确认后端正在运行。这里不显示空队列，避免误导。"
            />
          ) : (
            <EmptyHint
              icon={FileText}
              title={q.trim() || effectiveFilter !== 'all' ? '没有匹配的任务' : '队列为空'}
              hint={
                q.trim() || effectiveFilter !== 'all'
                  ? '换个关键词，或切回「全部」'
                  : '去「分件合并」或「通用转换」页提交任务，进度会实时出现在这里。'
              }
            />
          )
        }
      >
        {rows.map((t) => {
          const active = isActive(t)
          const outs = hasOutput(t)
          const archive = t.archive
          const shown = t.files.slice(0, FILE_ROWS)
          const rest = t.files.length - shown.length
          const isSelected = selectedId === t.id
          const failCount = t.files.filter((f) => f.status === 'error').length
          return (
            <tr
              key={t.id}
              data-task-id={t.id}
              data-state={isSelected ? 'selected' : t.status === 'error' ? 'error' : undefined}
              className={isSelected ? 'bg-primary/5' : undefined}
              onClick={(e) => {
                if ((e.target as HTMLElement).closest('button, a, details')) return
                setSelectedId(isSelected ? null : t.id)
              }}
              onDoubleClick={(e) => {
                if ((e.target as HTMLElement).closest('button, a, details')) return
                // 双击行 = 打开结果的等价快捷（仅已结束且有产物的批次）
                if (!active && outs) onPreview(t.id)
              }}
            >
              <td onClick={(e) => e.stopPropagation()}>
                <input
                  type="radio"
                  name="task-select"
                  aria-label={`选中批次 ${t.id}`}
                  className="accent-[var(--primary)]"
                  checked={isSelected}
                  onChange={() => setSelectedId(isSelected ? null : t.id)}
                />
              </td>
              <td title={t.id}>
                <div className="flex min-w-0 items-center gap-1">
                  <span className="min-w-0 truncate">{TYPE_SHORT[t.target] ?? t.target}</span>
                  {t.target === 'split_merge' && archive && (
                    <span
                      className="text-muted-foreground num shrink-0 text-[10px]"
                      title={`${archive.volumes} 卷 / ${archive.items} 件 / ${archive.pages} 页`}
                    >
                      {archive.volumes} 卷 / {archive.items} 件
                    </span>
                  )}
                </div>
              </td>
              <td>
                <StatusBadge status={t.status} />
                {failCount > 0 && (
                  <span className="text-destructive num ml-1 text-[10px]" title={`${failCount} 个文件失败`}>
                    {failCount}✗
                  </span>
                )}
              </td>
              <td>
                <ProgressCell done={t.pages_done} total={t.pages_total} status={t.status} />
              </td>
              <td
                style={{
                  height: 'auto',
                  minHeight: 28,
                  paddingTop: 3,
                  paddingBottom: 3,
                  verticalAlign: 'top',
                }}
              >
                <div className="flex flex-col gap-0.5">
                  {shown.map((f, fi) => (
                    <div key={`${f.name}:${fi}`} className="flex min-w-0 items-center gap-1.5">
                      <span className="min-w-0 truncate text-[11px]" title={f.name}>
                        {f.name}
                      </span>
                      {f.outputs.slice(0, 2).map((o) => (
                        <a
                          key={o}
                          href={api.fileUrl(t.id, o)}
                          download
                          className="text-primary flex max-w-[120px] shrink-0 items-center gap-0.5 text-[11px] hover:underline"
                          title={`下载 ${o}`}
                        >
                          <span className="min-w-0 truncate">{o}</span>
                        </a>
                      ))}
                      {f.outputs.length > 2 && (
                        <span className="text-muted-foreground shrink-0 text-[10px]">
                          +{f.outputs.length - 2}
                        </span>
                      )}
                    </div>
                  ))}
                  {rest > 0 && (
                    <span
                      className="text-muted-foreground text-[10px]"
                      title={`${rest} 个文件：\n${t.files.slice(FILE_ROWS).map((f) => f.name).join('\n')}`}
                    >
                      另有 {rest} 个文件…
                    </span>
                  )}
                  {t.files.length === 0 && <span className="text-muted-foreground text-[11px]">—</span>}
                  {(t.error || t.files.some((f) => f.error)) && (
                    <span
                      className="text-destructive truncate text-[11px]"
                      title={t.error || t.files.find((f) => f.error)?.error}
                    >
                      原因：{t.error || t.files.find((f) => f.error)?.error}
                    </span>
                  )}
                  {(() => {
                    // 第二行小字：后端给的「下一步建议」（可选），没有就不占位
                    const hint = t.hint || t.files.find((f) => f.error && f.hint)?.hint
                    if (!hint) return null
                    return (
                      <span className="text-muted-foreground truncate text-[10px]" title={hint}>
                        下一步：{hint}
                      </span>
                    )
                  })()}
                </div>
              </td>
              <td>
                <StageCell files={t.files} />
              </td>
              <td className="overflow-visible" onClick={(e) => e.stopPropagation()}>
                <MoreMenu
                  label=""
                  groups={[
                    {
                      title: '查看',
                      actions: [
                        {
                          label: '查看详情…',
                          onSelect: () => onGoResults(t.id),
                        },
                        {
                          label: '打开输出文件夹',
                          icon: FolderOpen,
                          onSelect: () => void openFolder(t.id),
                          disabled: !outs,
                          title: outs ? undefined : '还没有生成输出文件',
                        },
                      ],
                    },
                    {
                      title: '导出',
                      actions: [
                        {
                          label: '打包下载全部结果',
                          onSelect: () => {
                            // 走 <a download> 语义：这里用隐藏跳转
                            const a = document.createElement('a')
                            a.href = api.allUrl(t.id)
                            a.download = ''
                            a.click()
                          },
                          disabled: !outs || active,
                          title: active
                            ? '任务还在运行：打包只会包含已完成的件，等结束再打包'
                            : outs
                              ? undefined
                              : '还没有生成输出文件',
                        },
                        {
                          label: '导出清单（文件名 → 页数）',
                          onSelect: () => void exportList(t.id),
                          disabled: !(t.status === 'done' || t.status === 'error'),
                        },
                        {
                          label: '导出运行日志…',
                          onSelect: () => void downloadLog(t.id),
                          disabled: !(t.status === 'done' || t.status === 'error'),
                          title: '失败原因、每一步落盘记录都在日志里',
                        },
                      ],
                    },
                    {
                      title: '维护',
                      actions: [
                        ...(active
                          ? [
                              {
                                label: '停止本批…',
                                onSelect: () => setStopId(t.id),
                              },
                            ]
                          : []),
                        {
                          label: '从列表移除…',
                          onSelect: () => setRemoveId(t.id),
                          disabled: active,
                          title: active ? '任务运行中，先停止再移除' : '只删记录，不删输出文件',
                        },
                      ],
                    },
                  ]}
                />
              </td>
            </tr>
          )
        })}
      </DenseTable>

      {/* 底部：统计 + 选中批次唯一主操作（设计 §5） */}
      <div
        data-testid="task-list-footer"
        className="bg-card text-muted-foreground flex h-8 shrink-0 items-center gap-3 border-t px-2 text-[11px]"
      >
        <span>
          显示 <b className="num text-foreground">{rows.length}</b> / {filtered.length} 条
        </span>
        <span>
          进行中 <b className="num text-foreground">{activeCount}</b>
        </span>
        <span>
          已结束 <b className="num text-foreground">{finishedCount}</b>
        </span>
        <span>
          累计 <b className="num text-foreground">{totalPages}</b> 页
        </span>
        {hiddenCount > 0 && (
          <span className="text-muted-foreground/70">已折叠 {hiddenCount} 条较早记录</span>
        )}
        {finishedList.length > HISTORY_PAGE && (
          <Button
            size="xs"
            variant="ghost"
            className="h-5 px-1.5"
            onClick={() => setShowAll((v) => !v)}
          >
            {showAll ? (
              <>
                <ChevronUp className="size-3" />
                收起历史
              </>
            ) : (
              <>
                <ChevronDown className="size-3" />
                展开全部历史（{finishedList.length}）
              </>
            )}
          </Button>
        )}
        {selected && (
          <span className="ml-auto max-w-[320px] truncate" title={selected.id}>
            已选：<span className="num">{selected.id.slice(0, 12)}…</span>（
            {TYPE_SHORT[selected.target] ?? selected.target} ·{' '}
            {isActive(selected) ? '进行中' : selected.status === 'done' ? '已完成' : '失败/取消'}）
          </span>
        )}
        {selected && selectedHasOutput && (
          <Button size="xs" className="h-6" onClick={() => void openFolder(selected.id)}>
            <FolderOpen className="size-3.5" />
            打开本批输出
          </Button>
        )}
      </div>

      {/* 停止：确认对话框（与分件/转换页同语义，设计 §5） */}
      <ConfirmDialog
        open={!!stopId}
        title="停止本批任务？"
        message={
          stopTaskById
            ? `批次 ${stopTaskById.id}\n已生成文件保留；本批停止后不能续跑，重新开始会创建新批次。`
            : ''
        }
        confirmLabel="停止本批"
        destructive
        onConfirm={() => stopId && void stopTask(stopId)}
        onClose={() => setStopId(null)}
      />
      {/* 移除：只删记录不删文件 */}
      <ConfirmDialog
        open={!!removeId}
        title="从列表移除该批次？"
        message={
          removeTaskById
            ? `批次 ${removeTaskById.id}\n只删除本页记录，输出目录中的文件保留；结果页也将不再显示该批次。`
            : ''
        }
        confirmLabel="移除"
        destructive
        onConfirm={() => removeId && void removeTask(removeId)}
        onClose={() => setRemoveId(null)}
      />
      {/* 清理：默认只删记录；勾选删文件才带永久删除文案（设计 §5） */}
      <ConfirmDialog
        open={purgeConfirm}
        title="清理已结束记录？"
        message={`将清理 ${finishedCount} 条已结束记录（进行中 / 排队的保留）。${
          purgeFiles ? '\n勾选了「同时删除输出文件」：这些批次的输出文件将被永久删除。' : '\n输出目录中的文件保留。'
        }`}
        confirmLabel="确认清理"
        destructive
        onConfirm={() => void doPurge()}
        onClose={() => {
          setPurgeConfirm(false)
          setPurgeFiles(false)
        }}
      >
        {/* extra 内容区：勾选「同时删除输出文件」 */}
        <label className="flex items-center gap-2 text-[12.5px]">
          <input
            type="checkbox"
            checked={purgeFiles}
            onChange={(e) => setPurgeFiles(e.target.checked)}
            className="size-3.5 accent-[var(--primary)]"
          />
          同时删除输出文件（永久删除，不可恢复）
        </label>
      </ConfirmDialog>
    </div>
  )
}
