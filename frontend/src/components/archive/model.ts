/**
 * 分件合并的本地模型与纯逻辑。
 * 契约见 docs/设计/分件合并设计.md §1：页号语义、覆盖统计都在这里做一份本地实现，
 * 用于「失焦即时反馈」，随后仍以 api.validateSheet 的服务端结果为准。
 */
import type { SheetRow } from '@/lib/types'

/** 表格行：SheetRow + 稳定 uid（删除/换序后 React key 不跳） */
export interface EditableRow extends SheetRow {
  uid: number
}

/** 扫描件页流里的一条（来自 api.intake 的 files，附原始 File 以便重传） */
export interface FlowEntry {
  name: string
  pages: number
  size: number
  kind: string
  file?: File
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
    .trim()
    .replace(/[，,]/g, '-')
    .replace(/[–—~～至]/g, '-')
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

/**
 * 本地重算：单值终止页 = 下一条起始页 − 1（末条 = 总页数），显式区间原样使用。
 * 同时给出本地可判定的问题码（页号越界/重复档号/空题名），用于即时状态列。
 */
export function recalcRows(rows: EditableRow[], totalPages: number): EditableRow[] {
  const specs = rows.map((r) => parsePageSpec(r.page_spec))
  const dup = new Map<string, number>()
  for (const r of rows) {
    const key = r.file_no.trim()
    if (key) dup.set(key, (dup.get(key) ?? 0) + 1)
  }
  return rows.map((row, i) => {
    const spec = specs[i]
    const issues: string[] = []
    let start = 0
    let end = 0
    if (spec.unparsed) {
      issues.push('page_spec_unparsed')
    } else if (spec.explicit && spec.start !== null && spec.end !== null) {
      start = spec.start
      end = spec.end
    } else if (spec.start !== null) {
      start = spec.start
      let next: number | null = null
      for (let k = i + 1; k < specs.length; k += 1) {
        if (specs[k].start !== null) {
          next = specs[k].start
          break
        }
      }
      end = next !== null ? next - 1 : totalPages
    }
    if (spec.start !== null && spec.start < 1) issues.push('start_lt_1')
    if (totalPages > 0 && start > totalPages) issues.push('start_gt_total')
    if (start > 0 && end < start) issues.push('end_lt_start')
    const key = row.file_no.trim()
    if (key && (dup.get(key) ?? 0) > 1) issues.push('dup_file_no')
    if (!row.title.trim()) issues.push('empty_title')
    const pages = start >= 1 && end >= start ? end - start + 1 : 0
    return { ...row, idx: i, start, end, pages, issues }
  })
}

/** 页流累计：给每个文件算出「起止页」 */
export interface FlowRange extends FlowEntry {
  start: number
  end: number
}

export function flowRanges(entries: FlowEntry[]): FlowRange[] {
  const out: FlowRange[] = []
  let cursor = 0
  for (const e of entries) {
    const start = e.pages > 0 ? cursor + 1 : cursor
    const end = cursor + e.pages
    cursor = end
    out.push({ ...e, start, end })
  }
  return out
}

/** 覆盖统计（服务端 validate 不可用时的本地兜底） */
export function coverStats(rows: EditableRow[], totalPages: number): CoverStat {
  const counts = new Array<number>(totalPages + 2).fill(0)
  for (const r of rows) {
    if (r.start < 1 || r.end < r.start) continue
    const s = Math.max(1, r.start)
    const e = Math.min(totalPages, r.end)
    for (let p = s; p <= e; p += 1) counts[p] += 1
  }
  const uncovered: [number, number][] = []
  const overlaps: [number, number][] = []
  let covered = 0
  let uStart = 0
  let oStart = 0
  for (let p = 1; p <= totalPages; p += 1) {
    const c = counts[p]
    if (c > 0) covered += 1
    if (c === 0) {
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

/** 拖动排序：把 from 位置的元素移到 to 位置 */
export function moveItem<T>(list: T[], from: number, to: number): T[] {
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length) return list
  const next = [...list]
  const [item] = next.splice(from, 1)
  next.splice(to, 0, item)
  return next
}
