import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ChangeEvent } from 'react'
import {
  Ban,
  Download,
  Eye,
  FileSpreadsheet,
  FolderOpen,
  ListChecks,
  LoaderCircle,
  Play,
  Plus,
  RefreshCw,
  Scissors,
  Trash,
  Upload,
} from 'lucide-react'
import { toast } from 'sonner'

import { FolderBar } from '@/components/archive/FolderBar'
import { GroupTable } from '@/components/archive/GroupTable'
import { MergeOptionsBar } from '@/components/archive/MergeOptions'
import { SheetSummary } from '@/components/archive/SheetSummary'
import { SheetTable } from '@/components/archive/SheetTable'
import { SplitSheetOptions } from '@/components/archive/SplitSheetOptions'
import type { SplitExtra } from '@/components/archive/SplitSheetOptions'
import { TEMPLATE_COLUMNS } from '@/lib/types'
import type { EditableRow, FocusCell, SheetField, VolumePages } from '@/components/archive/model'
import {
  autoRows,
  blankRow,
  coverStats,
  importRows,
  recalcRows,
  scanVolumes,
  toSheetRow,
  volumeCount,
} from '@/components/archive/model'
import type { PanelRow, RowOpts } from '@/components/archive/panel'
import { directRows, lastSeg, overlayPreview, segments, sheetRows } from '@/components/archive/panel'
import { errText, isScanFile, toRanges } from '@/components/archive/format'
import {
  NAME_PATTERN_DEFAULT,
  PREF,
  readBoolPref,
  readNamePatternPref,
  readNumPref,
  readPref,
} from '@/components/dense/prefs'
import { FileActions } from '@/components/shell/FileActions'
import { FirstRunGuide } from '@/components/shell/FirstRunGuide'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { Section } from '@/components/shell/Section'
import { Button, buttonVariants } from '@/components/ui/button'
import { api } from '@/lib/api'
import { loadTab, saveTab } from '@/lib/tabState'
import type {
  MergeOptions,
  PreviewResult,
  ScanFile,
  ScanFolder,
  ScanResult,
  SheetValidation,
  SplitMergeOptions,
  TaskSummary,
} from '@/lib/types'
import { OUTPUT_FORMAT_LABELS, STATUS_LABELS, outputExt } from '@/lib/types'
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
type SourceKind = 'none' | 'folder' | 'intake'

/** 与设置页无关的固定默认值 */
const BASE_OPT: MergeOptions = {
  auto_rotate: true,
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

/** 设置页的默认参数真的会作用到本页：DPI / 质量 / 命名模板 / 布局 / 每卷合并 */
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
    layout: readPref(PREF.layout, 'by_volume') === 'flat' ? 'flat' : 'by_volume',
    namePattern: readNamePatternPref(),
    mergeVolume: readBoolPref(PREF.mergeVolume, false),
    exportCatalog: true,
  }
}

/** 「停止」的二次确认窗口：4 秒内再点一次才真的取消任务 */
const STOP_CONFIRM_MS = 4000

/** 来源表渲染上限（task-4）：上万行全画进 DOM 会卡数十秒，只渲染前 500 行；纯计算保持全量 */
const RENDER_CAP = 500

