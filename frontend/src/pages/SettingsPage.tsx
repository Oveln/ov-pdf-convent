import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { ChevronRight, RotateCcw } from 'lucide-react'
import { toast } from 'sonner'

import { api } from '@/lib/api'

import {
  NAME_PATTERN_DEFAULT,
  PREF,
  readBoolPref,
  readNamePatternPref,
  readNumPref,
  readPref,
  writeBoolPref,
  writePref,
} from '@/components/dense/prefs'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { EnginePanel } from '@/components/engine/EnginePanel'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

const LAYOUT_ITEMS = [
  { value: 'by_volume', label: '按案卷分目录（out/档号/文件.pdf）' },
  { value: 'flat', label: '平铺到输出目录（out/文件.pdf）' },
]

function applyTheme(dark: boolean): void {
  if (typeof document === 'undefined') return
  document.documentElement.classList.toggle('dark', dark)
}

// Electron 在恢复偏好后动态导入 App，本模块求值时应用已恢复的主题。
applyTheme(readPref(PREF.theme, 'light') === 'dark')

/** 默认值行：标签和说明在左，操作在右；窄窗口允许说明换行。 */
function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <div className="wb-setting-row" data-setting-label={label} role="group" aria-label={label}>
    <div className="wb-setting-description"><span>{label}</span>{hint && <p>{hint}</p>}</div>
    <div className="wb-setting-control">{children}</div>
  </div>
}

export interface SettingsPageProps {
  /** 预留：后续若需从设置页读取全局配置可在此扩展 */
  className?: string
  tasksRunning?: boolean
}

/**
 * 设置：只放默认参数（DPI / 质量 / 命名模板 / 布局 / 每卷合并 / 主题）。
 * 输出目录在「批量合并」和「通用转换」页的路径行里直接选并即时保存，不再放这里。
 */
