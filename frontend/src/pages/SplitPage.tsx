import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ChangeEvent } from 'react'
import {
  Ban,
  Download,
  FileSpreadsheet,
  FolderOpen,
  ListChecks,
  LoaderCircle,
  Play,
  Plus,
  RefreshCw,
  Scissors,
  SlidersHorizontal,
  Trash,
  TriangleAlert,
  Upload,
} from 'lucide-react'
import { toast } from 'sonner'

import { FileDetailDialog } from '@/components/archive/FileDetailDialog'
import { FileTable } from '@/components/archive/FileTable'
import { FolderBar } from '@/components/archive/FolderBar'
import { GroupTable } from '@/components/archive/GroupTable'
import { IndexedTable } from '@/components/archive/IndexedTable'
import { MergeParamsDialog } from '@/components/archive/MergeParamsDialog'
import type { SplitExtra } from '@/components/archive/MergeParamsDialog'
import { ReviewDialog } from '@/components/archive/ReviewDialog'
import type { ReviewBlocker, ReviewRow } from '@/components/archive/ReviewDialog'
import { VolumeIndex } from '@/components/archive/VolumeIndex'
import type { VolumeEntry } from '@/components/archive/VolumeIndex'
import {
  orientationFrom,
  orientationLabel,
  sameNameFrom,
  sameNameLabel,
} from '@/lib/orientation'
import { TEMPLATE_COLUMNS } from '@/lib/types'
import type { EditableRow, FocusCell, SheetField, VolumePages } from '@/components/archive/model'
import {
  autoRows,
  blankRow,
  importRows,
  validationMessages,
  recalcRows,
  scanVolumes,
  toSheetRow,
  volumeCount,
} from '@/components/archive/model'
import type { PanelRow, RowOpts } from '@/components/archive/panel'
import { directRows, overlayPreview, sheetRows } from '@/components/archive/panel'
import { failureText, stepFailed } from '@/lib/errors'
import { MoreMenu } from '@/components/shell/more-menu'
import type { MenuGroup } from '@/components/shell/more-menu'
import {
  migrateLegacyNamePatternPref,
  migrateNamePattern,
  NAME_PATTERN_DEFAULT,
  NAME_PATTERN_MIGRATION_REV,
  PREF,
  readNumPref,
} from '@/components/dense/prefs'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm'
import { api, buildSnapshot } from '@/lib/api'
import { loadTab, saveTab } from '@/lib/tabState'
import type {
  MergeOptions,
  PreviewResult,
  ScanResult,
  SheetValidation,
  SplitMergeOptions,
  TaskSummary,
} from '@/lib/types'
import { BLOCKING_ISSUE_CODES, OUTPUT_FORMAT_LABELS, STATUS_LABELS, outputExt } from '@/lib/types'

/** 该行是否有「阻塞开始」的问题（页号非法 / 档号重复 / 卷页数不足等）；题名为空只提示，不算问题 */
const hasBlockingIssue = (row: { issues: string[] }) =>
  row.issues.some((code) => BLOCKING_ISSUE_CODES.has(code))
import { cn } from 'cn'

/** 批量合并面板：直接合并 / 分件合并（对齐云鼎兰台操作顺序，见 docs/对标与对齐/操作流对齐-云鼎兰台.md §4） */
export interface SplitPageProps {
  tasks: TaskSummary[]
  outputDir: string
  onOutputDirChange: (d: string) => void
  onSubmitted: (taskId: string) => void
  onOpenResults: (taskId?: string) => void
  /** 跳到「使用帮助」页（首次使用引导里的入口） */
  onOpenHelp?: () => void
}

type Mode = 'direct' | 'split'
type ScanProgress = {
  folder: string
  files: { path: string; pages: number }[]
  generation?: number
  total_pages?: number
}
type TerminalPages = { event: ScanProgress; pages: Record<string, number> }

/** 与设置页无关的固定默认值 */
const BASE_OPT: MergeOptions = {
  // 页面方向默认「不转」（设计 §12/§12.1）：auto_rotate=false + rotate_deg=0。
  // 图纸类扫描件开自动转正可能误判，需要时在「参数」对话框里手动选。
  auto_rotate: false,
  rotate_deg: 0,
  keep_structure: true,
  prefix_folders: false,
  connect_char: '_',
  skip_existing: true,
  overwrite: false,
  export_meta: false,
  output_format: 'searchable',
  dpi: 300,
  jpeg_quality: 80,
}

/** 设置页的默认参数真的会作用到本页：DPI / 质量 */
function defaultOpt(): MergeOptions {
  return {
    ...BASE_OPT,
    dpi: readNumPref(PREF.dpi, 300),
    jpeg_quality: readNumPref(PREF.quality, 80),
  }
}

function defaultExtra(): SplitExtra {
  return {
    columns: { ...TEMPLATE_COLUMNS },
    pageSep: '-',
    layout: 'by_volume',
    namePattern: NAME_PATTERN_DEFAULT,
    mergeVolume: false,
    exportCatalog: true,
  }
}

/** 来源表渲染上限（task-4）：上万行全画进 DOM 会卡数十秒，只渲染前 500 行；纯计算保持全量。
 *  分件模式已改用 FileTable（100/页分页），此上限只作用于直接合并的分组表。 */
const RENDER_CAP = 500

