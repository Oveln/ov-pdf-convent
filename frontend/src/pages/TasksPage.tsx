import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import {
  Ban,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  Eye,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  PackageOpen,
  Search,
  ScrollText,
  Trash,
  TriangleAlert,
  X,
} from 'lucide-react'
import { toast } from 'sonner'

import { errText } from '@/components/archive/format'
import { DenseTable, type DenseCol } from '@/components/dense/DenseTable'
import { EmptyHint } from '@/components/dense/EmptyHint'
import { ProgressCell } from '@/components/dense/ProgressCell'
import { StageCell } from '@/components/dense/StageCell'
import { StatusBadge } from '@/components/dense/StatusBadge'
import { ToolbarChips, type ChipItem } from '@/components/dense/ToolbarChips'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import type { TaskSummary } from '@/lib/types'

type FilterKey = 'all' | 'active' | 'done'

/** 历史折叠：默认只显示最近 20 条已结束任务 */
const HISTORY_PAGE = 20
/** 文件·输出列每行最多铺几条，其余折叠为 +N */
const FILE_ROWS = 4
/** 行内危险操作（取消/移除）的二次确认窗口：4 秒内再点一次才真的执行（与分件页「停止」同款） */
const ROW_CONFIRM_MS = 4000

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
  { key: 'idx', label: '#', width: '40px', align: 'right' },
  { key: 'type', label: '类型', width: '190px' },
  { key: 'status', label: '状态', width: '92px' },
  { key: 'progress', label: '进度', width: '132px' },
  { key: 'pages', label: '页', width: '56px', align: 'right' },
  { key: 'files', label: '文件 · 输出' },
  { key: 'stage', label: '耗时分布', width: '148px' },
  { key: 'ops', label: '操作', width: '140px', align: 'right' },
]

const isActive = (t: TaskSummary) => t.status === 'queued' || t.status === 'running'
const hasOutput = (t: TaskSummary) => t.files.some((f) => f.outputs.length > 0)

function IconBtn({
  title,
  onClick,
  disabled,
  variant = 'ghost',
  children,
}: {
  title: string
  onClick: () => void
  disabled?: boolean
  variant?: 'ghost' | 'destructive'
  children: ReactNode
}) {
  return (
    <Button
      size="xs"
      variant={variant}
      className="h-[22px] w-[22px] px-0"
      title={title}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </Button>
  )
}

export interface TasksPageProps {
  tasks: TaskSummary[]
  onPreview: (taskId: string) => void
  onPurged: (ids: string[]) => void
  onGoResults: (taskId: string) => void
}

