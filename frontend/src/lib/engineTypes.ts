/** 引擎包（可插拔模型运行时）相关类型 —— 对应后端 `GET /api/engines` 等接口 */

export interface EngineGpuFact {
  id: string
  index: number | null
  vendor: string
  name: string
  mem_mb: number
}

export interface EngineFacts {
  os: string
  arch: string
  python: string
  gpus: EngineGpuFact[]
  ort_providers: string[]
}

export interface EnginePackRow {
  id: string
  name: string
  version: string
  compatible_devices: string[]
  provider: string
  isolation: string
  rank: number
  score: number
  usable: boolean
  /** 不可用原因（可用时为空串） */
  reason: string
  notes: string
  root: string
}

export interface EngineDescribe {
  /** 设置值：auto / builtin-cpu / win-x64-amd-dml … */
  setting: string
  gpu_device: string
  facts: EngineFacts
  chosen: { id: string | null; reason: string; device?: EngineGpuFact | null }
  /** 已经真正加载进进程的引擎（跑过任务才有） */
  engaged: { name: string; device: string }
  packs: EnginePackRow[]
  errors: string[]
}

export interface EngineInstallLogLine {
  t: string
  level: string
  msg: string
}

export interface EngineInstallStatus {
  id: string
  pack_id: string
  state: 'running' | 'done' | 'failed'
  pct: number
  msg: string
  result?: {
    package?: string
    version?: string
    mirror?: string
    files?: number
    bytes?: number
    whl?: string
  } | null
  error?: string | null
  log: EngineInstallLogLine[]
}

export interface EngineMirrorRow {
  mirror: string
  url?: string
  ok?: boolean
  version?: string
  file?: string
  error?: string
}
