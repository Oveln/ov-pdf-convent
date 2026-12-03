import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { toast } from 'sonner'

import { FolderBar } from '@/components/archive/FolderBar'
import { ReviewDialog } from '@/components/archive/ReviewDialog'
import type { ReviewBlocker, ReviewRow } from '@/components/archive/ReviewDialog'
import { ConvertFilesDialog } from '@/components/convert/ConvertFilesDialog'
import { ConvertParamsDialog } from '@/components/convert/ConvertParamsDialog'
import type { ConvertOpt } from '@/components/convert/ConvertParamsDialog'
import { MoreMenu } from '@/components/shell/more-menu'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { errText } from '@/components/archive/format'
import { PREF, readNumPref } from '@/components/dense/prefs'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm'
import { api, buildSnapshot } from '@/lib/api'
import { loadTab, saveTab } from '@/lib/tabState'
import type { PreviewResult, ScanResult, TaskSummary } from '@/lib/types'
import { cn } from 'cn'

// ─────────────────────────────────────────────────────────────
// 通用转换页（设计 §4）：六方向固定单选（2 行 × 3 列，改方向不重扫磁盘，
// 复用扫描元数据前端重算）；页面只留 4 个按钮 = 选择目录 / 更改输出 / 更多 /
// 开始转换；DPI 等参数收进「转换参数」对话框；逐文件明细收进「查看文件」，
// 页面只给默认批次摘要（文件数 / 页数 / 类型分布 / 异常数）。
// ─────────────────────────────────────────────────────────────

export interface ConvertPageProps {
  tasks: TaskSummary[]
  outputDir: string
  onOutputDirChange: (d: string) => void
  onSubmitted: (taskId: string) => void
  onOpenResults: (taskId?: string) => void
  /** 跳到「使用帮助」页（保留接口，本页已把提示条移除，设计 §4） */
  onOpenHelp?: () => void
}

/** 后端 `POST /api/tasks` 的 target 取值（与 pipeline 支持的六方向一一对应） */
type ConvertTarget = 'image2pdf' | 'pdf2png' | 'pdf2jpg' | 'pdf2tiff' | 'tiff2png' | 'png2tiff'

const TARGET_KEYS: ConvertTarget[] = [
  'image2pdf',
  'pdf2png',
  'pdf2jpg',
  'pdf2tiff',
  'tiff2png',
  'png2tiff',
]

const DIR_LABELS: Record<ConvertTarget, string> = {
  image2pdf: '图像 → PDF',
  pdf2png: 'PDF → PNG',
  pdf2jpg: 'PDF → JPG',
  pdf2tiff: 'PDF → TIFF',
  tiff2png: 'TIFF → PNG',
  png2tiff: 'PNG → TIFF',
}

const TARGET_HINTS: Record<ConvertTarget, string> = {
  image2pdf: '扫描图 / 图片合成 PDF（可选可搜索文字层）',
  pdf2png: 'PDF 每页转 PNG 图',
  pdf2jpg: 'PDF 每页转 JPG 图',
  pdf2tiff: 'PDF 每页转 TIFF 图',
  tiff2png: 'TIFF 每页转 PNG 图',
  png2tiff: 'PNG 图合成 TIFF',
}

const EXT: Record<ConvertTarget, string> = {
  image2pdf: '.pdf',
  pdf2png: '.png',
  pdf2jpg: '.jpg',
  pdf2tiff: '.tiff',
  tiff2png: '.png',
  png2tiff: '.tiff',
}

/** 逐页出图（多页源 zip 或 _p001 序列）的方向 */
const ZIP_DIRS = new Set<ConvertTarget>(['pdf2png', 'pdf2jpg', 'tiff2png'])

function extOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i <= 0 ? '' : name.slice(i).toLowerCase()
}

function stemOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i <= 0 ? name : name.slice(0, i)
}

function dirOf(rel: string): string {
  const i = rel.lastIndexOf('/')
  const j = rel.lastIndexOf('\\')
  const k = Math.max(i, j)
  return k <= 0 ? '' : rel.slice(0, k)
}

interface Row {
  key: string
  name: string
  /** 相对路径（正斜杠展示） */
  rel: string
  kind: string
  size: number
  pages: number
  outPath: string
  status: 'new' | 'skip' | 'overwrite' | 'done' | 'error' | 'merged' | 'queued' | 'running'
  issues: string[]
}