/** 任务队列：密集表格 + 筛选 chips + 搜索 + 清理已结束（含历史折叠） */
export function TasksPage({ tasks, onPreview, onPurged, onGoResults }: TasksPageProps) {
  const [filter, setFilter] = useState<FilterKey>('all')
  const [q, setQ] = useState('')
  const [showAll, setShowAll] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [purgeFiles, setPurgeFiles] = useState(false)
  const [busy, setBusy] = useState(false)
  /** 行内二次确认（同一时刻只 arm 一处，后点的覆盖先点的）；4 秒无二次点击自动退出 */
  const [rowConfirm, setRowConfirm] = useState<{ kind: 'cancel' | 'remove'; id: string } | null>(null)
  const rowConfirmTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const activeCount = useMemo(() => tasks.filter(isActive).length, [tasks])
  const finishedCount = tasks.length - activeCount
  const totalPages = useMemo(() => tasks.reduce((s, t) => s + t.pages_total, 0), [tasks])

  const filtered = useMemo(() => {
    const kw = q.trim().toLowerCase()
    return tasks.filter((t) => {
      if (filter === 'active' && !isActive(t)) return false
      if (filter === 'done' && isActive(t)) return false
      if (!kw) return true
      if (t.id.toLowerCase().includes(kw)) return true
      return t.files.some((f) => f.name.toLowerCase().includes(kw))
    })
  }, [tasks, filter, q])

  const activeList = filtered.filter(isActive)
  const finishedList = filtered.filter((t) => !isActive(t))
  const shownFinished = showAll ? finishedList : finishedList.slice(0, HISTORY_PAGE)
  const rows = [...activeList, ...shownFinished]
  const hiddenCount = filtered.length - rows.length

  const chips: ChipItem<FilterKey>[] = [
    { key: 'all', label: '全部', count: tasks.length },
    { key: 'active', label: '进行中', count: activeCount },
    { key: 'done', label: '已结束', count: finishedCount },
  ]

  /** 第一次点 → 进入确认态（按钮变红、title 提示再点一次）；4 秒内再点同一行同一操作 → 返回 true 并退出确认态 */
  const hitRowConfirm = (kind: 'cancel' | 'remove', id: string): boolean => {
    if (rowConfirmTimer.current) {
      clearTimeout(rowConfirmTimer.current)
      rowConfirmTimer.current = null
    }
    if (rowConfirm?.kind === kind && rowConfirm.id === id) {
      setRowConfirm(null)
      return true
    }
    setRowConfirm({ kind, id })
    rowConfirmTimer.current = setTimeout(() => {
      rowConfirmTimer.current = null
      setRowConfirm(null)
    }, ROW_CONFIRM_MS)
    return false
  }

  // 卸载时清掉确认定时器，避免对已卸载组件 setState
  useEffect(
    () => () => {
      if (rowConfirmTimer.current) clearTimeout(rowConfirmTimer.current)
    },
    [],
  )

  const cancelTask = async (id: string) => {
    if (!hitRowConfirm('cancel', id)) return
    try {
      await api.cancel(id)
      toast.success('已请求停止：当前批次结束后停止，已产出文件保留（不可续跑）')
    } catch (e) {
      toast.error(`取消失败：${errText(e)}`)
    }
  }

  const removeTask = async (id: string) => {
    if (!hitRowConfirm('remove', id)) return
    try {
      await api.deleteTask(id, false)
      onPurged([id])
      toast.success('已从列表移除（输出文件保留）')
    } catch (e) {
      toast.error(`移除失败：${errText(e)}`)
    }
  }

  const openFolder = async (id: string) => {
    try {
      await api.openFolder(id)
    } catch {
      toast.error('打开输出文件夹失败')
    }
  }

  /** 导出任务清单（文件名 → 页数 → 状态），只给已结束的任务 */
  const exportList = async (id: string) => {
    try {
      await api.exportTask(id)
      toast.success('已导出任务清单')
    } catch (e) {
      toast.error(`导出失败：${errText(e)}`)
    }
  }

  /** 导出运行日志（排障用）：失败原因、每一步落盘记录都在里面 */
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
      toast.error(`导出日志失败：${errText(e)}`)
    }
  }

  const doPurge = async () => {
    setBusy(true)
    try {
      const r = await api.purgeTasks(purgeFiles)
      onPurged(r.removed)
      setConfirm(false)
      toast.success(`已清理 ${r.count} 条已结束记录${purgeFiles ? '（含输出文件）' : ''}`)
    } catch (e) {
      toast.error(`清理失败：${errText(e)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageToolbar
        title="任务队列"
        summary={`共 ${tasks.length} 条 · ${activeCount} 进行中`}
        actions={
          <Button
            size="xs"
            variant="outline"
            className="h-7"
            disabled={busy || finishedCount === 0}
            onClick={() => setConfirm((v) => !v)}
          >
            <Trash className="size-3.5" />
            清理已结束({finishedCount})
          </Button>
        }
      >
        <ToolbarChips items={chips} value={filter} onChange={setFilter} />
        <div className="relative shrink-0">
          <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-1.5 size-3 -translate-y-1/2" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜索任务 id / 文件名"
            className="h-7 w-48 rounded-[3px] py-0 pl-6 text-[12px] md:text-[12px]"
          />
        </div>
      </PageToolbar>

      {confirm && (
        <div className="flex h-8 shrink-0 items-center gap-2 border-b bg-amber-500/10 px-2 text-[11px]">
          <TriangleAlert className="size-3.5 shrink-0 text-amber-600" />
          <span>
            将清理 <b className="num">{finishedCount}</b> 条已结束记录（进行中/排队的保留）
          </span>
          <label className="flex shrink-0 items-center gap-1 whitespace-nowrap">
            <input
              type="checkbox"
              checked={purgeFiles}
              onChange={(e) => setPurgeFiles(e.target.checked)}
              className="size-3 accent-[var(--primary)]"
            />
            同时删除输出文件
          </label>
          <div className="ml-auto flex shrink-0 items-center gap-1">
            <Button size="xs" variant="destructive" className="h-6" disabled={busy} onClick={doPurge}>
              <Check className="size-3.5" />
              确认清理
            </Button>
            <Button size="xs" variant="ghost" className="h-6" onClick={() => setConfirm(false)}>
              <X className="size-3.5" />
              取消
            </Button>
          </div>
        </div>
      )}

      <DenseTable
        cols={COLS}
        className="wb-task-table"
        minWidth={1100}
        isEmpty={rows.length === 0}
        empty={
          <EmptyHint
            icon={FileText}
            title={q.trim() || filter !== 'all' ? '没有匹配的任务' : '队列为空'}
            hint={
              q.trim() || filter !== 'all'
                ? '换个关键词，或切回「全部」'
                : '去「分件合并」或「通用转换」页提交任务，进度会实时出现在这里；失败原因显示在行内，可点右侧「导出运行日志」'
            }
          />
        }
      >
        {rows.map((t, i) => {
          const active = isActive(t)
          const outs = hasOutput(t)
          const archive = t.archive
          const shown = t.files.slice(0, FILE_ROWS)
          const rest = t.files.length - shown.length
          const confirmingCancel = rowConfirm?.kind === 'cancel' && rowConfirm.id === t.id
          const confirmingRemove = rowConfirm?.kind === 'remove' && rowConfirm.id === t.id
          return (
            <tr
              key={t.id}
              data-task-id={t.id}
              data-state={t.status === 'error' ? 'error' : undefined}
              onDoubleClick={(e) => {
                if ((e.target as HTMLElement).closest('button, a')) return
                if (outs) onGoResults(t.id)
              }}
            >
              <td className="num text-muted-foreground text-right" title={`${t.id} · 双击打开结果`}>
                {i + 1}
              </td>
              <td>
                <div className="flex min-w-0 items-center gap-1">
                  <span className="min-w-0 truncate">{TYPE_SHORT[t.target] ?? t.target}</span>
                  {t.target === 'split_merge' && archive && (
                    <span
                      className="text-muted-foreground num shrink-0 text-[10px]"
                      title={`${archive.volumes} 卷 / ${archive.items} 件 / ${archive.pages} 页`}
                    >
                      {archive.volumes} 卷 / {archive.items} 件 / {archive.pages} 页
                    </span>
                  )}
                </div>
              </td>
              <td>
                <StatusBadge status={t.status} />
              </td>
              <td>
                <ProgressCell done={t.pages_done} total={t.pages_total} status={t.status} />
              </td>
              <td className="num text-right">{t.pages_total || '—'}</td>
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
                      <FileText className="text-muted-foreground size-3 shrink-0" />
                      <span className="min-w-0 truncate text-[11px]" title={f.name}>
                        {f.name}
                      </span>
                      {f.outputs.slice(0, 3).map((o) => (
                        <a
                          key={o}
                          href={api.fileUrl(t.id, o)}
                          download
                          className="text-primary flex max-w-[130px] shrink-0 items-center gap-0.5 text-[11px] hover:underline"
                          title={`下载 ${o}`}
                        >
                          <Download className="size-3 shrink-0" />
                          <span className="min-w-0 truncate">{o}</span>
                        </a>
                      ))}
                      {f.outputs.length > 3 && (
                        <span className="text-muted-foreground shrink-0 text-[10px]">+{f.outputs.length - 3}</span>
                      )}
                      {f.error && (
                        <span className="text-destructive truncate text-[11px]" title={f.error}>
                          原因：{f.error}
                        </span>
                      )}
                    </div>
                  ))}
                  {rest > 0 && (
                    <span className="text-muted-foreground text-[10px]" title={t.files.map((f) => f.name).join('\n')}>
                      另有 {rest} 个文件…
                    </span>
                  )}
                  {t.files.length === 0 && <span className="text-muted-foreground text-[11px]">—</span>}
                  {t.error && (
                    <span className="text-destructive truncate text-[11px]" title={t.error}>
                      原因：{t.error}
                    </span>
                  )}
                </div>
              </td>
              <td>
                <StageCell files={t.files} />
              </td>
              <td>
                <div className="flex items-center justify-end gap-0.5">
                  {active && (
                    <IconBtn
                      title={
                        confirmingCancel
                          ? '再点一次确认取消：当前批次结束后停止，已产出文件保留（不可续跑）'
                          : '取消任务：当前批次结束后停止，已产出文件保留（不可续跑），需二次确认'
                      }
                      variant={confirmingCancel ? 'destructive' : 'ghost'}
                      onClick={() => cancelTask(t.id)}
                    >
                      <Ban className="size-3.5" />
                    </IconBtn>
                  )}
                  {outs && (
                    <IconBtn title="预览结果" onClick={() => onPreview(t.id)}>
                      <Eye className="size-3.5" />
                    </IconBtn>
                  )}
                  {outs && (
                    <IconBtn title="打开输出文件夹" onClick={() => openFolder(t.id)}>
                      <FolderOpen className="size-3.5" />
                    </IconBtn>
                  )}
                  {outs &&
                    (active ? (
                      <IconBtn
                        title="任务还在运行：打包只会包含已完成的件，等结束再打包"
                        disabled
                        onClick={() => {}}
                      >
                        <PackageOpen className="size-3.5" />
                      </IconBtn>
                    ) : (
                      <a href={api.allUrl(t.id)} download title="打包下载全部结果">
                        <Button size="xs" variant="ghost" className="h-[22px] w-[22px] px-0">
                          <PackageOpen className="size-3.5" />
                        </Button>
                      </a>
                    ))}
                  {(t.status === 'done' || t.status === 'error') && (
                    <IconBtn title="导出清单（文件名 → 页数）" onClick={() => exportList(t.id)}>
                      <FileSpreadsheet className="size-3.5" />
                    </IconBtn>
                  )}
                  {(t.status === 'done' || t.status === 'error') && (
                    <IconBtn title="导出运行日志（排障用：失败原因在最后几行）" onClick={() => downloadLog(t.id)}>
                      <ScrollText className="size-3.5" />
                    </IconBtn>
                  )}
                  {!active && (
                    <IconBtn
                      title={
                        confirmingRemove
                          ? '再点一次确认移除：输出文件保留，结果页也将不再显示该批次'
                          : '从列表移除（不删输出文件，结果页也将不再显示该批次），需二次确认'
                      }
                      variant={confirmingRemove ? 'destructive' : 'ghost'}
                      onClick={() => removeTask(t.id)}
                    >
                      <Trash className="size-3.5" />
                    </IconBtn>
                  )}
                </div>
              </td>
            </tr>
          )
        })}
      </DenseTable>

      <div data-testid="task-list-footer" className="bg-card text-muted-foreground flex h-7 shrink-0 items-center gap-3 border-t px-2 text-[11px]">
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
            className="ml-auto h-5 px-1.5"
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
      </div>
    </div>
  )
}
