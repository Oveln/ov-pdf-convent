import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Toaster } from '@/components/ui/sonner'
import { AppShell } from '@/components/shell/AppShell'
import { TaskCenterTabs } from '@/components/shell/TaskCenterTabs'
import type { NavKey } from '@/components/shell/nav'
import { api } from '@/lib/api'
import { stepFailed } from '@/lib/errors'
import type { FileUpdateEvent, MetricsSnap, SystemInfo, TaskSummary } from '@/lib/types'
import { ConvertPage } from '@/pages/ConvertPage'
import { HelpPage } from '@/pages/HelpPage'
import { ResultsPage } from '@/pages/ResultsPage'
import { SettingsPage } from '@/pages/SettingsPage'
import { SplitPage } from '@/pages/SplitPage'
import { TasksPage } from '@/pages/TasksPage'

const NAV_TITLE: Record<NavKey, string> = {
  split: '分件合并',
  convert: '通用转换',
  tasks: '任务中心',
  results: '任务中心',
  settings: '设置',
  help: '使用帮助',
}

const NAV_KEYS: NavKey[] = ['split', 'convert', 'tasks', 'results', 'settings', 'help']

/** 支持 ?nav=tasks 深链（外部跳转/排障用）；不把当前页写回地址栏，避免下次启动停在上次那一页 */
function navFromUrl(): NavKey {
  const q = new URLSearchParams(location.search).get('nav')
  return (NAV_KEYS as string[]).includes(q ?? '') ? (q as NavKey) : 'split'
}

