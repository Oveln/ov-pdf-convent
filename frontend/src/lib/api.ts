import type {
  BoxLine,
  IntakeResult,
  MetricsSnap,
  PreviewResult,
  ScanFile,
  ScanResult,
  SheetRow,
  SheetValidation,
  SystemInfo,
  TaskSummary,
} from './types'
import type {
  EngineDescribe,
  EngineInstallStatus,
  EngineMirrorRow,
} from './engineTypes'

/**
 * 统一错误文案：FastAPI 的失败响应体是 `{"detail":"目录不存在：D:\\x"}`，
 * 直接拼 `${status} ${text}` 会让全站 toast 显示「500 Internal Server Error」这种看不懂的话。
 * 这里优先取 `.detail`，取不到再退回原文 / 状态码。
 */
async function readError(r: Response): Promise<string> {
  let raw = ''
  try {
    raw = await r.text()
  } catch {
    /* 响应体读不出来（连接中途断开）：只靠状态码 */
  }
  const detail = detailOf(raw)
  return detail || raw.trim() || r.statusText || '请求失败'
}

/** 从响应原文里挑出可读消息（JSON 的 detail / message / error，否则原文） */
function detailOf(raw: string): string {
  const text = (raw ?? '').trim()
  if (!text) return ''
  if (text.startsWith('{') || text.startsWith('[')) {
    try {
      const body = JSON.parse(text) as unknown
      if (body && typeof body === 'object') {
        for (const key of ['detail', 'message', 'error'] as const) {
          const v = (body as Record<string, unknown>)[key]
          if (typeof v === 'string' && v.trim()) return v.trim()
          if (Array.isArray(v) && v.length) {
            // pydantic 校验错误是对象数组：尽量拼成人能读的样子
            const parts = v
              .map((it) =>
                it && typeof it === 'object'
                  ? String((it as Record<string, unknown>).msg ?? JSON.stringify(it))
                  : String(it),
              )
              .filter(Boolean)
            if (parts.length) return parts.join('；')
          }
        }
      }
    } catch {
      /* 不是 JSON：退回原文 */
    }
  }
  return text
}

const j = async (r: Response) => {
  if (!r.ok) throw new Error(await readError(r))
  return r.json()
}

/** 二进制响应（导出 xlsx / 日志文本）失败时同样给出可读中文 */
async function failOf(r: Response): Promise<Error> {
  return new Error(await readError(r))
}

