import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ChangeEvent } from 'react'
import {
  Ban,
  Download,
  Eye,
  FileSpreadsheet,
  ListChecks,
  LoaderCircle,
  Play,
  Plus,
  RefreshCw,
  Scissors,
  Trash,
  Upload,
  X,
} from 'lucide-react'
import { toast } from 'sonner'

import { FolderBar } from '@/components/archive/FolderBar'
import { GroupTable } from '@/components/archive/GroupTable'
import { MergeOptionsBar } from '@/components/archive/MergeOptions'
import { ResultList } from '@/components/archive/ResultList'
import { SheetSummary } from '@/components/archive/SheetSummary'
import { SheetTable } from '@/components/archive/SheetTable'
import { SplitSheetOptions } from '@/components/archive/SplitSheetOptions'
import type { SplitExtra } from '@/components/archive/SplitSheetOptions'
import type { EditableRow, FocusCell, SheetField } from '@/components/archive/model'
import {
  autoRows,
  blankRow,
  coverStats,
  importRows,
  recalcRows,
  toSheetRow,
  volumeCount,
} from '@/components/archive/model'
import type { PanelRow, RowOpts } from '@/components/archive/panel'
import { directRows, lastSeg, overlayPreview, segments, sheetRows } from '@/components/archive/panel'
import { errText, isScanFile, toRanges } from '@/components/archive/format'
import { PageToolbar } from '@/components/shell/PageToolbar'
import { Section } from '@/components/shell/Section'
import { Button, buttonVariants } from '@/components/ui/button'
import { api } from '@/lib/api'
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
import { STATUS_LABELS, outputExt } from '@/lib/types'
import { cn } from 'cn'

/** 批量合并面板：直接合并 / 分件合并（对齐云鼎兰台操作顺序，见 docs/操作流对齐-云鼎兰台.md §4） */
export interface SplitPageProps {
  tasks: TaskSummary[]
  outputDir: string
  onOutputDirChange: (d: string) => void
  onSubmitted: (taskId: string) => void
  onOpenResults: (taskId?: string) => void
}

type Mode = 'direct' | 'split'
type SourceKind = 'none' | 'folder' | 'intake'