/** 计划输出路径：与后端目录语义一致（平铺 / 保结构 / 合并 / zip / <stem>/p001 序列） */
function predictOut(
  r: { name: string; rel: string; pages: number },
  target: ConvertTarget,
  o: { keep: boolean; mergeOn: boolean; mergedName: string; zipOutput: boolean },
): string {
  const ext = EXT[target]
  if (target === 'image2pdf' && o.mergeOn) return `${o.mergedName}${ext}`
  const dir = o.keep ? dirOf(r.rel) : ''
  const p = (s: string) => (dir ? `${dir}\\${s}` : s)
  if (ZIP_DIRS.has(target) && o.zipOutput && r.pages > 1) {
    return p(`${stemOf(r.name)}${ext}.zip`)
  }
  if (ZIP_DIRS.has(target) && !o.zipOutput) {
    // 与后端一致（pipeline.py:543）：默认一个源文件一个同名文件夹，代表页 <stem>/p001.<ext>
    return p(`${stemOf(r.name)}\\p001${ext}`)
  }
  return p(`${stemOf(r.name)}${ext}`)
}

const STATUS_TEXT: Record<Row['status'], string> = {
  new: '待转换',
  skip: '跳过',
  overwrite: '覆盖',
  done: '完成',
  error: '失败',
  merged: '已并入',
  queued: '排队中',
  running: '进行中',
}

function statusHint(s: Row['status']): string {
  switch (s) {
    case 'done':
      return '已生成输出文件'
    case 'error':
      return '转换失败，详见本批日志'
    case 'skip':
      return '输出已存在，按同名处理跳过（不算失败）'
    case 'overwrite':
      return '输出已存在，本次将覆盖'
    case 'merged':
      return '本文件已并入合并产物，不单独出文件'
    case 'queued':
      return '已排队，等待处理'
    case 'running':
      return '正在转换'
    default:
      return '尚未开始'
  }
}

function statusTone(s: Row['status']): 'positive' | 'critical' | 'attention' | undefined {
  if (s === 'done') return 'positive'
  if (s === 'error') return 'critical'
  if (s === 'skip' || s === 'overwrite') return 'attention'
  return undefined
}

function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function mergedFolderName(folder: string): string {
  const parts = folder.split(/[\\/]/).filter(Boolean)
  return parts[parts.length - 1] ?? '合并输出'
}

/** 与设置页无关的固定默认值（DPI / 质量取设置页默认值，设计 §4：DPI 移参数对话框） */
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

function buildOptions(o: ConvertOpt): object {
  const base: Record<string, unknown> = {
    dpi: Number(o.dpi) || 300,
    keep_structure: o.keepStructure,
    auto_rotate: o.autoRotate,
    rotate_deg: Number(o.rotateDeg) || 0,
    skip_existing: o.skipExisting,
    overwrite: o.overwrite,
    zip_output: o.zipOutput,
  }
  if (o.fmt === 'searchable') {
    // 图像 → PDF：可搜索层 + JPEG 质量 + 整批合并开关
    base.output_format = 'searchable'
    base.jpeg_quality = Number(o.quality) || 80
    base.merge = o.merge
  }
  return base
}

const TASK_STATUS: Record<string, string> = {
  queued: '排队中',
  running: '进行中',
  done: '已完成',
  error: '失败',
  cancelled: '已取消',
}

