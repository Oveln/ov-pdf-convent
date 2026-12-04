import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, Check, ChevronRight, Cpu, Download, RefreshCw, Zap } from 'lucide-react'
import { toast } from 'sonner'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { failureText, friendlyError } from '@/lib/errors'
import type { EngineDescribe, EngineInstallStatus, EngineMirrorRow } from '@/lib/engineTypes'

const PROVIDER_LABEL: Record<string, string> = {
  cpu: 'CPU',
  dml: 'DirectML（DX12）',
  dml_gpu: 'DirectML（DX12）',
  webgpu: 'WebGPU',
  rocm: 'ROCm',
  cuda: 'CUDA',
  vulkan: 'Vulkan',
  custom: '自定义',
}

function canonical(setting: string): string {
  return ({ cpu: 'builtin-cpu', dml: 'win-x64-amd-dml', gpu: 'auto' } as Record<string, string>)[setting.toLowerCase()] ?? setting
}

function fmtMB(mb: number): string {
  return mb >= 1024 ? String((mb / 1024).toFixed(1)) + ' GB' : String(mb) + ' MB'
}

function fmtBytes(n?: number): string {
  if (!n) return '-'
  return n >= 1024 * 1024 ? String((n / 1048576).toFixed(1)) + ' MB' : String(Math.round(n / 1024)) + ' KB'
}

