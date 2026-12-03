/**
 * 批量合并面板的行模型（docs/对标与对齐/操作流对齐-云鼎兰台.md §4）。
 * 面板表格列：序号 | 档号 | 页号 | 状态 | 图像文件路径。
 */
import { NAME_PATTERN_DEFAULT } from '@/components/dense/prefs'
import type { PreviewGroup, ScanFile, ScanFolder } from '@/lib/types'
import { MERGE_STATUS_LABELS } from '@/lib/types'

import type { EditableRow } from './model'

export interface PanelRow {
  key: string
  /** 档号：直接合并=末层文件夹名（或前缀链），分件合并=文件级档号 */
  code: string
  /** 页号显示：起止页或分件表的页区间（卷内页码） */
  pageLabel: string
  /** 页号 tooltip：全局页流区间（卷内页码换算后的真实切页位置） */
  pageLabelTitle?: string
  /** pending / running / done / skipped / error / cancelled */
  status: string
  /** 图像文件路径（相对路径，tooltip 给绝对路径） */
  pathLabel: string
  pathTitle: string
  pages: number
  files: number
  /** 预计/实际输出路径（扩展名随产物格式变） */
  outPath: string
  issues: string[]
}

/** 推导输出文件名所需的上下文 */
export interface RowOpts {
  /** 加文件夹名为前缀 */
  prefix: boolean
  /** 多层级前缀连接符 */
  connect: string
  /** 输出根目录（为空则只显示文件名） */
  outDir: string
  /** 产物扩展名：`.pdf` / `.tif` */
  ext: string
  /** 分件合并的输出命名模板 */
  namePattern?: string
  /** 分件合并 layout=by_volume：按案卷级档号建子目录 */
  byVolume?: boolean
  /** 直接合并：保留父级目录层级（末层目录名变文件名）；false = 全部平铺 */
  keepStructure?: boolean
}

export function statusText(status: string): string {
  return MERGE_STATUS_LABELS[status] ?? status
}

export function rowTone(status: string): string {
  switch (status) {
    case 'running':
      return 'text-blue-600'
    case 'done':
      return 'text-emerald-600'
    case 'error':
      return 'text-red-600'
    case 'skipped':
      return 'text-amber-600'
    default:
      return 'text-muted-foreground'
  }
}