export function ConvertPage({
  tasks,
  outputDir,
  onOutputDirChange,
  onSubmitted,
  onOpenResults,
}: ConvertPageProps) {
  // 只读一次：loadTab 会摸 sessionStorage，别在每次渲染里都读
  const initRef = useRef<Record<string, unknown> | null | undefined>(undefined)
  if (initRef.current === undefined) initRef.current = loadTab('convert')
  const cached = initRef.current

  const [target, setTarget] = useState<ConvertTarget>(
    (cached?.target as ConvertTarget) ?? 'image2pdf',
  )
  /** 用户手动选过方向后，自动推荐不再覆盖 */
  const [manualPick, setManualPick] = useState((cached?.manualPick as boolean) ?? false)
  const [srcFolder, setSrcFolder] = useState((cached?.folder as string) ?? '')
  const [outFolder, setOutFolder] = useState(outputDir)
  const [scan, setScan] = useState<ScanResult | null>((cached?.scan as ScanResult) ?? null)
  /** 扫描失败的中文原因（ScanResult 本身没有 error 字段，失败时 scan 置空 + 这里留话） */
  const [scanError, setScanError] = useState('')
  const [scanning, setScanning] = useState(false)
  const [opt, setOpt] = useState<ConvertOpt>((cached?.opt as ConvertOpt) ?? defaultOpt())
  const [optOpen, setOptOpen] = useState(false)
  const [filesOpen, setFilesOpen] = useState(false)
  const [reviewOpen, setReviewOpen] = useState(false)
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [previewStale, setPreviewStale] = useState(false)
  const [taskId, setTaskId] = useState((cached?.taskId as string) ?? '')
  const [submitting, setSubmitting] = useState(false)
  const [stopConfirm, setStopConfirm] = useState(false)
  const [clearConfirm, setClearConfirm] = useState(false)
  const scanSeq = useRef(0)
  const submitLock = useRef(false)
  /** 提交时的输入版本：完成态下再改任何输入，主区应重新出现「开始转换」（§4 可以连续跑多批） */
  const submitRevRef = useRef(0)

  /** 输入版本号：来源 / 表 / 参数 / 输出任一变更 +1，与试算时记录的版本比对 → 「上次核对已失效」 */
  const [inputRev, setInputRev] = useState(0)
  const inputRevRef = useRef(0)
  const previewRevRef = useRef(-1)
  const bumpInput = useCallback(() => {
    inputRevRef.current += 1
    setInputRev(inputRevRef.current)
  }, [])

  const isImage2pdf = target === 'image2pdf'
  const isZipDir = ZIP_DIRS.has(target)
  const task = useMemo(
    () => tasks.find((t) => t.id === taskId) ?? null,
    [tasks, taskId],
  )
  const running = task?.status === 'running' || task?.status === 'queued'
  const finished = task?.status === 'done'
  const failed = task?.status === 'error' || task?.status === 'cancelled'

  /* ---------------- 持久化（切页签不丢） ---------------- */
  useEffect(() => {
    saveTab(
      'convert',
      { target, manualPick, folder: srcFolder, scan, opt, taskId },
      ['target', 'manualPick', 'folder', 'opt', 'taskId'],
    )
  }, [target, manualPick, srcFolder, scan, opt, taskId])

  /* ---------------- 扫描（换目录才扫；改方向不重扫磁盘） ---------------- */
  const scanFolder = useCallback(async (p: string) => {
    const seq = ++scanSeq.current
    setScanning(true)
    setPreview(null)
    setScanError('')
    try {
      const res = await api.scanFolder(p, true)
      if (seq !== scanSeq.current) return // 迟到结果：目录已改，丢弃
      setScan(res)
    } catch (e) {
      if (seq !== scanSeq.current) return
      setScan(null)
      setScanError(errText(e))
    } finally {
      if (seq === scanSeq.current) setScanning(false)
    }
  }, [])

  const onSourceChange = useCallback(
    (v: string) => {
      setSrcFolder(v)
      bumpInput()
      if (!v.trim()) setScan(null)
    },
    [bumpInput],
  )

  const onSourceCommit = useCallback(() => {
    const f = srcFolder.trim()
    if (!f) {
      setScan(null)
      return
    }
    if (scan?.folder === f) return // 同目录未变化：不重复扫
    setTaskId('')
    void scanFolder(f)
  }, [srcFolder, scan?.folder, scanFolder])

  const pickSource = useCallback(async () => {
    const p = await api.pickFolder(srcFolder.trim())
    if (!p) return
    setSrcFolder(p)
    setTaskId('')
    bumpInput()
    await scanFolder(p)
  }, [srcFolder, scanFolder, bumpInput])

  const pickOutput = useCallback(async () => {
    const p = await api.pickFolder(outFolder.trim())
    if (!p) return
    setOutFolder(p)
    try {
      const r = await api.saveConfig(p)
      onOutputDirChange(r.output_dir)
      toast.success('输出目录已保存')
    } catch (e) {
      toast.error(`保存输出目录失败：${errText(e)}`)
    }
  }, [outFolder, onOutputDirChange])

  // 输出框被清空时给提示并回填原值（否则点开始又会静默写回旧目录）
  const commitOutput = useCallback(async () => {
    const next = outFolder.trim()
    if (!next) {
      toast.error('输出目录不能为空')
      setOutFolder(outputDir)
      return
    }
    if (next === outputDir) return
    try {
      const r = await api.saveConfig(next)
      onOutputDirChange(r.output_dir)
      toast.success('输出目录已保存')
    } catch (e) {
      // 非法路径留在框里，让用户就地改（回填会把刚输入的内容吞掉）
      toast.error(`保存输出目录失败：${errText(e)}`)
    }
  }, [outFolder, outputDir, onOutputDirChange])

  /* ---------------- 方向切换：只改 target，不重扫（设计 §4） ---------------- */
  const pickTarget = useCallback(
    (t: ConvertTarget) => {
      setManualPick(true)
      setTarget(t)
      bumpInput()
    },
    [bumpInput],
  )

  // 自动推荐：有 PDF 源 → 默认 PDF → PNG，否则 图像 → PDF；手动选过就不再抢
  useEffect(() => {
    if (manualPick || !scan || scan.files.length === 0) return
    const rec: ConvertTarget = scan.files.some((f) => extOf(f.name) === '.pdf')
      ? 'pdf2png'
      : 'image2pdf'
    if (rec !== target) setTarget(rec)
  }, [manualPick, scan, target])

  /* ---------------- 行表：扫描结果 + 计划输出 + 试算/任务回填 ---------------- */
  const mergedName = useMemo(() => mergedFolderName(srcFolder.trim()), [srcFolder])

  const rows = useMemo<Row[]>(() => {
    if (!scan) return []
    return scan.files.map((f, i) => {
      const rel = (f.rel || f.name).replace(/\\/g, '/')
      const issues: string[] = []
      if (f.pages !== null && f.pages <= 0) issues.push('文件页数异常，可能损坏')
      return {
        key: String(i),
        name: f.name,
        rel,
        kind: f.kind || extOf(f.name) || '(无扩展名)',
        size: f.size,
        pages: f.pages ?? 1,
        outPath: predictOut(
          { name: f.name, rel, pages: f.pages ?? 1 },
          target,
          { keep: opt.keepStructure, mergeOn: isImage2pdf && opt.merge, mergedName, zipOutput: opt.zipOutput },
        ),
        status: 'new',
        issues,
      }
    })
  }, [scan, target, opt.keepStructure, opt.merge, opt.zipOutput, isImage2pdf, mergedName])

  const view = useMemo<Row[]>(() => {
    const g = rows.map((r) => ({ ...r }))
    if (preview?.groups?.length) {
      const byName = new Map(preview.groups.map((x) => [x.name ?? x.file_no ?? '', x]))
      for (const r of g) {
        const pg = byName.get(r.name) ?? byName.get(stemOf(r.name)) ?? byName.get(r.rel)
        if (pg) {
          if (pg.status === 'skip') r.status = 'skip'
          else if (pg.status === 'overwrite') r.status = 'overwrite'
          if (pg.out_path) r.outPath = pg.out_path
          if (pg.issues?.length) r.issues = [...r.issues, ...pg.issues]
        }
      }
    }
    if (task && task.files.length === g.length) {
      task.files.forEach((tf, i) => {
        const r = g[i]
        if (!r) return
        r.status = (tf.status as Row['status']) ?? r.status
        if (tf.error) r.issues = [...r.issues, tf.error]
      })
    }
    // 整批合并：第 1 个文件承载产物，其余文件「已并入」不单独出文件
    if (isImage2pdf && opt.merge && g.length > 1) {
      for (let i = 1; i < g.length; i++) {
        if (g[i].status === 'new') g[i].status = 'merged'
      }
    }
    return g
  }, [rows, preview, task, isImage2pdf, opt.merge])

  const hasSource = !!scan && scan.files.length > 0
  const errors = useMemo(() => view.filter((r) => r.status === 'error').length, [view])

  /* ---------------- 「上次核对已失效」：输入版本 vs 试算版本 ---------------- */
  useEffect(() => {
    setPreviewStale(previewRevRef.current !== inputRevRef.current)
  }, [inputRev, preview])

  /* ---------------- 试算 / 提交 / 停止 ---------------- */
  const runPreview = useCallback(async () => {
    if (!srcFolder.trim() || !hasSource) {
      toast.error('请先选择来源目录')
      return
    }
    const rev = inputRevRef.current
    setPreviewing(true)
    try {
      // 扫描快照：服务端按 size+mtime 复核后复用页数，核对不整目录重扫
      const r = await api.previewTask({
        target,
        source_folder: srcFolder.trim(),
        options: buildOptions(opt),
        snapshot: buildSnapshot(scan?.files ?? []),
      })
      previewRevRef.current = rev
      setPreview(r)
      if (r.warnings?.length) toast.warning(r.warnings.slice(0, 3).join('；'))
    } catch (e) {
      toast.error('核对失败：' + errText(e))
    } finally {
      setPreviewing(false)
    }
  }, [srcFolder, hasSource, target, opt, scan])

  /** 「核对输出」：打开对话框，没有有效试算就现场算一份 */
  const openReview = useCallback(() => {
    setReviewOpen(true)
    if (!preview || previewStale) void runPreview()
  }, [preview, previewStale, runPreview])

  /** 主按钮禁用原因（按钮旁直接写出来，不靠 hover 提示，设计 §8） */
  const startHint = running
    ? undefined
    : !srcFolder.trim()
      ? '先选择来源目录'
      : scanError
        ? '来源目录读取失败：修正路径后重试'
        : !hasSource
          ? '来源目录没有可转换的文件'
          : undefined

  const submit = useCallback(async () => {
    if (submitLock.current) return
    if (running) {
      toast.error('当前批次正在运行：等它结束或先「停止」，再开始新一批（重复开始会重复整批任务）')
      return
    }
    // 路径框改了但还没重扫：提交的目录与摘要统计的不是同一份
    if (scan && scan.folder !== srcFolder.trim()) {
      toast.error('路径已修改但还没重新扫描：正在重新扫描，完成后请核对清单再点「开始转换」')
      void scanFolder(srcFolder.trim())
      return
    }
    if (!hasSource || startHint) {
      toast.error(startHint ?? '当前状态不能开始')
      return
    }
    submitLock.current = true
    submitRevRef.current = inputRevRef.current
    setSubmitting(true)
    try {
      const r = await api.submitFolder(
        srcFolder.trim(),
        target,
        buildOptions(opt),
        true,
        buildSnapshot(scan?.files ?? []),
      )
      setTaskId(r.task_id)
      bumpInput() // taskId 也是输入的一部分：旧试算失效
      if (r.deduped) {
        toast.info(`该批次已在运行（${r.task_id}），未重复提交`, {
          action: { label: '任务队列', onClick: () => onSubmitted(r.task_id) },
          duration: 8000,
        })
      } else {
        toast.success(`已开始转换：${r.task_id}`, {
          action: { label: '任务队列', onClick: () => onSubmitted(r.task_id) },
          duration: 8000,
        })
      }
    } catch (e) {
      toast.error(`提交失败：${errText(e)}`)
    } finally {
      submitLock.current = false
      setSubmitting(false)
    }
  }, [running, scan, srcFolder, hasSource, startHint, target, opt, scanFolder, onSubmitted, bumpInput])

  /** 停止 = 当前批次结束，已生成文件保留，不可续跑；先提示已提交请求，最终状态以服务端为准 */
  const stopTask = useCallback(async () => {
    setStopConfirm(false)
    if (!taskId) return
    toast.info('停止请求已提交：以服务端实际结束状态为准')
    try {
      await api.cancel(taskId)
    } catch (e) {
      toast.error(`停止失败：${errText(e)}`)
    }
  }, [taskId])

  const openOutput = useCallback(async () => {
    if (!taskId) return
    try {
      await api.openFolder(taskId)
    } catch (e) {
      toast.error(`打开输出目录失败：${errText(e)}`)
    }
  }, [taskId])

  /** 清空本页：运行中禁止；只清本页引用，不删输出目录里的文件 */
  const clearAll = useCallback(() => {
    setClearConfirm(false)
    if (running) return
    setScan(null)
    setSrcFolder('')
    setPreview(null)
    setTaskId('')
    bumpInput()
  }, [running, bumpInput])

  /* ---------------- 导出 ---------------- */
  const exportList = useCallback(async () => {
    if (!scan?.files.length) {
      toast.error('先选择来源目录')
      return
    }
    try {
      if (taskId) {
        await api.exportTask(taskId)
        toast.success('已导出任务清单')
        return
      }
      await api.exportScan(scan.files)
      toast.success(`已导出文件清单（${scan.files.length} 个文件）`)
    } catch (e) {
      toast.error(`导出清单失败：${errText(e)}`)
    }
  }, [scan, taskId])

  const exportLog = useCallback(async () => {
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
  }, [taskId])

  /* ---------------- 摘要与映射 ---------------- */
  const totalPages = useMemo(() => rows.reduce((s, r) => s + (r.pages || 1), 0), [rows])
  const skipped = view.filter((r) => r.status === 'skip').length
  const overwritten = view.filter((r) => r.status === 'overwrite').length

  // 默认批次摘要（设计 §4）：文件数 / 页数 / 类型分布 / 异常数
  const batchStat = useMemo(() => {
    if (!hasSource) return ''
    const kindCount = new Map<string, number>()
    for (const r of rows) kindCount.set(r.kind, (kindCount.get(r.kind) ?? 0) + 1)
    const kinds = [...kindCount.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 4)
      .map(([k, n]) => `${k}×${n}`)
      .join(' / ')
    const more = kindCount.size > 4 ? ' 等' : ''
    const errPart = errors > 0 ? ` · ${errors} 个异常` : ''
    return `${rows.length} 个文件 · ${totalPages} 页 · ${kinds}${more}${errPart}`
  }, [hasSource, rows, totalPages, errors])

  const reviewRows = useMemo<ReviewRow[]>(
    () =>
      view.map((r) => ({
        group: isImage2pdf && opt.merge ? '整批合并' : dirOf(r.rel) || '(根目录)',
        code: r.name,
        pageLabel: String(r.pages),
        outPath: r.outPath,
        status:
          r.status === 'skip' ? 'skip' : r.status === 'overwrite' ? 'overwrite' : 'new',
        issues: r.issues,
      })),
    [view, isImage2pdf, opt.merge],
  )

  const blockers = useMemo<ReviewBlocker[]>(() => {
    const out: ReviewBlocker[] = []
    if (scanError) out.push({ message: `扫描来源目录失败：${scanError}` })
    const bad = reviewRows.filter((r) => r.issues.length > 0).length
    if (bad > 0) out.push({ message: `${bad} 个文件有问题，处理后才能开始转换` })
    return out
  }, [scanError, reviewRows])

  const reviewPending = !preview || previewStale
  const previewOutRoot = preview?.out_root || task?.out_dir || outputDir

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageToolbar
        title="通用转换"
        summary={batchStat || '把整目录的图片 / PDF / TIFF 在 6 种方向之间批量转换'}
        actions={
          <MoreMenu
            groups={[
              {
                title: '转换',
                actions: [
                  { label: '转换参数…', onSelect: () => setOptOpen(true) },
                  {
                    label: '查看文件…',
                    onSelect: () => setFilesOpen(true),
                    disabled: !hasSource,
                  },
                  {
                    label: '核对输出…',
                    onSelect: openReview,
                    disabled: !hasSource || running,
                  },
                ],
              },
              {
                title: '导出',
                actions: [
                  {
                    label: '导出文件清单…',
                    onSelect: () => void exportList(),
                    disabled: !hasSource,
                  },
                  ...(taskId
                    ? [
                        {
                          label: '导出本批日志…',
                          onSelect: () => void exportLog(),
                          disabled: !finished && !failed,
                        },
                      ]
                    : []),
                ],
              },
              {
                title: '维护',
                actions: [
                  {
                    label: '重新扫描来源',
                    icon: RefreshCw,
                    onSelect: () => {
                      const f = srcFolder.trim()
                      if (f) void scanFolder(f)
                    },
                    disabled: !srcFolder.trim() || running,
                  },
                  {
                    label: '清空本页…',
                    onSelect: () => setClearConfirm(true),
                    disabled: running || (!scan && !srcFolder.trim()),
                  },
                ],
              },
            ]}
          />
        }
      >
        {/* 六方向固定单选组：2 行 × 3 列（设计 §4） */}
        <div
          role="radiogroup"
          aria-label="转换方向"
          className="flex flex-wrap items-center gap-1"
        >
          {TARGET_KEYS.map((t) => (
            <label
              key={t}
              title={TARGET_HINTS[t]}
              className={cn(
                'flex cursor-pointer items-center gap-1.5 rounded-[4px] border px-2 py-0.5 text-[13px]',
                target === t
                  ? 'border-primary bg-primary/5 font-medium text-foreground'
                  : 'border-border text-muted-foreground hover:bg-accent',
              )}
            >
              <input
                type="radio"
                name="convert-target"
                className="sr-only"
                checked={target === t}
                onChange={() => pickTarget(t)}
              />
              <span
                aria-hidden
                className={cn(
                  'inline-block size-2.5 rounded-full border',
                  target === t ? 'border-primary border-[3.5px]' : 'border-muted-foreground/40',
                )}
              />
              {DIR_LABELS[t]}
            </label>
          ))}
        </div>
      </PageToolbar>

      <FolderBar
        source={srcFolder}
        sourceLabel="来源目录"
        sourceHint="支持图片 / PDF / TIFF 混合目录；子目录默认一并纳入"
        onSourceChange={onSourceChange}
        onSourceCommit={onSourceCommit}
        onScan={() => {
          // 「扫描」按钮强制重扫（含同目录）：目录里新添/删除了文件也能刷新统计
          const f = srcFolder.trim()
          if (f) void scanFolder(f)
        }}
        onPickSource={() => void pickSource()}
        scanning={scanning}
        output={outFolder}
        onOutputChange={(v) => {
          setOutFolder(v)
          bumpInput()
        }}
        onOutputCommit={() => void commitOutput()}
        onPickOutput={() => void pickOutput()}
      />

      {/* 工作信息行：方向提示 + 参数摘要（设计 §3.4：信息不靠弹窗） */}
      <div className="flex h-7 shrink-0 items-center gap-2 border-b bg-card px-2 text-[12px]">
        <span className="text-muted-foreground" title={TARGET_HINTS[target]}>
          {DIR_LABELS[target]}
          {isImage2pdf && opt.merge ? '（整批合并为一个 PDF）' : ''}
          {!opt.autoRotate ? ' · 不自动转正' : ''}
        </span>
        <span className="text-border">·</span>
        <span
          className="min-w-0 flex-1 truncate text-muted-foreground"
          title={`DPI ${opt.dpi} · ${opt.keepStructure ? '保持文件夹结构' : '平铺'} · 同名${
            opt.overwrite ? '覆盖' : '跳过'
          }${opt.autoRotate ? ' · 自动转正' : ''}${
            opt.rotateDeg !== '0' ? ` · 手动旋转 ${opt.rotateDeg}°` : ''
          }${isZipDir && opt.zipOutput ? ' · 多页源打 ZIP' : ''}`}
        >
          参数 DPI {opt.dpi} · {opt.keepStructure ? '保持文件夹结构' : '平铺'} · 同名
          {opt.overwrite ? '覆盖' : '跳过'} · 自动转正{opt.autoRotate ? '开' : '关'}
        </span>
        {scanning && <span className="shrink-0 text-muted-foreground">正在读取目录并统计文件页数…</span>}
        {scanError && (
          <span className="shrink-0 text-destructive" title={scanError}>
            扫描失败：{scanError}
          </span>
        )}
      </div>

      {/* 主区：默认批次摘要已在上文；逐文件明细只占满列表（设计 §4） */}
      <div className="min-h-0 flex-1 overflow-auto border-b bg-card">
        <table className="w-full border-collapse text-[13px]">
          <thead className="sticky top-0 z-10 bg-muted/90 text-left text-muted-foreground">
            <tr>
              <th className="w-10 px-2 py-1 font-medium">#</th>
              <th className="px-2 py-1 font-medium">文件名</th>
              <th className="px-2 py-1 font-medium">相对路径</th>
              <th className="w-16 px-2 py-1 font-medium">类型</th>
              <th className="w-14 px-2 py-1 text-right font-medium">页数</th>
              <th className="w-20 px-2 py-1 text-right font-medium">大小</th>
              <th className="w-16 px-2 py-1 font-medium">状态</th>
              <th className="px-2 py-1 font-medium">计划输出</th>
            </tr>
          </thead>
          <tbody>
            {view.slice(0, 500).map((r, i) => (
              <tr key={r.key} className="border-t border-border/60 hover:bg-accent/40">
                <td className="px-2 py-[3px] text-muted-foreground">{i + 1}</td>
                <td className="max-w-[220px] truncate px-2 py-[3px]" title={r.name}>
                  {r.name}
                </td>
                <td
                  className="max-w-[200px] truncate px-2 py-[3px] text-muted-foreground"
                  title={r.rel}
                >
                  {dirOf(r.rel) || '—'}
                </td>
                <td className="px-2 py-[3px] text-muted-foreground">{r.kind}</td>
                <td className="px-2 py-[3px] text-right tabular-nums">{r.pages}</td>
                <td className="px-2 py-[3px] text-right tabular-nums text-muted-foreground">
                  {fmtSize(r.size)}
                </td>
                <td className="px-2 py-[3px]">
                  <span
                    className={cn(
                      statusTone(r.status) === 'critical'
                        ? 'text-destructive'
                        : statusTone(r.status) === 'positive'
                          ? 'text-emerald-600 dark:text-emerald-400'
                          : statusTone(r.status) === 'attention'
                            ? 'text-amber-600 dark:text-amber-400'
                            : 'text-muted-foreground',
                    )}
                    title={statusHint(r.status) + (r.issues.length ? ` · ${r.issues.join('；')}` : '')}
                  >
                    {STATUS_TEXT[r.status]}
                  </span>
                </td>
                <td
                  className="max-w-[260px] truncate px-2 py-[3px] text-muted-foreground"
                  title={r.outPath}
                >
                  {r.outPath}
                </td>
              </tr>
            ))}
            {view.length === 0 && (
              <tr>
                <td
                  colSpan={8}
                  className="px-2 py-10 text-center text-[13px] text-muted-foreground"
                >
                  {scan
                    ? '目录里没有可转换的文件：换个目录，或在「更多 → 维护 → 重新扫描来源」。'
                    : '选择来源目录后自动扫描；方向、参数、明细都从这里或「更多」菜单进入。'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {view.length > 500 && (
          <div className="border-t px-2 py-1 text-[12px] text-muted-foreground">
            仅显示前 500 个，共 {view.length} 个文件；完整明细在「更多 → 查看文件」
          </div>
        )}
      </div>

      {/* 底部执行区（设计 §8：页面直显主操作与阻塞原因） */}
      <div
        data-slot="page-footer"
        className="flex min-h-[44px] shrink-0 flex-wrap items-center gap-2 bg-card px-2 py-1.5"
      >
        <div className="flex min-w-0 flex-1 flex-col text-[12.5px] leading-[16px]">
          <span className="truncate text-muted-foreground" title={previewOutRoot}>
            {hasSource
              ? `${batchStat} · 输出：${previewOutRoot}`
              : scanError
                ? `扫描失败：${scanError}`
                : '尚未选择来源目录'}
          </span>
          <span className="truncate text-muted-foreground">
            {running
              ? `任务 ${taskId} · ${TASK_STATUS[task!.status] ?? task!.status}（${task?.pages_done ?? 0}/${task?.pages_total ?? 0} 页）`
              : finished
                ? task?.error
                  ? `任务 ${taskId} · 已完成（有告警）：${task.error}`
                  : `任务 ${taskId} · 已完成，输出在输出目录`
                : failed
                  ? `任务 ${taskId} · ${TASK_STATUS[task!.status] ?? task!.status}：可在「更多 → 导出本批日志」查看原因`
                  : (startHint ?? '准备就绪')}
          </span>
        </div>
        {running ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() => onOpenResults(taskId)}
            title="转到任务详情查看进度与逐文件状态"
          >
            查看任务
          </Button>
        ) : (
          <Button
            variant="outline"
            size="sm"
            onClick={openReview}
            disabled={!hasSource}
            title={
              previewStale
                ? '来源 / 方向 / 参数有变更，需重新核对'
                : '按当前方向与参数预演转换，不写盘'
            }
          >
            {previewing ? '核对中…' : reviewPending ? '核对输出' : '核对输出'}
          </Button>
        )}
        {finished && taskId && (
          <Button size="sm" onClick={() => void openOutput()}>
            打开本批输出
          </Button>
        )}
        {(!finished || !taskId || inputRev !== submitRevRef.current) && (
          <Button
            size="sm"
            disabled={!hasSource || !!startHint || running || submitting}
            onClick={() => void submit()}
            title={startHint || undefined}
          >
            {submitting ? '正在创建…' : '开始转换'}
          </Button>
        )}
        {running && (
          <Button variant="outline" size="sm" onClick={() => setStopConfirm(true)}>
            停止本批
          </Button>
        )}
      </div>

      <ConvertParamsDialog
        open={optOpen}
        onClose={() => setOptOpen(false)}
        opt={opt}
        isImage2pdf={isImage2pdf}
        isZipDir={isZipDir}
        onApply={(o) => {
          setOpt(o)
          setOptOpen(false)
          bumpInput()
        }}
      />

      <ConvertFilesDialog
        open={filesOpen}
        onClose={() => setFilesOpen(false)}
        rows={view.map((r) => ({
          rel: r.rel,
          pages: r.pages,
          outPath: r.outPath,
          statusText: STATUS_TEXT[r.status],
          statusTone: statusTone(r.status),
          hint: statusHint(r.status) + (r.issues.length ? ` · ${r.issues.join('；')}` : ''),
        }))}
      />

      <ReviewDialog
        open={reviewOpen}
        onClose={() => setReviewOpen(false)}
        titles={
          previewStale
            ? '来源 / 方向 / 参数已变化，上次核对结果已失效'
            : '按当前方向与参数预演转换：以下为计划生成的输出文件'
        }
        stats={{
          items: isImage2pdf && opt.merge ? 1 : rows.length,
          pages: totalPages,
          skipped,
          overwrite: overwritten,
        }}
        groups={reviewRows}
        ready={!reviewPending && !previewing && blockers.length === 0}
        invalid={previewStale}
        blockers={blockers}
        pending={reviewPending || previewing}
        onRecheck={() => void runPreview()}
      />

      <ConfirmDialog
        open={stopConfirm}
        title="停止本批转换？"
        message={'已生成文件保留；本批停止后不能续跑，重新开始会创建新批次。'}
        confirmLabel="停止本批"
        destructive
        onConfirm={() => void stopTask()}
        onClose={() => setStopConfirm(false)}
      />
      <ConfirmDialog
        open={clearConfirm}
        title="清空本页？"
        message={'将清除来源目录、扫描结果与本页任务引用。\n输出目录中的已生成文件不会删除。'}
        confirmLabel="清空"
        destructive
        onConfirm={clearAll}
        onClose={() => setClearConfirm(false)}
      />
    </div>
  )
}
