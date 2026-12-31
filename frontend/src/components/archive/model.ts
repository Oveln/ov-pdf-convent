/**
 * 分件合并的本地模型与纯逻辑。
 * 契约见 docs/设计/分件合并设计.md §1：页号语义、覆盖统计都在这里做一份本地实现，
 * 用于「失焦即时反馈」，随后仍以 api.validateSheet 的服务端结果为准。
 */
import type { SheetRow, SheetValidation } from '@/lib/types'

/** 主页和核对对话框共用。兼容没有 problems 的旧版服务。 */
export function validationMessages(result: SheetValidation): string[] {
  if (result.ok) return []
  const messages = new Set<string>()
  for (const p of result.problems ?? []) {
    if (p.severity === 'error') messages.add(p.message + p.hint)
  }
  if (messages.size) return [...messages]
  for (const warning of [...(result.blocked ?? []), ...(result.warnings ?? [])]) messages.add(warning)
  for (const volume of result.volumes ?? []) {
    if (!volume.ok && volume.reason) messages.add(`案卷 ${volume.name}：${volume.reason}`)
  }
  const range = ([a, b]: number[]) => a === b ? `${a}` : `${a}-${b}`
  for (const gap of result.uncovered ?? []) messages.add(`第 ${range(gap)} 页没有分件覆盖，请核对相邻件的起止页。`)
  for (const overlap of result.overlaps ?? []) messages.add(`第 ${range(overlap)} 页被重复分件，请核对起止页。`)
  if (!messages.size) messages.add('请核对表内标记的页号和文件级档号，修正后重试。')
  return [...messages]
}

/** 表格行：SheetRow + 稳定 uid（删除/换序后 React key 不跳） */
export interface EditableRow extends SheetRow {
  uid: number
}

/** 行内编辑焦点坐标：r = 行下标，c = 可编辑列下标（SHEET_FIELDS） */
export interface FocusCell {
  r: number
  c: number
}

/** 可编辑列，顺序即焦点坐标 c */
export const SHEET_FIELDS = ['volume_no', 'file_no', 'page_spec', 'title', 'extra'] as const
export type SheetField = (typeof SHEET_FIELDS)[number]

export interface SpecParsed {
  start: number | null
  end: number | null
  explicit: boolean
  unparsed: boolean
}

export interface CoverStat {
  covered: number
  uncovered: [number, number][]
  overlaps: [number, number][]
}

let uidSeq = 0

export function nextUid(): number {
  uidSeq += 1
  return uidSeq
}

/** 本地行 → 契约行（去掉 uid，避免污染后端解析） */
export function toSheetRow(row: EditableRow): SheetRow {
  return {
    idx: row.idx,
    source_row: row.source_row,
    volume_no: row.volume_no,
    file_no: row.file_no,
    page_spec: row.page_spec,
    title: row.title,
    extra: row.extra,
    start: row.start,
    end: row.end,
    pages: row.pages,
    issues: row.issues,
  }
}

export function importRows(rows: SheetRow[]): EditableRow[] {
  return rows.map((r) => ({ ...r, issues: r.issues ?? [], uid: nextUid() }))
}

/** 页号解析：单值 = 起始页；`4-10` = 显式区间；其余视为无法解析 */
export function parsePageSpec(spec: string): SpecParsed {
  const s = (spec ?? '')
    .normalize('NFKC')
    .replace(/[第页頁共个個]/g, '')
    .replace(/\bp(?=\s*\d)/gi, '')
    .replace(/[-–—~～〜至到]+/g, '-')
    .replace(/\s+/g, '')
  if (!s) return { start: null, end: null, explicit: false, unparsed: true }
  const range = /^(\d+)-(\d+)$/.exec(s)
  if (range) {
    return { start: Number(range[1]), end: Number(range[2]), explicit: true, unparsed: false }
  }
  const single = /^(\d+)$/.exec(s)
  if (single) return { start: Number(single[1]), end: null, explicit: false, unparsed: false }
  return { start: null, end: null, explicit: false, unparsed: true }
}

/** 案卷目录页数表：按「根目录下的一级子目录 = 案卷」聚合（顺序 = 扁平页流顺序） */
export interface VolumePages {
  /** 目录名（= 分件表的案卷级档号） */
  name: string
  /** 有文件待实测时整卷未知 */
  pages: number | null
}