/** 路径分段：兼容 `\` 与 `/` */
export function segments(rel: string): string[] {
  return (rel || '')
    .split(/[\\/]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

export function lastSeg(rel: string): string {
  const segs = segments(rel)
  return segs.length ? segs[segs.length - 1] : rel
}

/** 文件名安全化：与后端 catalog.safe_filename 同规则 */
export function safeName(name: string): string {
  return (name || '')
    .replace(/[\\/:*?"<>|]/g, '_')
    .replace(/_{2,}/g, '_')
    .replace(/^[_\s.]+|[_\s.]+$/g, '')
}

/** 命名模板渲染：{volume_no} {file_no} {title} {extra} {idx} */
export function renderName(pattern: string, vars: Record<string, string | number>): string {
  return safeName(
    (pattern || '').replace(/\{(\w+)\}/g, (_m, key: string) => {
      const v = vars[key]
      return v === undefined || v === null ? '' : String(v)
    }),
  )
}

/** 拼接输出路径（只做展示用推导，真实路径以预览/任务结果为准） */
export function joinPath(dir: string, name: string): string {
  const d = (dir || '').replace(/[\\/]+$/, '')
  if (!d) return name
  return `${d}\\${name}`
}

/** 页区间 → 覆盖的扫描件（页流顺序） */
export function filesForRange(files: ScanFile[], start: number, end: number): ScanFile[] {
  const out: ScanFile[] = []
  let cursor = 0
  for (const f of files) {
    const s = cursor + 1
    // defer_pages 扫描里页数未知（null）的文件按 0 页跳过（不推进游标）；
    // 补完由 scan_progress 回填后 recalcRows/sheetRows 会整表重算
    const pages = f.pages ?? 0
    const e = cursor + pages
    cursor = e
    if (pages > 0 && e >= start && s <= end) out.push(f)
  }
  return out
}

function pathLabelOf(files: ScanFile[]): string {
  const first = files[0]
  if (!first) return '—'
  return files.length > 1
    ? `${first.rel || first.name} 等 ${files.length} 个文件`
    : first.rel || first.name
}

function pathTitleOf(files: ScanFile[]): string {
  return files.length ? files.map((f) => f.path).join('\n') : '未扫描到源文件'
}

/**
 * 直接合并：一个末层目录 = 一份产物。
 * 落盘规则（§6.1）：保留**父级**相对路径，末层目录名直接当文件名 —— 不再套一层同名目录。
 * rel 为空（文件就在源根下）→ `<outDir>/<源目录名>.<ext>`；keep_structure=false → 全部平铺。
 */
export function directRows(folders: ScanFolder[], o: RowOpts): PanelRow[] {
  return folders.map((f, i) => {
    // /api/scan 的 rel 是「相对 source_folder」的，不含被扫目录名本身
    const segs = segments(f.rel || f.path)
    const code =
      (o.prefix ? segs.join(o.connect || '_') : f.name || segs[segs.length - 1] || lastSeg(f.path)) ||
      '未命名'
    const stem = safeName(code) || '未命名'
    const parent = o.keepStructure === false ? '' : segs.slice(0, -1).join('\\')
    return {
      key: `d${i}-${f.path}`,
      code,
      pageLabel: f.pages > 0 ? `1-${f.pages}` : '—',
      status: 'pending',
      pathLabel: f.rel || f.path,
      pathTitle: f.path,
      pages: f.pages,
      files: f.files,
      outPath: joinPath(o.outDir, `${parent ? `${parent}\\` : ''}${stem}${o.ext}`),
      issues: [],
    }
  })
}

/** 分件合并：分件表一行 = 一份产物（output_format=tif 时为 .tif） */
export function sheetRows(rows: EditableRow[], files: ScanFile[], o: RowOpts): PanelRow[] {
  // 与后端缺省一致（catalog.DEFAULT_NAME_PATTERN = 仅件号）
  const pattern = o.namePattern?.trim() || NAME_PATTERN_DEFAULT
  return rows.map((r, i) => {
    // 页流定位优先用全局页号 g_start/g_end（服务端回填或本地按卷 offset 换算）：
    // 卷内 start/end 是「本卷第几张」，拿它当扁平页流下标会把后面的卷全部错位。
    // 只在拿不到全局页号时（旧服务端）才退回 start/end 兜底。
    const gs = r.g_start ?? 0
    const ge = r.g_end ?? 0
    const hasG = gs >= 1 && ge >= gs
    const covered = r.pages > 0 ? filesForRange(files, hasG ? gs : r.start, hasG ? ge : r.end) : []
    const code = r.file_no || r.volume_no || `件${i + 1}`
    const rendered =
      renderName(pattern, {
        volume_no: r.volume_no,
        file_no: r.file_no,
        title: r.title,
        extra: r.extra,
        idx: i + 1,
      }) || safeName(code)
    const stem = rendered || `件${i + 1}`
    const sub = o.byVolume && r.volume_no.trim() ? `${r.volume_no.trim()}\\` : ''
    return {
      key: `r${r.uid}`,
      code,
      pageLabel: r.pages > 0 ? `${r.start}-${r.end}` : r.page_spec || '—',
      pageLabelTitle: hasG ? `卷内 ${r.start}-${r.end} · 全局页流 ${gs}-${ge}` : undefined,
      status: 'pending',
      pathLabel: pathLabelOf(covered),
      pathTitle: pathTitleOf(covered),
      pages: r.pages,
      files: covered.length,
      outPath: joinPath(o.outDir, `${sub}${stem}${o.ext}`),
      issues: r.issues,
    }
  })
}

/** 预览结果覆盖到行上（只改状态与输出路径，保留源文件路径） */
export function overlayPreview(rows: PanelRow[], groups: PreviewGroup[]): PanelRow[] {
  if (groups.length === 0) return rows
  const byName = new Map<string, PreviewGroup>()
  for (const g of groups) {
    if (g.name) byName.set(g.name, g)
    if (g.file_no) byName.set(g.file_no, g)
  }
  return rows.map((r, i) => {
    const g = byName.get(r.code) ?? groups[i]
    if (!g) return r
    return {
      ...r,
      status: g.status === 'skip' ? 'skipped' : g.status === 'overwrite' ? 'pending' : r.status,
      outPath: g.out_path || r.outPath,
      pages: g.pages > 0 ? g.pages : r.pages,
      issues: g.issues?.length ? g.issues : r.issues,
    }
  })
}