export default function App() {
  const [nav, setNav] = useState<NavKey>(navFromUrl)

  const go = (k: NavKey) => setNav(k)
  const [metrics, setMetrics] = useState<MetricsSnap | null>(null)
  const [sys, setSys] = useState<SystemInfo | null>(null)
  const [tasks, setTasks] = useState<TaskSummary[]>([])
  /** 任务列表读取失败（/api/tasks 报错）：任务中心显示重试，不冒充空队列 */
  const [tasksError, setTasksError] = useState(false)
  const [focusTask, setFocusTask] = useState<string | undefined>(undefined)
  const [outDir, setOutDir] = useState('')
  const [wsOk, setWsOk] = useState(false)
  const tasksRef = useRef<TaskSummary[]>([])
  // 已清理的任务 id：拦住清理瞬间在途的轮询/WS 帧，避免行又冒回来
  const purgedRef = useRef<Set<string>>(new Set())

  useEffect(() => {
    tasksRef.current = tasks
  }, [tasks])

  const onPurged = (ids: string[]) => {
    for (const id of ids) purgedRef.current.add(id)
    if (ids.length === 0) return
    setTasks((p) => p.filter((t) => !purgedRef.current.has(t.id)))
  }

  const goResults = (id?: string) => {
    setFocusTask(id)
    go('results')
  }

  // 初始快照 + 兜底轮询
  const refreshTasks = useCallback(() => {
    api
      .tasks()
      .then((list) => {
        const live = new Set(list.map((t) => t.id))
        for (const id of [...purgedRef.current]) {
          if (!live.has(id)) purgedRef.current.delete(id)
        }
        setTasks(list.filter((t) => !purgedRef.current.has(t.id)))
        setTasksError(false)
      })
      .catch(() => setTasksError(true))
  }, [])

  useEffect(() => {
    const refresh = () => {
      refreshTasks()
      api.metrics().then(setMetrics).catch(() => {})
      api.system().then(setSys).catch(() => {})
      api
        .getConfig()
        .then((c) => setOutDir(c.output_dir))
        .catch(() => {})
    }
    refresh()
    const timer = setInterval(refresh, 10000)
    return () => clearInterval(timer)
  }, [refreshTasks])

  // WebSocket 实时事件
  useEffect(() => {
    let closed = false
    let ws: WebSocket | null = null
    let retry: ReturnType<typeof setTimeout> | null = null

    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws`)
      ws.onopen = () => setWsOk(true)
      ws.onmessage = (e) => {
        try {
          const msg = JSON.parse(e.data)
          if (msg.type === 'metrics_tick') {
            setMetrics(msg.data)
          } else if (msg.type === 'task_update') {
            const d = msg.data as TaskSummary
            if (purgedRef.current.has(d.id)) return
            const prev = tasksRef.current.find((t) => t.id === d.id)
            setTasks((p) => {
              const i = p.findIndex((t) => t.id === d.id)
              if (i >= 0) {
                const c = [...p]
                c[i] = d
                return c
              }
              return [d, ...p]
            })
            if (prev && prev.status !== 'done' && d.status === 'done') {
              const stat = d.archive
              toast.success(
                stat
                  ? `分件合并完成：${stat.items} 件 / ${stat.volumes} 卷 / ${stat.pages} 页，已保存到输出文件夹`
                  : `转换完成：共 ${d.pages_done} 页，已保存到输出文件夹`,
                {
                  action: {
                    label: '打开文件夹',
                    onClick: () => {
                      api.openFolder(d.id).catch(() => {})
                    },
                  },
                  duration: 8000,
                },
              )
            } else if (prev && prev.status !== 'error' && d.status === 'error') {
              const reason = (d.error || '').trim()
              toast.error(`任务 ${d.id}：${reason || '处理没有完成，没有生成任何输出。'}`, {
                description: d.hint || '按上面的原因修正后重新提交；完整日志可在任务队列导出。',
                action: { label: '查看任务队列', onClick: () => setNav('tasks') },
                duration: 12000,
              })
            }
          } else if (msg.type === 'scan_progress') {
            // 扫描后台补页（defer_pages）：转发给当前挂载的 SplitPage，
            // 它按 folder 过滤后增量回填页数并重算分件表（监听 ov-scan-progress）
            window.dispatchEvent(new CustomEvent('ov-scan-progress', { detail: msg.data }))
          } else if (msg.type === 'file_update') {
            // 批量任务逐件增量：只更新这一行 + 重算进度合计，不重建全量 summary
            const d = msg.data as FileUpdateEvent
            if (purgedRef.current.has(d.task_id)) return
            setTasks((p) =>
              p.map((t) => {
                if (t.id !== d.task_id) return t
                const files = t.files.map((f) =>
                  f.name === d.name
                    ? {
                        ...f,
                        status: d.status,
                        pages: d.pages,
                        pages_done: d.pages_done,
                        outputs: d.outputs,
                        stage_ms: d.stage_ms,
                        error: d.error,
                        hint: d.hint,
                      }
                    : f,
                )
                return {
                  ...t,
                  files,
                  pages_done: files.reduce((s, f) => s + f.pages_done, 0),
                }
              }),
            )
          }
        } catch {
          /* 忽略坏帧 */
        }
      }
      ws.onclose = () => {
        setWsOk(false)
        if (!closed) retry = setTimeout(connect, 2000)
      }
      ws.onerror = () => ws?.close()
    }
    connect()
    return () => {
      closed = true
      if (retry) clearTimeout(retry)
      ws?.close()
    }
  }, [])

  const running = tasks.filter((t) => t.status === 'running' || t.status === 'queued').length

  /** 版本展示：后端 /api/system 的 app_version；字段缺失（老版本/接口异常）显示「开发版」 */
  const version = (sys?.app_version ?? '').trim()
  const versionLabel = version || '开发版'
  const channel = (sys?.build_channel ?? '').trim()
  const versionTitle = [
    version ? `版本 ${version}${channel && channel !== 'stable' ? `（${channel}）` : ''}` : '源码运行（开发版）',
    sys?.frozen ? '打包版' : '源码运行',
    '更新方式：本软件离线运行，不联网检查更新。安装版运行新版安装包覆盖安装即可（保留设置与输出）；绿色版退出后解压新包覆盖旧目录。',
  ].join('；')

  const openOutput = async () => {
    try {
      await api.openOutputDir()
    } catch (e) {
      toast.error(stepFailed('输出文件夹', '打开', e))
    }
  }

  return (
    <>
      <AppShell
        nav={nav}
        onNav={go}
        product={
          <div className="wb-brand-text"><strong>OV 双层 PDF</strong><small>档案数字化工作台</small></div>
        }
        title={NAV_TITLE[nav]}
        topRight={
          <>
            <span
              className={`inline-flex items-center gap-1 text-[11px] ${wsOk ? 'text-emerald-600' : 'text-destructive'}`}
              title={wsOk ? '实时连接正常' : '实时连接断开，正在重连'}
            >
              <span
                className={`inline-block h-1.5 w-1.5 rounded-full ${wsOk ? 'bg-emerald-500' : 'bg-destructive'}`}
              />
              {wsOk ? '已连接' : '离线'}
            </span>
            <span className="text-border">|</span>
            <span className="text-muted-foreground text-[11px]">
              引擎 {metrics?.engine && metrics.engine !== '-' ? metrics.engine : '待初始化'}
            </span>
            <span className="text-border">|</span>
            <span className="text-muted-foreground text-[11px]">
              队列 <b className="num text-foreground">{running}</b>
            </span>
          </>
        }
        statusLeft={
          <>
            <span className="kv">
              <span className="kv-k">吞吐</span>
              <span className="kv-v">{metrics?.pages_per_sec ?? '—'}</span>
              <span className="kv-k">页/s</span>
            </span>
            <span className="kv">
              <span className="kv-k">CPU</span>
              <span className="kv-v">{metrics ? `${metrics.cpu_percent}%` : '—'}</span>
            </span>
            <span className="kv">
              <span className="kv-k">累计</span>
              <span className="kv-v">{metrics?.total_pages ?? '—'}</span>
              <span className="kv-k">页</span>
            </span>
          </>
        }
        statusRight={
          <>
            <span className="text-muted-foreground shrink-0 cursor-help" title={versionTitle}>
              版本 <b className="text-foreground font-medium">{versionLabel}</b>
            </span>
            <span className="text-border">|</span>
            <span className="max-w-[42vw] truncate" title={outDir}>
              输出：{outDir || '读取中…'}
            </span>
            <Button size="xs" variant="ghost" className="h-5 px-1.5" onClick={openOutput}>
              打开
            </Button>
          </>
        }
      >
        {(nav === 'tasks' || nav === 'results') && <TaskCenterTabs value={nav} onChange={go} />}
        <div className="wb-page-surface" {...((nav === 'tasks' || nav === 'results') ? { role: 'tabpanel', id: 'task-center-panel', 'aria-labelledby': 'task-view-' + nav } : {})}>
        {nav === 'split' && (
          <SplitPage
            tasks={tasks}
            outputDir={outDir}
            onOutputDirChange={setOutDir}
            onSubmitted={() => go('tasks')}
            onOpenResults={goResults}
            onOpenHelp={() => go('help')}
          />
        )}
        {nav === 'convert' && (
          <ConvertPage
            tasks={tasks}
            outputDir={outDir}
            onOutputDirChange={setOutDir}
            onSubmitted={() => go('tasks')}
            onOpenResults={goResults}
            onOpenHelp={() => go('help')}
          />
        )}
        {nav === 'tasks' && (
          <TasksPage
            tasks={tasks}
            loadError={tasksError}
            onRetry={refreshTasks}
            onPreview={goResults}
            onPurged={onPurged}
            onGoResults={goResults}
          />
        )}
        {nav === 'results' && <ResultsPage tasks={tasks} focusTaskId={focusTask} />}
        {nav === 'settings' && <SettingsPage tasksRunning={running > 0} />}
        {nav === 'help' && (
          <HelpPage
            appVersion={version}
            buildChannel={channel}
            frozen={!!sys?.frozen}
            onOpenOutput={openOutput}
          />
        )}
        </div>
      </AppShell>
      {/* 右下角：toast 放上面（top-center）会盖住路径输入框与工具条 */}
      <Toaster richColors position="bottom-right" />
    </>
  )
}