/** 卷在扁平页流里的位置：offset = 卷起始全局页（1 基），pages = 卷实际页数 */
interface VolumeSpan {
  offset: number
  pages: number
}

/** volumes（页流顺序）→ {归一化目录名: 卷位置}，无名/重名（首个优先）剔除；空 → null */
function volumeSpans(volumes?: VolumePages[] | null): Map<string, VolumeSpan> | null {
  if (!volumes || volumes.length === 0) return null
  const spans = new Map<string, VolumeSpan>()
  let cursor = 1
  for (const v of volumes) {
    const name = (v?.name ?? '').trim()
    if (v.pages == null) return null
    const pages = Math.max(0, Math.floor(v.pages))
    if (!name) continue
    const key = name.toLowerCase()
    if (spans.has(key)) continue
    spans.set(key, { offset: cursor, pages })
    cursor += pages
  }
  return spans.size > 0 ? spans : null
}

/** auto 模式判定（与后端 sheet._detect_mode 一致）：起始页出现回退（卷内页码重排）→ 卷模式 */
function startsFallBack(rows: EditableRow[]): boolean {
  let prev: number | null = null
  for (const r of rows) {
    const start = parsePageSpec(r.page_spec).start
    if (start === null) continue
    if (prev !== null && start < prev) return true
    prev = start
  }
  return false
}

/** 连续相同 volume_no 切组（与后端 _consecutive_groups 一致），返回 [(起, 止)] 含两端 */
function consecutiveGroups(rows: EditableRow[]): [number, number][] {
  const groups: [number, number][] = []
  if (rows.length === 0) return groups
  let begin = 0
  for (let i = 1; i < rows.length; i += 1) {
    if (rows[i].volume_no !== rows[begin].volume_no) {
      groups.push([begin, i - 1])
      begin = i
    }
  }
  groups.push([begin, rows.length - 1])
  return groups
}

/**
 * 扫描结果 → 案卷目录页数表（volumes）：按 rel 的一级目录聚合，顺序 = 页流首次出现序。
 * 仅当每个文件都在根目录下的一级子目录里（rel 含目录段）才返回卷表；
 * 有文件直接躺在根目录 → null（不是「根 / 案卷目录 / 图片」结构，保持全局页流语义）。
 */
export function scanVolumes(
  scan: { files: { rel: string; pages: number | null }[]; page_policy?: string } | null | undefined,
): VolumePages[] | null {
  if (!scan || scan.files.length === 0) return null
  const order: string[] = []
  const pages = new Map<string, number | null>()
  for (const f of scan.files) {
    const rel = (f.rel || '').replace(/\\/g, '/')
    const i = rel.indexOf('/')
    if (i <= 0) return null
    const name = rel.slice(0, i)
    if (!pages.has(name)) {
      pages.set(name, 0)
      order.push(name)
    }
    const current = pages.get(name)
    pages.set(name, scan.page_policy === 'volume_lazy' || current == null || f.pages == null
      ? null : current + Math.max(0, f.pages))
  }
  return order.map((name) => ({ name, pages: pages.get(name) ?? null }))
}

/** 卷语义解析计划：分组 + 每组在页流里的目录位置（recalcRows / coverStats 共用，保证两者一致） */
interface VolumePlan {
  groups: [number, number][]
  /** 行下标 → 组下标 */
  groupOf: number[]
  /** 组下标 → 目录位置 */
  groupSpans: VolumeSpan[]
}

/**
 * 卷语义解析：卷页数表给定 + 起始页出现回退 + 每个连续卷组都能对到案卷目录
 * （客户「档号 = 目录名」形态）才启用；否则返回 null = 按全局语义。
 * 对不到目录的组退回全局语义是刻意的：权威结论交给紧随其后的服务端校验，
 * 本地兜底不该发明服务端没有的「按顺序兜底绑定」。
 */
function resolveVolumePlan(rows: EditableRow[], volumes?: VolumePages[] | null): VolumePlan | null {
  const spans = volumeSpans(volumes)
  if (spans === null || !startsFallBack(rows)) return null
  const groups = consecutiveGroups(rows)
  const groupOf = new Array<number>(rows.length).fill(-1)
  groups.forEach(([a, b], gi) => {
    for (let k = a; k <= b; k += 1) groupOf[k] = gi
  })
  const groupSpans: (VolumeSpan | null)[] = groups.map(([a]) =>
    spans.get(rows[a].volume_no.trim().toLowerCase()) ?? null,
  )
  if (groupSpans.some((s) => s === null)) return null
  return { groups, groupOf, groupSpans: groupSpans as VolumeSpan[] }
}