const DEFAULT_OPT: MergeOptions = {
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

const DEFAULT_EXTRA: SplitExtra = {
  excelPath: '',
  columns: { volume_no: 0, file_no: 0, page_spec: 0, title: 0, extra: 0 },
  pageSep: '-',
  layout: 'by_volume',
  namePattern: '{file_no}_{title}',
  mergeVolume: false,
  exportCatalog: true,
}

/** 扫描接口未就绪时的演示数据（3 个案卷目录 / 12 个文件 / 36 页） */
function mockScan(folder: string): ScanResult {
  const files: ScanFile[] = []
  const folders: ScanFolder[] = []
  let total = 0
  for (const vol of ['001-002-0001', '001-002-0002', '001-002-0003']) {
    let volPages = 0
    let volFiles = 0
    for (let i = 1; i <= 4; i += 1) {
      const pages = 2 + (i % 3)
      const name = `scan_${String(i).padStart(3, '0')}.tif`
      files.push({
        path: `${folder}\\${vol}\\${name}`,
        name,
        rel: `${vol}\\${name}`,
        pages,
        size: 1_200_000 + i * 12_000,
        kind: 'tif',
      })
      volPages += pages
      volFiles += 1
    }
    total += volPages
    folders.push({ path: `${folder}\\${vol}`, name: vol, files: volFiles, pages: volPages, rel: vol })
  }
  return { folder, files, total_pages: total, folders }
}

export function SplitPage({
  tasks,
  outputDir,
  onOutputDirChange,
  onSubmitted,
  onOpenResults,
}: SplitPageProps) {
  /* ---------------- 面板 ---------------- */
  const [mode, setMode] = useState<Mode>('direct')
  const [sourceKind, setSourceKind] = useState<SourceKind>('none')
  const [srcFolder, setSrcFolder] = useState('')
  const [outFolder, setOutFolder] = useState(outputDir)
  const [desktop, setDesktop] = useState(() => api.isDesktop())
  const [scan, setScan] = useState<ScanResult | null>(null)
  const [mock, setMock] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [progress, setProgress] = useState<number | null>(null)
  const [intakeId, setIntakeId] = useState('')
  const [opt, setOpt] = useState<MergeOptions>(DEFAULT_OPT)
  const [extra, setExtra] = useState<SplitExtra>(DEFAULT_EXTRA)

  /* ---------------- 分件表 ---------------- */
  const [rows, setRows] = useState<EditableRow[]>([])
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [focus, setFocus] = useState<FocusCell | null>(null)
  const [validation, setValidation] = useState<SheetValidation | null>(null)
  const [validating, setValidating] = useState(false)

  /* ---------------- 任务 ---------------- */
  const [taskId, setTaskId] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [showResults, setShowResults] = useState(false)
  const [dragOver, setDragOver] = useState(false)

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

  useEffect(() => {
    setOutFolder(outputDir)
  }, [outputDir])

  useEffect(() => {
    rowsRef.current = rows
    selectedRef.current = selected
  }, [rows, selected])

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
  const hasSource =
    sourceKind === 'folder' ? srcFolder.trim().length > 0 : sourceKind === 'intake' && !!intakeId
  const task = useMemo(() => tasks.find((t) => t.id === taskId) ?? null, [tasks, taskId])
  const running = !!task && (task.status === 'running' || task.status === 'queued')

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
        .validateSheet(next.map(toSheetRow), totalPages)
        .then((v) => {
          if (seq !== validateSeq.current) return
          setValidation(v)
          setRows((cur) => {
            if (!Array.isArray(v.rows) || v.rows.length !== cur.length) return cur
            return cur.map((r, i) => {
              const s = v.rows[i]
              return { ...r, start: s.start, end: s.end, pages: s.pages, issues: s.issues ?? [] }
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
    [totalPages],
  )

  const scheduleValidate = useCallback(() => {
    if (validateTimer.current) clearTimeout(validateTimer.current)
    validateTimer.current = setTimeout(() => runValidate(rowsRef.current), 250)
  }, [runValidate])

  useEffect(() => {
    return () => {
      if (validateTimer.current) clearTimeout(validateTimer.current)
    }
  }, [])

  useEffect(() => {
    setRows((prev) => (prev.length ? recalcRows(prev, totalPages) : prev))
  }, [totalPages])

  const applyRows = useCallback(
    (next: EditableRow[]) => {
      const recalculated = recalcRows(next, totalPages)
      rowsRef.current = recalculated
      setRows(recalculated)
      if (recalculated.length) scheduleValidate()
      else setValidation(null)
    },
    [scheduleValidate, totalPages],
  )

  /* ---------------- 路径与扫描 ---------------- */
  const scanFolder = useCallback(async (folder: string) => {
    const f = folder.trim()
    if (!f) return
    setScanning(true)
    try {
      const r = await api.scanFolder(f, true)
      setScan(r)
      setMock(false)
      setPreview(null)
      toast.success(
        `扫描完成：${r.files.length} 个文件 / ${r.total_pages} 页 / ${r.folders.length} 个目录`,
      )
    } catch (e) {
      const m = mockScan(f)
      setScan(m)
      setMock(true)
      setPreview(null)
      toast.warning(`扫描接口未就绪（${errText(e)}），已载入演示数据`)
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
      setMock(false)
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
    if (scan?.folder === f && !mock) return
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

  const commitOutput = async () => {
    const next = outFolder.trim()
    if (!next || next === outputDir) return
    try {
      const r = await api.saveConfig(next)
      onOutputDirChange(r.output_dir)
      toast.success('输出目录已保存')
    } catch (e) {
      toast.error(`保存输出目录失败：${errText(e)}`)
    }
  }

  /* ---------------- 浏览器上传（退化路径） ---------------- */
  const runIntake = useCallback(async (files: File[]) => {
    setProgress(0)
    try {
      const res = await api.intake(files, (p) => setProgress(Math.round(p)))
      const byName = new Map(files.map((f) => [f.name, f]))
      const relOf = (name: string): string => {
        const f = byName.get(name) as (File & { webkitRelativePath?: string }) | undefined
        return f?.webkitRelativePath || name
      }
      const sf: ScanFile[] = res.files.map((f) => {
        const rel = relOf(f.name)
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
      const root = sf[0] ? segments(sf[0].rel)[0] ?? '上传目录' : '上传目录'
      setScan({ folder: root, files: sf, total_pages: pages, folders: [...dirs.values()] })
      setIntakeId(res.intake_id)
      setSourceKind('intake')
      setSrcFolder(root)
      setMock(false)
      setPreview(null)
      toast.success(`已上传 ${sf.length} 个文件 / ${pages} 页`)
    } catch (e) {
      toast.error(`上传失败：${errText(e)}`)
    } finally {
      setProgress(null)
    }
  }, [])

  const addFiles = useCallback(
    (incoming: File[]) => {
      if (incoming.length === 0) return
      const scanFiles = incoming.filter((f) => isScanFile(f.name))
      if (scanFiles.length === 0) {
        toast.error('仅支持 TIF / TIFF / PDF / PNG / JPG / BMP')
        return
      }
      const have = new Set(pickedRef.current.map((f) => f.name))
      const fresh: File[] = []
      for (const f of scanFiles) {
        if (have.has(f.name)) continue
        have.add(f.name)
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
    setRows((prev) => {
      const next = prev.map((r) => {
        if (r.uid !== uid) return r
        const patch: Partial<EditableRow> = {}
        patch[field] = value
        return { ...r, ...patch }
      })
      const recalculated = recalcRows(next, totalPages)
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
    toast.success(`已按页流生成 ${totalPages} 件（每页一件，档号待补）`)
  }

  const importSheetFile = async (file: File) => {
    try {
      const res = await api.parseSheet(file)
      const next = importRows(res.rows ?? [])
      applyRows(next)
      setSelected(new Set())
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

  const pickExcel = async () => {
    if (desktop) {
      const p = await api.pickFile(['Excel 文件 (*.xlsx)'])
      if (p) {
        setExtra((s) => ({ ...s, excelPath: p }))
        toast.success('已选择分件表（服务端解析）')
      }
      return
    }
    sheetInputRef.current?.click()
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
      name_pattern: extra.namePattern.trim() || '{file_no}_{title}',
      export_catalog: extra.exportCatalog,
      columns: extra.columns,
      page_sep: extra.pageSep || '-',
    }
    if (extra.excelPath.trim()) o.excel = extra.excelPath.trim()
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
      toast.warning(`预览接口未就绪（${errText(e)}），表格显示的是本地推导结果`)
    } finally {
      setPreviewing(false)
    }
  }

  const canStart =
    hasSource && (mode === 'direct' || rows.length > 0 || !!extra.excelPath.trim())

  /** 主按钮禁用原因（hover 提示） */
  const startHint = !hasSource
    ? '先选择原图像存储文件夹'
    : mode === 'split' && rows.length === 0 && !extra.excelPath.trim()
      ? '先导入分件表'
      : undefined

  const submit = async () => {
    if (!hasSource) {
      toast.error('请先选择原图像存储文件夹')
      return
    }
    if (!canStart) {
      toast.error('分件表为空：请导入 Excel 或点「按页流自动分件」')
      return
    }
    setSubmitting(true)
    try {
      const target = mode === 'direct' ? 'direct_merge' : 'split_merge'
      const options = buildOptions()
      const r =
        sourceKind === 'folder'
          ? await api.submitFolder(srcFolder.trim(), target, options)
          : await api.submitIntake(intakeId, target, options)
      setTaskId(r.task_id)
      setShowResults(true)
      toast.success(`已开始${mode === 'direct' ? '直接合并' : '分件合并'}：${r.task_id}`, {
        action: { label: '任务队列', onClick: () => onSubmitted(r.task_id) },
        duration: 8000,
      })
    } catch (e) {
      toast.error(`提交失败：${errText(e)}`)
    } finally {
      setSubmitting(false)
    }
  }

  const pauseTask = async () => {
    if (!taskId) return
    try {
      await api.cancel(taskId)
      toast.success('已暂停：当前批次结束，已产出的文件保留')
    } catch (e) {
      toast.error(`暂停失败：${errText(e)}`)
    }
  }

  const endTask = () => {
    setTaskId('')
    setPreview(null)
    setShowResults(false)
    toast.success('已结束当前面板（输出文件未删除）')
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
    if (task && task.files.length > 0) {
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

  const localStats = useMemo(() => coverStats(rows, totalPages), [rows, totalPages])
  const stat = useMemo(
    () => ({
      covered: validation?.covered_pages ?? localStats.covered,
      uncovered: validation ? toRanges(validation.uncovered) : localStats.uncovered,
      overlaps: validation ? toRanges(validation.overlaps) : localStats.overlaps,
    }),
    [validation, localStats],
  )

  const sourceHint = scan
    ? `${fileCount} 个文件 · ${totalPages} 页 · ${scan.folders.length} 个目录${mock ? ' · 演示数据' : ''}`
    : progress !== null
      ? `上传中 ${progress}%`
      : ''

  const emptyHint =
    mode === 'direct'
      ? '选择原图像存储文件夹后自动扫描：每个末层目录合并成一份 PDF'
      : '导入分件表或点「按页流自动分件」；下方表格可逐行编辑'

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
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
        summary={mode === 'direct' ? '直接合并' : '分件合并'}
        actions={
          <>
            <Button
              size="xs"
              variant="ghost"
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
                size="xs"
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
            <Button size="xs" variant="ghost" disabled={!running} onClick={() => void pauseTask()}>
              <Ban className="size-4" />
              暂停
            </Button>
            <Button size="xs" variant="ghost" disabled={!taskId} onClick={endTask}>
              <X className="size-4" />
              结束
            </Button>
            <Button
              size="xs"
              variant="ghost"
              disabled={!taskId && !scan?.files.length}
              title="导出「文件名 → 页数」Excel 清单"
              onClick={() => void exportList()}
            >
              <FileSpreadsheet className="size-4" />
              导出清单
            </Button>
            <Button size="xs" variant="ghost" disabled={!taskId} onClick={() => void exportLog()}>
              <Download className="size-4" />
              导出日志
            </Button>
          </>
        }
      >
        <div className="flex items-center gap-0.5 rounded border p-0.5">
          <Button
            size="xs"
            variant={mode === 'direct' ? 'default' : 'ghost'}
            className="h-5 px-2 text-[11px]"
            onClick={() => setMode('direct')}
          >
            直接合并
          </Button>
          <Button
            size="xs"
            variant={mode === 'split' ? 'default' : 'ghost'}
            className="h-5 px-2 text-[11px]"
            onClick={() => setMode('split')}
          >
            分件合并
          </Button>
        </div>
      </PageToolbar>

      <FolderBar
        source={srcFolder}
        sourceLocked={sourceKind === 'intake'}
        sourceHint={sourceHint}
        onSourceChange={onSourceChange}
        onSourceCommit={onSourceCommit}
        onPickSource={() => void pickSource()}
        scanning={scanning}
        output={outFolder}
        onOutputChange={setOutFolder}
        onOutputCommit={() => void commitOutput()}
        onPickOutput={() => void pickOutput()}
        desktop={desktop}
      />

      <MergeOptionsBar
        mode={mode}
        value={opt}
        onChange={(patch) => setOpt((s) => ({ ...s, ...patch }))}
      />

      {mode === 'split' && (
        <SplitSheetOptions
          value={extra}
          onChange={(patch) => setExtra((s) => ({ ...s, ...patch }))}
          onPickExcel={() => void pickExcel()}
          desktop={desktop}
        />
      )}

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
        <GroupTable rows={rowsView} empty={emptyHint} busy={scanning} />
      </Section>

      {mode === 'split' && (
        <Section
          title="分件表"
          summary={`共 ${totalPages} 页 · 已覆盖 ${stat.covered} 页 · ${rows.length} 件 · ${volumeCount(rows)} 卷`}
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
          className="h-[30%] min-h-[150px] shrink-0 border-b"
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
          />
          <SheetTable
            rows={rows}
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

      {showResults && task && (
        <Section
          title="本次结果"
          summary={`${task.id} · ${STATUS_LABELS[task.status] ?? task.status} · ${
            task.archive
              ? `${task.archive.items} 件 / ${task.archive.volumes} 卷 / ${task.archive.pages} 页`
              : `${task.files.length} 件 / ${task.pages_total} 页`
          }`}
          actions={
            <Button size="xs" variant="ghost" onClick={() => onOpenResults(task.id)}>
              <Eye className="size-4" />
              在结果页预览
            </Button>
          }
          className="h-[24%] max-h-[220px] min-h-[120px] shrink-0 border-b"
        >
          <ResultList task={task} onOpenResults={onOpenResults} />
        </Section>
      )}

      <div className="flex h-6 shrink-0 items-center gap-2 border-t bg-card px-2 text-[11px]">
        <span className="num">共 {fileCount} 个文件</span>
        <span className="text-border">·</span>
        <span className="num">{totalPages} 页</span>
        <span className="text-border">·</span>
        <span className="num">分组 {rowsView.length} 个</span>
        <span className="text-border">·</span>
        <span className="min-w-0 truncate" title={outFolder}>
          输出 <span className="font-mono">{outFolder || '—'}</span>
        </span>
        {mock && (
          <span className="text-amber-600 shrink-0" title="扫描接口未就绪，当前为演示数据">
            演示数据
          </span>
        )}
        {progress !== null && <span className="text-blue-600 shrink-0">上传 {progress}%</span>}
        {scanning && <span className="text-blue-600 shrink-0">扫描中…</span>}
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {task && (
            <span className="text-muted-foreground">
              任务 {task.id} · {STATUS_LABELS[task.status] ?? task.status}
            </span>
          )}
          <Button
            size="xs"
            variant="ghost"
            className="h-5 px-1.5"
            disabled={!task}
            onClick={() => setShowResults((v) => !v)}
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