export function SettingsPage({ tasksRunning = false }: SettingsPageProps) {
  const [dpi, setDpi] = useState(() => String(readNumPref(PREF.dpi, 300)))
  const [quality, setQuality] = useState(() => String(readNumPref(PREF.quality, 80)))
  const [pattern, setPattern] = useState(() => readNamePatternPref())
  const [layout, setLayout] = useState(() => readPref(PREF.layout, 'by_volume'))
  const [mergeVolume, setMergeVolume] = useState(() => readBoolPref(PREF.mergeVolume, false))
  const [dark, setDark] = useState(() => readPref(PREF.theme, 'light') === 'dark')
  // 并行线程数是服务端设置（config.json），随引擎面板一起从 /api/config 读。
  // saved 记住「服务端已知值」：保存失败或输入非法时回退到它，避免界面显示
  // 一个看似已保存、其实没存进去的数字。
  const [workers, setWorkers] = useState('4')
  const [savedWorkers, setSavedWorkers] = useState('4')
  const [workersLoading, setWorkersLoading] = useState(true)
  const [workersLoadError, setWorkersLoadError] = useState(false)
  const [workersLoadAttempt, setWorkersLoadAttempt] = useState(0)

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
        toast.error(`读取并行线程数失败：${e instanceof Error ? e.message : '未知错误'}（可在本页重试读取）`)
      })
      .finally(() => {
        if (alive) setWorkersLoading(false)
      })
    return () => {
      alive = false
    }
  }, [workersLoadAttempt])

  const resetDefaults = () => {
    writePref(PREF.dpi, '300')
    writePref(PREF.quality, '80')
    writePref(PREF.namePattern, NAME_PATTERN_DEFAULT)
    writePref(PREF.layout, 'by_volume')
    writeBoolPref(PREF.mergeVolume, false)
    setDpi('300')
    setQuality('80')
    setPattern(NAME_PATTERN_DEFAULT)
    setLayout('by_volume')
    setMergeVolume(false)
    toast.success('默认值已恢复')
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageToolbar
        title="设置"
        summary="为新任务设置默认值，修改后自动保存"
        actions={
          <Button size="xs" variant="ghost" className="h-7" onClick={resetDefaults}>
            <RotateCcw className="size-3.5" />
            恢复默认
          </Button>
        }
      />

      <div className="wb-settings-scroll">
        <section className="wb-settings-block"><div className="wb-block-heading"><h2>输出默认值</h2><p>新建任务时使用，当前任务的选项仍可单独调整。</p></div>
        <Row label="默认 DPI" hint="扫描件建议 300，识别更准、耗时也更长">
          <Input
            type="number"
            min={72}
            max={600}
            aria-label="默认 DPI"
            value={dpi}
            onChange={(e) => setDpi(e.target.value)}
            onBlur={() => {
              // 越界钳到合法区间再保存（不拦的话要到提交任务时才报 400，离根因太远）；
              // 非法输入（空/非数字）恢复为已保存值，避免界面与实际生效值不一致
              const n = Number(dpi)
              if (Number.isFinite(n) && n > 0) {
                const clamped = Math.min(600, Math.max(72, Math.round(n)))
                setDpi(String(clamped))
                if (clamped !== Math.round(n)) toast.info('DPI 已按 72–600 的范围调整为 ' + clamped)
                writePref(PREF.dpi, String(clamped))
              } else {
                setDpi(String(readNumPref(PREF.dpi, 300)))
              }
            }}
            className="h-6 w-24 rounded-[3px] px-1.5 py-0 text-[12px] md:text-[12px]"
          />
        </Row>

        <Row label="默认 JPEG 质量" hint="50–95，仅彩色/灰度页生效，黑白页自动无损">
          <Input
            type="number"
            min={50}
            max={95}
            aria-label="默认 JPEG 质量"
            value={quality}
            onChange={(e) => setQuality(e.target.value)}
            onBlur={() => {
              const n = Number(quality)
              if (Number.isFinite(n) && n > 0) {
                const clamped = Math.min(95, Math.max(50, Math.round(n)))
                setQuality(String(clamped))
                if (clamped !== Math.round(n)) toast.info('质量已按 50–95 的范围调整为 ' + clamped)
                writePref(PREF.quality, String(clamped))
              } else {
                setQuality(String(readNumPref(PREF.quality, 80)))
              }
            }}
            className="h-6 w-24 rounded-[3px] px-1.5 py-0 text-[12px] md:text-[12px]"
          />
        </Row>

        </section>
        <section className="wb-settings-block"><div className="wb-block-heading"><h2>文件组织</h2><p>分件合并时的命名和目录规则。</p></div>
        <Row label="默认命名模板" hint="可用占位：{idx} {volume_no} {file_no} {title} {extra}">
          <Input
            aria-label="默认命名模板"
            value={pattern}
            onChange={(e) => {
              setPattern(e.target.value)
              writePref(PREF.namePattern, e.target.value)
            }}
            placeholder="{title}"
            className="h-6 max-w-[360px] rounded-[3px] px-1.5 py-0 font-mono text-[12px] md:text-[12px]"
          />
          <code className="bg-muted text-muted-foreground shrink-0 rounded-[3px] px-1 py-px font-mono text-[11px]">
            {'{title}'}
          </code>
        </Row>

        <Row label="默认布局">
          <Select
            items={LAYOUT_ITEMS}
            value={layout}
            onValueChange={(v) => {
              if (typeof v === 'string') {
                setLayout(v)
                writePref(PREF.layout, v)
              }
            }}
          >
            <SelectTrigger size="sm" className="h-7 w-[320px] rounded-[3px] py-0 text-[12px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {LAYOUT_ITEMS.map((it) => (
                <SelectItem key={it.value} value={it.value}>
                  {it.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Row>

        <Row label="默认每卷合并" hint="每个案卷额外产出一份带书签的案卷 PDF">
          <input
            type="checkbox"
            aria-label="默认每卷合并"
            checked={mergeVolume}
            onChange={(e) => {
              setMergeVolume(e.target.checked)
              writeBoolPref(PREF.mergeVolume, e.target.checked)
            }}
            className="size-3.5 accent-[var(--primary)]"
          />
        </Row>

        </section>
        <section className="wb-settings-block"><div className="wb-block-heading"><h2>外观</h2></div>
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

        </section>
        <section className="wb-settings-block"><div className="wb-block-heading"><h2>识别与性能</h2><p>自动匹配可用运行库；更多并发会使用更多内存，速度取决于文件与设备。</p></div>
        {workersLoadError && <div className="wb-engine-notice flex items-center gap-3" role="status">
          <span className="min-w-0 flex-1">并行线程数读取失败，重试后可继续设置。</span>
          <Button size="xs" variant="outline" aria-label="重试读取并行线程数" onClick={() => setWorkersLoadAttempt(value => value + 1)}>重试读取</Button>
        </div>}
        <details data-testid="advanced-settings" className="group border-b">
          <summary className="bg-secondary/60 flex h-7 cursor-pointer items-center border-y px-3 text-[12px] font-medium">
            <ChevronRight aria-hidden="true" data-testid="disclosure-chevron" className="text-muted-foreground mr-1 size-3.5 shrink-0 transition-transform group-open:rotate-90" />
            <span>高级设置</span>
            <span className="text-muted-foreground ml-2 text-[11px]">
              并行线程数 {workersLoading ? '读取中…' : workersLoadError ? '尚未确认' : workers}
            </span>
          </summary>
          <Row
            label="并行线程数"
            hint="按件或文件并行；每线程独占一个引擎实例。增加线程会提高内存和显存需求，下一个空闲任务生效。"
          >
            <Input
              type="number"
              min={1}
              max={16}
              aria-label="并行线程数"
              value={workers}
              disabled={workersLoading || workersLoadError || tasksRunning}
              onChange={(e) => setWorkers(e.target.value)}
              onBlur={() => {
                if (workersLoading) return
                const n = Math.round(Number(workers))
                if (!Number.isFinite(n) || n < 1 || n > 16) {
                  setWorkers(savedWorkers) // 非法值不留在框里，回退到已知值
                  toast.error('并行线程数应在 1–16 之间，已恢复原值')
                  return
                }
                if (String(n) === savedWorkers) return // 没变化不重复提交
                api
                  .saveWorkers(n)
                  .then((c) => {
                    setWorkers(String(c.workers))
                    setSavedWorkers(String(c.workers))
                    setWorkersLoadError(false)
                    toast.success(`并行线程数已设为 ${c.workers}（下一个任务生效）`)
                  })
                  .catch((e) => {
                    setWorkers(savedWorkers) // 保存失败也要回退，别显示「看似已保存」
                    toast.error(`保存失败：${e instanceof Error ? e.message : '未知错误'}`)
                  })
              }}
              className="h-6 w-24 rounded-[3px] px-1.5 py-0 text-[12px] md:text-[12px]"
            />
          </Row>
        </details>

        <EnginePanel tasksRunning={tasksRunning} />
        </section>
      </div>

      <div className="bg-card text-muted-foreground flex h-7 shrink-0 items-center border-t px-3 text-[11px]">
        输出目录在合并 / 转换页的路径行中设置。
      </div>
    </div>
  )
}