/**
 * 本地重算：单值终止页 = 下一条起始页 − 1（末条 = 总页数），显式区间原样使用。
 * 同时给出本地可判定的问题码（页号越界/重复档号/空题名），用于即时状态列。
 *
 * `volumes`（案卷目录页数表，页流顺序）给定时支持「卷内页码」：起始页出现回退
 * （每卷从 1 重排）即按卷语义解析——start/end 保持卷内页码，g_start/g_end 按
 * 各卷 offset 累加换算成全局页号（与后端 _resolve_volume 同规则：单值 end =
 * 同卷下一条 start − 1，卷末条 = 本卷目录页数；卷内页码超出本卷页数报
 * volume_page_out）。整表页号连续递增、或拿不到卷信息时，保持全局语义。
 */
export function recalcRows(
  rows: EditableRow[],
  totalPages: number,
  volumes?: VolumePages[] | null,
): EditableRow[] {
  const specs = rows.map((r) => parsePageSpec(r.page_spec))
  const dup = new Map<string, number>()
  for (const r of rows) {
    const key = r.file_no.trim()
    if (key) dup.set(key, (dup.get(key) ?? 0) + 1)
  }
  const plan = resolveVolumePlan(rows, volumes)
  const pending = !plan && (totalPages <= 0 || volumes?.some((v) => v.pages == null))
  return rows.map((row, i) => {
    const spec = specs[i]
    const issues: string[] = []
    let start = 0
    let end = 0
    let gStart = 0
    let gEnd = 0
    if (spec.unparsed) {
      issues.push('page_spec_unparsed')
    } else if (plan) {
      // 卷内页码：组内解析后按卷 offset 换算全局页号（与后端 _resolve_volume 同规则）
      const span = plan.groupSpans[plan.groupOf[i]]
      const volPages = span.pages
      start = spec.start as number
      const given = spec.explicit && spec.end !== null ? spec.end : null
      if (given !== null) {
        end = given
      } else {
        let next: number | null = null
        const b = plan.groups[plan.groupOf[i]][1]
        for (let k = i + 1; k <= b; k += 1) {
          if (specs[k].start !== null && (specs[k].start as number) > start) {
            next = specs[k].start
            break
          }
        }
        end = next !== null ? (next as number) - 1 : volPages
      }
      gStart = span.offset + start - 1
      gEnd = span.offset + end - 1
      if (start < 1) issues.push('start_lt_1')
      if (totalPages > 0 && gStart > totalPages) issues.push('start_gt_total')
      if (end > volPages) issues.push('volume_page_out')
      if (end < start) issues.push('end_lt_start')
    } else if (spec.explicit && spec.start !== null && spec.end !== null) {
      start = spec.start
      end = spec.end
      gStart = start
      gEnd = end
    } else if (spec.start !== null) {
      start = spec.start
      let next: number | null = null
      for (let k = i + 1; k < specs.length; k += 1) {
        if (pending && rows[k].volume_no !== row.volume_no) break
        if (specs[k].start !== null) {
          next = specs[k].start
          break
        }
      }
      end = next !== null ? next - 1 : pending ? 0 : totalPages
      gStart = start
      gEnd = end
    }
    if (!plan) {
      if (spec.start !== null && spec.start < 1) issues.push('start_lt_1')
      if (totalPages > 0 && start > totalPages) issues.push('start_gt_total')
      if (start > 0 && end < start && (spec.explicit || !pending || end !== 0)) issues.push('end_lt_start')
    }
    const key = row.file_no.trim()
    if (key && (dup.get(key) ?? 0) > 1) issues.push('dup_file_no')
    if (!row.title.trim()) issues.push('empty_title')
    const pages = start >= 1 && end >= start ? end - start + 1 : 0
    return { ...row, idx: i, start, end, pages, g_start: gStart, g_end: gEnd, issues }
  })
}

/**
 * 覆盖统计（服务端 validate 不可用时的本地兜底）。
 * 卷模式（与 recalcRows 共用 resolveVolumePlan 判定）下逐卷只核对「表引用到的那段页」：
 * 卷尾未纳入分件表的页不算空洞（与后端一致，多出页汇总由核对输出对话框呈现）。
 */
