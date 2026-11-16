import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, Check, Cpu, Download, RefreshCw, Zap } from 'lucide-react'
import { toast } from 'sonner'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import type {
  EngineDescribe,
  EngineInstallStatus,
  EngineMirrorRow,
} from '@/lib/engineTypes'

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

function fmtMB(mb: number): string {
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb} MB`
}

function fmtBytes(n?: number): string {
  if (!n) return '-'
  return n >= 1024 * 1024 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.round(n / 1024)} KB`
}

/**
 * 引擎管理：可插拔模型运行时的列表 / 安装 / 切换。
 *
 * 交互闭环（都走已有接口）：
 * GET /api/engines → 每个包能不能用、为什么不能用、auto 会选谁
 * POST /api/engines/install → 后台下载（国内镜像自动选源），轮询 job 进度
 * POST /api/engines/active → 切换引擎（写 config.json，下一个任务生效）
 */
export function EnginePanel() {
  const [data, setData] = useState<EngineDescribe | null>(null)
  const [job, setJob] = useState<EngineInstallStatus | null>(null)
  const [mirrors, setMirrors] = useState<EngineMirrorRow[] | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const timer = useRef<number | null>(null)

  const refresh = useCallback(async () => {
    try {
      const d = await api.engines()
      setData(d)
      setError('')
      return d
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      return null
    }
  }, [])

  useEffect(() => {
    void refresh()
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
        const st = await api.engineInstallStatus(jobId)
        setJob(st)
        if (st.state === 'done') {
          stopPolling()
          toast.success(`${packId} 安装完成`, {
            description: `${st.result?.files ?? 0} 个文件 / ${fmtBytes(st.result?.bytes)}（来源 ${st.result?.mirror ?? '-'} ${st.result?.version ?? ''}）`,
          })
          setBusy('')
          await refresh()
        } else if (st.state === 'failed') {
          stopPolling()
          toast.error(`${packId} 安装失败`, { description: st.error ?? st.msg })
          setBusy('')
        }
      } catch (e) {
        stopPolling()
        setBusy('')
        toast.error('安装进度查询失败', { description: e instanceof Error ? e.message : String(e) })
      }
    }
    timer.current = window.setInterval(tick, 900)
    void tick()
  }

  const install = async (packId: string) => {
    setBusy(packId)
    setJob(null)
    try {
      const r = await api.installEngine(packId)
      toast.info(`开始安装 ${packId}`, { description: '国内镜像自动选源，断点续传' })
      pollJob(r.job_id, packId)
    } catch (e) {
      setBusy('')
      toast.error('启动安装失败', { description: e instanceof Error ? e.message : String(e) })
    }
  }

  const switchTo = async (engine: string) => {
    setBusy(engine)
    try {
      const r = await api.setEngineActive(engine)
      toast.success('已切换引擎', {
        description: `${r.chosen.id ?? engine} · 下一个任务生效`,
      })
      await refresh()
    } catch (e) {
      toast.error('切换失败', { description: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusy('')
    }
  }

  const probe = async () => {
    setBusy('mirrors')
    try {
      const r = await api.engineMirrors()
      setMirrors(r.mirrors)
    } catch (e) {
      toast.error('镜像探测失败', { description: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusy('')
    }
  }

  const gpus = (data?.facts.gpus ?? []).filter((g) => g.vendor !== 'unknown')
  const setting = data?.setting ?? 'auto'
  const chosenId = data?.chosen.id ?? null

  return (
    <div className="flex flex-col">
      <div className="bg-secondary/60 flex h-7 shrink-0 items-center gap-2 border-y px-2">
        <span className="sec-title">模型引擎</span>
        <span className="text-muted-foreground truncate text-[11px]">
          可插拔运行时：换显卡只换引擎包，不重装主程序
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-1">
          <Button
            size="xs"
            variant="ghost"
            className="h-6"
            disabled={busy === 'mirrors'}
            onClick={() => void probe()}
          >
            <Zap className="size-3" />
            镜像探活
          </Button>
          <Button size="xs" variant="ghost" className="h-6" onClick={() => void refresh()}>
            <RefreshCw className="size-3" />
            刷新
          </Button>
        </div>
      </div>

      {error && (
        <div className="text-destructive flex items-center gap-1.5 border-b px-3 py-1.5 text-[12px]">
          <AlertCircle className="size-3.5" />
          {error}
        </div>
      )}

      <div className="grid h-8 grid-cols-[160px_1fr] items-center gap-2 border-b px-3">
        <div className="text-muted-foreground text-[12px]">当前设置</div>
        <div className="flex min-w-0 items-center gap-1.5 text-[12px]">
          <Badge variant="outline" className="font-mono text-[11px]">
            {setting}
          </Badge>
          <span className="text-muted-foreground">→ 将使用</span>
          <Badge variant={chosenId ? 'secondary' : 'destructive'} className="font-mono text-[11px]">
            {chosenId ?? '无可用引擎'}
          </Badge>
          {data?.engaged.name && data.engaged.name !== '-' && (
            <span className="text-muted-foreground truncate text-[11px]">
              已加载 {data.engaged.name} · {data.engaged.device}
            </span>
          )}
          <Button
            size="xs"
            variant="ghost"
            className="ml-auto h-6"
            disabled={busy === 'auto'}
            onClick={() => void switchTo('auto')}
          >
            自动选择
          </Button>
        </div>
      </div>

      <div className="grid h-8 grid-cols-[160px_1fr] items-center gap-2 border-b px-3">
        <div className="text-muted-foreground text-[12px]">主机 GPU</div>
        <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px]">
          <Cpu className="text-muted-foreground size-3" />
          {gpus.length === 0 && <span className="text-muted-foreground">未探测到独显（将走 CPU）</span>}
          {gpus.map((g) => (
            <span key={g.name} className="bg-muted rounded-[3px] px-1 py-px font-mono">
              {g.name}
              {g.mem_mb ? ` · ${fmtMB(g.mem_mb)}` : ''}
            </span>
          ))}
          <span className="text-muted-foreground/70">
            {data?.facts.os}/{data?.facts.arch} · onnxruntime: {(data?.facts.ort_providers ?? []).join(', ') || '-'}
          </span>
        </div>
      </div>

      {(data?.packs ?? []).map((p) => {
        const isCurrent = setting === p.id || (setting === 'auto' && chosenId === p.id)
        const canSwitch = p.usable && !isCurrent
        return (
          <div
            key={p.id}
            className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 border-b px-3 py-1.5"
          >
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 text-[12px]">
                <span className="truncate font-medium">{p.name}</span>
                <Badge variant={p.usable ? 'secondary' : 'destructive'} className="text-[10px]">
                  {p.usable ? '可用' : '不可用'}
                </Badge>
                {isCurrent && (
                  <Badge className="text-[10px]">
                    <Check className="size-2.5" />
                    当前
                  </Badge>
                )}
                <span className="text-muted-foreground font-mono text-[10px]">{p.id}</span>
              </div>
              <div className="text-muted-foreground truncate text-[11px]">
                {PROVIDER_LABEL[p.provider] ?? p.provider} · 隔离 {p.isolation} · 权重 {p.rank}
                {p.reason ? ` · ${p.reason}` : p.notes ? ` · ${p.notes}` : ''}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              {!p.usable && (
                <Button
                  size="xs"
                  variant="outline"
                  className="h-6"
                  disabled={busy === p.id || (job?.state === 'running' && busy === p.id)}
                  onClick={() => void install(p.id)}
                >
                  <Download className="size-3" />
                  {busy === p.id ? '安装中' : '安装运行库'}
                </Button>
              )}
              <Button
                size="xs"
                variant={isCurrent ? 'ghost' : 'outline'}
                className="h-6"
                disabled={!canSwitch || busy === p.id}
                onClick={() => void switchTo(p.id)}
              >
                使用
              </Button>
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
            <div
              className="bg-primary h-full transition-all"
              style={{ width: `${Math.max(2, Math.min(100, job.pct))}%` }}
            />
          </div>
        </div>
      )}

      {mirrors && (
        <div className="border-b px-3 py-1.5">
          <div className="text-muted-foreground mb-1 text-[11px]">PyPI 镜像（国内下载源）</div>
          <div className="flex flex-wrap gap-1.5">
            {mirrors.map((m) => (
              <span
                key={m.mirror}
                className="bg-muted rounded-[3px] px-1 py-px font-mono text-[10px]"
                title={m.file ?? m.error ?? ''}
              >
                {m.mirror} · {m.ok ? (m.version ?? 'ok') : '不可用'}
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="text-muted-foreground flex items-center gap-1.5 px-3 py-1.5 text-[11px]">
        <AlertCircle className="size-3 shrink-0" />
        <span className="truncate">
          运行库装在 <code className="font-mono">data/runtimes/&lt;id&gt;/</code>（升级不覆盖）；
          有任务运行时暂不能切换（等它结束再切），切换后对下一个任务生效。
        </span>
      </div>
    </div>
  )
}
