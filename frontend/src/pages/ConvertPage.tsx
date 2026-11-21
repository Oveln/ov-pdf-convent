import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import {
  Ban,
  Download,
  Eye,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  ListChecks,
  LoaderCircle,
  Play,
  RefreshCw,
  Trash,
  Upload,
} from 'lucide-react'
import { toast } from 'sonner'

import { DenseTable, type DenseCol } from '@/components/dense/DenseTable'
import { EmptyHint } from '@/components/dense/EmptyHint'
import { PREF, readNumPref } from '@/components/dense/prefs'
import { FolderBar } from '@/components/archive/FolderBar'
import { errText } from '@/components/archive/format'
import { FileActions } from '@/components/shell/FileActions'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { FirstRunGuide } from '@/components/shell/FirstRunGuide'
import { Section } from '@/components/shell/Section'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { api } from '@/lib/api'
import { loadTab, saveTab } from '@/lib/tabState'
import type { OutputFormat, PreviewGroup, PreviewResult, ScanResult, TaskSummary } from '@/lib/types'
import { OUTPUT_FORMAT_LABELS, STATUS_LABELS } from '@/lib/types'
import { cn } from 'cn'

const ACCEPT = ['.png', '.jpg', '.jpeg', '.tif', '.tiff', '.pdf']
const TARGET_KEYS = ['image2pdf', 'pdf2png', 'pdf2jpg', 'pdf2tiff', 'tiff2png', 'png2tiff'] as const
type TargetKey = (typeof TARGET_KEYS)[number]

/** 方向目录：image2pdf 的产物格式另选，所以这里不再写死「双层」 */
const DIR_LABELS: Record<TargetKey, string> = {
  image2pdf: '图像 → PDF',
  pdf2png: 'PDF → PNG',
  pdf2jpg: 'PDF → JPG',
  pdf2tiff: 'PDF → TIFF',
  tiff2png: 'TIFF → PNG',
  png2tiff: 'PNG → TIFF',
}
const TARGET_ITEMS = TARGET_KEYS.map((k) => ({ value: k, label: DIR_LABELS[k] }))

/** 方向 → 产物扩展名（与后端 pipeline._CONVERT_EXT 一致） */
const EXT: Record<TargetKey, string> = {
  image2pdf: '.pdf',
  pdf2png: '.png',
  pdf2jpg: '.jpg',
  pdf2tiff: '.tiff',
  tiff2png: '.png',
  png2tiff: '.tiff',
}
/** 逐页出图的方向：默认每个源文件一个同名文件夹（`<原名>\p001.png`…）；勾「压缩成 ZIP」才打成 `<stem>.<ext>.zip` */
const ZIP_DIRS = new Set<TargetKey>(['pdf2png', 'pdf2jpg', 'tiff2png'])
/** 单帧图片：页数可直接判定；PDF / 多页 TIFF 的页数由后端解析 */
const ONE_PAGE = new Set(['png', 'jpg', 'jpeg', 'bmp', 'webp'])

//: 人工兜底的整批旋转角度（在自动转正之前生效）
const ROT_ITEMS = [
  { value: '0', label: '方向：不转' },
  { value: '90', label: '方向：顺转 90°' },
  { value: '180', label: '方向：180°' },
  { value: '270', label: '方向：顺转 270°' },
]

const FMT_ITEMS = [
  { value: 'searchable', label: OUTPUT_FORMAT_LABELS.searchable },
  { value: 'pdf', label: OUTPUT_FORMAT_LABELS.pdf },
]

const COLS: DenseCol[] = [
  { key: 'idx', label: '#', width: '44px', align: 'right' },
  { key: 'name', label: '文件名' },
  { key: 'rel', label: '相对路径' },
  { key: 'kind', label: '类型', width: '64px' },
  { key: 'pages', label: '页数', width: '56px', align: 'right' },
  { key: 'size', label: '大小', width: '78px', align: 'right' },
  { key: 'status', label: '状态', width: '76px' },
  { key: 'out', label: '输出文件（相对输出目录）' },
  { key: 'op', label: '移除', width: '48px', align: 'center' },
]

/** 列表行：路径扫描与上传统一成一种形状 */
interface Row {
  key: string
  name: string
  rel: string
  kind: string
  size: number
  pages: number
  /** 预览 / 任务回填的输出路径（空 = 用本地推导） */
  outPath: string
  /** pending / 预览状态（new|skip|overwrite）/ 任务状态 */
  status: string
  issues: string[]
}

function extOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i + 1).toLowerCase() : ''
}

function stemOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i > 0 ? name.slice(0, i) : name
}