export function coverStats(
  rows: EditableRow[],
  totalPages: number,
  volumes?: VolumePages[] | null,
): CoverStat {
  const plan = resolveVolumePlan(rows, volumes)
  const counts = new Array<number>(totalPages + 2).fill(0)
  const inSeg = new Uint8Array(totalPages + 2)
  if (plan) {
    plan.groups.forEach((_g, gi) => {
      const span = plan.groupSpans[gi]
      if (span.pages <= 0) return
      const [a, b] = plan.groups[gi]
      let required = 0
      for (let k = a; k <= b; k += 1) {
        const r = rows[k]
        if (r.start >= 1 && r.end >= r.start) required = Math.max(required, r.end)
      }
      const usable = Math.min(span.pages, required)
      if (usable <= 0) return
      const lo = Math.max(1, span.offset)
      const hi = Math.min(totalPages, span.offset + usable - 1)
      for (let p = lo; p <= hi; p += 1) inSeg[p] = 1
    })
  } else {
    for (let p = 1; p <= totalPages; p += 1) inSeg[p] = 1
  }
  for (const r of rows) {
    const gs = r.g_start ?? r.start
    const ge = r.g_end ?? r.end
    if (gs < 1 || ge < gs) continue
    const s = Math.max(1, gs)
    const e = Math.min(totalPages, ge)
    for (let p = s; p <= e; p += 1) if (inSeg[p]) counts[p] += 1
  }
  const uncovered: [number, number][] = []
  const overlaps: [number, number][] = []
  let covered = 0
  let uStart = 0
  let oStart = 0
  for (let p = 1; p <= totalPages; p += 1) {
    const c = counts[p]
    if (c > 0) covered += 1
    if (inSeg[p] && c === 0) {
      if (uStart === 0) uStart = p
    } else if (uStart !== 0) {
      uncovered.push([uStart, p - 1])
      uStart = 0
    }
    if (c > 1) {
      if (oStart === 0) oStart = p
    } else if (oStart !== 0) {
      overlaps.push([oStart, p - 1])
      oStart = 0
    }
  }
  if (uStart !== 0) uncovered.push([uStart, totalPages])
  if (oStart !== 0) overlaps.push([oStart, totalPages])
  return { covered, uncovered, overlaps }
}

export function volumeCount(rows: EditableRow[]): number {
  const set = new Set<string>()
  for (const r of rows) {
    const v = r.volume_no.trim()
    if (v) set.add(v)
  }
  return set.size
}

/** 档号尾号 +1：001-002-0001-001 → 001-002-0001-002 */
export function nextFileNo(prev?: EditableRow): string {
  const base = prev?.file_no.trim() ?? ''
  if (!base) return ''
  const m = /^(.*?)(\d+)$/.exec(base)
  if (!m) return base
  const width = m[2].length
  return `${m[1]}${String(Number(m[2]) + 1).padStart(width, '0')}`
}

export function blankRow(prev?: EditableRow): EditableRow {
  const spec = prev ? String(Math.max(1, (prev.end || 0) + 1)) : '1'
  return {
    uid: nextUid(),
    idx: prev ? prev.idx + 1 : 0,
    volume_no: prev?.volume_no ?? '',
    file_no: nextFileNo(prev),
    page_spec: spec,
    title: '',
    extra: '',
    start: 0,
    end: 0,
    pages: 0,
    issues: [],
  }
}

/** 按页流自动分件：每页一件，题名「第N页」 */
export function autoRows(totalPages: number): EditableRow[] {
  const rows: EditableRow[] = []
  for (let p = 1; p <= totalPages; p += 1) {
    rows.push({
      uid: nextUid(),
      idx: p - 1,
      volume_no: '',
      file_no: '',
      page_spec: String(p),
      title: `第${p}页`,
      extra: '',
      start: p,
      end: p,
      pages: 1,
      issues: [],
    })
  }
  return rows
}

/** 案卷级档号前缀：001-002-0001-001 → 001-002-0001（不足 3 段则不拆） */
export function volumeOf(fileNo: string): string {
  const name = (fileNo || '').trim()
  if (!name) return '未分卷'
  const parts = name.split('-').filter(Boolean)
  if (parts.length < 3) return '未分卷'
  return parts.slice(0, -1).join('-')
}