export function SplitPage({
  tasks,
  outputDir,
  onOutputDirChange,
  onSubmitted,
  onOpenResults,
  onOpenHelp,
}: SplitPageProps) {
  /* ---------------- 面板（切页签后从 lib/tabState 复原） ---------------- */
  // 只读一次：loadTab 会摸 localStorage，别在每次渲染里都读
  const initRef = useRef<Record<string, unknown> | null | undefined>(undefined)
  if (initRef.current === undefined) initRef.current = loadTab('split')
  const cached = initRef.current
  const modeLabelId = useId()
  const [mode, setMode] = useState<Mode>(() => (cached?.mode === 'split' ? 'split' : 'direct'))
  const [sourceKind, setSourceKind] = useState<SourceKind>(() => {
    const k = cached?.sourceKind
    if (k === 'folder' || k === 'intake') return k
    return 'none'
  })
  const [srcFolder, setSrcFolder] = useState(() =>
    typeof cached?.srcFolder === 'string' ? cached.srcFolder : '',
  )
  const [outFolder, setOutFolder] = useState(outputDir)
  const [desktop, setDesktop] = useState(() => api.isDesktop())
  const [scan, setScan] = useState<ScanResult | null>(() => (cached?.scan as ScanResult) ?? null)
  const [scanning, setScanning] = useState(false)
  const [progress, setProgress] = useState<number | null>(null)
  const [intakeId, setIntakeId] = useState(() =>
    typeof cached?.intakeId === 'string' ? cached.intakeId : '',
  )
  const [opt, setOpt] = useState<MergeOptions>(() => ({
    ...defaultOpt(),
    ...((cached?.opt as Partial<MergeOptions> | undefined) ?? {}),
  }))
  const [extra, setExtra] = useState<SplitExtra>(() => {
    const e: SplitExtra = {
      ...defaultExtra(),
      ...((cached?.extra as Partial<SplitExtra> | undefined) ?? {}),
    }
    // 旧版默认列位是全 0（= 自动识别）。缓存里恰好还是全 0 视为「从没动过」，
    // 一次性升级成模板列位；用户显式改过的任何非 0 组合不受影响。
    const c = e.columns
    if (!c.volume_no && !c.file_no && !c.page_spec && !c.title && !c.extra) {
      e.columns = { ...TEMPLATE_COLUMNS }
    }
    // 旧版默认命名模板 {file_no}_{title}：缓存里恰好还是它视为「从没动过」，
    // 一次性升级成新默认；用户显式改过的任何其它模板不受影响。
    if (e.namePattern === '{file_no}_{title}') {
      e.namePattern = NAME_PATTERN_DEFAULT
    }
    return e
  })

  /* ---------------- 分件表 ---------------- */
  const initialRows: EditableRow[] = Array.isArray(cached?.rows)
    ? (cached.rows as EditableRow[])
    : []
  const [rows, setRows] = useState<EditableRow[]>(initialRows)
  /** 分件表可收起：默认「有数据就展开，没数据收起」，用户手动切换后记住选择 */
  const [sheetOpen, setSheetOpen] = useState<boolean>(() =>
    typeof cached?.sheetOpen === 'boolean' ? cached.sheetOpen : initialRows.length > 0,
  )
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [focus, setFocus] = useState<FocusCell | null>(null)
  const [validation, setValidation] = useState<SheetValidation | null>(null)
  const [validating, setValidating] = useState(false)

  /* ---------------- 任务 ---------------- */
  const [taskId, setTaskId] = useState(() =>
    typeof cached?.taskId === 'string' ? cached.taskId : '',
  )
  const [submitting, setSubmitting] = useState(false)
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [previewing, setPreviewing] = useState(false)
  /** 合并选项默认收起：把版面让给合并清单，需要改参数时再展开 */
  const [optOpen, setOptOpen] = useState<boolean>(() => cached?.optOpen === true)
  const [dragOver, setDragOver] = useState(false)
  const [confirmStop, setConfirmStop] = useState(false)

  /* ---------------- refs ---------------- */
  const dirInputRef = useRef<HTMLInputElement>(null)
  const sheetInputRef = useRef<HTMLInputElement>(null)
  const pickedRef = useRef<File[]>([])
  const rowsRef = useRef<EditableRow[]>([])
  const selectedRef = useRef<Set<number>>(new Set())
  const validateTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const validateSeq = useRef(0)
  const addFilesRef = useRef<(files: File[]) => void>(() => {})
  const deleteRef = useRef<() => void>(() => {})
  // in-flight 锁：setSubmitting 之后按钮才禁用，同一帧双击会建两个任务
  const submitLock = useRef(false)
  const stopTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    setOutFolder(outputDir)
  }, [outputDir])

  useEffect(() => {
    rowsRef.current = rows
    selectedRef.current = selected
  }, [rows, selected])

  // 切页签会把本页卸载：状态写回 tabState（File 之类的只留在内存里）
  useEffect(() => {
    saveTab(
      'split',
      { mode, sourceKind, srcFolder, intakeId, scan, rows, extra, opt, taskId, optOpen, sheetOpen },
      ['mode', 'srcFolder', 'rows', 'extra', 'opt', 'optOpen', 'sheetOpen'],
    )
  }, [mode, sourceKind, srcFolder, intakeId, scan, rows, extra, opt, taskId, optOpen, sheetOpen])

  // 桌面桥是页面加载后才注入的：就绪后切到"桌面模式"（原生对话框 + 路径源）
  useEffect(() => api.onDesktopReady(() => setDesktop(true)), [])

  // ?folder=<绝对路径> 深链：把文件夹拖到 exe/快捷方式上打开，或命令行带参数启动时直接扫目录
  useEffect(() => {
    const q = new URLSearchParams(location.search).get('folder')
    if (!q) return
    const f = q.trim()
    if (!f) return
    setSrcFolder(f)
    setSourceKind('folder')
    void scanFolder(f)
    history.replaceState(null, '', location.pathname)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 浏览器模式的文件夹选择：webkitdirectory 不在 React 类型里
  useEffect(() => {
    const el = dirInputRef.current
    if (!el) return
    el.setAttribute('webkitdirectory', '')
    el.setAttribute('directory', '')
  }, [])

  const totalPages = scan?.total_pages ?? 0
  const fileCount = scan?.files.length ?? 0
  /** 案卷目录页数表：按 rel 一级目录聚合（「根 / 案卷目录 / 图片」树才有；null = 全局页流语义） */
  const volumePages = useMemo<VolumePages[] | null>(() => scanVolumes(scan), [scan])
  const hasSource =
    sourceKind === 'folder' ? srcFolder.trim().length > 0 : sourceKind === 'intake' && !!intakeId
  const task = useMemo(() => tasks.find((t) => t.id === taskId) ?? null, [tasks, taskId])
  const running = !!task && (task.status === 'running' || task.status === 'queued')
  /** 路径框已改但还没重新扫描（回车/点「扫描」才提交）：清单/校验/页数还是旧目录的，不能开始 */
  const sourceStale = sourceKind === 'folder' && (!scan || scan.folder !== srcFolder.trim())

  /* ---------------- 分件表校验 ---------------- */
  const runValidate = useCallback(
    (next: EditableRow[]) => {
      if (next.length === 0) {
        setValidation(null)
        setValidating(false)
        return
      }
      const seq = validateSeq.current + 1
      validateSeq.current = seq
      setValidating(true)
      api
        .validateSheet(next.map(toSheetRow), totalPages, volumePages ?? undefined)
        .then((v) => {
          if (seq !== validateSeq.current) return
          setValidation(v)
          setRows((cur) => {
            if (!Array.isArray(v.rows) || v.rows.length !== cur.length) return cur
            return cur.map((r, i) => {
              const s = v.rows[i]
              return {
                ...r,
                start: s.start,
                end: s.end,
                pages: s.pages,
                g_start: s.g_start,
                g_end: s.g_end,
                issues: s.issues ?? [],
              }
            })
          })
        })
        .catch(() => {
          if (seq === validateSeq.current) setValidation(null)
        })
        .finally(() => {
          if (seq === validateSeq.current) setValidating(false)
        })
    },
    [totalPages, volumePages],
  )

  const scheduleValidate = useCallback(() => {
    if (validateTimer.current) clearTimeout(validateTimer.current)
    validateTimer.current = setTimeout(() => runValidate(rowsRef.current), 250)
  }, [runValidate])

  useEffect(() => {
    return () => {
      if (validateTimer.current) clearTimeout(validateTimer.current)
      if (stopTimer.current) clearTimeout(stopTimer.current)
    }
  }, [])

  useEffect(() => {
    setRows((prev) => (prev.length ? recalcRows(prev, totalPages, volumePages) : prev))
  }, [totalPages, volumePages])

  const applyRows = useCallback(
    (next: EditableRow[]) => {
      const recalculated = recalcRows(next, totalPages, volumePages)
      rowsRef.current = recalculated
      setRows(recalculated)
      setPreview(null)
      if (recalculated.length) scheduleValidate()
      else setValidation(null)
    },
    [scheduleValidate, totalPages, volumePages],
  )

  /* ---------------- 路径与扫描 ---------------- */
  const scanFolder = useCallback(async (folder: string) => {
    const f = folder.trim()
    if (!f) return
    setScanning(true)
    try {
      const r = await api.scanFolder(f, true)
      setScan(r)
      setPreview(null)
      if (r.files.length === 0) {
        toast.warning('没找到可处理的图像/PDF：支持 TIF/TIFF、PDF、PNG、JPG、BMP、WebP，请确认目录选对')
      } else {
        toast.success(
          `扫描完成：${r.files.length} 个文件 / ${r.total_pages} 页 / ${r.folders.length} 个目录`,
        )
      }
    } catch (e) {
      // 扫描失败就是失败：清单清空、开始按钮禁用，绝不拿假数据顶上
      setScan(null)
      setPreview(null)
      toast.error('扫描失败：' + errText(e))
    } finally {
      setScanning(false)
    }
  }, [])

  const onSourceChange = (v: string) => {
    if (sourceKind === 'intake') return
    setSrcFolder(v)
    if (v.trim()) {
      setSourceKind('folder')
    } else {
      setSourceKind('none')
      setScan(null)
    }
  }

  const onSourceCommit = () => {
    if (sourceKind === 'intake') return
    const f = srcFolder.trim()
    if (!f) {
      setSourceKind('none')
      setScan(null)
      return
    }
    setSourceKind('folder')
    if (scan?.folder === f) return
    void scanFolder(f)
  }

  const pickSource = async () => {
    if (desktop) {
      const p = await api.pickFolder(srcFolder.trim())
      if (!p) return
      setSrcFolder(p)
      setSourceKind('folder')
      setIntakeId('')
      pickedRef.current = []
      await scanFolder(p)
      return
    }
    dirInputRef.current?.click()
  }

  const pickOutput = async () => {
    if (!desktop) {
      toast.info('浏览器模式：请直接输入服务端可写的绝对路径')
      return
    }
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
  }

  // 输出框被清空时给提示并回填原值（否则点开始又会静默写回旧目录）
  const commitOutput = async () => {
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
  }

  /* ---------------- 浏览器上传（退化路径） ---------------- */
  const runIntake = useCallback(async (files: File[]) => {
    setProgress(0)
    try {
      // rel = webkitRelativePath 去掉第一段（用户所选根目录名）后的 POSIX 路径：
      // 后端按 rel 建目录落盘，各案卷目录里的同名文件（001/1.jpg 与 002/1.jpg）不再互相覆盖
      const relOf = (f: File): string => {
        const wrp = (f as File & { webkitRelativePath?: string }).webkitRelativePath || ''
        const segs = wrp.replace(/\\/g, '/').split('/').filter(Boolean)
        return segs.length > 1 ? segs.slice(1).join('/') : f.name
      }
      const rels = files.map(relOf)
      const res = await api.intake(files, rels, (p) => setProgress(Math.round(p)))
      const sf: ScanFile[] = res.files.map((f, i) => {
        // 优先用后端返回的 rel（落盘用的就是它）；老后端没有 rel 时退回本地算的
        const rel = f.rel || rels[i] || f.name
        return { path: rel, name: f.name, rel, pages: f.pages, size: f.size, kind: f.kind }
      })
      const dirs = new Map<string, ScanFolder>()
      for (const f of sf) {
        const dir = segments(f.rel).slice(0, -1).join('\\')
        const cur = dirs.get(dir)
        if (cur) {
          cur.files += 1
          cur.pages += f.pages
        } else {
          dirs.set(dir, {
            path: dir,
            name: lastSeg(dir) || '根目录',
            files: 1,
            pages: f.pages,
            rel: dir,
          })
        }
      }
      const pages = sf.reduce((s, f) => s + f.pages, 0)
      // 根目录显示名 = webkitRelativePath 的第一段（用户所选目录名）；拖拽上传没有目录信息
      const first = files[0] as (File & { webkitRelativePath?: string }) | undefined
      const root =
        (first?.webkitRelativePath || '').replace(/\\/g, '/').split('/').filter(Boolean)[0] ||
        '上传目录'
      setScan({ folder: root, files: sf, total_pages: pages, folders: [...dirs.values()] })
      setIntakeId(res.intake_id)
      setSourceKind('intake')
      setSrcFolder(root)
      setPreview(null)
      toast.success(`已上传 ${sf.length} 个文件 / ${pages} 页`)
    } catch (e) {
      toast.error(`上传失败：${errText(e)}`)
    } finally {
      setProgress(null)
    }
  }, [])

  // 上传身份 = webkitRelativePath（含目录结构）；只按 f.name 去重会把各案卷目录里
  // 同名的 001.jpg 静默丢掉（真实客户树每个卷目录都有 001.jpg）
  const fileIdent = (f: File): string =>
    (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name

  const addFiles = useCallback(
    (incoming: File[]) => {
      if (incoming.length === 0) return
      const scanFiles = incoming.filter((f) => isScanFile(f.name))
      if (scanFiles.length === 0) {
        toast.error('仅支持 TIF / TIFF / PDF / PNG / JPG / BMP')
        return
      }
      const have = new Set(pickedRef.current.map(fileIdent))
      const fresh: File[] = []
      for (const f of scanFiles) {
        const id = fileIdent(f)
        if (have.has(id)) continue
        have.add(id)
        fresh.push(f)
      }
      if (fresh.length === 0) {
        toast.info('这些文件已在上传列表中')
        return
      }
      const merged = [...pickedRef.current, ...fresh]
      pickedRef.current = merged
      void runIntake(merged)
    },
    [runIntake],
  )

  useEffect(() => {
    addFilesRef.current = addFiles
  }, [addFiles])

  // 整窗拖拽（浏览器模式补充上传；桌面模式走路径）
  useEffect(() => {
    let depth = 0
    const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer?.types ?? []).includes('Files')
    const onEnter = (e: DragEvent) => {
      if (!hasFiles(e)) return
      depth += 1
      setDragOver(true)
    }
    const onOver = (e: DragEvent) => {
      if (!hasFiles(e)) return
      e.preventDefault()
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
    }
    const onLeave = () => {
      depth = Math.max(0, depth - 1)
      if (depth === 0) setDragOver(false)
    }
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return
      e.preventDefault()
      depth = 0
      setDragOver(false)
      const files = Array.from(e.dataTransfer?.files ?? [])
      if (files.length) addFilesRef.current(files)
    }
    window.addEventListener('dragenter', onEnter)
    window.addEventListener('dragover', onOver)
    window.addEventListener('dragleave', onLeave)
    window.addEventListener('drop', onDrop)
    return () => {
      window.removeEventListener('dragenter', onEnter)
      window.removeEventListener('dragover', onOver)
      window.removeEventListener('dragleave', onLeave)
      window.removeEventListener('drop', onDrop)
    }
  }, [])

  const onPickSourceFiles = (e: ChangeEvent<HTMLInputElement>) => {
    const list = e.target.files
    if (list && list.length) addFiles(Array.from(list))
    e.target.value = ''
  }

  /* ---------------- 分件表操作 ---------------- */
  const editCell = (uid: number, field: SheetField, value: string) => {
    setPreview(null)
    setRows((prev) => {
      const next = prev.map((r) => {
        if (r.uid !== uid) return r
        const patch: Partial<EditableRow> = {}
        patch[field] = value
        return { ...r, ...patch }
      })
      const recalculated = recalcRows(next, totalPages, volumePages)
      rowsRef.current = recalculated
      return recalculated
    })
  }

  const toggleRow = (uid: number, additive: boolean) => {
    setSelected((prev) => {
      const next = additive ? new Set(prev) : new Set<number>()
      if (additive && prev.has(uid)) next.delete(uid)
      else next.add(uid)
      return next
    })
  }

  const toggleAll = () => {
    setSelected((prev) =>
      prev.size === rowsRef.current.length ? new Set() : new Set(rowsRef.current.map((r) => r.uid)),
    )
  }

  const reorderRows = (from: number, to: number) => {
    if (from === to) return
    const list = [...rowsRef.current]
    const [item] = list.splice(from, 1)
    if (!item) return
    list.splice(to, 0, item)
    applyRows(list)
    setFocus({ r: to, c: focus?.c ?? 0 })
  }

  const addRow = () => {
    const list = rowsRef.current
    const next = [...list, blankRow(list[list.length - 1])]
    applyRows(next)
    setSheetOpen(true)
    setFocus({ r: next.length - 1, c: 2 })
  }

  const deleteSelected = () => {
    if (selected.size === 0) return
    const next = rowsRef.current.filter((r) => !selected.has(r.uid))
    applyRows(next)
    setSelected(new Set())
  }

  useEffect(() => {
    deleteRef.current = deleteSelected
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
      toast.error('先扫描原图像存储文件夹')
      return
    }
    applyRows(autoRows(totalPages))
    setSelected(new Set())
    setSheetOpen(true)
    toast.success(`已按页流生成 ${totalPages} 件（每页一件，档号待补）`)
  }

  const importSheetFile = async (file: File) => {
    try {
      const res = await api.parseSheet(file)
      const next = importRows(res.rows ?? [])
      applyRows(next)
      setSelected(new Set())
      setSheetOpen(true)
      toast.success(`已导入 ${next.length} 行分件表`)
    } catch (e) {
      toast.error(`导入失败：${errText(e)}`)
    }
  }

  const onPickSheet = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) void importSheetFile(file)
    e.target.value = ''
  }

  const exportSheet = async () => {
    if (rowsRef.current.length === 0) {
      toast.error('分件表为空')
      return
    }
    try {
      await api.exportSheet(rowsRef.current.map(toSheetRow), totalPages, { columns: 'sheet' })
    } catch (e) {
      toast.error(`导出失败：${errText(e)}`)
    }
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
    }
    return o
  }, [mode, opt, extra])

  const runPreview = async () => {
    if (!hasSource) {
      toast.error('请先选择原图像存储文件夹')
      return
    }
    setPreviewing(true)
    try {
      const r = await api.previewTask({
        target: mode === 'direct' ? 'direct_merge' : 'split_merge',
        ...(sourceKind === 'folder' ? { source_folder: srcFolder.trim() } : { intake_id: intakeId }),
        options: buildOptions(),
      })
      setPreview(r)
      toast.success(
        `预览：${r.total_groups} 组 / ${r.total_pages} 页${r.skipped ? ` / 跳过 ${r.skipped}` : ''}`,
      )
      if (r.warnings?.length) toast.warning(r.warnings.slice(0, 3).join('；'))
    } catch (e) {
      toast.error('预览失败：' + errText(e))
    } finally {
      setPreviewing(false)
    }
  }

  // 必须有真实扫描结果才允许开始：宁可禁用，也不拿空/假清单跑任务
  // 分件模式下服务端校验 ok=false（卷页数不足 / 越界 / 重叠等）直接拦截：
  // 后端对「案卷目录页数不足」是 fail-closed（任务失败且不写产物），提前在这里挡住
  const splitInvalid = mode === 'split' && validation?.ok === false
  // 任务在排队/运行中不允许再点「开始」：再点会原样重跑整批（重复 OCR、重复产物），
  // 而且页面转跟新任务后，本页「停止」就取消不到旧任务了；
  // 路径改了没重扫同样不能开始：提交的目录与清单校验的数据不是同一份，会静默产出错页序的档案
  const canStart =
    hasSource &&
    !!scan &&
    scan.files.length > 0 &&
    (mode === 'direct' || rows.length > 0) &&
    !splitInvalid &&
    !running &&
    !sourceStale

  /** 主按钮禁用原因（hover 提示） */
  const startHint = running
    ? '当前批次正在运行：等它结束或先「停止」，再开始新一批（重复开始会重复整批任务）'
    : !hasSource
      ? '先选择原图像存储文件夹'
      : sourceStale
        ? '路径已修改但还没重新扫描：先点「扫描」或按回车刷新清单，再开始'
        : !scan || scan.files.length === 0
          ? '先扫描原图像存储文件夹（没有扫描结果不能开始）'
          : splitInvalid
        ? '分件表校验未通过：请处理汇总条里的问题（卷页数不足 / 超出本卷页数 / 重叠等）'
        : mode === 'split' && rows.length === 0
          ? '先导入分件表'
          : undefined

  const submit = async () => {
    if (submitLock.current) return
    if (running) {
      toast.error('当前批次正在运行：等它结束或先「停止」，再开始新一批（重复开始会重复整批任务）')
      return
    }
    // 路径框改了但还没重扫：分件表是按旧页流切的，提交新目录会静默产出错页序的档案
    if (sourceKind === 'folder' && scan?.folder !== srcFolder.trim()) {
      toast.error('路径已修改但还没重新扫描：正在重新扫描，完成后请核对分件表与清单再点「开始」')
      void scanFolder(srcFolder.trim())
      return
    }
    if (!hasSource) {
      toast.error('请先选择原图像存储文件夹')
      return
    }
    if (!scan || scan.files.length === 0) {
      toast.error('扫描结果为空：请选一个能读到扫描件的文件夹')
      return
    }
    if (!canStart) {
      toast.error('分件表为空：请导入 Excel 或点「按页流自动分件」')
      return
    }
    submitLock.current = true
    setSubmitting(true)
    try {
      const target = mode === 'direct' ? 'direct_merge' : 'split_merge'
      const options = buildOptions()
      const r =
        sourceKind === 'folder'
          ? await api.submitFolder(srcFolder.trim(), target, options)
          : await api.submitIntake(intakeId, target, options)
      setTaskId(r.task_id)
      // 不再弹「本次结果」面板：合并清单本身就是逐行状态视图（任务进度实时回填到每行）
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
      toast.error(`提交失败：${errText(e)}`)
    } finally {
      submitLock.current = false
      setSubmitting(false)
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
        toast.error('先选择原图像存储文件夹')
        return
      }
      await api.exportScan(scan.files)
      toast.success(`已导出扫描清单（${scan.files.length} 个文件）`)
    } catch (e) {
      toast.error(`导出清单失败：${errText(e)}`)
    }
  }

  /** 导出元数据 xlsx：扫描完成即可导出（案卷分组的卷内起止页；已导入分件表时附「分件表」工作表） */
  const exportMeta = async () => {
    if (!scan?.files.length) {
      toast.error('先选择原图像存储文件夹')
      return
    }
    try {
      await api.exportScan(scan.files, '元数据.xlsx', {
        mode: 'meta',
        rows: rowsRef.current.map(toSheetRow),
      })
      toast.success(`已导出元数据（${scan.files.length} 个文件）`)
    } catch (e) {
      toast.error(`导出元数据失败：${errText(e)}`)
    }
  }

  /* ---------------- 合并清单行 ---------------- */
  const ext = outputExt(opt.output_format)
  const rowsView = useMemo<PanelRow[]>(() => {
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
  // 校验 / 预览 / 导出 / 任务仍按全量 rows 执行，flowRanges 等纯计算不受影响
  const rowsShown = rows.length > RENDER_CAP ? rows.slice(0, RENDER_CAP) : rows
  const rowsViewShown = rowsView.length > RENDER_CAP ? rowsView.slice(0, RENDER_CAP) : rowsView

  const localStats = useMemo(() => coverStats(rows, totalPages, volumePages), [rows, totalPages, volumePages])
  const stat = useMemo(
    () => ({
      covered: validation?.covered_pages ?? localStats.covered,
      uncovered: validation ? toRanges(validation.uncovered) : localStats.uncovered,
      overlaps: validation ? toRanges(validation.overlaps) : localStats.overlaps,
    }),
    [validation, localStats],
  )

  /** 选项区收起时，段头摘要要让用户不用展开就知道当前参数 */
  const optSummary = useMemo(() => {
    const parts: string[] = [OUTPUT_FORMAT_LABELS[opt.output_format]]
    if (mode === 'split') {
      parts.push(extra.layout === 'by_volume' ? '按案卷分目录' : '平铺')
      parts.push(`命名 ${extra.namePattern.trim() || NAME_PATTERN_DEFAULT}`)
    } else {
      if (opt.keep_structure) parts.push('保持结构')
      if (opt.prefix_folders) parts.push('加文件夹名前缀')
    }
    if (opt.auto_rotate !== false) parts.push('自动转正')
    if (opt.rotate_deg) parts.push(`转 ${opt.rotate_deg}°`)
    if (opt.skip_existing) parts.push('跳过已存在')
    if (opt.overwrite) parts.push('覆盖')
    if (opt.export_meta) parts.push('元数据')
    return parts.join(' · ')
  }, [mode, opt, extra])

  /** 分件表段头摘要：收起时校验结论也要一眼可见（详细数字在展开后的汇总条里） */
  const sheetStat = useMemo(() => {
    const base = `${rows.length} 件 · ${volumeCount(rows)} 卷`
    if (rows.length === 0) return base
    if (validating) return `${base} · 校验中`
    if (validation?.ok === true) return `${base} · 校验通过`
    if (validation?.ok === false) {
      const bad = rows.filter((r) => r.issues.length > 0).length
      return `${base} · 校验未通过${bad > 0 ? `（${bad} 行待处理）` : ''}`
    }
    return `${base} · 本地预统计`
  }, [rows, validation, validating])

  const sourceHint = scan
    ? `${fileCount} 个文件 · ${totalPages} 页 · ${scan.folders.length} 个目录`
    : progress !== null
      ? `上传中 ${progress}%`
      : ''

  const emptyHint =
    mode === 'direct'
      ? '选择原图像存储文件夹后自动扫描：每个末层目录合并成一份 PDF'
      : '导入分件表或点「按页流自动分件」；下方表格可逐行编辑'

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
      <input
        ref={dirInputRef}
        type="file"
        multiple
        className="hidden"
        onChange={onPickSourceFiles}
      />
      <input
        ref={sheetInputRef}
        type="file"
        accept=".xlsx,.xls"
        className="hidden"
        onChange={onPickSheet}
      />

      <PageToolbar
        title="批量合并"
        summary={mode === 'direct' ? '按末层目录合并为独立文件' : '按分件表的页号范围合并'}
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
            <span className="inline-flex" title={startHint}>
              <Button
                size="sm"
                variant="default"
                disabled={!canStart || submitting}
                onClick={() => void submit()}
              >
                {submitting ? (
                  <LoaderCircle className="size-4 animate-spin" />
                ) : (
                  <Play className="size-4" />
                )}
                开始
              </Button>
            </span>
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
                  label: '导出元数据',
                  icon: FileSpreadsheet,
                  disabled: !scan || scan.files.length === 0,
                  title: '导出元数据 Excel（案卷分组的卷内起止页；已导入分件表时附「分件表」工作表，不必等转换）',
                  onSelect: () => void exportMeta(),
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

      <FirstRunGuide onOpenHelp={onOpenHelp} />

      <FolderBar
        source={srcFolder}
        sourceLocked={sourceKind === 'intake'}
        sourceHint={sourceHint}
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
        onOutputChange={setOutFolder}
        onOutputCommit={() => void commitOutput()}
        onPickOutput={() => void pickOutput()}
        desktop={desktop}
      />

      {/* 合并选项可收起：默认收起把版面让给合并清单；段头摘要显示当前关键参数 */}
      <Section
        title="合并选项"
        summary={optSummary}
        collapsible
        open={optOpen}
        onOpenChange={setOptOpen}
        className="shrink-0 border-b"
      >
        <MergeOptionsBar
          mode={mode}
          value={opt}
          onChange={(patch) => {
            setOpt((s) => ({ ...s, ...patch }))
            setPreview(null)
          }}
        />
        {mode === 'split' && (
          <SplitSheetOptions
            value={extra}
            onChange={(patch) => {
              setExtra((s) => ({ ...s, ...patch }))
              setPreview(null)
            }}
          />
        )}
      </Section>

      <Section
        title="合并清单"
        summary={`分组 ${rowsView.length} 个${preview ? ' · 已预览' : ''}`}
        actions={
          <Button
            size="xs"
            variant="ghost"
            disabled={!hasSource || scanning || sourceKind !== 'folder'}
            onClick={() => void scanFolder(srcFolder)}
          >
            <RefreshCw className="size-4" />
            重新扫描
          </Button>
        }
        className="min-h-0 flex-1 border-b"
      >
        <GroupTable
          rows={rowsViewShown}
          empty={emptyHint}
          busy={scanning}
          hiddenCount={rowsView.length - rowsViewShown.length}
        />
      </Section>

      {mode === 'split' && (
        <Section
          title="分件表"
          /* 汇总细节由下方 SheetSummary 承担，段头只留短摘要；收起时校验结论也要可见（sheetStat） */
          summary={sheetStat}
          collapsible
          open={sheetOpen}
          onOpenChange={setSheetOpen}
          actions={
            <>
              <Button size="xs" variant="ghost" onClick={() => sheetInputRef.current?.click()}>
                <Upload className="size-4" />
                导入分件表
              </Button>
              <Button
                size="xs"
                variant="ghost"
                disabled={rows.length === 0}
                onClick={() => void exportSheet()}
              >
                <Download className="size-4" />
                导出分件表
              </Button>
              <a
                className={cn(buttonVariants({ variant: 'ghost', size: 'xs' }), 'h-6 px-2 text-xs')}
                href={api.sheetTemplateUrl}
                download
                title="下载空白分件表模板（xlsx）"
              >
                <FileSpreadsheet className="size-4" />
                下载模板
              </a>
              <span className="bg-border mx-0.5 h-4 w-px" />
              <Button size="xs" variant="ghost" disabled={totalPages <= 0} onClick={autoSplit}>
                <Scissors className="size-4" />
                按页流自动分件
              </Button>
              <Button size="xs" variant="ghost" onClick={addRow}>
                <Plus className="size-4" />
                新增行
              </Button>
              <Button
                size="xs"
                variant="ghost"
                className="text-destructive hover:text-destructive"
                disabled={selected.size === 0}
                onClick={deleteSelected}
              >
                <Trash className="size-4" />
                删除选中{selected.size > 0 ? `（${selected.size}）` : ''}
              </Button>
            </>
          }
          className={cn('shrink-0 border-b', sheetOpen && 'h-[30%] min-h-[150px]')}
        >
          <SheetSummary
            totalPages={totalPages}
            covered={stat.covered}
            items={rows.length}
            volumes={volumeCount(rows)}
            uncovered={stat.uncovered}
            overlaps={stat.overlaps}
            serverBacked={validation !== null}
            validating={validating}
            problemRows={rows.filter((r) => r.issues.length > 0).length}
            pageMode={validation?.mode}
            volumeChecks={validation?.volumes}
            serverOk={validation?.ok}
          />
          <SheetTable
            rows={rowsShown}
            totalRows={rows.length}
            selected={selected}
            focus={focus}
            onFocusChange={setFocus}
            onEdit={editCell}
            onBlurCell={scheduleValidate}
            onToggleRow={toggleRow}
            onToggleAll={toggleAll}
            onReorder={reorderRows}
          />
        </Section>
      )}

      <div
        data-slot="page-footer"
        className="flex h-6 shrink-0 items-center gap-2 border-t bg-card px-2 text-[11px]"
      >
        <span className="num">共 {fileCount} 个文件</span>
        <span className="text-border">·</span>
        <span className="num">{totalPages} 页</span>
        <span className="text-border">·</span>
        <span className="num">分组 {rowsView.length} 个</span>
        <span className="text-border">·</span>
        <span className="min-w-0 truncate" title={outFolder}>
          输出 <span className="font-mono">{outFolder || '—'}</span>
        </span>
        {progress !== null && <span className="text-blue-600 shrink-0">上传 {progress}%</span>}
        {scanning && <span className="text-blue-600 shrink-0">扫描中…</span>}
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {task && (
            <span className="text-muted-foreground">
              任务 {task.id} · {STATUS_LABELS[task.status] ?? task.status}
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

      {dragOver && (
        <div className="border-primary bg-primary/5 pointer-events-none absolute inset-1 z-30 flex items-center justify-center border-2 border-dashed">
          <div className="bg-background flex items-center gap-2 rounded px-3 py-1.5 text-[12px] shadow-sm">
            <Upload className="size-4" />
            松开导入扫描件（浏览器模式上传；桌面模式请用「选择」选目录）
          </div>
        </div>
      )}
    </div>
  )
}