/** 相对路径的目录部分（统一成 `\` 分隔） */
function dirOf(rel: string): string {
  const norm = (rel || '').replace(/\//g, '\\')
  const i = norm.lastIndexOf('\\')
  return i > 0 ? norm.slice(0, i) : ''
}

function fmtSize(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`
  if (n >= 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${n} B`
}

function isTargetKey(v: string): v is TargetKey {
  return (TARGET_KEYS as readonly string[]).includes(v)
}

/** 本地推导输出路径（与后端 plan_convert_groups 同规则，预览接口返回后以其为准） */
function predictOut(
  r: Row,
  target: TargetKey,
  opts: { keep: boolean; mergeOn: boolean; mergedName: string; zipOutput: boolean },
): string {
  if (target === 'image2pdf' && opts.mergeOn) return opts.mergedName || '合并文档'
  const ext = EXT[target]
  const stem = stemOf(r.name)
  // 逐页出图：默认每个源文件一个同名文件夹、页名 p001…；勾 ZIP 时多页出 zip、单页仍单图
  const name = ZIP_DIRS.has(target)
    ? opts.zipOutput
      ? r.pages > 1
        ? `${stem}${ext}.zip`
        : `${stem}${ext}`
      : `${stem}\\p001${ext}`
    : `${stem}${ext}`
  const dir = opts.keep ? dirOf(r.rel) : ''
  return dir ? `${dir}\\${name}` : name
}

function statusText(status: string): string {
  if (!status || status === 'pending') return '待处理'
  if (status === 'new') return '待处理'
  if (status === 'skip') return '跳过'
  if (status === 'skipped') return '跳过'
  if (status === 'overwrite') return '覆盖'
  if (status === 'merged') return '并入'
  return STATUS_LABELS[status] ?? '待处理'
}

/** 状态列的悬停说明（列宽只有 84px，细节放 title） */
function statusHint(status: string): string {
  if (status === 'skip' || status === 'skipped') return '输出文件已存在，本次跳过（不算失败）'
  if (status === 'overwrite') return '输出文件已存在，本次覆盖'
  if (status === 'new') return '输出文件不存在，将新建'
  if (status === 'merged') return '并入本批合并产物（只有第一行出文件）'
  return ''
}

function statusTone(status: string): string {
  if (status === 'running') return 'text-blue-600'
  if (status === 'done') return 'text-emerald-600'
  if (status === 'error') return 'text-red-600'
  if (status === 'skip' || status === 'skipped') return 'text-amber-600'
  if (status === 'overwrite') return 'text-emerald-600'
  if (status === 'merged') return 'text-muted-foreground/70'
  return 'text-muted-foreground'
}

export interface ConvertPageProps {
  tasks: TaskSummary[]
  outputDir: string
  onOutputDirChange: (d: string) => void
  onSubmitted: (taskId: string) => void
  onOpenResults: (taskId?: string) => void
  /** 跳到「使用帮助」页（首次使用引导里的入口） */
  onOpenHelp?: () => void
}

/** 「停止」的二次确认窗口：4 秒内再点一次才真的取消任务 */
const STOP_CONFIRM_MS = 4000

/** 选项行的一整份快照（切页签缓存 / 恢复都用它） */
interface ConvertOpt {
  dpi: string
  quality: string
  fmt: OutputFormat
  merge: boolean
  autoRotate: boolean
  rotateDeg: string
  keepStructure: boolean
  skipExisting: boolean
  overwrite: boolean
  /** 逐页出图方向是否打 zip；默认 false = 每个源文件一个同名文件夹 */
  zipOutput: boolean
}

/** 默认选项：DPI / 质量取设置页保存的本机偏好 */
function defaultOpt(): ConvertOpt {
  return {
    dpi: String(readNumPref(PREF.dpi, 300)),
    quality: String(readNumPref(PREF.quality, 80)),
    fmt: 'searchable',
    merge: false,
    autoRotate: true,
    rotateDeg: '0',
    keepStructure: true,
    skipExisting: false,
    overwrite: true,
    zipOutput: false,
  }
}

/**
 * 通用转换：与批量合并页同一套操作流——
 * 路径行（原图像存储文件夹 / 输出根目录）→ 选项行（方向·格式·结构）→
 * 待转换清单（含预测输出路径）→ 预览 / 开始 / 停止 / 结果 / 导出。
 * 输出按原目录结构与原文件名落盘，只换扩展名（§6.1）。
 */
export function ConvertPage({
  tasks,
  outputDir,
  onOutputDirChange,
  onSubmitted,
  onOpenResults,
  onOpenHelp,
}: ConvertPageProps) {
  // 只读一次：loadTab 会摸 localStorage，别在每次渲染里都读
  const initRef = useRef<Record<string, unknown> | null | undefined>(undefined)
  if (initRef.current === undefined) initRef.current = loadTab('convert')
  const cached = initRef.current
  const [files, setFiles] = useState<File[]>(() =>
    Array.isArray(cached?.pickedFiles) ? (cached.pickedFiles as File[]) : [],
  )
  const [folder, setFolder] = useState(() =>
    typeof cached?.folder === 'string' ? cached.folder : '',
  )
  const [outFolder, setOutFolder] = useState(outputDir)
  const [scan, setScan] = useState<ScanResult | null>(() => (cached?.scan as ScanResult) ?? null)
  const [scanning, setScanning] = useState(false)
  const [desktop, setDesktop] = useState(() => api.isDesktop())
  const targetId = useId()
  const targetLabelId = useId()
  const fmtId = useId()
  const fmtLabelId = useId()
  const [target, setTarget] = useState<TargetKey>(() => {
    const t = cached?.target
    return typeof t === 'string' && isTargetKey(t) ? t : 'image2pdf'
  })
  const [manualPick, setManualPick] = useState(() => cached?.manualPick === true)
  const firstOpt = { ...defaultOpt(), ...((cached?.opt as Partial<ConvertOpt> | undefined) ?? {}) }
  const [dpi, setDpi] = useState(() => firstOpt.dpi)
  const [quality, setQuality] = useState(() => firstOpt.quality)
  const [fmt, setFmt] = useState<OutputFormat>(() => firstOpt.fmt)
  const [merge, setMerge] = useState(() => firstOpt.merge)
  const [autoRotate, setAutoRotate] = useState(() => firstOpt.autoRotate)
  const [rotateDeg, setRotateDeg] = useState(() => firstOpt.rotateDeg)
  const [keepStructure, setKeepStructure] = useState(() => firstOpt.keepStructure)
  const [skipExisting, setSkipExisting] = useState(() => firstOpt.skipExisting)
  const [overwrite, setOverwrite] = useState(() => firstOpt.overwrite)
  const [zipOutput, setZipOutput] = useState(() => firstOpt.zipOutput)
  const [busy, setBusy] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [taskId, setTaskId] = useState(() =>
    typeof cached?.taskId === 'string' ? cached.taskId : '',
  )
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [previewing, setPreviewing] = useState(false)
  /** 转换选项默认收起：把版面让给待转换清单，需要改参数时再展开 */
  const [optOpen, setOptOpen] = useState<boolean>(() => cached?.optOpen === true)
  const [confirmStop, setConfirmStop] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const dirRef = useRef<HTMLInputElement>(null)
  // in-flight 锁：setBusy 之后按钮才禁用，同一帧双击会建两个任务
  const submitLock = useRef(false)
  const stopTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  // 选项快照：写回切页签缓存用（拆成依赖，避免每帧重存）
  const optSnap = useMemo<ConvertOpt>(
    () => ({ dpi, quality, fmt, merge, autoRotate, rotateDeg, keepStructure,
             skipExisting, overwrite, zipOutput }),
    [dpi, quality, fmt, merge, autoRotate, rotateDeg, keepStructure,
     skipExisting, overwrite, zipOutput],
  )

  // 切页签会把本页卸载（App.tsx 条件渲染）：状态写回 lib/tabState，回来时清单还在
  useEffect(() => {
    saveTab(
      'convert',
      { target, manualPick, pickedFiles: files, folder, scan, opt: optSnap, taskId, optOpen },
      ['target', 'folder', 'opt', 'optOpen'],
    )
  }, [target, manualPick, files, folder, scan, optSnap, taskId, optOpen])

  useEffect(() => setOutFolder(outputDir), [outputDir])
  // 桌面桥是页面加载后才注入的：就绪后切到桌面模式（原生对话框 + 路径源）
  useEffect(() => api.onDesktopReady(() => setDesktop(true)), [])
  useEffect(() => {
    return () => {
      if (stopTimer.current) clearTimeout(stopTimer.current)
    }
  }, [])

  const sourceKind: 'none' | 'folder' | 'upload' = scan
    ? 'folder'
    : files.length
      ? 'upload'
      : 'none'
  const hasSource = sourceKind !== 'none'
  const task = useMemo(() => tasks.find((t) => t.id === taskId) ?? null, [tasks, taskId])
  const running = !!task && (task.status === 'running' || task.status === 'queued')
  /** 路径框已改但还没重新扫描（回车/点「扫描」才提交）：清单与页数还是旧目录的，不能开始 */
  const sourceStale = sourceKind === 'folder' && (!scan || scan.folder !== folder.trim())

  const addFiles = useCallback((list: FileList | null) => {
    if (!list || list.length === 0) return
    const picked: File[] = []
    for (const f of Array.from(list)) {
      if (ACCEPT.includes(`.${extOf(f.name)}`)) picked.push(f)
    }
    if (picked.length === 0) {
      toast.error(`不支持的文件类型，仅支持 ${ACCEPT.join(' / ')}`)
      return
    }
    setScan(null)
    setFolder('')
    setPreview(null)
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`))
      const add = picked.filter((f) => !seen.has(`${f.name}:${f.size}`))
      return add.length ? [...prev, ...add] : prev
    })
  }, [])

  const rows = useMemo<Row[]>(() => {    if (scan) {
      return scan.files.map((f, i) => ({
        key: `s${i}:${f.path}`,
        name: f.name,
        rel: f.rel || f.name,
        kind: f.kind || extOf(f.name),
        size: f.size,
        pages: f.pages,
        outPath: '',
        status: 'pending',
        issues: [],
      }))
    }
    return files.map((f, i) => {
      const ext = extOf(f.name)
      const rel = (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name
      return {
        key: `f${i}:${f.name}:${f.size}`,
        name: f.name,
        rel,
        kind: ext,
        size: f.size,
        pages: ONE_PAGE.has(ext) ? 1 : -1,
        outPath: '',
        status: 'pending',
        issues: [],
      }
    })
  }, [scan, files])

  /** 合并模式下的产物名：路径式用源目录名，上传模式后端仍用「合并文档」 */
  const mergedName = useMemo(() => {
    if (!scan?.folder) return '合并文档'
    const segs = scan.folder.replace(/\//g, '\\').split('\\').filter(Boolean)
    return segs[segs.length - 1] || '合并文档'
  }, [scan])

  const view = useMemo<Row[]>(() => {
    const base = rows.map((r) => ({
      ...r,
      outPath: predictOut(r, target, { keep: keepStructure, mergeOn: merge, mergedName, zipOutput }),
    }))
    let next = base
    if (preview?.groups?.length) {
      const byName = new Map<string, PreviewGroup>()
      const byStem = new Map<string, PreviewGroup>()
      for (const g of preview.groups) {
        if (g.name) byName.set(g.name, g)
        if (g.file_no) byStem.set(g.file_no, g)
      }
      next = next.map((r, i) => {
        const g = byName.get(r.name) ?? byStem.get(stemOf(r.name)) ?? preview.groups[i]
        if (!g) return r
        return {
          ...r,
          status: g.status,
          outPath: g.out_path || r.outPath,
          pages: g.pages > 0 ? g.pages : r.pages,
          issues: g.issues ?? [],
        }
      })
    }
    // 任务状态只回填到与提交时同形状的清单：行数对不上说明清单已变（加/删文件），
    // 旧状态按下标贴会错位（新行显示上一任务的状态）
    if (task && task.files.length > 0 && task.files.length === next.length) {
      next = next.map((r, i) => {
        const f = task.files[i]
        if (!f) return r
        return {
          ...r,
          status: f.status || r.status,
          outPath: f.outputs[0] ?? r.outPath,
          pages: f.pages > 0 ? f.pages : r.pages,
          issues: f.error ? [f.error] : r.issues,
        }
      })
    }
    // 合并模式：整批只出一份，只有第一行承载产物名，其余标「并入上一份」
    if (target === 'image2pdf' && merge) {
      next = next.map((r, i) => (i === 0 ? r : { ...r, outPath: '', status: 'merged' }))
    }
    return next
  }, [rows, target, keepStructure, merge, mergedName, zipOutput, preview, task])

  /** 输出路径展示：剥掉输出根前缀，只显示「相对输出目录」的部分（与清单列语义一致） */
  const outRoots = useMemo(() => {
    const list = [preview?.out_root, task?.out_dir, outFolder]
      .map((p) => (p || '').trim())
      .filter(Boolean) as string[]
    return list.sort((a, b) => b.length - a.length)
  }, [preview, task, outFolder])

  const shortOut = useCallback(
    (p: string): string => {
      if (!p) return ''
      for (const root of outRoots) {
        if (p.toLowerCase().startsWith(root.toLowerCase())) {
          return p.slice(root.length).replace(/^[\\/]+/, '')
        }
      }
      return p
    },
    [outRoots],
  )

  const hasPdfSource = useMemo(
    () => rows.some((r) => r.kind === 'pdf' || /\.pdf$/i.test(r.name)),
    [rows],
  )

  // 按文件类型自动推荐方向；用户手动选过则不覆盖
  useEffect(() => {
    if (manualPick || rows.length === 0) return
    setTarget(hasPdfSource ? 'pdf2png' : 'image2pdf')
  }, [hasPdfSource, manualPick, rows.length])

  // 整窗拖拽：窗口任意位置松手都算添加（浏览器模式的上传入口）
  useEffect(() => {
    let depth = 0
    const onEnter = () => {
      depth += 1
      setDragging(true)
    }
    const onLeave = () => {
      depth = Math.max(0, depth - 1)
      if (depth === 0) setDragging(false)
    }
    const onOver = (e: DragEvent) => e.preventDefault()
    const onDrop = (e: DragEvent) => {
      e.preventDefault()
      depth = 0
      setDragging(false)
      addFiles(e.dataTransfer?.files ?? null)
    }
    window.addEventListener('dragenter', onEnter)
    window.addEventListener('dragleave', onLeave)
    window.addEventListener('dragover', onOver)
    window.addEventListener('drop', onDrop)
    return () => {
      window.removeEventListener('dragenter', onEnter)
      window.removeEventListener('dragleave', onLeave)
      window.removeEventListener('dragover', onOver)
      window.removeEventListener('drop', onDrop)
    }
  }, [addFiles])

  const totalSize = useMemo(() => rows.reduce((s, r) => s + r.size, 0), [rows])
  const totalPages = useMemo(
    () => rows.reduce((s, r) => s + (r.pages > 0 ? r.pages : 0), 0),
    [rows],
  )

  /* ---------------- 路径与扫描 ---------------- */
  const scanFolder = useCallback(async (path: string) => {
    const p = path.trim()
    if (!p) return
    setScanning(true)
    try {
      const r = await api.scanFolder(p, true)
      setScan(r)
      setFiles([])
      setPreview(null)
      if (r.files.length === 0) {
        toast.warning('没找到可处理的图像/PDF：支持 TIF/TIFF、PDF、PNG、JPG、BMP、WebP，请确认目录选对')
      } else {
        toast.success(
          `扫描完成：${r.files.length} 个文件 / ${r.total_pages} 页 / ${r.folders.length} 个目录`,
        )
      }
    } catch (e) {
      toast.error(`扫描失败：${errText(e)}`)
    } finally {
      setScanning(false)
    }
  }, [])

  const commitFolder = () => {
    const p = folder.trim()
    if (!p) {
      setScan(null)
      setPreview(null)
      return
    }
    if (scan?.folder === p) return
    void scanFolder(p)
  }

  // ?folder=<绝对路径> 深链：带目录参数启动（或把文件夹拖到 exe 上）时直接扫该目录
  useEffect(() => {
    const params = new URLSearchParams(location.search)
    const q = (params.get('folder') || '').trim()
    if (!q) return
    setFolder(q)
    void scanFolder(q)
    params.delete('folder')
    const qs = params.toString()
    history.replaceState(null, '', location.pathname + (qs ? `?${qs}` : ''))
  }, [scanFolder])

  const pickFolder = async () => {
    if (desktop) {
      const p = await api.pickFolder(folder.trim())
      if (!p) return
      setFolder(p)
      await scanFolder(p)
      return
    }
    dirRef.current?.click()
  }

  const pickOutput = async () => {
    if (!desktop) {
      toast.info('浏览器模式：请直接输入服务端可写的绝对路径')
      return
    }
    const p = await api.pickFolder(outFolder.trim())
    if (!p) return
    setOutFolder(p)
    await saveOutput(p)
  }

  const saveOutput = async (next: string) => {
    const p = (next || '').trim()
    // 空串：提示并回填当前已保存的输出根（否则点开始又会静默写回旧目录）
    if (!p) {
      toast.error('输出目录不能为空')
      setOutFolder(outputDir)
      return
    }
    if (p === outputDir) return
    try {
      const r = await api.saveConfig(p)
      onOutputDirChange(r.output_dir)
      toast.success('输出目录已保存')
    } catch (e) {
      // 非法路径留在框里，让用户就地改
      toast.error(`保存输出目录失败：${errText(e)}`)
    }
  }

  const clearAll = () => {
    // 运行中清空 = 又一个「结束」式泄露：任务不会停，但本页失去「停止」入口且守卫失效
    if (running) {
      toast.error('任务运行中不能清空：清空不会停止任务，反而会让本页失去「停止」入口；请先等它结束或「停止」')
      return
    }
    setFiles([])
    setScan(null)
    setFolder('')
    setManualPick(false)
    setPreview(null)
    setTaskId('')
  }

  const removeRow = (i: number) => {
    setFiles((prev) => prev.filter((_, j) => j !== i))
    setPreview(null)
  }

  /* ---------------- 预览 ---------------- */
  const buildOptions = useCallback((): Record<string, unknown> => {
    const opts: Record<string, unknown> = {
      dpi: Number(dpi) || 300,
      keep_structure: keepStructure,
      auto_rotate: autoRotate,
      rotate_deg: Number(rotateDeg) || 0,
      skip_existing: skipExisting,
      overwrite,
      zip_output: zipOutput,
    }
    if (target === 'image2pdf') {
      opts.jpeg_quality = Number(quality) || 80
      opts.output_format = fmt
      if (merge) opts.merge = true
    }
    return opts
  }, [dpi, quality, target, fmt, merge, keepStructure, skipExisting, overwrite,
      autoRotate, rotateDeg, zipOutput])

  const runPreview = async () => {
    if (sourceKind !== 'folder') {
      toast.info('预览需要本机文件夹路径（浏览器上传模式在提交后由后端解析）')
      return
    }
    setPreviewing(true)
    try {
      const r = await api.previewTask({
        target,
        source_folder: folder.trim(),
        options: buildOptions(),
      })
      setPreview(r)
      toast.success(
        `预览：${r.total_groups} 份产物 / ${r.total_pages} 页${r.skipped ? ` / 跳过 ${r.skipped}` : ''}`,
      )
      if (r.warnings?.length) toast.warning(r.warnings.slice(0, 3).join('；'))
    } catch (e) {
      toast.error(`预览失败：${errText(e)}`)
    } finally {
      setPreviewing(false)
    }
  }

  /* ---------------- 提交 ---------------- */
  const submit = async () => {
    if (submitLock.current) return
    if (running) {
      toast.error('当前批次正在运行：等它结束或先「停止」，再开始新一批（重复开始会重复整批任务）')
      return
    }
    // 路径框改了但还没重扫：提交的目录与清单校验的数据不是同一份，先重扫再让用户开始
    if (sourceKind === 'folder' && scan?.folder !== folder.trim()) {
      toast.error('路径已修改但还没重新扫描：正在重新扫描，完成后请核对清单再点「开始转换」')
      void scanFolder(folder.trim())
      return
    }
    if (!hasSource) {
      toast.error('请先选择文件夹或添加文件')
      return
    }
    submitLock.current = true
    setBusy(true)
    try {
      const options = buildOptions()
      const r =
        sourceKind === 'folder'
          ? await api.submitFolder(folder.trim(), target, options)
          : await api.submit(files, target, options)
      setTaskId(r.task_id)
      // 不再弹「本次结果」面板：待转换清单本身就是逐行状态视图（任务进度实时回填到每行）
      if (r.deduped) {
        // 后端幂等去重命中：同指纹批次已在排队/运行，直接转跟既有任务
        toast.info(`该批次已在运行（${r.task_id}），未重复提交`, {
          action: { label: '任务队列', onClick: () => onSubmitted(r.task_id) },
          duration: 8000,
        })
      } else {
        toast.success(`已开始转换：${DIR_LABELS[target]}（${rows.length} 个文件）`, {
          action: { label: '任务队列', onClick: () => onSubmitted(r.task_id) },
          duration: 8000,
        })
      }
    } catch (e) {
      toast.error(`提交失败：${errText(e)}`)
    } finally {
      submitLock.current = false
      setBusy(false)
    }
  }

  /** 真正取消任务（停止 = 当前批次结束，已产出文件保留，不可续跑） */
  const stopTask = async () => {
    if (!taskId) return
    try {
      await api.cancel(taskId)
      toast.success('已停止：当前批次结束，已产出文件保留，不可续跑')
    } catch (e) {
      toast.error(`停止失败：${errText(e)}`)
    }
  }

  /** 「停止」按钮：4 秒内再点一次才真的取消，避免误点把整批作废 */
  const onStopClick = () => {
    if (!taskId) return
    if (stopTimer.current) {
      clearTimeout(stopTimer.current)
      stopTimer.current = null
    }
    if (!confirmStop) {
      setConfirmStop(true)
      stopTimer.current = setTimeout(() => {
        setConfirmStop(false)
        stopTimer.current = null
      }, STOP_CONFIRM_MS)
      return
    }
    setConfirmStop(false)
    void stopTask()
  }

  const exportLog = async () => {
    if (!taskId) return
    try {
      const text = await api.taskLog(taskId)
      const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${taskId}.log`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      toast.error(`导出日志失败：${errText(e)}`)
    }
  }

  /** 导出「文件名 → 页数」清单：有任务导任务清单，否则导当前扫描结果 */
  const exportList = async () => {
    try {
      if (taskId) {
        await api.exportTask(taskId)
        toast.success('已导出任务清单')
        return
      }
      if (!scan?.files.length) {
        toast.error('先扫描原图像存储文件夹')
        return
      }
      await api.exportScan(scan.files)
      toast.success(`已导出扫描清单（${scan.files.length} 个文件）`)
    } catch (e) {
      toast.error(`导出清单失败：${errText(e)}`)
    }
  }

  const sourceHint = scan
    ? `${scan.files.length} 个文件 · ${scan.total_pages} 页 · ${scan.folders.length} 个目录`
    : ''

  const outHint = EXT[target]
    ? `${DIR_LABELS[target]} · 产物 ${EXT[target]}${
        ZIP_DIRS.has(target) ? (zipOutput ? '（多页打包 zip）' : '（每份源文件一个文件夹）') : ''
      }`
    : ''

  /** 选项区收起时，段头摘要要让用户不用展开就知道当前参数 */
  const optSummary = useMemo(() => {
    const parts: string[] = [outHint]
    if (target === 'image2pdf') parts.push(OUTPUT_FORMAT_LABELS[fmt])
    parts.push(`${dpi || '300'} DPI`)
    if (target === 'image2pdf') parts.push(`质量 ${quality || '80'}`)
    parts.push(keepStructure ? '保持结构' : '平铺到输出根')
    if (autoRotate) parts.push('自动转正')
    if (rotateDeg !== '0') parts.push(`转 ${rotateDeg}°`)
    if (target === 'image2pdf' && merge) parts.push('合并为一份')
    if (ZIP_DIRS.has(target) && zipOutput) parts.push('打 ZIP')
    if (skipExisting) parts.push('跳过已存在')
    if (overwrite) parts.push('覆盖')
    return parts.join(' · ')
  }, [outHint, target, fmt, dpi, quality, keepStructure, autoRotate, rotateDeg, merge, zipOutput, skipExisting, overwrite])

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
      {dragging && (
        <div className="border-primary bg-primary/5 pointer-events-none fixed inset-0 z-50 flex items-center justify-center border-2 border-dashed">
          <div className="bg-card flex items-center gap-2 rounded-[4px] border px-3 py-1.5 text-[12px] font-medium shadow-sm">
            <Upload className="size-4" />
            松手即可添加文件
          </div>
        </div>
      )}

      <PageToolbar
        title="通用转换"
        summary={
          rows.length
            ? `${DIR_LABELS[target]} · ${rows.length} 个文件 · ${fmtSize(totalSize)}`
            : '选文件夹路径，或拖拽文件到窗口任意位置'
        }
        actions={
          <>
            <Button
              size="sm"
              variant="outline"
              disabled={!hasSource || previewing}
              onClick={() => void runPreview()}
              title="不写盘、不做 OCR，只算出将产出什么"
            >
              {previewing ? (
                <LoaderCircle className="size-4 animate-spin" />
              ) : (
                <Eye className="size-4" />
              )}
              预览
            </Button>
            <Button
              size="sm"
              variant="default"
              disabled={busy || !hasSource || running || sourceStale}
              title={
                running
                  ? '当前批次正在运行：等它结束或先「停止」，再开始新一批（重复开始会重复整批任务）'
                  : sourceStale
                    ? '路径已修改但还没重新扫描：先点「扫描」或按回车刷新清单，再开始'
                    : undefined
              }
              onClick={() => void submit()}
            >
              {busy ? <LoaderCircle className="size-4 animate-spin" /> : <Play className="size-4" />}
              开始转换
            </Button>
            <Button
              size="sm"
              variant={confirmStop ? 'destructive' : 'outline'}
              disabled={!running && !confirmStop}
              title={
                confirmStop
                  ? '再点一次确认停止：当前批次结束，已产出文件保留，不可续跑'
                  : '停止：当前批次结束，已产出文件保留（不可续跑），需二次确认'
              }
              onClick={onStopClick}
            >
              <Ban className="size-4" />
              {confirmStop ? '确认停止' : '停止'}
            </Button>
            <FileActions
              actions={[
                {
                  label: '导出清单',
                  icon: FileSpreadsheet,
                  disabled: !taskId && !scan?.files.length,
                  title: '导出「文件名 → 页数」Excel 清单',
                  onSelect: () => void exportList(),
                },
                {
                  label: '导出日志',
                  icon: Download,
                  disabled: !taskId,
                  onSelect: () => void exportLog(),
                },
              ]}
            />
          </>
        }
      >
        <div className="flex items-center gap-2">
          <label id={targetLabelId} htmlFor={targetId} className="font-medium text-[13px]">转换方向</label>
          <Select
            items={TARGET_ITEMS}
            value={target}
            onValueChange={(v) => {
              if (typeof v === 'string' && isTargetKey(v)) {
                setTarget(v)
                setManualPick(true)
                setPreview(null)
              }
            }}
          >
            <SelectTrigger
              id={targetId}
              aria-labelledby={targetLabelId}
              size="sm"
              className="w-40 text-[13px] data-[size=sm]:rounded-[4px]"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {TARGET_ITEMS.map((it) => (
                <SelectItem key={it.value} value={it.value}>
                  {it.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <label className="ml-1 flex items-center gap-2 text-[13px]">
          <span className="font-medium">DPI</span>
          <Input
            type="number"
            min={72}
            max={600}
            value={dpi}
            onChange={(e) => setDpi(e.target.value)}
            className="h-7 w-20 rounded-[4px] px-2 py-0 text-[13px] md:text-[13px]"
          />
        </label>
      </PageToolbar>

      <FirstRunGuide onOpenHelp={onOpenHelp} />

      <FolderBar
        source={folder}
        sourceLocked={false}
        sourceHint={sourceHint}
        onSourceChange={(v) => {
          setFolder(v)
          if (!v.trim()) setScan(null)
        }}
        onSourceCommit={commitFolder}
        onScan={() => {
          // 「扫描」按钮强制重扫（含同目录）：目录里新添/删除了文件也能刷新统计
          const f = folder.trim()
          if (f) void scanFolder(f)
        }}
        onPickSource={() => void pickFolder()}
        scanning={scanning}
        output={outFolder}
        outputLabel="输出根目录"
        onOutputChange={setOutFolder}
        onOutputCommit={() => void saveOutput(outFolder)}
        onPickOutput={() => void pickOutput()}
        desktop={desktop}
      />

      {/* 转换选项可收起：默认收起把版面让给待转换清单；段头摘要显示当前关键参数 */}
      <Section
        title="转换选项"
        summary={optSummary}
        collapsible
        open={optOpen}
        onOpenChange={setOptOpen}
        className="shrink-0 border-b"
      >
        <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 bg-card px-3 py-2 text-[13px] sm:px-4">
          {target === 'image2pdf' && (
            <>
              <div className="flex items-center gap-2">
                <label
                  id={fmtLabelId}
                  htmlFor={fmtId}
                  className="font-medium"
                  title="双层PDF = 图像层 + 不可见文本层（可搜索，做 OCR）；普通PDF 不做 OCR，速度快"
                >
                  输出格式
                </label>
                <Select
                  items={FMT_ITEMS}
                  value={fmt}
                  onValueChange={(v) => {
                    if (v === 'searchable' || v === 'pdf') setFmt(v)
                  }}
                >
                  <SelectTrigger
                    id={fmtId}
                    aria-labelledby={fmtLabelId}
                    size="sm"
                    className="w-40 text-[13px] data-[size=sm]:rounded-[4px]"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FMT_ITEMS.map((it) => (
                      <SelectItem key={it.value} value={it.value}>
                        {it.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <label className="flex items-center gap-2">
                <span className="font-medium">质量</span>
                <Input
                  type="number"
                  min={50}
                  max={95}
                  value={quality}
                  onChange={(e) => setQuality(e.target.value)}
                  className="h-7 w-16 rounded-[4px] px-2 py-0 text-[13px] md:text-[13px]"
                />
              </label>
            </>
          )}

          <label
            className="flex shrink-0 items-center gap-1"
            title="保留源目录层级：输出/<相对目录>/<原文件名>.<新扩展>；取消勾选则全部平铺到输出根"
          >
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={keepStructure}
              onChange={(e) => {
                setKeepStructure(e.target.checked)
                setPreview(null)
              }}
            />
            保持文件夹结构
          </label>
          <label
            className="flex shrink-0 items-center gap-1"
            title="按 EXIF 方向标签与文字方向自动把侧躺 90/270 的图转正（产物页面跟着正过来）；关掉则保持源方向"
          >
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={autoRotate}
              onChange={(e) => {
                setAutoRotate(e.target.checked)
                setPreview(null)
              }}
            />
            自动转正
          </label>
          <Select
            items={ROT_ITEMS}
            value={rotateDeg}
            onValueChange={(v) => {
              if (v) setRotateDeg(v)
              setPreview(null)
            }}
          >
            <SelectTrigger
              size="sm"
              className="w-32 text-[13px] data-[size=sm]:rounded-[4px]"
              aria-label="手动旋转方向"
              title="人工兜底：整批先顺时针再转这个角度（自动转正之前生效），用于 180° 倒置等自动判不出的情况"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ROT_ITEMS.map((it) => (
                <SelectItem key={it.value} value={it.value}>
                  {it.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {target === 'image2pdf' && (
            <label className="flex shrink-0 items-center gap-1" title="整批合成一份 PDF，名字取源文件夹名">
              <input
                type="checkbox"
                className="size-4 accent-primary"
                checked={merge}
                onChange={(e) => {
                  setMerge(e.target.checked)
                  setPreview(null)
                }}
              />
              合并为一个 PDF
            </label>
          )}
          {ZIP_DIRS.has(target) && (
            <label
              className="flex shrink-0 items-center gap-1"
              title="逐页出图（PDF→PNG/JPG、TIFF→PNG）：不勾选时每个源文件单独建一个同名文件夹（<原名>\p001.png…）；勾选后多页源打成一个 <原名>.png.zip（解压同样是 <原名>\p001.png…），单页源仍是一张图"
            >
              <input
                type="checkbox"
                className="size-4 accent-primary"
                checked={zipOutput}
                onChange={(e) => {
                  setZipOutput(e.target.checked)
                  setPreview(null)
                }}
              />
              压缩成 ZIP
            </label>
          )}
          <label className="flex shrink-0 items-center gap-1" title="产物已存在则跳过（状态=跳过）">
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={skipExisting}
              onChange={(e) => setSkipExisting(e.target.checked)}
            />
            跳过已存在
          </label>
          <label className="flex shrink-0 items-center gap-1" title="产物已存在则覆盖（优先于跳过）">
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={overwrite}
              onChange={(e) => setOverwrite(e.target.checked)}
            />
            覆盖
          </label>
        </div>
      </Section>

      <Section
        title="待转换清单"
        summary={
          rows.length
            ? `${rows.length} 个 · ${fmtSize(totalSize)} · ${
                sourceKind === 'folder' ? '路径模式' : '上传模式'
              }${preview ? ' · 已预览' : ''}`
            : '支持 PNG / JPG / TIFF（多页）/ PDF，可整窗拖拽'
        }
        actions={
          <>
            {sourceKind === 'folder' && (
              <Button
                size="xs"
                variant="ghost"
                disabled={scanning}
                onClick={() => void scanFolder(folder)}
              >
                <RefreshCw className="size-4" />
                重新扫描
              </Button>
            )}
            {sourceKind === 'upload' && (
              <Button size="xs" variant="ghost" onClick={() => fileRef.current?.click()}>
                <Upload className="size-4" />
                添加文件
              </Button>
            )}
            {rows.length > 0 && (
              <Button
                size="xs"
                variant="ghost"
                disabled={running}
                title={running ? '任务运行中不能清空（会失去本页「停止」入口）' : '清空文件列表与扫描结果'}
                onClick={clearAll}
              >
                <Trash className="size-4" />
                清空
              </Button>
            )}
          </>
        }
        className="min-h-0 flex-1 border-b"
      >
        <DenseTable
          cols={COLS}
          isEmpty={rows.length === 0}
          empty={
            <EmptyHint
              icon={Upload}
              title="拖拽文件/文件夹到这里，或填「原图像存储文件夹」后点扫描"
              hint="桌面窗口可直接读本机目录；上传模式与 PDF / 多页 TIFF 的页数在提交后由后端解析"
            />
          }
        >
          {view.map((r, i) => (
            <tr key={r.key} data-state={r.status === 'error' ? 'error' : undefined}>
              <td className="num text-muted-foreground text-right">{i + 1}</td>
              <td title={r.outPath ? `源：${r.rel}\n输出：${r.outPath}` : r.rel}>
                <div className="flex min-w-0 items-center gap-1.5">
                  <FileText className="text-muted-foreground size-3.5 shrink-0" />
                  <span className="min-w-0 truncate">{r.name}</span>
                </div>
              </td>
              <td className="text-muted-foreground" title={r.rel}>
                {r.rel}
              </td>
              <td>
                <span className="text-muted-foreground text-[11px]">
                  {r.kind ? r.kind.toUpperCase() : '—'}
                </span>
              </td>
              <td className="num text-right">{r.pages > 0 ? r.pages : '—'}</td>
              <td className="num text-right">{fmtSize(r.size)}</td>
              <td className={cn('whitespace-nowrap', statusTone(r.status))} title={statusHint(r.status)}>
                {statusText(r.status)}
              </td>
              <td className="text-muted-foreground" title={r.outPath}>
                <span className="truncate">
                  {r.outPath ? (
                    <>
                      <span className="text-muted-foreground/60">→ </span>
                      <span className="text-emerald-700/90">{shortOut(r.outPath)}</span>
                    </>
                  ) : (
                    '—'
                  )}
                </span>
              </td>
              <td className="text-center">
                <Button
                  size="xs"
                  variant="ghost"
                  className="h-[22px] w-[22px] px-0"
                  title={sourceKind === 'folder' ? '路径模式以文件夹为准，移除不会影响提交' : '从列表移除'}
                  disabled={sourceKind === 'folder'}
                  onClick={() => removeRow(i)}
                >
                  <Trash className="size-3.5" />
                </Button>
              </td>
            </tr>
          ))}
        </DenseTable>
      </Section>

      <div
        data-slot="page-footer"
        className="bg-card text-muted-foreground flex h-6 shrink-0 items-center gap-2 border-t px-2 text-[11px]"
      >
        <span>
          共 <b className="num text-foreground">{rows.length}</b> 个文件
        </span>
        <span className="text-border">·</span>
        <span className="num">
          合计 <b className="text-foreground">{fmtSize(totalSize)}</b>
        </span>
        <span className="text-border">·</span>
        <span className="num">{totalPages} 页</span>
        <span className="text-border">·</span>
        <span className="truncate">
          方向 <b className="text-foreground">{DIR_LABELS[target]}</b>
          {target === 'image2pdf' && ` · ${OUTPUT_FORMAT_LABELS[fmt]}`}
          {manualPick ? '（手动）' : rows.length ? '（自动推荐）' : ''}
        </span>
        <span className="min-w-0 truncate" title={outFolder}>
          输出 <span className="font-mono">{outFolder || '—'}</span>
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {task && (
            <span className="text-muted-foreground truncate">
              {task.id} · {STATUS_LABELS[task.status] ?? task.status}
            </span>
          )}
          {task && (
            <Button
              size="xs"
              variant="ghost"
              className="h-5 px-1.5"
              title="打开本次任务的输出文件夹"
              onClick={() => api.openFolder(task.id).catch(() => toast.error('打开文件夹失败'))}
            >
              <FolderOpen className="size-4" />
              打开文件夹
            </Button>
          )}
          <Button
            size="xs"
            variant="ghost"
            className="h-5 px-1.5"
            disabled={!task}
            title="在「结果与预览」页查看本次任务的产物"
            onClick={() => onOpenResults(taskId || undefined)}
          >
            <ListChecks className="size-4" />
            结果
          </Button>
        </div>
      </div>

      <input
        ref={fileRef}
        type="file"
        multiple
        accept={ACCEPT.join(',')}
        className="hidden"
        onChange={(e) => {
          addFiles(e.target.files)
          e.target.value = ''
        }}
      />
      <input
        ref={(el) => {
          if (el) {
            el.setAttribute('webkitdirectory', '')
            el.setAttribute('directory', '')
          }
          dirRef.current = el
        }}
        type="file"
        multiple
        className="hidden"
        onChange={(e) => {
          addFiles(e.target.files)
          e.target.value = ''
        }}
      />
    </div>
  )
}