export const api = {
  system: (): Promise<SystemInfo> => fetch('/api/system').then(j),
  metrics: (): Promise<MetricsSnap> => fetch('/api/metrics').then(j),
  tasks: (): Promise<TaskSummary[]> => fetch('/api/tasks').then(j),

  /** 通用转换：直接带文件提交；deduped=true 表示后端命中同指纹活跃任务、未新建 */
  submit: (files: File[], target: string, options: object): Promise<{ task_id: string; deduped?: boolean }> => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    fd.append('target', target)
    fd.append('options', JSON.stringify(options))
    return fetch('/api/tasks', { method: 'POST', body: fd }).then(j)
  },

  /** 复用已上传的页流提交任务（分件合并走这条，避免二次上传）；deduped 同上 */
  submitIntake: (
    intakeId: string,
    target: string,
    options: object,
  ): Promise<{ task_id: string; deduped?: boolean }> => {
    const fd = new FormData()
    fd.append('intake_id', intakeId)
    fd.append('target', target)
    fd.append('options', JSON.stringify(options))
    return fetch('/api/tasks', { method: 'POST', body: fd }).then(j)
  },

  /* ---------------- 分件合并 ---------------- */

  /**
   * 上传扫描件页流，返回总页数与逐文件页数。
   * `rels` 与 files 同序，每项是该文件相对「用户所选根目录」的 POSIX 路径
   * （webkitRelativePath 去掉第一段）；给出时后端按 rel 建目录落盘，
   * 各案卷目录里的同名文件（001/1.jpg 与 002/1.jpg）不再互相覆盖。
   */
  intake: (
    files: File[],
    rels?: string[],
    onProgress?: (pct: number) => void,
  ): Promise<IntakeResult> =>
    new Promise((resolve, reject) => {
      const fd = new FormData()
      files.forEach((f) => fd.append('files', f))
      if (rels && rels.length === files.length) fd.append('rels', JSON.stringify(rels))
      const xhr = new XMLHttpRequest()
      xhr.open('POST', '/api/intake')
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && onProgress) onProgress((e.loaded / e.total) * 100)
      }
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText))
          } catch (err) {
            reject(err instanceof Error ? err : new Error('返回不是合法 JSON'))
          }
        } else {
          reject(new Error(detailOf(xhr.responseText) || `上传失败（HTTP ${xhr.status}）`))
        }
      }
      xhr.onerror = () => reject(new Error('上传失败（网络错误）'))
      xhr.send(fd)
    }),

  getIntake: (id: string): Promise<IntakeResult> => fetch(`/api/intake/${id}`).then(j),

  dropIntake: (id: string): Promise<{ ok: boolean }> =>
    fetch(`/api/intake/${id}`, { method: 'DELETE' }).then(j),

  /**
   * 分件表校验：回填 start/end/pages/g_start/g_end/issues 与覆盖情况。
   * `volumes`（可选）= 当前扫描到的案卷目录页数表（[{name, pages}]，顺序 = 扁平页流顺序）；
   * 给出时按「案卷目录实际页数」逐卷对账，目录页数不足 → 该卷行标 volume_page_out 且 ok=false。
   */
  validateSheet: (
    rows: SheetRow[],
    totalPages: number,
    volumes?: { name: string; pages: number }[],
  ): Promise<SheetValidation> =>
    fetch('/api/sheet/validate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        rows,
        total_pages: totalPages,
        ...(volumes && volumes.length > 0 ? { volumes } : {}),
      }),
    }).then(j),

  /** 导入分件表 xlsx */
  parseSheet: (file: File): Promise<{ rows: SheetRow[] }> => {
    const fd = new FormData()
    fd.append('file', file)
    return fetch('/api/sheet/parse', { method: 'POST', body: fd }).then(j)
  },

  /** 导出分件表 / 卷内目录 xlsx（触发浏览器下载） */
  exportSheet: async (
    rows: SheetRow[],
    totalPages: number,
    opts: { filename?: string; columns?: 'sheet' | 'catalog' } = {},
  ): Promise<void> => {
    const r = await fetch('/api/sheet/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        rows,
        total_pages: totalPages,
        filename: opts.filename ?? '分件表.xlsx',
        columns: opts.columns ?? 'sheet',
      }),
    })
    if (!r.ok) throw await failOf(r)
    const blob = await r.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = opts.filename ?? '分件表.xlsx'
    a.click()
    URL.revokeObjectURL(url)
  },

  sheetTemplateUrl: '/api/sheet/template',

  /* ---------------- 任务 ---------------- */

  cancel: (id: string): Promise<{ ok: boolean }> =>
    fetch(`/api/tasks/${id}/cancel`, { method: 'POST' }).then(j),

  deleteTask: (id: string, deleteFiles = false): Promise<{ ok: boolean; removed: string[] }> =>
    fetch(`/api/tasks/${id}?delete_files=${deleteFiles ? 1 : 0}`, { method: 'DELETE' }).then(j),

  purgeTasks: (
    deleteFiles = false,
  ): Promise<{ ok: boolean; removed: string[]; count: number }> =>
    fetch('/api/tasks/purge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ delete_files: deleteFiles }),
    }).then(j),

  /* ---------------- 配置 ---------------- */

  getConfig: (): Promise<{ output_dir: string; workers: number }> =>
    fetch('/api/config').then(j),
  saveConfig: (outputDir: string): Promise<{ output_dir: string; workers: number }> =>
    fetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ output_dir: outputDir }),
    }).then(j),
  /** 保存并行线程数（1–16，服务端 config.json；任务空闲时生效） */
  saveWorkers: (workers: number): Promise<{ output_dir: string; workers: number }> =>
    fetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workers }),
    }).then(j),
  openFolder: (id: string): Promise<{ ok: boolean; path: string }> =>
    fetch(`/api/tasks/${id}/open_folder`, { method: 'POST' }).then(j),
  openOutputDir: (): Promise<{ ok: boolean; path: string }> =>
    fetch('/api/open_output', { method: 'POST' }).then(j),

  /* ---------------- 引擎包（可插拔模型运行时） ---------------- */

  engines: (): Promise<EngineDescribe> => fetch('/api/engines').then(j),

  /** 切换引擎（auto / builtin-cpu / 引擎包 id）；写 config.json，下一个任务生效 */
  setEngineActive: (engine: string): Promise<{ setting: string; chosen: { id: string | null; reason: string }; note: string }> =>
    fetch('/api/engines/active', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ engine }),
    }).then(j),

  /** 后台安装引擎包运行库（国内镜像自动选源） */
  installEngine: (packId: string, mirror?: string): Promise<{ job_id: string; pack_id: string }> =>
    fetch('/api/engines/install', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pack_id: packId, ...(mirror ? { mirror } : {}) }),
    }).then(j),

  engineInstallStatus: (jobId: string): Promise<EngineInstallStatus> =>
    fetch(`/api/engines/install/${jobId}`).then(j),

  /** 逐个 PyPI 镜像探活（国内网络排障） */
  engineMirrors: (): Promise<{ package: string; mirrors: EngineMirrorRow[] }> =>
    fetch('/api/engines/mirrors').then(j),

  /* ---------------- 预览 ---------------- */

  boxes: (
    tid: string,
    file: string,
    page: number,
  ): Promise<{ file: string; page: number; page_count?: number; lines: BoxLine[] }> =>
    fetch(`/api/boxes/${tid}?file=${encodeURIComponent(file)}&page=${page}`).then(j),

  fileUrl: (tid: string, name: string) => `/api/results/${tid}/${encodeURIComponent(name)}`,

  allUrl: (tid: string) => `/api/results/${tid}/all/all.zip`,

  previewUrl: (tid: string, file: string, page: number) =>
    `/api/preview/${tid}?file=${encodeURIComponent(file)}&page=${page}&dpi=130`,

  /* ---------------- 文件清单导出（文件名 → 页数） ---------------- */

  /** 导出页流清单 xlsx：按上传顺序给出每个扫描件的页数与起止页 */
  exportIntake: (iid: string, filename = '页流清单.xlsx'): Promise<void> =>
    downloadBlob(`/api/intake/${iid}/export`, filename),

  /** 导出任务清单 xlsx：逐文件页数 / 中文状态 / 输出文件名 */
  exportTask: (tid: string, filename?: string): Promise<void> =>
    downloadBlob(`/api/tasks/${tid}/export`, filename ?? `${tid}_清单.xlsx`),

  /**
   * 导出扫描清单 xlsx。mode 缺省 = flow（页流清单：文件名 → 页数/起止页）；
   * mode='meta' = 元数据（按 rel 一级目录=案卷分组的卷内起止页），`rows`（分件表）
   * 给定时追加「分件表」工作表 —— 扫描完成即可导出，不必等转换。
   */
  exportScan: (
    files: ScanFile[],
    filename = '页流清单.xlsx',
    extra?: { mode?: 'flow' | 'meta'; rows?: SheetRow[] },
  ): Promise<void> => downloadBlob('/api/scan/export', filename, { files, ...(extra ?? {}) }),

  /* ---------------- 批量合并（路径式，docs/对标与对齐/操作流对齐-云鼎兰台.md §3） ---------------- */

  /** 扫本机目录成页流（不上传），返回逐文件页数与目录聚合 */
  scanFolder: (folder: string, recursive = true): Promise<ScanResult> =>
    fetch('/api/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ folder, recursive }),
    }).then(j),

  /** dry-run 预览：不写盘、不做 OCR，只算将产出什么 */
  previewTask: (payload: {
    target: string
    source_folder?: string
    intake_id?: string
    options: object
  }): Promise<PreviewResult> =>
    fetch('/api/tasks/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }).then(j),

  /** 任务运行日志（纯文本，每行 `时间 级别 消息`） */
  taskLog: async (tid: string): Promise<string> => {
    const r = await fetch(`/api/tasks/${tid}/log`)
    if (!r.ok) throw await failOf(r)
    return r.text()
  },

  /** 路径源提交：服务端直接读盘，不复制扫描件；deduped 同上 */
  submitFolder: (
    folder: string,
    target: string,
    options: object,
    recursive = true,
  ): Promise<{ task_id: string; deduped?: boolean }> => {
    const fd = new FormData()
    fd.append('source_folder', folder)
    fd.append('recursive', recursive ? '1' : '0')
    fd.append('target', target)
    fd.append('options', JSON.stringify(options))
    return fetch('/api/tasks', { method: 'POST', body: fd }).then(j)
  },

  /**
   * 选本机文件夹：桌面窗口优先 Electron、兼容 pywebview 原生对话框，浏览器模式返回 '' 由调用方退化上传。
   */
  pickFolder: async (initial = ''): Promise<string> => {
    const desktop = typeof window !== 'undefined' ? window.ovDesktop : undefined
    const legacy = typeof window !== 'undefined' ? window.pywebview?.api : undefined
    if (!desktop?.pickFolder && !legacy?.pick_folder) return ''
    try {
      const p = desktop?.pickFolder ? await desktop.pickFolder(initial) : await legacy!.pick_folder(initial)
      return typeof p === 'string' ? p : ''
    } catch {
      return ''
    }
  },

  /** 选本机文件（Excel 等）：桌面窗口走原生对话框，浏览器模式返回 '' */
  pickFile: async (types: string[] = ['Excel 文件 (*.xlsx)']): Promise<string> => {
    const desktop = typeof window !== 'undefined' ? window.ovDesktop : undefined
    const legacy = typeof window !== 'undefined' ? window.pywebview?.api : undefined
    if (!desktop?.pickFile && !legacy?.pick_file) return ''
    try {
      const p = desktop?.pickFile ? await desktop.pickFile(types) : await legacy!.pick_file!(types)
      return typeof p === 'string' ? p : ''
    } catch {
      return ''
    }
  },

  /** 是否运行在桌面窗口（Electron 或 pywebview 桥可用） */
  isDesktop: (): boolean =>
    typeof window !== 'undefined' && !!(window.ovDesktop?.pickFolder || window.pywebview?.api?.pick_folder),

  /**
   * 桌面桥就绪回调。pywebview 的 `window.pywebview` 是**页面加载之后**才注入的，
   * 挂载时直接检查会误判成浏览器模式（表现为路径旁一直标"浏览器模式"、走上传分支）。
   */
  onDesktopReady: (cb: () => void): (() => void) => {
    if (typeof window === 'undefined') return () => {}
    if (window.ovDesktop?.pickFolder || window.pywebview?.api?.pick_folder) {
      cb()
      return () => {}
    }
    const handler = () => cb()
    window.addEventListener('pywebviewready', handler)
    return () => window.removeEventListener('pywebviewready', handler)
  },
}

/**
 * POST 一个导出接口，把返回的 xlsx 二进制存成文件（blob + `<a download>`）。
 *
 * 与 `exportSheet` 的下载尾巴同源；函数声明会提升，所以放在文件末尾也能被上面的
 * `api` 直接调用。
 */
async function downloadBlob(url: string, filename: string, body?: unknown): Promise<void> {
  const init: RequestInit = body === undefined
    ? { method: 'POST' }
    : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }
  const r = await fetch(url, init)
  if (!r.ok) throw await failOf(r)
  const blob = await r.blob()
  const href = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = href
  a.download = filename
  a.click()
  URL.revokeObjectURL(href)
}