/** 可插拔运行库状态与管理。日常视图显示选择结果；安装和排障按需展开。 */
export function EnginePanel({
  tasksRunning = false,
  onSaveErrorChange,
}: {
  tasksRunning?: boolean
  onSaveErrorChange?: (failed: boolean) => void
}) {
  const [data, setData] = useState<EngineDescribe | null>(null)
  const [job, setJob] = useState<EngineInstallStatus | null>(null)
  const [mirrors, setMirrors] = useState<EngineMirrorRow[] | null>(null)
  const [busy, setBusy] = useState('')
  const [draft, setDraft] = useState<{ engine: string; device: string } | null>(null)
  const dirty = useRef(false)
  const mutating = useRef(false)
  const [error, setError] = useState('')
  const [saveError, setSaveError] = useState('')
  const timer = useRef<number | null>(null)
  const revision = useRef(0)
  const [refreshedAt, setRefreshedAt] = useState<Date | null>(null)

  const refresh = useCallback(async () => {
    if (mutating.current) return null
    const current = ++revision.current
    try {
      const result = await api.engines()
      if (current !== revision.current) return null
      setData(result)
      if (!dirty.current) setDraft({ engine: canonical(result.setting), device: result.gpu_device ?? 'auto' })
      setRefreshedAt(new Date())
      setError('')
      return result
    } catch (e) {
      if (current !== revision.current) return null
      setError(e instanceof Error ? e.message : String(e))
      return null
    }
  }, [])

  useEffect(() => {
    void refresh()
    const poll = window.setInterval(() => { if (!document.hidden) void refresh() }, 5000)
    return () => { window.clearInterval(poll); revision.current += 1 }
  }, [refresh])

  const stopPolling = () => {
    if (timer.current !== null) {
      window.clearInterval(timer.current)
      timer.current = null
    }
  }
  useEffect(() => stopPolling, [])

  const pollJob = (jobId: string, packId: string) => {
    stopPolling()
    const tick = async () => {
      try {
        const status = await api.engineInstallStatus(jobId)
        setJob(status)
        if (status.state === 'done') {
          stopPolling()
          toast.success(packId + ' 安装完成', {
            description: String(status.result?.files ?? 0) + ' 个文件 / ' + fmtBytes(status.result?.bytes) + '（来源 ' + (status.result?.mirror ?? '-') + ' ' + (status.result?.version ?? '') + '）',
          })
          setBusy('')
          await refresh()
        } else if (status.state === 'failed') {
          stopPolling()
          toast.error(`引擎包 ${packId}：安装失败，引擎没有更换。`, { description: status.error ?? status.msg })
          setBusy('')
        }
      } catch (e) {
        stopPolling()
        setBusy('')
        toast.error('安装进度：查询没有完成，本次显示的可能不是最新状态。', {
          description: friendlyError(e),
        })
      }
    }
    timer.current = window.setInterval(tick, 900)
    void tick()
  }

  const install = async (packId: string) => {
    if (tasksRunning || busy) return
    setBusy(packId)
    setJob(null)
    try {
      const result = await api.installEngine(packId)
      toast.info('开始安装 ' + packId, { description: '国内镜像自动选源，断点续传' })
      pollJob(result.job_id, packId)
    } catch (e) {
      setBusy('')
      toast.error(`引擎包 ${packId}：安装没有开始。`, { description: friendlyError(e) })
    }
  }

  const apply = async () => {
    if (tasksRunning || busy || !draft || mutating.current) return
    setSaveError('')
    onSaveErrorChange?.(false)
    mutating.current = true
    revision.current += 1
    setBusy('save')
    try {
      const result = await api.setEngineActive(draft.engine, draft.device)
      setData(previous => previous ? { ...previous, ...result } : previous)
      dirty.current = false
      setDraft({ engine: canonical(result.setting), device: result.gpu_device })
      setSaveError('')
      onSaveErrorChange?.(false)
      toast.success('配置已应用，下一个任务生效')
    } catch (e) {
      const message = friendlyError(e)
      setSaveError(message)
      onSaveErrorChange?.(true)
      toast.error(failureText('引擎设置：保存失败，仍按原来的设置运行。', e))
    } finally {
      mutating.current = false
      setBusy('')
      void refresh()
    }
  }

  const probe = async () => {
    setBusy('mirrors')
    try {
      const result = await api.engineMirrors()
      setMirrors(result.mirrors)
    } catch (e) {
      toast.error('镜像状态：探测没有完成，本次没有更新镜像列表。', {
        description: friendlyError(e),
      })
    } finally {
      setBusy('')
    }
  }

  const gpus = data?.facts.gpus ?? []
  const canonicalSetting = canonical(data?.setting ?? '')
  const chosenId = data?.chosen.id ?? null
  const automatic = canonicalSetting === 'auto'
  const chosenPack = data?.packs.find(pack => pack.id === chosenId)
  const statePlaceholder = error ? '读取失败' : '正在读取…'
  const chosenLabel = data ? chosenPack?.name ?? '无可用引擎' : statePlaceholder
  const selectedPack = data?.packs.find(pack => pack.id === draft?.engine)
  const cpu = selectedPack?.provider === 'cpu'
  const compatible = new Set(draft?.engine === 'auto'
    ? data?.packs.filter(pack => pack.usable).flatMap(pack => pack.compatible_devices ?? [])
    : selectedPack?.compatible_devices ?? [])
  const devices = gpus.filter(gpu => gpu.id && gpu.index !== null && compatible.has(gpu.id))
  const disabled = !data || Boolean(busy) || tasksRunning
  const changed = Boolean(draft && (draft.engine !== canonicalSetting || draft.device !== (data?.gpu_device ?? 'auto')))
  const update = (engine: string, device: string) => {
    dirty.current = engine !== canonicalSetting || device !== (data?.gpu_device ?? 'auto')
    setDraft({ engine, device })
  }
  const loaded = Boolean(data?.engaged.name && data.engaged.name !== '-')
  const loadedSummary = data
    ? loaded ? data.engaged.name + ' · ' + data.engaged.device : '未加载；首次 OCR 任务开始时会载入运行库'
    : statePlaceholder
  return (
    <div className="wb-engine-panel flex flex-col">
      <div className="wb-engine-heading">
        <h2 className="sec-title">算力引擎</h2>
        <span className="text-muted-foreground truncate text-[11px]">选择引擎与执行设备，应用后用于新任务</span>
      </div>

      {tasksRunning && <p data-testid="engine-busy-notice" role="status" className="wb-engine-notice">任务进行中，结束后可切换或安装运行库。</p>}
      {error && (
        <div className="text-destructive flex items-center gap-1.5 border-b px-3 py-1.5 text-[12px]">
          <AlertCircle className="size-3.5 shrink-0" />
          <span className="min-w-0 flex-1">{data ? '状态更新失败，保留上次查询结果：' : '状态读取失败：'}{error}</span>
          <Button size="xs" variant="ghost" className="h-6 shrink-0" onClick={() => void refresh()}>
            重试
          </Button>
        </div>
      )}
      {saveError && (
        <div className="text-destructive border-b px-3 py-1.5 text-[12px]" role="alert">
          引擎配置保存失败：{saveError}
        </div>
      )}

      <div data-testid="engine-selection" className="wb-engine-status-row">
        <label htmlFor="engine-select" className="text-muted-foreground text-[12px]">引擎</label>
        <div className="flex min-w-0 flex-wrap items-center gap-2 text-[12px]">
          <select id="engine-select" aria-label="引擎" className="wb-engine-select" disabled={disabled} value={draft?.engine ?? ''}
            onChange={event => update(event.target.value, 'auto')}>
            {!draft && <option value="">{statePlaceholder}</option>}
            <option value="auto">自动选择</option>
            {draft && draft.engine !== 'auto' && !selectedPack && <option value={draft.engine}>已配置引擎（不可用）</option>}
            {(data?.packs ?? []).map(pack => <option key={pack.id} value={pack.id} disabled={!pack.usable}>
              {pack.provider === 'cpu' ? 'CPU（内置）' : PROVIDER_LABEL[pack.provider] ?? pack.name}{!pack.usable ? ' · 未就绪' : ''}
            </option>)}
          </select>
          <span className="text-muted-foreground text-[11px]">{data ? (automatic ? '已保存：自动选择' : '已保存：手动指定') : statePlaceholder}</span>
        </div>
      </div>
      <div data-testid="engine-device" className="wb-engine-status-row">
        <label htmlFor="gpu-select" className="text-muted-foreground text-[12px]">GPU 设备</label>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <select id="gpu-select" aria-label="GPU 设备" className="wb-engine-select" value={draft?.device ?? 'auto'}
            disabled={disabled || cpu || devices.length === 0} onChange={event => update(draft!.engine, event.target.value)}>
            <option value="auto">{!data ? statePlaceholder : cpu ? 'CPU 无需 GPU' : devices.length ? '自动选择兼容设备' : '没有可选择的兼容设备'}</option>
            {draft?.device && draft.device !== 'auto' && !devices.some(gpu => gpu.id === draft.device) &&
              <option value={draft.device} disabled>已保存设备（不可用，请重新选择）</option>}
            {devices.map(gpu => <option key={gpu.id} value={gpu.id}>
              {gpu.name} · 适配器 {gpu.index}{gpu.mem_mb ? ' · ' + fmtMB(gpu.mem_mb) : ''}
            </option>)}
          </select>
          <Button size="xs" disabled={disabled || !changed} onClick={() => void apply()}>{busy === 'save' ? '应用中…' : '应用配置'}</Button>
        </div>
      </div>
      <div data-testid="engine-loaded" className="wb-engine-status-row text-[12px]" role="status">
        <span className="text-muted-foreground">运行状态</span>
        <span className="min-w-0" title={data?.chosen.reason}>
          {data && !data.chosen.id ? data.chosen.reason : loadedSummary}
          {data && !loaded && data.chosen.id && <span className="text-muted-foreground"> · 下次使用 {chosenLabel}{data.chosen.device ? ' / ' + data.chosen.device.name + ' · 适配器 ' + data.chosen.device.index : ''}</span>}
        </span>
      </div>
      <details data-testid="engine-manager" className="group border-b">
        <summary className="bg-secondary/60 flex h-7 cursor-pointer items-center px-3 text-[12px] font-medium">
          <ChevronRight aria-hidden="true" data-testid="disclosure-chevron" className="text-muted-foreground mr-1 size-3.5 shrink-0 transition-transform group-open:rotate-90" />
          管理运行库（{data ? data.packs.length + ' 个包' : '安装与诊断'}）
        </summary>
        <div className="flex items-center justify-end gap-1 border-b px-3 py-1">
          <Button size="xs" variant="ghost" className="h-6" disabled={busy === 'mirrors'} onClick={() => void probe()}>
            <Zap className="size-3" /> 镜像探活
          </Button>
          <span data-testid="engine-refreshed" className="text-muted-foreground mr-auto text-[11px]">{refreshedAt ? '查询于 ' + refreshedAt.toLocaleTimeString('zh-CN', { hour12: false }) : '状态待确认'}</span>
          <Button size="xs" variant="ghost" className="h-6" onClick={() => void refresh()}>
            <RefreshCw className="size-3" /> 刷新
          </Button>
        </div>
        <div className="grid h-8 grid-cols-[160px_1fr] items-center gap-2 border-b px-3">
          <div className="text-muted-foreground text-[12px]">GPU 与运行时</div>
          <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px]">
            <Cpu className="text-muted-foreground size-3" />
            {gpus.map((gpu) => <span key={gpu.id || gpu.name} className="bg-muted rounded-[3px] px-1 py-px font-mono">{gpu.name}{gpu.mem_mb ? ' · ' + fmtMB(gpu.mem_mb) : ''}</span>)}
            <span className="text-muted-foreground/70">{data?.facts.os}/{data?.facts.arch} · ONNX Runtime：{(data?.facts.ort_providers ?? []).join(', ') || '-'}</span>
          </div>
        </div>

        {(data?.packs ?? []).map((pack) => {
          const isCurrent = canonicalSetting === pack.id || (automatic && chosenId === pack.id)
          return (
            <div key={pack.id} data-engine-id={pack.id} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 border-b px-3 py-1.5">
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-[12px]">
                  <span className="truncate font-medium">{pack.name}</span>
                  <Badge variant={pack.usable ? 'secondary' : 'destructive'} className="text-[10px]">{pack.usable ? '可用' : '不可用'}</Badge>
                  {isCurrent && <Badge className="text-[10px]"><Check className="size-2.5" />当前</Badge>}
                  <span className="text-muted-foreground font-mono text-[10px]">{pack.id}</span>
                </div>
                <div className="text-muted-foreground truncate text-[11px]">
                  {(PROVIDER_LABEL[pack.provider] ?? pack.provider) + ' · 隔离 ' + pack.isolation + ' · 权重 ' + pack.rank}
                  {pack.reason ? ' · ' + pack.reason : pack.notes ? ' · ' + pack.notes : ''}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                {!pack.usable && (
                  <Button size="xs" variant="outline" className="h-6" disabled={Boolean(busy) || tasksRunning || job?.state === 'running'} onClick={() => void install(pack.id)}>
                    <Download className="size-3" />{busy === pack.id ? '安装中' : '安装运行库'}
                  </Button>
                )}
              </div>
            </div>
          )
        })}

        {job && (
          <div className="border-b px-3 py-1.5">
            <div className="flex items-center gap-2 text-[11px]">
              <span className="font-mono">{job.pack_id}</span>
              <span className="text-muted-foreground truncate">{job.msg}</span>
              <span className="text-muted-foreground ml-auto tabular-nums">{job.pct.toFixed(0)}%</span>
            </div>
            <div className="bg-muted mt-1 h-1 w-full overflow-hidden rounded">
              <div className="bg-primary h-full transition-all" style={{ width: String(Math.max(2, Math.min(100, job.pct))) + '%' }} />
            </div>
          </div>
        )}

        {mirrors && (
          <div className="border-b px-3 py-1.5">
            <div className="text-muted-foreground mb-1 text-[11px]">PyPI 镜像（国内下载源）</div>
            <div className="flex flex-wrap gap-1.5">
              {mirrors.map((mirror) => (
                <span key={mirror.mirror} className="bg-muted rounded-[3px] px-1 py-px font-mono text-[10px]" title={mirror.file ?? mirror.error ?? ''}>
                  {mirror.mirror + ' · ' + (mirror.ok ? (mirror.version ?? 'ok') : '不可用')}
                </span>
              ))}
            </div>
          </div>
        )}

        <div className="text-muted-foreground flex items-center gap-1.5 px-3 py-1.5 text-[11px]">
          <AlertCircle className="size-3 shrink-0" />
          <span className="truncate">运行库装在 <code className="font-mono">data/runtimes/&lt;id&gt;/</code>（升级不覆盖）；有任务运行时暂不能切换，切换后对下一个任务生效。</span>
        </div>
      </details>
    </div>
  )
}