export function SplitPage({
  tasks,
  outputDir,
  onOutputDirChange,
  onSubmitted,
}: SplitPageProps) {
  /* ---------------- 面板（切页签后从 lib/tabState 复原） ---------------- */
  // 只读一次：loadTab 会摸 localStorage，别在每次渲染里都读
  const initRef = useRef<Record<string, unknown> | null | undefined>(undefined)
  if (initRef.current === undefined) initRef.current = loadTab('split')
  const cached = initRef.current
  const modeLabelId = useId()
  // 默认「分件合并」（设计 §2/§3）：主视图是件表；只有缓存里明确是 direct 才回直接合并
  const [mode, setMode] = useState<Mode>(() => (cached?.mode === 'direct' ? 'direct' : 'split'))
  const [srcFolder, setSrcFolder] = useState(() =>
    typeof cached?.srcFolder === 'string' ? cached.srcFolder : '',
  )
  const [outFolder, setOutFolder] = useState(outputDir)
  const [scan, setScanState] = useState<ScanResult | null>(() => (cached?.scan as ScanResult) ?? null)
  // 与每次写入同步，事件处理不能依赖 React updater 的执行时机。
  const scanRef = useRef(scan)
  const pendingTerminalRef = useRef<TerminalPages | null>(null)
  const scanFolderRef = useRef<(folder: string) => Promise<void>>(async () => {})
  const [scanning, setScanning] = useState(false)
  const [scanError, setScanError] = useState('')
  const [opt, setOpt] = useState<MergeOptions>(() => ({
    ...defaultOpt(),
    ...((cached?.opt as Partial<MergeOptions> | undefined) ?? {}),
  }))
  const [extra, setExtra] = useState<SplitExtra>(() => {
    const cachedExtra = (cached?.extra as Partial<SplitExtra> | undefined) ?? {}
    const e: SplitExtra = {
      ...defaultExtra(),
      ...cachedExtra,
    }
    // 旧版默认列位是全 0（= 自动识别）。缓存里恰好还是全 0 视为「从没动过」，
    // 一次性升级成模板列位；用户显式改过的任何非 0 组合不受影响。
    const c = e.columns
    if (!c.volume_no && !c.file_no && !c.page_spec && !c.title && !c.extra) {
      e.columns = { ...TEMPLATE_COLUMNS }
    }
    // 模板类型守卫：缓存里的模板不是字符串（对象/数组等损坏值）时按无值回退，保留其它字段
    if (typeof e.namePattern !== 'string') e.namePattern = NAME_PATTERN_DEFAULT
    // 旧版默认命名模板 {file_no}_{title} / {title}：只看「原始缓存值 + 缓存迁移版本」，
    // 一次性升级成新默认；其它模板原样保留。不对合并后的默认值再判断（否则升级后
    // 用户重新选择题名模板又会被改回去）。无缓存/无模板字段时直接使用新默认。
    const cachedRev = cached?.namePatternMigrationRev
    const alreadyMigrated =
      typeof cachedRev === 'number' && cachedRev >= NAME_PATTERN_MIGRATION_REV
    const cachedPattern = (cachedExtra as Record<string, unknown>).namePattern
    if (!alreadyMigrated && typeof cachedPattern === 'string') {
      e.namePattern = migrateNamePattern(cachedPattern)
    }
    return e
  })

  /* ---------------- 分件表 ---------------- */
  const initialRows: EditableRow[] = Array.isArray(cached?.rows)
    ? (cached.rows as EditableRow[])
    : []
  const [rows, setRows] = useState<EditableRow[]>(initialRows)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [focus, setFocus] = useState<FocusCell | null>(null)
  const [validation, setValidation] = useState<SheetValidation | null>(null)
  const [validating, setValidating] = useState(false)
  /** 最近一次校验请求的失败原因（非空 = 校验不可用，需要重试） */
  const [validateError, setValidateError] = useState('')
  /** 主从视图筛选：卷索引选中项（'all' = 全部卷）/ 只看问题行 / 搜索词 */
  const [volFilter, setVolFilter] = useState('all')
  const [issueOnly, setIssueOnly] = useState(false)
  const [search, setSearch] = useState('')
  /** 「选中件详情」对话框 */
  const [detailUid, setDetailUid] = useState<number | null>(null)

  /* ---------------- 任务 ---------------- */
  const [taskId, setTaskId] = useState(() =>
    typeof cached?.taskId === 'string' ? cached.taskId : '',
  )
  const [submitting, setSubmitting] = useState(false)
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [previewing, setPreviewing] = useState(false)
  /** 合并参数对话框：所有合并选项收进对话框，页面常驻区只留摘要与「参数」入口 */
  const [paramsOpen, setParamsOpen] = useState(false)
  /** 「核对输出」对话框（试算计划在对话框里看，开始仍在底部执行区） */
  const [reviewOpen, setReviewOpen] = useState(false)
  /** 破坏性确认对话框（设计 §8：停止/删除/覆盖/清空都进对话框，不做页面双击确认） */
  const [confirmStop, setConfirmStop] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [confirmAutoSplit, setConfirmAutoSplit] = useState(false)
  const [confirmClear, setConfirmClear] = useState(false)

  /* ---------------- refs ---------------- */
  const sheetInputRef = useRef<HTMLInputElement>(null)
  const rowsRef = useRef<EditableRow[]>([])
  const selectedRef = useRef<Set<number>>(new Set())
  const validateTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const validateSeq = useRef(0)
  const importSeq = useRef(0)
  const previewSeq = useRef(0)
  const [importing, setImporting] = useState(false)
  const [sheetRev, setSheetRev] = useState(0)

  // 输入变化时同步作废请求，不能等下一次防抖回调才更新序号。
  const invalidateValidation = useCallback(() => {
    ++validateSeq.current
    ++previewSeq.current
    if (validateTimer.current) clearTimeout(validateTimer.current)
    validateTimer.current = null
    setValidation(null)
    setValidateError('')
    setValidating(false)
    setPreview(null)
    setPreviewing(false)
  }, [])
  const setScan = useCallback((next: ScanResult | null) => {
    invalidateValidation()
    scanRef.current = next
    setScanState(next)
  }, [invalidateValidation])
  const deleteRef = useRef<() => void>(() => {})
  // in-flight 锁：setSubmitting 之后按钮才禁用，同一帧双击会建两个任务
  const submitLock = useRef(false)
  /** 迟到扫描守卫：慢扫描晚返回会覆盖新目录的清单，序号对不上就丢弃 */
  const scanSeq = useRef(0)
  const activeIndex = useRef('')
  const [scanProgress, setScanProgress] = useState('')
  const invalidateScan = useCallback(() => {
    ++scanSeq.current
    if (activeIndex.current) void api.cancelIndex(activeIndex.current).catch(() => {})
    activeIndex.current = ''
  }, [])
  useEffect(() => invalidateScan, [invalidateScan])
  /** 「上次核对已失效」版本号：任何输入变化 inputRev+1，试算时记下当时的 rev */
  const inputRevRef = useRef(0)
  const [inputRev, setInputRev] = useState(0)
  const [previewRev, setPreviewRev] = useState(-1)
  /** 提交时的输入版本（-1=本会话还没提交过）：完成态下再改任何输入，「开始合并」应重新出现（§3.6 可连续跑多批） */
  /** 提交时的输入版本（state 镜像；渲染期只读 state，不读 ref） */
  const [submitRev, setSubmitRev] = useState(-1)

  useEffect(() => {
    setOutFolder(outputDir)
  }, [outputDir])

  useEffect(() => {
    rowsRef.current = rows
    selectedRef.current = selected
  }, [rows, selected])

  // 来源 / 表 / 参数 / 输出任一变化 → 试算结果过期（设计 §3.5「上次核对已失效」）
  useEffect(() => {
    inputRevRef.current += 1
    setInputRev(inputRevRef.current)
  }, [srcFolder, scan, sheetRev, mode, opt, extra, outFolder])

  // 切页签会把本页卸载：状态写回 tabState（File 之类的只留在内存里）
  // namePatternMigrationRev 记录模板迁移版本，使历史默认只升级一次（不因切页签/刷新反复改写）
  useEffect(() => {
    saveTab(
      'split',
      {
        mode,
        srcFolder,
        scan,
        rows,
        extra,
        opt,
        taskId,
        namePatternMigrationRev: NAME_PATTERN_MIGRATION_REV,
      },
      [
        'mode',
        'srcFolder',
        'rows',
        'extra',
        'opt',
        'taskId',
        'namePatternMigrationRev',
      ],
    )
  }, [mode, srcFolder, scan, rows, extra, opt, taskId])

  // 旧全局键 ov.name_pattern 的存量值一次性升级。B 方案下该键仍不参与新作业默认值，
  // 这里只做迁移（不 bump 偏好版本，避免用户的行表 / 自定义模板缓存整页失效）。
  useEffect(() => {
    migrateLegacyNamePatternPref()
  }, [])

  // ?folder=<绝对路径> 深链：把文件夹拖到 exe/快捷方式上打开，或命令行带参数启动时直接扫目录
  useEffect(() => {
    const q = initialQuery.current.get('folder')
    if (!q) return
    const f = q.trim()
    if (!f) return
    setSrcFolder(f)
    void scanFolder(f)
    history.replaceState(null, '', location.pathname)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 首轮 render 抓住原始 query：深链 effect 在同一 commit 里先执行并
  // replaceState 清掉 ?folder=，挂载重扫 effect 再读 location.search 永远读
  // 不到 —— 守卫曾是死代码（审核 Minor②）。ref 在任何 effect 之前就固定住。
  const initialQuery = useRef(new URLSearchParams(window.location.search))

  /** 声明策略允许待实测提交；旧策略仍等待后台补页。 */
  const declaredMode = scan?.page_policy === 'volume_lazy'
  const pagesPending = !!scan?.pages_pending && !declaredMode
  const pendingCount =
    scan?.pending_count ?? scan?.files.filter((f) => f.pages == null).length ?? 0

  const totalPages = pagesPending ? 0 : (scan?.total_pages ?? 0)
  /** 页数未实测：声明策略不打开 PDF/TIFF，扫描结果的 total_pages 为 null（不是 0 页） */
  const pagesUnmeasured = !!scan && scan.total_pages == null
  /** 页数统计的展示文案：未实测 / 补页中不冒充真实页数 */
  const pagesLabel = pagesPending ? '页数统计中' : pagesUnmeasured ? '页数待实测' : `${totalPages} 页`
  const fileCount = scan?.total_files ?? scan?.files.length ?? 0
  /** 案卷目录页数表：按 rel 一级目录聚合（「根 / 案卷目录 / 图片」树才有；null = 全局页流语义） */
  const volumePages = useMemo<VolumePages[] | null>(() => scan?.scan_id ? null : scanVolumes(scan), [scan])
  const hasSource = srcFolder.trim().length > 0
  const task = useMemo(() => tasks.find((t) => t.id === taskId) ?? null, [tasks, taskId])
  const running = !!task && (task.status === 'running' || task.status === 'queued')
  const finished = !!task && (task.status === 'done' || task.status === 'error' || task.status === 'cancelled')
  const failedCount = task?.files.filter((f) => f.status === 'error').length ?? 0
  const volumeFailureCount = task?.volume_failure_count ?? 0
  const partialLabel = volumeFailureCount > 0
    ? `部分完成（${volumeFailureCount} 卷失败）`
    : `部分失败（${failedCount} 件）`
  /** 任务级介质/读取方式：只做一行说明，不改变主视图结构 */
  const storageText = task?.storage
    ? `源目录：${
        task.storage.kind === 'hdd'
          ? '机械盘'
          : task.storage.kind === 'ssd'
            ? '固态盘'
            : '介质未知'
      } · ${task.readers?.mode === 'single' ? '单读者' : `并行 ${task.readers?.concurrency ?? ''}`}`
    : ''
  /** 路径框已改但还没重新扫描（回车/点「扫描」才提交）：清单/校验/页数还是旧目录的，不能开始 */
  const sourceStale = !!scan && scan.folder !== srcFolder.trim()

  /* ---------------- 后台补页进度（WS scan_progress → App.tsx 转发的 CustomEvent） ---------------- */
  const applyTerminal = useCallback(({ event: d, pages }: TerminalPages) => {
    const cur = scanRef.current
    if (!cur || cur.scan_id || cur.folder !== d.folder) return
    // 终态缓存已复核文件签名，允许更新代次；迟到的旧终态仍丢弃。
    if (typeof d.generation === 'number' && d.generation < (cur.generation ?? 0)) return
    const patch = new Map(Object.entries(pages))
    const files = cur.files.map((f) => patch.has(f.path) ? { ...f, pages: patch.get(f.path)! } : f)
    const missingAfter = files.some((f) => f.pages == null)
    const byDir = new Map<string, number>()
    for (const f of files) {
      const i = f.rel.lastIndexOf('\\')
      const k = i < 0 ? '' : f.rel.slice(0, i)
      byDir.set(k, (byDir.get(k) ?? 0) + (f.pages ?? 0))
    }
    const folders = (cur.folders ?? []).map((g) => ({ ...g, pages: byDir.get(g.rel) ?? g.pages }))
    setScan({ ...cur, files, folders, pages_pending: missingAfter,
      pending_count: files.filter((f) => f.pages == null).length,
      total_pages: files.reduce((sum, f) => sum + (f.pages ?? 0), 0) })
    if (missingAfter) {
      toast.warning('还有文件的页数没有核对完：本次没有开始合并。请等扫描结束后再点「开始」。')
      void scanFolderRef.current(d.folder)
    }
  }, [setScan])

  useEffect(() => {
    const handler = (e: Event) => {
      const d = (e as CustomEvent<ScanProgress>).detail
      if (!d || typeof d.folder !== 'string' || !Array.isArray(d.files)) return
      if (scanRef.current?.scan_id || activeIndex.current) return
      if (d.files.length === 0) {
        void (async () => {
          let latest: Record<string, number> = {}
          for (let round = 0; round < 2; round += 1) {
            try {
              const result = await api.scanPages(d.folder)
              latest = result.pages
              if (result.complete) break
            } catch { /* 下一轮重试，保持 fail-closed */ }
            if (round === 0) await new Promise((resolve) => setTimeout(resolve, 300))
          }
          const terminal = { event: d, pages: latest }
          const pending = pendingTerminalRef.current
          if (pending?.event.folder === d.folder && typeof pending.event.generation === 'number'
            && typeof d.generation === 'number' && d.generation < pending.event.generation) return
          // 即使当前是上一代快照，也保留到 HTTP 响应落地，避免被 pending 响应覆盖。
          pendingTerminalRef.current = terminal
          applyTerminal(terminal)
        })()
        return
      }
      const cur = scanRef.current
      if (!cur || cur.folder !== d.folder) return
      if (typeof d.generation !== 'number' || cur.generation !== d.generation) return
      const patch = new Map(d.files.map((x) => [x.path, x.pages]))
      const files = cur.files.map((f) => {
        const p = patch.get(f.path)
        return p === undefined ? f : { ...f, pages: p }
      })
      setScan({ ...cur, files,
        pending_count: files.filter((f) => f.pages == null).length })
    }
    window.addEventListener('ov-scan-progress', handler)
    return () => window.removeEventListener('ov-scan-progress', handler)
  }, [applyTerminal, setScan])

  // 页签恢复 / 刷新时快照的 pages_pending 可能已经过时：切走的期间后台补完、
  // 终态事件全丢 → 「开始」永久禁用。挂载时还挂着 pending 就重扫一次兜底
  // （后端同目录去重：线程还在跑就并入其事件流，已结束就重新补数）。
  // 深链场景（?folder=）已在上面 effect 里扫描，跳过避免双扫。
  useEffect(() => {
    if (scan?.page_policy === 'volume_lazy' || !scan?.pages_pending || !scan.folder) return
    if (initialQuery.current.get('folder')) return
    void scanFolder(scan.folder)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /* ---------------- 分件表校验 ---------------- */
  const runValidate = useCallback((next: EditableRow[]) => {
    if (!next.length || pagesPending || scanning || importing || sourceStale || !scan || scan.scan_id) return
    const seq = ++validateSeq.current
    setValidating(true)
    setValidateError('')
    // 卷号、页号、绑定都由服务端从同一份行数据推导。
    api.validateSheet(next.map(toSheetRow), totalPages, volumePages ?? undefined, declaredMode)
      .then((v) => {
        if (seq !== validateSeq.current || scan !== scanRef.current) return
        if (!Array.isArray(v.rows) || v.rows.length !== next.length) {
          throw new Error('返回的行数与当前分件表不一致，请重试校验。')
        }
        // 卷级问题也要能从“只看问题”筛选到对应行。
        const byRow = new Map<number, string[]>()
        for (const problem of v.problems ?? []) {
          if (problem.severity !== 'error' || problem.idx == null) continue
          const codes = byRow.get(problem.idx) ?? []
          codes.push(problem.code)
          byRow.set(problem.idx, codes)
        }
        const checked = next.map((row, i) => {
          const { start, end, pages, g_start, g_end, issues } = v.rows[i]
          const codes = new Set([...(issues ?? []), ...(byRow.get(i) ?? [])])
          return { ...row, start, end, pages, g_start, g_end, issues: [...codes] }
        })
        rowsRef.current = checked
        setRows(checked)
        setValidation(v)
      })
      .catch((e) => {
        if (seq !== validateSeq.current) return
        setValidation(null)
        setValidateError(failureText('分件表校验失败', e))
      })
      .finally(() => {
        if (seq === validateSeq.current) setValidating(false)
      })
  }, [scan, totalPages, volumePages, declaredMode, pagesPending, scanning, importing, sourceStale])

  // 同目录重扫或相同总页数的来源变化也重算。校验回填不修改 sheetRev。
  useEffect(() => {
    if (!rowsRef.current.length || scanning || importing || sourceStale) return
    const next = recalcRows(rowsRef.current, totalPages, volumePages)
    rowsRef.current = next
    setRows(next)
    if (!scan || scan.scan_id || pagesPending) return
    setValidating(true)
    const timer = setTimeout(() => {
      validateTimer.current = null
      runValidate(next)
    }, 250)
    validateTimer.current = timer
    return () => clearTimeout(timer)
  }, [sheetRev, scan, totalPages, volumePages, pagesPending, scanning, importing, sourceStale, runValidate])

  useEffect(() => () => {
    ++validateSeq.current
    ++importSeq.current
    ++previewSeq.current
  }, [])

  const applyRows = useCallback((next: EditableRow[]) => {
    ++importSeq.current
    setImporting(false)
    invalidateValidation()
    rowsRef.current = next
    setRows(next)
    setSheetRev((rev) => rev + 1)
  }, [invalidateValidation])

  /* ---------------- 路径与扫描 ---------------- */
  const scanFolder = useCallback(async (folder: string) => {
    const f = folder.trim()
    if (!f) return
    // 迟到扫描守卫：用户已改选 B 目录、A 目录的慢扫描才返回时，序号对不上直接丢弃
    invalidateScan()
    invalidateValidation()
    const seq = scanSeq.current
    setScanProgress('')
    setScanning(true)
    setScanError('')
    try {
      // defer_pages：目录枚举零开文件立即可用，PDF/TIFF 页数后台补（scan_progress 回填）
      let r = await api.scanFolder(f, true, true, 'volume_lazy', true)
      if (r.page_policy === 'volume_lazy' && !scanVolumes(r)) {
        r = await api.scanFolder(f, true, true, 'legacy', true)
      }
      if (r.scan_id) {
        const id = r.scan_id
        if (seq !== scanSeq.current) {
          void api.cancelIndex(id).catch(() => {})
          return
        }
        activeIndex.current = id
        setScan(null)
        while (r.state === 'scanning' || r.state === 'sorting') {
          setScanProgress(`${r.state === 'sorting' ? '正在排序分组' : '正在建立索引'} · 已读取 ${r.total_files} 个文件`)
          await new Promise((resolve) => setTimeout(resolve, 400))
          if (seq !== scanSeq.current) return
          r = await api.indexPage(id)
          if (seq !== scanSeq.current) return
        }
        if (r.state === 'error' || r.state === 'cancelled') throw new Error(r.error || '扫描已取消')
        activeIndex.current = ''
        setPreview(null)
        setScan(r)
        setSrcFolder(r.folder)
        if (!r.complete) toast.error(`超过索引上限，仅列出 ${r.total_files} 个文件。请缩小范围后重扫。`)
        else toast.success(`索引完成：${r.total_files} 个文件，${r.total_folders} 个目录`)
        return
      }
      if (seq !== scanSeq.current) return
      setScan(r)
      const terminal = pendingTerminalRef.current
      if (terminal?.event.folder === r.folder) {
        pendingTerminalRef.current = null
        applyTerminal(terminal)
      }
      setPreview(null)
      if (r.complete === false) {
        toast.error(r.truncated
          ? '扫描不完整：文件数量超过扫描上限，清单只更新了一部分。请缩小目录范围后重新扫描。'
          : `扫描不完整：这些目录读不出来（${r.skipped_dirs?.map((d) => d.path).join('、') ?? '权限或路径不可读'}），清单里没有它们。请检查目录权限后重新扫描。`)
      } else if (r.files.length === 0) {
        toast.warning('没找到可处理的图像/PDF：这次没有生成清单。请确认目录选对（支持 TIF/TIFF、PDF、PNG、JPG、BMP、WebP）后重新扫描。')
      } else if (r.pages_pending) {
        toast.success(
          `扫描完成：${r.files.length} 个文件 / ${r.folders.length} 个目录 · 页数待实测（执行到该卷时核对）`,
        )
      } else {
        toast.success(
          `扫描完成：${r.files.length} 个文件 / ${r.total_pages} 页 / ${r.folders.length} 个目录`,
        )
      }
    } catch (e) {
      if (seq !== scanSeq.current) return
      // 扫描失败就是失败：清单清空、开始按钮禁用，绝不拿假数据顶上
      setScan(null)
      setPreview(null)
      setScanError(failureText('扫描失败', e))
      toast.error(failureText(
        `目录 ${folder}：扫描失败，清单没有更新。请确认目录存在且可读取后重新扫描。`,
        e,
      ))
    } finally {
      if (seq === scanSeq.current) setScanning(false)
    }
  }, [applyTerminal, setScan, invalidateScan, invalidateValidation])

  const cancelScan = () => {
    invalidateScan()
    setScanning(false)
    setScan(null)
    setScanError('扫描已取消，可重新扫描。')
  }

  useEffect(() => {
    scanFolderRef.current = scanFolder
  }, [scanFolder])

  // WS 事件不可重放：断线/重连或响应晚于事件时，短暂重扫兜底；主路径仍是 WS。
  // 每个目录最多重试两次，避免后台标签页持续轮询；完成或换目录时清零。
  const pageFillRetry = useRef({ folder: '', count: 0 })
  useEffect(() => {
    const folder = scan?.folder ?? ''
    if (pageFillRetry.current.folder !== folder || !scan?.pages_pending) {
      pageFillRetry.current = { folder, count: 0 }
    }
    if (scan?.page_policy === 'volume_lazy' || !scan?.pages_pending || pageFillRetry.current.count >= 2) return
    const timer = setTimeout(() => {
      pageFillRetry.current.count += 1
      void scanFolder(folder)
    }, 3000)
    // 终态、目录变化及卸载都会清 timer；chunk 更新也会重新确认 pending。
    return () => clearTimeout(timer)
  }, [scan, scanFolder])

  const onSourceChange = (v: string) => {
    if (scanning) cancelScan()
    if (v.trim() !== srcFolder.trim()) invalidateValidation()
    setSrcFolder(v)
    setScanError('')
    if (!v.trim()) setScan(null)
  }

  const onSourceCommit = () => {
    const f = srcFolder.trim()
    if (!f) {
      setScan(null)
      return
    }
    if (scan?.folder === f) return
    void scanFolder(f)
  }

  const pickSource = async () => {
    const p = await api.pickFolder(srcFolder.trim())
    if (!p) return
    setSrcFolder(p)
    await scanFolder(p)
  }

  const pickOutput = async () => {
    const p = await api.pickFolder(outFolder.trim())
    if (!p) return
    setOutFolder(p)
    try {
      const r = await api.saveConfig(p)
      onOutputDirChange(r.output_dir)
      toast.success('输出目录已保存')
    } catch (e) {
      toast.error(stepFailed('输出目录', '保存', e))
    }
  }

  // 输出框被清空时给提示并回填原值（否则点开始又会静默写回旧目录）
  const commitOutput = async () => {
    const next = outFolder.trim()
    if (!next) {
      toast.error('输出目录不能为空：本次没有保存。请填写一个可写文件夹后重试。')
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
      toast.error(stepFailed('输出目录', '保存', e))
    }
  }

  /* ---------------- 分件表操作 ---------------- */
  const editCell = (uid: number, field: SheetField, value: string) => {
    applyRows(rowsRef.current.map((row) => row.uid === uid ? { ...row, [field]: value } : row))
  }

  const toggleRow = (uid: number, additive: boolean) => {
    setSelected((prev) => {
      const next = additive ? new Set(prev) : new Set<number>()
      if (additive && prev.has(uid)) next.delete(uid)
      else next.add(uid)
      return next
    })
  }

  /** 全选/取消本页（FileTable 表头勾选框）：已全选本页则清除，否则追加 */
  const togglePage = (uids: number[]) => {
    setSelected((prev) => {
      const all = uids.length > 0 && uids.every((u) => prev.has(u))
      const next = new Set(prev)
      for (const u of uids) {
        if (all) next.delete(u)
        else next.add(u)
      }
      return next
    })
  }

  const selectAllFiltered = () => {
    setSelected(new Set(filteredRows.map((r) => r.uid)))
  }

  /** 拖拽排序：FileTable 传的是「过滤后视图」里的下标，换算回全表 uid 再移动 */
  const reorderByUid = (a?: number, b?: number) => {
    if (a === undefined || b === undefined || a === b) return
    const list = [...rowsRef.current]
    const i = list.findIndex((r) => r.uid === a)
    const j = list.findIndex((r) => r.uid === b)
    if (i < 0 || j < 0) return
    const [item] = list.splice(i, 1)
    if (!item) return
    list.splice(j, 0, item)
    applyRows(list)
    setFocus(null)
  }

  const addRow = () => {
    const list = rowsRef.current
    const next = [...list, blankRow(list[list.length - 1])]
    applyRows(next)
    setFocus({ r: next.length - 1, c: 2 })
  }

  const deleteSelected = () => {
    if (selected.size === 0) return
    const next = rowsRef.current.filter((r) => !selected.has(r.uid))
    applyRows(next)
    setSelected(new Set())
  }

  /** Delete 键 = 打开删除确认（设计 §8：删除进确认对话框） */
  useEffect(() => {
    deleteRef.current = () => {
      if (selectedRef.current.size > 0) setConfirmDelete(true)
    }
  })

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Delete' || selectedRef.current.size === 0) return
      const tag = (e.target as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA') return
      e.preventDefault()
      deleteRef.current()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const autoSplit = () => {
    if (totalPages <= 0) {
      toast.error('还没有可用的扫描结果：本次没有生成分件行。请先扫描原图像存储文件夹。')
      return
    }
    applyRows(autoRows(totalPages))
    setSelected(new Set())
    setVolFilter('all')
    setIssueOnly(false)
    toast.success(`已按页流生成 ${totalPages} 件（每页一件，档号待补）`)
  }

  /** 「按页流生成：每页一件」入口：覆盖已有表时先确认（设计 §8） */
  const onAutoSplitClick = () => {
    if (totalPages <= 0) {
      toast.error('还没有可用的扫描结果：本次没有生成分件行。请先扫描原图像存储文件夹。')
      return
    }
    if (rowsRef.current.length > 0) setConfirmAutoSplit(true)
    else autoSplit()
  }

  const importSheetFile = async (file: File) => {
    const seq = ++importSeq.current
    invalidateValidation()
    setImporting(true)
    try {
      if (!/\.xlsx$/i.test(file.name)) throw new Error('仅支持 .xlsx，请用 Excel 另存为 .xlsx 后重试。')
      const res = await api.parseSheet(file)
      if (seq !== importSeq.current) return
      if (!res.rows?.length) throw new Error('第一个工作表没有分件数据，请检查表头和数据行。')
      const next = importRows(res.rows)
      applyRows(next)
      setSelected(new Set())
      // 导入成功 → 自动切分件模式 + 回「全部卷」（设计 §3：先选 A 后选 B 互不覆盖）
      setMode('split')
      setVolFilter('all')
      setIssueOnly(false)
      setSearch('')
      setFocus(null)
      setDetailUid(null)
      toast.success(`已导入 ${next.length} 行分件表（${file.name}）`)
    } catch (e) {
      if (seq !== importSeq.current) return
      const retained = rowsRef.current.length ? '已保留原分件表。' : ''
      toast.error(stepFailed(`分件表 ${file.name}`, '导入', e) + retained)
    } finally {
      if (seq === importSeq.current) {
        setImporting(false)
        setSheetRev((rev) => rev + 1)
      }
    }
  }

  const onPickSheet = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) void importSheetFile(file)
    e.target.value = ''
  }

  const exportSheet = async () => {
    if (rowsRef.current.length === 0) {
      toast.error('分件表为空：本次没有导出。请先导入或填写分件表后重试。')
      return
    }
    try {
      await api.exportSheet(rowsRef.current.map(toSheetRow), totalPages, { columns: 'sheet' })
    } catch (e) {
      toast.error(stepFailed('分件表', '导出', e))
    }
  }

  /** 更多 → 分件表：导出两工作表统计（案卷件数/页数、每件页数），不等扫描/合并 */
  const exportSheetSummary = async () => {
    if (rowsRef.current.length === 0) {
      toast.error('分件表为空：本次没有导出；请先导入或填写分件表后重试。')
      return
    }
    try {
      await api.exportSheetSummary(
        rowsRef.current.map(toSheetRow),
        totalPages,
        volumePages ?? undefined,
      )
      toast.success('已导出分件统计.xlsx')
    } catch (e) {
      toast.error(stepFailed('分件表', '导出', e))
    }
  }

  /** 清空面板（更多 → 维护）：只清本页工作状态，不动已产出的文件 */
  const clearPanel = () => {
    if (scanning) cancelScan()
    applyRows([])
    setSelected(new Set())
    setFocus(null)
    setScan(null)
    setSrcFolder('')
    setPreview(null)
    setTaskId('')
    setValidation(null)
    setValidateError('')
    setScanError('')
    setVolFilter('all')
    setIssueOnly(false)
    setSearch('')
  }

  /* ---------------- 预览 / 执行 ---------------- */
  const buildOptions = useCallback((): MergeOptions | SplitMergeOptions => {
    if (mode === 'direct') return { ...opt }
    const o: SplitMergeOptions = {
      ...opt,
      rows: rowsRef.current.map(toSheetRow),
      layout: extra.layout,
      merge_volume: extra.mergeVolume,
      name_pattern: extra.namePattern.trim() || NAME_PATTERN_DEFAULT,
      export_catalog: extra.exportCatalog,
      columns: extra.columns,
      page_sep: extra.pageSep || '-',
      ...(declaredMode && volumePages ? { page_policy: 'volume_lazy' } : {}),
    }
    return o
  }, [mode, opt, extra, declaredMode, volumePages])

  const runPreview = async () => {
    if (!hasSource) {
      toast.error('请先选择原图像存储文件夹：本次没有核对输出。选好文件夹并扫描后再点「核对输出」。')
      return
    }
    if (mode === 'split' && !splitValidated) return
    const seq = ++previewSeq.current
    const rev = inputRevRef.current
    setPreviewing(true)
    try {
      // 扫描快照：服务端按 size+mtime 复核后复用页数，预览不再整目录重扫
      // （路径已改未重扫时快照是旧目录的，不传 → 服务端自己数页）
      const r = await api.previewTask({
        target: mode === 'direct' ? 'direct_merge' : 'split_merge',
        source_folder: srcFolder.trim(),
        options: buildOptions(),
        snapshot: sourceStale ? undefined : buildSnapshot(scan?.files ?? []),
      })
      if (seq !== previewSeq.current || rev !== inputRevRef.current) return
      setPreview(r)
      setPreviewRev(rev)
      if (r.warnings?.length) toast.warning(r.warnings.slice(0, 3).join('；'))
    } catch (e) {
      if (seq !== previewSeq.current || rev !== inputRevRef.current) return
      toast.error(failureText('分件表核对失败，问题清单没有更新。', e))
    } finally {
      if (seq === previewSeq.current) setPreviewing(false)
    }
  }

  /** 「核对输出」：打开对话框，没有有效试算就现场算一份 */
  const openReview = () => {
    setReviewOpen(true)
    if (!preview || previewStale) void runPreview()
  }

  // 必须有真实扫描结果才允许开始：宁可禁用，也不拿空/假清单跑任务
  // 分件模式下服务端校验 ok=false（卷页数不足 / 越界 / 重叠等）直接拦截：
  // 后端对「案卷目录页数不足」是 fail-closed（任务失败且不写产物），提前在这里挡住
  const blockers = useMemo<ReviewBlocker[]>(() => mode === 'split' && validation && !validation.ok
    ? validationMessages(validation).map((message) => ({ message })) : [], [mode, validation])
  const blockerText = blockers.length
    ? blockers[0].message + (blockers.length > 1 ? `（另有 ${blockers.length - 1} 项，点“核对输出”查看）` : '')
    : ''
  const splitInvalid = mode === 'split' && validation?.ok === false
  // 校验必须「已完成且通过」才能开始（设计 §3.5）：校验中 / 首次校验前 / 校验请求失败都不能开始
  const splitValidated = mode === 'split' && validation !== null && validation.ok === true && validation.can_submit !== false && !validating && !importing
  // 任务在排队/运行中不允许再点「开始」：再点会原样重跑整批（重复 OCR、重复产物），
  // 而且页面转跟新任务后，本页「停止」就取消不到旧任务了；
  // 路径改了没重扫同样不能开始：提交的目录与清单校验的数据不是同一份，会静默产出错页序的档案；
  // 旧策略等待后台补页；声明策略以结构校验与绑定结果决定能否开始。
  const canStart =
    hasSource &&
    !importing &&
    !scanning &&
    !!scan &&
    fileCount > 0 &&
    (!scan.scan_id || mode === 'direct') &&
    (mode === 'direct' || rows.length > 0) &&
    (mode === 'direct' || splitValidated) &&
    !splitInvalid &&
    !running &&
    !sourceStale &&
    !pagesPending &&
    scan.complete !== false

  /** 主按钮禁用原因（按钮旁直接写出来，不靠 hover 提示） */
  const startHint = running
    ? undefined
    : !hasSource
      ? '先选择原图像存储文件夹。'
      : sourceStale
        ? '路径已修改但还没重新扫描：按回车或「更多 → 重新扫描来源」刷新清单，再开始。'
        : scan?.scan_id && mode !== 'direct'
          ? '大目录请切换到直接合并。分件表合并请分批扫描。'
        : !scan || fileCount === 0
          ? '先扫描原图像存储文件夹（没有扫描结果不能开始）。'
          : scan.complete === false
            ? '扫描不完整：请检查文件数量限制或目录权限后重新扫描。'
          : pagesPending
            ? `正在统计 ${pendingCount} 个 PDF/TIFF 页数…`
            : splitInvalid
              ? blockerText
              : mode === 'split' && rows.length === 0
                ? '先导入分件表。'
                : mode === 'split' && validating
                  ? '正在核对分件表…'
                : mode === 'split' && validateError
                  ? validateError
                  : mode === 'split' && validation === null
                    ? '分件表还没核对完成：校验通过后才能开始（导入/编辑后自动进行）。'
                    : undefined

  const submit = async () => {
    if (submitLock.current) return
    if (running) {
      toast.error('当前批次正在运行：本次没有开始新一批。请等它结束或先点「停止」（重复开始会重复整批任务）。')
      return
    }
    // 路径框改了但还没重扫：分件表是按旧页流切的，提交新目录会静默产出错页序的档案
    if (scan && scan.folder !== srcFolder.trim()) {
      toast.error('路径已修改但还没重新扫描：本次没有提交任务。正在重新扫描，完成后请核对分件表与清单再点「开始」。')
      void scanFolder(srcFolder.trim())
      return
    }
    if (!hasSource) {
      toast.error('请先选择原图像存储文件夹：本次没有提交任务。选好文件夹并扫描后再点「开始」。')
      return
    }
    if (!scan || fileCount === 0) {
      toast.error('扫描结果为空：本次没有提交任务。请选一个能读到扫描件的文件夹后重新扫描。')
      return
    }
    if (!canStart) {
      toast.error(startHint ?? '当前状态不能开始')
      return
    }
    submitLock.current = true
    setSubmitRev(inputRevRef.current)
    setSubmitting(true)
    try {
      const target = mode === 'direct' ? 'direct_merge' : 'split_merge'
      const options = buildOptions()
      // 扫描快照：服务端按 size+mtime 复核后复用页数，提交不再整目录重扫
      const r = await api.submitFolder(
        srcFolder.trim(),
        target,
        options,
        true,
        scan.scan_id ? undefined : buildSnapshot(scan.files),
        scan.scan_id,
      )
      setTaskId(r.task_id)
      if (r.deduped) {
        // 后端幂等去重命中：同指纹批次已在排队/运行，直接转跟既有任务
        toast.info(`该批次已在运行（${r.task_id}），未重复提交`, {
          action: { label: '任务队列', onClick: () => onSubmitted(r.task_id) },
          duration: 8000,
        })
      } else {
        toast.success(`已开始${mode === 'direct' ? '直接合并' : '分件合并'}：${r.task_id}`, {
          action: { label: '任务队列', onClick: () => onSubmitted(r.task_id) },
          duration: 8000,
        })
      }
    } catch (e) {
      toast.error(stepFailed('任务', '提交', e))
    } finally {
      submitLock.current = false
      setSubmitting(false)
    }
  }

  /** 真正取消任务（停止 = 当前批次结束，已产出文件保留，不可续跑）。
   *  先提示已提交请求，最终状态以服务端实际结束状态为准（toast 不抢答成功）。 */
  const stopTask = async () => {
    if (!taskId) return
    toast.info('停止请求已提交：以服务端实际结束状态为准')
    try {
      await api.cancel(taskId)
    } catch (e) {
      toast.error(stepFailed('任务', '停止', e))
    }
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
      toast.error(stepFailed('运行日志', '导出', e))
    }
  }

  /** 扫描清单与任务清单分开导出，分页时由后端遍历整个索引。 */
  const exportList = async (taskOnly = false) => {
    try {
      if (taskOnly && taskId) {
        await api.exportTask(taskId)
        toast.success('已导出任务清单')
        return
      }
      if (scan?.scan_id && scan.complete) {
        await api.exportIndex(scan.scan_id)
        toast.success(`已导出扫描清单（${scan.total_files} 个文件）`)
        return
      }
      if (!scan?.files.length || scan.complete === false) {
        toast.error('还没有扫描结果：本次没有导出清单。请先选择原图像存储文件夹并扫描，或先在任务队列生成任务。')
        return
      }
      await api.exportScan(scan.files)
      toast.success(`已导出扫描清单（${scan.files.length} 个文件）`)
    } catch (e) {
      toast.error(stepFailed('扫描清单', '导出', e))
    }
  }

  /** 导出失败卷汇总：只在该任务确有失败卷时显示入口 */
  const exportFailures = async () => {
    if (!taskId) return
    try {
      await api.exportTaskFailures(taskId)
      toast.success('已导出失败卷汇总')
    } catch (e) {
      toast.error(stepFailed('失败卷汇总', '导出', e))
    }
  }

  /** 导出元数据 xlsx：扫描完成即可导出（案卷分组的卷内起止页；已导入分件表时附「分件表」工作表） */
  const exportMeta = async () => {
    if (!scan?.files.length || scan.complete === false || scan.scan_id) {
      toast.error('还没有扫描结果：本次没有导出元数据。请先选择原图像存储文件夹并扫描。')
      return
    }
    try {
      await api.exportScan(scan.files, '元数据.xlsx', {
        mode: 'meta',
        rows: rowsRef.current.map(toSheetRow),
      })
      toast.success(`已导出元数据（${scan.files.length} 个文件）`)
    } catch (e) {
      toast.error(stepFailed('元数据', '导出', e))
    }
  }

  /** 「下载模板」收进更多菜单后用临时锚点触发下载 */
  const downloadTemplate = () => {
    const a = document.createElement('a')
    a.href = api.sheetTemplateUrl
    a.download = ''
    a.click()
  }

  /* ---------------- 合并清单行 ---------------- */
  const ext = outputExt(opt.output_format)
  const rowsView = useMemo<PanelRow[]>(() => {
    if (scan?.scan_id) return []
    const files = scan?.files ?? []
    const ro: RowOpts = {
      prefix: opt.prefix_folders,
      connect: opt.connect_char,
      outDir: outFolder.trim(),
      ext,
      namePattern: extra.namePattern,
      byVolume: extra.layout === 'by_volume',
      keepStructure: opt.keep_structure,
    }
    let base: PanelRow[] =
      mode === 'direct' ? directRows(scan?.folders ?? [], ro) : sheetRows(rows, files, ro)
    if (preview) base = overlayPreview(base, preview.groups)
    // 任务状态只回填到与提交时同形状的清单：行数对不上说明用户已改表/换源，
    // 旧状态按下标贴会错位（新行显示上一任务的已完成/失败）
    if (task && task.files.length > 0 && task.files.length === base.length) {
      base = base.map((r, i) => {
        const f = task.files[i]
        if (!f) return r
        return {
          ...r,
          status: f.status || r.status,
          outPath: f.outputs[0] ?? r.outPath,
          issues: f.error ? [f.error] : r.issues,
        }
      })
    }
    return base
  }, [mode, scan, opt, extra, rows, preview, task, outFolder, ext])

  // 来源表只画前 RENDER_CAP 行（task-4：12202 行 ≈ 8.5 万 DOM 节点会卡数十秒）；
  // 校验 / 预览 / 导出 / 任务仍按全量 rows 执行，不受渲染截断影响
  const rowsViewShown = rowsView.length > RENDER_CAP ? rowsView.slice(0, RENDER_CAP) : rowsView

  /** 参数摘要：不用打开对话框就知道当前参数（输出 / 方向 / 同名 / 命名等关键项） */
  const optSummary = useMemo(() => {
    const parts: string[] = [
      OUTPUT_FORMAT_LABELS[opt.output_format],
      `${opt.dpi || 300} DPI · 质量 ${opt.jpeg_quality || 80}`,
      orientationLabel(orientationFrom(opt.auto_rotate, opt.rotate_deg)),
      sameNameLabel(sameNameFrom(opt.skip_existing, opt.overwrite), false),
    ]
    if (mode === 'direct') {
      if (opt.keep_structure) parts.push('保持结构')
      if (opt.prefix_folders) parts.push('加文件夹名前缀')
    } else {
      parts.push(extra.layout === 'by_volume' ? '按案卷分目录' : '平铺')
      parts.push(`命名 ${extra.namePattern.trim() || NAME_PATTERN_DEFAULT}`)
    }
    if (opt.export_meta) parts.push('元数据')
    return parts.join(' · ')
  }, [mode, opt, extra])

  /* ---------------- 主从视图（卷索引 + 件表） ---------------- */
  /** 校验问题行数（筛选入口 / 反馈行 / 阻塞摘要共用） */
  const problemRowCount = rows.filter((r) => hasBlockingIssue(r)).length

  /** 左侧卷索引：按行的案卷级档号分组；逐卷对账结果按 name 匹配回填 */
  const volumeEntries = useMemo<VolumeEntry[]>(() => {
    const checks = validation?.volumes ?? preview?.volumes ?? []
    const byName = new Map(checks.map((v) => [v.name, v]))
    const all: VolumeEntry = { value: 'all', count: rows.length }
    const list: VolumeEntry[] = [all]
    const byCode = new Map<string, VolumeEntry>()
    for (const r of rows) {
      const code = r.volume_no.trim()
      const key = code || '（未分卷）'
      let e = byCode.get(key)
      if (!e) {
        e = { value: key, code: code || undefined, count: 0, pages: 0, bad: 0 }
        byCode.set(key, e)
        list.push(e)
      }
      e.count++
      if (r.pages > 0) e.pages = (e.pages ?? 0) + r.pages
      if (hasBlockingIssue(r)) e.bad = (e.bad ?? 0) + 1
    }
    for (const e of byCode.values()) {
      const c = e.code ? byName.get(e.code) : undefined
      if (c) e.checked = c.ok
    }
    return list
  }, [rows, validation, preview])

  /** 右侧件表的过滤视图：卷 × 问题 × 搜索（全部基于全量数据，不改行序） */
  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase()
    return rows.filter((r) => {
      if (issueOnly && !hasBlockingIssue(r)) return false
      if (volFilter !== 'all') {
        const key = r.volume_no.trim() || '（未分卷）'
        if (key !== volFilter) return false
      }
      if (q && ![r.volume_no, r.file_no, r.title, r.extra].some((v) => v.toLowerCase().includes(q)))
        return false
      return true
    })
  }, [rows, volFilter, issueOnly, search])

  /** 只有在「全部卷 + 无筛选」视图下才允许拖拽改全表顺序 */
  const canReorder = volFilter === 'all' && !issueOnly && search.trim() === ''

  /** 待核对：有行但还没有服务端校验结论（校验中 / 补页中 / 尚未触发） */
  const pagePending = validation === null

  /** 校验结论 / 当前状态的一行反馈（设计 §3.4：反馈区，不用弹窗） */
  const stateText = useMemo(() => {
    if (importing) return '正在导入分件表…'
    if (scanning) return '正在读取目录并统计 PDF/TIFF 页数…'
    if (sourceStale) return '来源已更换：按回车或重新扫描后继续'
    if (pagesPending) return `正在后台统计 ${pendingCount} 个 PDF/TIFF 页数…（期间不能开始合并）`
    if (running) return scan?.scan_id ? '正在按目录合并，请在任务中心查看总进度。' : '正在合并：进度见每行状态，可随时停止本批。'
    if (scan?.scan_id && mode === 'split') return '大目录已分页，请切换到直接合并。分件表合并请分批扫描。'
    if (mode === 'split' && rows.length) {
      if (!scan || !fileCount) return '已载入分件表，请先扫描含有图像或 PDF 的来源目录。'
      if (scan.complete === false) return '来源扫描不完整，请检查目录权限和文件数量后重新扫描。'
      if (validating) return '正在核对分件表…'
      if (validateError) return validateError
      if (blockerText) return `校验未通过。${blockerText}`
    }
    if (task?.result === 'partial' && inputRev === submitRev)
      return volumeFailureCount > 0
        ? `本批完成，部分成功：${volumeFailureCount} 卷失败未产出，详见失败汇总`
        : `本批完成，部分失败：${failedCount} 件未产出，详见任务详情`
    if (task?.status === 'done' && inputRev === submitRev) return '本批已完成，产物在输出目录'
    if (task?.status === 'error' && inputRev === submitRev) return '本批失败：详见任务详情（已产出文件保留）'
    if (task?.status === 'cancelled' && inputRev === submitRev) return '本批已停止：已产出文件保留，不可续跑'
    if (mode === 'direct') {
      if (!scan) return ''
      if (pagesPending) return `共 ${fileCount} 个文件，页数统计中，按末层目录合并`
      if (pagesUnmeasured) return `共 ${fileCount} 个文件，页数待实测，按末层目录合并`
      return `共 ${fileCount} 个文件 · ${totalPages} 页，按末层目录合并`
    }
    if (rows.length === 0) return scan ? '已扫描来源：导入分件表（Excel），或按页流生成每页一件。' : ''
    if (validating) return '正在核对分件表…'
    if (validation === null) return '待核对：分件表已就绪，等页数与校验完成后给出结论'
    if (validation.ok === true) return declaredMode
      ? '分件表校验通过，页数待实测（执行到该卷时核对）。'
      : '校验通过：可以开始合并（建议先核对输出）'
    return '请重新核对分件表与来源目录。'
  }, [
    scanning,
    sourceStale,
    pagesPending,
    pagesUnmeasured,
    declaredMode,
    pendingCount,
    running,
    task,
    failedCount,
    volumeFailureCount,
    mode,
    scan,
    fileCount,
    totalPages,
    rows.length,
    validating,
    validation,
    blockerText,
    importing,
    validateError,
    inputRev,
    submitRev,
  ])

  /** 试算结果是否还有效（来源/表/参数/输出任一变更即失效） */
  const previewStale = !!preview && previewRev !== inputRev

  /** 核对输出对话框的试算行 */
  const reviewRows = useMemo<ReviewRow[]>(() => {
    if (!preview) return []
    return preview.groups.map((g) => ({
      group: g.volume_no || g.name,
      code: g.file_no || g.name,
      pageLabel:
        g.g_start !== undefined && g.g_end !== undefined && g.g_start >= 1
          ? `${g.g_start}-${g.g_end}`
          : g.pages > 0
            ? `1-${g.pages}`
            : '—',
      outPath: g.out_path,
      status: g.status === 'skip' ? 'skip' : g.status === 'overwrite' ? 'overwrite' : 'new',
      issues: g.issues ?? [],
    }))
  }, [preview])

  const reviewReady =
    !!preview &&
    !previewStale &&
    blockers.length === 0 &&
    (mode === 'direct' || validation?.ok === true)

  /** 详情对话框的行与试算输出路径 */
  const detailRow = detailUid === null ? null : (rows.find((r) => r.uid === detailUid) ?? null)
  const detailOutPath = detailRow
    ? (preview?.groups.find((g) => g.file_no && g.file_no === detailRow.file_no)?.out_path ??
      rowsView.find((p) => p.code === detailRow.file_no)?.outPath)
    : undefined

  /* ---------------- 更多菜单 ---------------- */
  const moreGroups = useMemo<MenuGroup[]>(() => {
    const exportGroup = {
      title: '导出',
      actions: [
        {
          label: '导出扫描清单',
          icon: FileSpreadsheet,
          disabled: !fileCount || scan?.complete === false || scanning,
          title: '导出「文件名 → 页数」Excel 清单',
          onSelect: () => void exportList(),
        },
        {
          label: '导出本批任务清单',
          icon: FileSpreadsheet,
          disabled: !taskId,
          title: '导出本批任务的文件清单（以服务端记录为准）',
          onSelect: () => void exportList(true),
        },
        {
          label: '导出元数据',
          icon: FileSpreadsheet,
          disabled: !scan || !!scan.scan_id || !scan.files.length || scan.complete === false,
          title: '导出元数据 Excel（案卷分组卷内起止页；已导入分件表时附「分件表」工作表，不必等转换）',
          onSelect: () => void exportMeta(),
        },
        {
          label: '导出本批日志',
          icon: Download,
          disabled: !taskId,
          title: '下载本批任务的运行日志（.log）',
          onSelect: () => void exportLog(),
        },
      ],
    }
    const sheetGroup = {
      title: '分件表',
      actions: [
        {
          label: '导出分件表',
          icon: Download,
          disabled: rows.length === 0,
          title: '把当前分件表导出为 Excel（可再导入）',
          onSelect: () => void exportSheet(),
        },
        {
          label: '导出件数页数汇总',
          icon: FileSpreadsheet,
          disabled: rows.length === 0,
          title: '导出两工作表统计：各案卷件数/页数、每件文件页数（导入分件表后即可导出）',
          onSelect: () => void exportSheetSummary(),
        },
        {
          label: '下载模板',
          icon: FileSpreadsheet,
          title: '下载空白分件表模板（xlsx）',
          onSelect: downloadTemplate,
        },
        {
          label: '按页流生成：每页一件',
          icon: Scissors,
          disabled: totalPages <= 0 || !!scan?.scan_id,
          title: '覆盖当前分件表：每页生成一件（档号待补）',
          onSelect: onAutoSplitClick,
        },
        {
          label: '新增行',
          icon: Plus,
          title: '在表尾追加一行空白件',
          onSelect: addRow,
        },
        {
          label: selected.size > 0 ? `删除选中（${selected.size}）` : '删除选中',
          icon: Trash,
          disabled: selected.size === 0,
          title: '删除选中的件行（确认后执行；不动原文件）',
          onSelect: () => setConfirmDelete(true),
        },
      ],
    }
    const maintainGroup = {
      title: '维护',
      actions: [
        {
          label: '重新扫描来源',
          icon: RefreshCw,
          disabled: !srcFolder.trim() || scanning,
          title: '强制重扫当前目录（含同目录），刷新文件与页数统计',
          onSelect: () => {
            void scanFolder(srcFolder)
          },
        },
        {
          label: '打开输出根目录',
          icon: FolderOpen,
          title: '在文件管理器里打开输出根目录本身（本批产物在其下的 <时间戳>_<任务号> 子目录里）',
          onSelect: () => api.openOutputDir().catch(() => toast.error('没有打开输出文件夹：请确认输出目录仍存在后重试，或在任务详情里打开。')),
        },
        {
          label: '新建下一批',
          icon: Plus,
          disabled: running,
          // 设计（ui-redesign.md :43）：清空本批来源/表/结果关联，回到准备态；输出目录与参数保留
          title: '清空来源目录、分件表与本批结果关联，回到准备态（输出目录与参数保留）',
          onSelect: () => {
            if (scanning) cancelScan()
            setSrcFolder('')
            setScan(null)
            setRows([])
            setSelected(new Set())
            setFocus(null)
            setValidation(null)
            setVolFilter('all')
            setIssueOnly(false)
            setSearch('')
            setTaskId('')
            setPreview(null)
            setValidateError('')
            setScanError('')
            toast.info('已回到准备态：选择来源目录、导入分件表后开始下一批')
          },
        },
        {
          label: '清空本页',
          icon: Trash,
          title: '清空来源、分件表与任务转跟（不动已产出的文件）',
          onSelect: () => setConfirmClear(true),
        },
      ],
    }
    return mode === 'split'
      ? [exportGroup, sheetGroup, maintainGroup]
      : [exportGroup, maintainGroup]
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, scan, taskId, rows.length, selected.size, totalPages, srcFolder, scanning])

  const sourceHint = scan
    ? `${fileCount} 个文件 · ${pagesLabel} · ${scan.total_folders ?? scan.folders.length} 个目录`
    : ''

  const emptyHint =
    mode === 'direct'
      ? '选择原图像存储文件夹后自动扫描：每个末层目录合并成一份 PDF。'
      : '导入分件表（Excel），或在「更多 → 分件表」里按页流生成每页一件'

  const detailOpen = detailUid !== null
  const closeDetail = () => setDetailUid(null)

  /** 完成态有失败 → 主按钮旁标「部分完成/部分失败」并可下载失败汇总 */
  const showPartialFail = finished && (failedCount > 0 || volumeFailureCount > 0)

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
      <input
        ref={sheetInputRef}
        type="file"
        accept=".xlsx"
        className="hidden"
        onChange={onPickSheet}
      />

      <PageToolbar
        title="分件合并"
        summary={mode === 'direct' ? '按末层目录合并为独立文件' : '按分件表的页号范围合并'}
        actions={
          <>
            <label className="flex h-8 items-center gap-1 rounded-[4px] border bg-background px-2 text-[12px]" title="产物格式">
              <span className="text-muted-foreground">输出格式</span>
              <select className="h-6 max-w-40 bg-transparent text-[12px] outline-none" value={opt.output_format} onChange={(e) => {
                const v = e.target.value
                if (v === 'searchable' || v === 'pdf' || v === 'tif') setOpt((o) => ({ ...o, output_format: v }))
              }} aria-label="输出格式">
                <option value="searchable">双层PDF（可搜索）</option>
                <option value="pdf">普通PDF（仅图像）</option>
                <option value="tif">多页TIFF</option>
              </select>
            </label>
            {mode === 'split' && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => sheetInputRef.current?.click()}
                title="仅支持 .xlsx，导入成功后替换原分件表"
              >
                <Upload className="size-4" />
                导入/替换分件表
              </Button>
            )}
            <Button
              size="sm"
              variant="outline"
              onClick={() => setParamsOpen(true)}
              title="输出格式、命名、页面方向、同名处理、附加产物等全部合并参数"
            >
              <SlidersHorizontal className="size-4" />
              参数
            </Button>
            <MoreMenu groups={moreGroups} />
          </>
        }
      >
        <span id={modeLabelId} className="font-medium text-[13px]">合并模式</span>
        <div role="group" aria-labelledby={modeLabelId} className="flex items-center gap-0.5 rounded-[4px] border bg-muted/35 p-0.5">
          <Button
            size="sm"
            variant={mode === 'direct' ? 'default' : 'ghost'}
            aria-pressed={mode === 'direct'}
            className="h-7 rounded-[4px] px-3 text-[13px]"
            onClick={() => {
              setMode('direct')
              setPreview(null)
            }}
          >
            直接合并
          </Button>
          <Button
            size="sm"
            variant={mode === 'split' ? 'default' : 'ghost'}
            aria-pressed={mode === 'split'}
            className="h-7 rounded-[4px] px-3 text-[13px]"
            onClick={() => {
              setMode('split')
              setPreview(null)
            }}
          >
            分件合并
          </Button>
        </div>
      </PageToolbar>

      <FolderBar
        source={srcFolder}
        sourceLabel="来源目录"
        sourceHint={sourceHint}
        onSourceChange={onSourceChange}
        onSourceCommit={onSourceCommit}
        onPickSource={() => void pickSource()}
        scanning={scanning}
        output={outFolder}
        onOutputChange={setOutFolder}
        onOutputCommit={() => void commitOutput()}
        onPickOutput={() => void pickOutput()}
      />

      {scanning && (
        <div className="flex items-center gap-3 border-b px-3 py-1 text-xs" role="status">
          {scanProgress || '正在读取来源目录…'}
          <Button size="xs" variant="outline" onClick={cancelScan}>取消扫描</Button>
        </div>
      )}
      {scan?.scan_id && (
        <div className="flex items-center gap-3 border-b px-3 py-1 text-xs">
          {scan.truncated ? <span role="alert" className="text-destructive">已超上限，仅显示 {fileCount} 个文件，请缩小范围重扫。</span>
            : <span>大目录索引 · 共 {fileCount} 个文件 · 直接合并会处理全部目录，新增文件请重扫。</span>}
          {mode === 'split' && <Button size="xs" onClick={() => setMode('direct')}>切换到直接合并</Button>}
          <Button size="xs" variant="outline" disabled={scanning || running} onClick={() => void scanFolder(srcFolder)}>重新扫描</Button>
        </div>
      )}
      {(scanError || (mode === 'split' && validateError)) && (
        <div className="flex shrink-0 items-center gap-2 border-b border-destructive/30 bg-destructive/5 px-3 py-1.5 text-[12px] text-destructive" role="alert">
          {scanError && <span className="min-w-0 flex-1">{scanError}</span>}
          {mode === 'split' && validateError && (
            <span className="min-w-0 flex-1">{validateError}</span>
          )}
          {scanError && (
            <Button size="xs" variant="outline" className="h-6" disabled={scanning} onClick={() => void scanFolder(srcFolder)}>
              {scanning ? '扫描中…' : '重试扫描'}
            </Button>
          )}
          {mode === 'split' && validateError && (
            <Button size="xs" variant="outline" className="h-6" disabled={validating} onClick={() => runValidate(rowsRef.current)}>
              {validating ? '校验中…' : '重试校验'}
            </Button>
          )}
        </div>
      )}

      {/* 工作信息行：搜索 / 问题筛选（分件模式）+ 参数摘要（设计 §3.4：信息不靠弹窗） */}
      <div className="flex h-7 shrink-0 items-center gap-2 border-b bg-card px-2 text-[12px]">
        {mode === 'split' && !scan?.scan_id && (
          <>
            <input
              className="h-6 w-44 shrink-0 rounded-[4px] border bg-background px-1.5 text-[12px] outline-none focus:border-primary"
              placeholder="搜索档号 / 题名…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              aria-label="搜索件行"
            />
            <Button
              size="xs"
              variant={issueOnly ? 'default' : 'ghost'}
              className="h-5 px-1.5"
              onClick={() => setIssueOnly((v) => !v)}
              title="只显示有问题的件行"
            >
              <TriangleAlert className="size-4" />
              问题{problemRowCount > 0 ? ` ${problemRowCount}` : ''}
            </Button>
            <span className="text-border">·</span>
          </>
        )}
        <span className="text-muted-foreground min-w-0 flex-1 truncate" title={optSummary}>
          参数 {optSummary}
        </span>
      </div>

      {/* 主区：左卷索引 + 右主表（设计 §3.1 主从视图） */}
      <div className="flex min-h-0 flex-1">
        {mode === 'split' && !scan?.scan_id && (
          <VolumeIndex
            entries={volumeEntries}
            value={volFilter}
            onChange={setVolFilter}
            waiting={!scan}
          />
        )}
        {scan?.scan_id ? (
          <IndexedTable key={scan.scan_id} scan={scan} options={{
            prefix: opt.prefix_folders, connect: opt.connect_char, outDir: outFolder.trim(),
            ext, keepStructure: opt.keep_structure,
          }} />
        ) : mode === 'split' ? (
          <FileTable
            rows={filteredRows}
            selected={selected}
            focus={focus}
            onFocusChange={setFocus}
            onEdit={editCell}
            onToggleRow={toggleRow}
            onTogglePage={togglePage}
            onSelectAllFiltered={selectAllFiltered}
            onReorder={
              canReorder
                ? (from, to) => reorderByUid(filteredRows[from]?.uid, filteredRows[to]?.uid)
                : undefined
            }
            onOpenDetail={setDetailUid}
            pageMode={validation?.mode ?? preview?.mode}
            pending={pagePending}
            emptyHint={emptyHint}
            filteredEmptyHint="当前筛选没有匹配的件：调整卷 / 问题 / 搜索条件"
          />
        ) : (
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            <GroupTable
              rows={rowsViewShown}
              empty={emptyHint}
              busy={scanning}
              hiddenCount={rowsView.length - rowsViewShown.length}
            />
          </div>
        )}
      </div>

      {/* 底部执行区（设计 §3.6）：状态反馈 + 核对输出 / 开始合并（打开本批输出）/ 停止本批 */}
      <div
        data-slot="page-footer"
        className="flex min-h-[44px] shrink-0 items-center gap-2 border-t bg-card px-2 text-[12px]"
      >
        <div className="flex min-w-0 flex-1 flex-col leading-tight">
          <span role="status" className={cn(blockers.length || validateError ? 'break-words text-red-600' : 'truncate')} title={stateText}>
            {stateText || '准备就绪'}
          </span>
          <span className="text-muted-foreground flex items-center gap-1 truncate text-[11px]">
            <span className="num">共 {fileCount} 个文件</span>
            <span className="text-border">·</span>
            <span className="num">{pagesLabel}</span>
            {mode === 'split' && (
              <>
                <span className="text-border">·</span>
                <span className="num">
                  {rows.length} 件 · {volumeCount(rows)} 卷
                </span>
              </>
            )}
            <span className="text-border">·</span>
            <span className="truncate font-mono" title={outFolder}>
              输出 {outFolder || '—'}
            </span>
            {task && (
              <>
                <span className="text-border">·</span>
                <span className="num truncate">
                  任务 {task.id} · {STATUS_LABELS[task.status] ?? task.status}
                </span>
              </>
            )}
            {storageText && (
              <>
                <span className="text-border">·</span>
                <span className="truncate text-muted-foreground">{storageText}</span>
              </>
            )}
            {showPartialFail && (
              <span className="flex items-center gap-2 text-amber-600">
                {partialLabel}
                {volumeFailureCount > 0 && (
                  <button
                    type="button"
                    className="rounded border border-amber-300 px-1.5 py-0.5 text-[11px] hover:bg-amber-50"
                    onClick={exportFailures}
                  >
                    失败汇总
                  </button>
                )}
              </span>
            )}
          </span>
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {startHint && !blockerText && !running && !finished && (
            <span className="text-muted-foreground hidden max-w-72 truncate text-[11px] lg:inline" title={startHint}>
              {startHint}
            </span>
          )}
          {validateError && !running && (
            <Button
              size="sm"
              variant="ghost"
              className="h-6"
              onClick={() => runValidate(rowsRef.current)}
              title="重新发送校验请求"
            >
              重试校验
            </Button>
          )}
          {running ? (
            /* 运行态：核对输出原位改「查看任务」（设计 §3.6） */
            <Button
              size="sm"
              variant="outline"
              onClick={() => onSubmitted(taskId)}
              title="跳到「任务中心」查看本批进度"
            >
              <ListChecks className="size-4" />
              查看任务
            </Button>
          ) : (
            <Button
              size="sm"
              variant="outline"
              disabled={!hasSource || previewing || scanning || importing || sourceStale || !!scan?.scan_id || (mode === 'split' && !splitValidated && !splitInvalid)}
              onClick={openReview}
              title="不写盘、不做 OCR，只算出将产出什么；核对通过后再开始合并"
            >
              {previewing ? (
                <LoaderCircle className="size-4 animate-spin" />
              ) : (
                <ListChecks className="size-4" />
              )}
              核对输出
            </Button>
          )}
          {finished && task?.status !== 'cancelled' && (
            /* 完成态：主按钮原位变「打开本批输出」 */
            <Button
              size="sm"
              variant="default"
              onClick={() => {
                if (task) api.openFolder(task.id).catch(() => toast.error('没有打开输出文件夹：请确认输出目录仍存在后重试，或在任务详情里打开。'))
              }}
            >
              <FolderOpen className="size-4" />
              打开本批输出
            </Button>
          )}
          {(!finished || (scan?.scan_id && task?.status !== 'done') || (submitRev >= 0 && inputRev !== submitRev)) && (
            <span className="inline-flex" title={startHint}>
              <Button
                size="sm"
                variant="default"
                disabled={!canStart || submitting || running}
                onClick={() => void submit()}
              >
                {submitting ? (
                  <LoaderCircle className="size-4 animate-spin" />
                ) : (
                  <Play className="size-4" />
                )}
                {'开始合并'}
              </Button>
            </span>
          )}
          {running && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setConfirmStop(true)}
              title="停止：当前批次结束，已产出文件保留（不可续跑），需确认"
            >
              <Ban className="size-4" />
              停止本批
            </Button>
          )}
        </div>
      </div>

      {/* ---------------- 对话框 ---------------- */}
      {paramsOpen && (
        <MergeParamsDialog
          mode={mode}
          opt={opt}
          extra={extra}
          onApply={(o, e) => {
            setOpt(o)
            setExtra(e)
            setPreview(null)
            setParamsOpen(false)
          }}
          onClose={() => setParamsOpen(false)}
        />
      )}

      <ReviewDialog
        open={reviewOpen}
        onClose={() => setReviewOpen(false)}
        titles={`来源 ${srcFolder.trim() || '—'} · ${mode === 'split' ? `表 ${rows.length} 行` : '按末层目录分组'} · ${optSummary}`}
        stats={{
          items: preview?.total_groups ?? 0,
          pages: preview?.declared_total_pages ?? preview?.total_pages ?? 0,
          skipped: preview?.skipped ?? 0,
          overwrite: preview?.groups.filter((g) => g.status === 'overwrite').length ?? 0,
        }}
        groups={reviewRows}
        ready={reviewReady}
        invalid={previewStale}
        blockers={blockers}
        pending={previewing}
        onRecheck={() => void runPreview()}
      />

      <FileDetailDialog
        open={detailOpen}
        onClose={closeDetail}
        row={detailRow}
        outPath={detailOutPath}
      />

      <ConfirmDialog
        open={confirmStop}
        title="停止本批合并？"
        message={`任务 ${taskId} 将停止：\n· 已生成的文件保留\n· 本批停止后不能续跑\n· 重新开始会创建新批次（已跳过/已完成的件不会自动续接）`}
        confirmLabel="停止本批"
        destructive
        onConfirm={() => void stopTask()}
        onClose={() => setConfirmStop(false)}
      />

      <ConfirmDialog
        open={confirmDelete}
        title="删除选中的件行？"
        message={`将从分件表删除选中的 ${selected.size} 件。\n删除只改分件表，不动原文件，删除后需重新核对。`}
        confirmLabel="删除"
        destructive
        onConfirm={deleteSelected}
        onClose={() => setConfirmDelete(false)}
      />

      <ConfirmDialog
        open={confirmAutoSplit}
        title="替换当前分件表？"
        message={`已有一份分件表（${rows.length} 行）。\n继续将整表替换为「每页一件」的新表（${totalPages} 件），原表不保留。`}
        confirmLabel="替换"
        destructive
        onConfirm={autoSplit}
        onClose={() => setConfirmAutoSplit(false)}
      />

      <ConfirmDialog
        open={confirmClear}
        title="清空本页？"
        message="将清空来源目录、分件表与任务跟踪。\n只清本页工作状态，不动已产出的文件与任务记录。"
        confirmLabel="清空"
        destructive
        onConfirm={clearPanel}
        onClose={() => setConfirmClear(false)}
      />
    </div>
  )
}
