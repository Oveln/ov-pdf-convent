import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { ChevronRight, RotateCcw } from 'lucide-react'
import { toast } from 'sonner'

import { api } from '@/lib/api'
import { failureText } from '@/lib/errors'

import {
  PREF,
  readNumPref,
  readPref,
  writePref,
} from '@/components/dense/prefs'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { EnginePanel } from '@/components/engine/EnginePanel'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm'
import { Input } from '@/components/ui/input'
function applyTheme(dark: boolean): void {
  if (typeof document === 'undefined') return
  document.documentElement.classList.toggle('dark', dark)
}

// Electron 在恢复偏好后动态导入 App，本模块求值时应用已恢复的主题。
applyTheme(readPref(PREF.theme, 'light') === 'dark')

type SaveState = 'idle' | 'saving' | 'saved' | 'error'

/** 单项保存状态（设计 §6：失焦自动保存 + 每项保存状态，不靠 toast 确认一切） */
function SaveDot({ state, onRetry }: { state: SaveState; onRetry?: () => void }) {
  if (state === 'idle') return null
  if (state === 'saving') return <span className="text-muted-foreground text-[11px]">保存中…</span>
  if (state === 'error')
    return (
      <span className="text-destructive text-[11px]">
        保存失败{onRetry && (
          <>
            {' · '}
            <button className="underline" onClick={onRetry}>
              重试
            </button>
          </>
        )}
      </span>
    )
  return <span className="text-muted-foreground text-[11px]">已保存</span>
}

/** 默认值行：标签和说明在左，操作在右；窄窗口允许说明换行。 */
function Row({
  label,
  hint,
  error,
  children,
}: {
  label: string
  hint?: string
  error?: string | null
  children: ReactNode
}) {
  return <div className="wb-setting-row" data-setting-label={label} role="group" aria-label={label}>
    <div className="wb-setting-description"><span>{label}</span>{hint && <p>{hint}</p>}{error && <p className="text-destructive" role="alert">{error}</p>}</div>
    <div className="wb-setting-control">{children}</div>
  </div>
}

/** 可展开设置组（设计 §6 三组）；组摘要外显关键状态，展开才见到全部字段 */
function Group({
  title,
  summary,
  error,
  defaultOpen,
  children,
  testid,
}: {
  title: string
  summary?: ReactNode
  error?: boolean
  defaultOpen?: boolean
  children: ReactNode
  testid?: string
}) {
  return (
    <details data-testid={testid} open={defaultOpen} className="group border-b">
      <summary className="bg-secondary/60 flex h-7 cursor-pointer items-center border-y px-3 text-[12px] font-medium">
        <ChevronRight aria-hidden="true" className="text-muted-foreground mr-1 size-3.5 shrink-0 transition-transform group-open:rotate-90" />
        <span>{title}</span>
        {error && (
          <span className="ml-2 inline-flex items-center gap-1 text-destructive" role="status">
            <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
            保存失败
          </span>
        )}
        {summary && (
          <span className="text-muted-foreground ml-2 truncate text-[11px]" title={typeof summary === 'string' ? summary : undefined}>
            {summary}
          </span>
        )}
      </summary>
      <div className="py-1">{children}</div>
    </details>
  )
}

export interface SettingsPageProps {
  /** 预留：后续若需从设置页读取全局配置可在此扩展 */
  className?: string
  tasksRunning?: boolean
}

/**
 * 设置（设计 §6）：三组可展开，无常驻主按钮——「恢复输出默认值」在「日常默认值」组内，
 * 范围只有 DPI 300 / JPEG 质量 80，不动引擎、线程、主题、输出目录与已有作业。
 * 输出目录在「批量合并」和「通用转换」页的路径行里直接选并即时保存，不再放这里。
 */
export function SettingsPage({ tasksRunning = false }: SettingsPageProps) {
  const [dpi, setDpi] = useState(() => String(readNumPref(PREF.dpi, 300)))
  const [quality, setQuality] = useState(() => String(readNumPref(PREF.quality, 80)))
  const [dark, setDark] = useState(() => readPref(PREF.theme, 'light') === 'dark')
  // 并行线程数是服务端设置（config.json）。saved 记住「服务端已知值」：保存失败或
  // 输入非法时回退到它，避免界面显示一个看似已保存、其实没存进去的数字。
  // 读取未成功（含失败）一律显示「读取中」，不冒充默认值（设计 §6）。
  const [workers, setWorkers] = useState('4')
  const [savedWorkers, setSavedWorkers] = useState<string | null>(null)
  const [workersLoading, setWorkersLoading] = useState(true)
  const [workersLoadError, setWorkersLoadError] = useState(false)
  const [workersLoadAttempt, setWorkersLoadAttempt] = useState(0)
  const [engineSaveError, setEngineSaveError] = useState(false)
  const [restoreConfirm, setRestoreConfirm] = useState(false)
  // 每项保存状态（dpi / quality 写本地偏好，落盘即「已保存」；失败只会来自写入异常）
  const [dpiState, setDpiState] = useState<SaveState>('idle')
  const [qualityState, setQualityState] = useState<SaveState>('idle')
  const [workersState, setWorkersState] = useState<SaveState>('idle')
  // 行内错误说明（r2 审核 M4：越界/非法不静默改值，也不只用 toast）
  const [dpiError, setDpiError] = useState<string | null>(null)
  const [qualityError, setQualityError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    setWorkersLoading(true)
    setWorkersLoadError(false)
    api
      .getConfig()
      .then((c) => {
        if (!alive) return
        setWorkers(String(c.workers))
        setSavedWorkers(String(c.workers))
      })
      .catch((e) => {
        if (!alive) return
        setWorkersLoadError(true)
        toast.error(failureText(
          '并行线程数：读取没有完成，本次显示的是默认值。可在本页重试读取。',
          e,
        ))
      })
      .finally(() => {
        if (alive) setWorkersLoading(false)
      })
    return () => {
      alive = false
    }
  }, [workersLoadAttempt])

  const applyDpi = (raw: string) => {
    const n = Number(raw)
    if (!Number.isFinite(n) || n <= 0) {
      setDpi(String(readNumPref(PREF.dpi, 300)))
      setDpiState('error')
      setDpiError('请输入 72–600 之间的整数（当前值无效，已回退）')
      return
    }
    const clamped = Math.min(600, Math.max(72, Math.round(n)))
    if (clamped !== Math.round(n)) {
      // 越界不静默夹值（r2 审核 M4）：保留输入，行内说明 + 显式提示
      setDpi(String(Math.round(n)))
      setDpiState('error')
      setDpiError(`超出范围：DPI 需在 72–600 之间，当前输入 ${Math.round(n)}`)
      return
    }
    setDpi(String(clamped))
    setDpiError(null)
    try {
      writePref(PREF.dpi, String(clamped))
      setDpiState('saved')
    } catch {
      setDpiState('error')
      setDpiError('保存失败（写入本地偏好失败），可重试')
    }
  }

  const applyQuality = (raw: string) => {
    const n = Number(raw)
    if (!Number.isFinite(n) || n <= 0) {
      setQuality(String(readNumPref(PREF.quality, 80)))
      setQualityState('error')
      setQualityError('请输入 50–95 之间的整数（当前值无效，已回退）')
      return
    }
    const clamped = Math.min(95, Math.max(50, Math.round(n)))
    if (clamped !== Math.round(n)) {
      setQuality(String(Math.round(n)))
      setQualityState('error')
      setQualityError(`超出范围：质量需在 50–95 之间，当前输入 ${Math.round(n)}`)
      return
    }
    setQuality(String(clamped))
    setQualityError(null)
    try {
      writePref(PREF.quality, String(clamped))
      setQualityState('saved')
    } catch {
      setQualityState('error')
      setQualityError('保存失败（写入本地偏好失败），可重试')
    }
  }

  /**
   * 保存并行线程数（r2 审核 F7）：失败时不清空输入、不回滚到旧值——
   * 保留用户输入 + 行内错误（SaveDot 提供重试），重试用当前框里的值再提交。
   */
  const saveWorkers = (n: number) => {
    setWorkersState('saving')
    api
      .saveWorkers(n)
      .then((c) => {
        setWorkers(String(c.workers))
        setSavedWorkers(String(c.workers))
        setWorkersLoadError(false)
        setWorkersState('saved')
        toast.success(`并行线程数已设为 ${c.workers}（下一个任务生效）`)
      })
      .catch((e) => {
        setWorkersState('error')
        toast.error(failureText(
          '并行线程数：保存没有完成，输入已保留。请修改后失焦重试，或点「重试」。',
          e,
        ))
      })
  }

  /** 恢复输出默认值：只动 DPI / JPEG 质量；引擎、线程、主题、输出目录、已有作业不受影响 */
  const resetDefaults = () => {
    setRestoreConfirm(false)
    writePref(PREF.dpi, '300')
    writePref(PREF.quality, '80')
    setDpi('300')
    setQuality('80')
    setDpiState('saved')
    setQualityState('saved')
    toast.success('已恢复输出默认值：DPI 300 · JPEG 质量 80（其余设置未变）')
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageToolbar title="设置" summary="三组可展开：日常默认值 / 引擎与设备 / 性能与诊断" />

      <div className="wb-settings-scroll">
        {/* 组 1：日常默认值（设计 §6：DPI / JPEG 质量 / 主题；恢复输出默认值也在这里） */}
        <section className="wb-settings-block">
          <Group
            title="日常默认值"
            testid="daily-defaults"
            error={dpiState === 'error' || qualityState === 'error'}
            summary={`新建任务时使用 · DPI ${dpi} · 质量 ${quality}`}
          >
            <Row label="默认 DPI" hint="扫描件建议 300，识别更准、耗时也更长" error={dpiError}>
              <div className="flex items-center gap-2">
                <Input
                  type="number"
                  min={72}
                  max={600}
                  aria-label="默认 DPI"
                  value={dpi}
                  onChange={(e) => setDpi(e.target.value)}
                  onBlur={() => applyDpi(dpi)}
                  className="h-6 w-24 rounded-[3px] px-1.5 py-0 text-[12px] md:text-[12px]"
                />
                <SaveDot state={dpiState} />
              </div>
            </Row>

            <Row label="默认 JPEG 质量" hint="50–95，作用于全部页面模式（含黑白转灰度）；TIFF 输出的黑白页仍为 CCITT G4" error={qualityError}>
              <div className="flex items-center gap-2">
                <Input
                  type="number"
                  min={50}
                  max={95}
                  aria-label="默认 JPEG 质量"
                  value={quality}
                  onChange={(e) => setQuality(e.target.value)}
                  onBlur={() => applyQuality(quality)}
                  className="h-6 w-24 rounded-[3px] px-1.5 py-0 text-[12px] md:text-[12px]"
                />
                <SaveDot state={qualityState} />
              </div>
            </Row>

            <Row label="暗色主题" hint="立即生效，记录在本机桌面偏好">
              <input
                type="checkbox"
                aria-label="暗色主题"
                checked={dark}
                onChange={(e) => {
                  const on = e.target.checked
                  setDark(on)
                  writePref(PREF.theme, on ? 'dark' : 'light')
                  applyTheme(on)
                }}
                className="size-3.5 accent-[var(--primary)]"
              />
            </Row>

            <Row
              label="恢复输出默认值"
              hint="只恢复 DPI 300 与 JPEG 质量 80；不影响引擎、并行线程数、主题、输出目录与已有作业"
            >
              <Button
                size="xs"
                variant="outline"
                onClick={() => setRestoreConfirm(true)}
                disabled={dpi === '300' && quality === '80'}
                title={dpi === '300' && quality === '80' ? '已经是默认值' : undefined}
              >
                <RotateCcw className="size-3.5" />
                恢复输出默认值
              </Button>
            </Row>
          </Group>
        </section>

        {/* 组 2：引擎与设备（摘要外显运行状态；展开后见 EnginePanel：更改配置 / 管理运行库） */}
        <section className="wb-settings-block">
          <Group
            title="引擎与设备"
            testid="engine-settings"
            error={engineSaveError}
            summary={
              tasksRunning
                ? '有任务运行中：引擎改动在下一个空闲任务生效'
                : '当前空闲：改动立即对下一个任务生效'
            }
          >
            <EnginePanel tasksRunning={tasksRunning} onSaveErrorChange={setEngineSaveError} />
          </Group>
        </section>

        {/* 组 3：性能与诊断（读取未成功一律显示「读取中」，不冒充默认值） */}
        <section className="wb-settings-block">
          <Group
            title="性能与诊断"
            testid="advanced-settings"
            error={workersState === 'error'}
            summary={`并行线程数 ${
              workersLoading || !savedWorkers
                ? '读取中…'
                : workersLoadError
                  ? '读取中…（上次读取失败，可重试）'
                  : workers
            }`}
          >
            {workersLoadError && <div className="wb-engine-notice flex items-center gap-3" role="status">
              <span className="min-w-0 flex-1">并行线程数读取失败，重试后可继续设置。</span>
              <Button size="xs" variant="outline" aria-label="重试读取并行线程数" onClick={() => setWorkersLoadAttempt(value => value + 1)}>重试读取</Button>
            </div>}
            <Row
              label="并行线程数"
              hint="按件或文件并行；每线程独占一个引擎实例。增加线程会提高内存和显存需求，下一个空闲任务生效。"
            >
              <div className="flex items-center gap-2">
                <Input
                  type="number"
                  min={1}
                  max={16}
                  aria-label="并行线程数"
                  value={workers}
                  disabled={workersLoading || workersLoadError || tasksRunning}
                  onChange={(e) => setWorkers(e.target.value)}
                  onBlur={() => {
                    if (workersLoading || workersLoadError) return
                    const n = Math.round(Number(workers))
                    if (!Number.isFinite(n) || n < 1 || n > 16) {
                      setWorkers(savedWorkers ?? '') // 非法值不留在框里，回退到已知值
                      setWorkersState('error')
                      toast.error('并行线程数应在 1–16 之间：本次没有保存，已恢复原值。请填写这个范围内的整数后重试。')
                      return
                    }
                    if (String(n) === savedWorkers) return // 没变化不重复提交
                    saveWorkers(n)
                  }}
                  className="h-6 w-24 rounded-[3px] px-1.5 py-0 text-[12px] md:text-[12px]"
                />
                <SaveDot
                  state={workersState}
                  onRetry={() => {
                    const n = Math.round(Number(workers))
                    if (Number.isFinite(n) && n >= 1 && n <= 16) saveWorkers(n)
                  }}
                />
              </div>
            </Row>
          </Group>
        </section>
      </div>

      <div className="bg-card text-muted-foreground flex h-7 shrink-0 items-center border-t px-3 text-[11px]">
        输出目录在合并 / 转换页的路径行中设置。
      </div>

      <ConfirmDialog
        open={restoreConfirm}
        title="恢复输出默认值？"
        message={'将把默认 DPI 恢复为 300、默认 JPEG 质量恢复为 80。\n引擎、并行线程数、主题、输出目录与已有作业不受影响。'}
        confirmLabel="恢复"
        destructive
        onConfirm={resetDefaults}
        onClose={() => setRestoreConfirm(false)}
      />
    </div>
  )
}
