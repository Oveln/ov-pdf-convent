/** 密集列表用的小格式化工具（纯函数，无 React 依赖） */
import { friendlyError } from '@/lib/errors'
import { ISSUE_LABELS } from '@/lib/types'

export function fmtBytes(n: number): string {
  if (!n || n < 0) return '—'
  const units = ['B', 'KB', 'MB', 'GB']
  let v = n
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i += 1
  }
  return `${i === 0 || v >= 100 ? Math.round(v) : v.toFixed(1)} ${units[i]}`
}

export function fmtInt(n: number): string {
  return new Intl.NumberFormat('zh-CN').format(Number.isFinite(n) ? n : 0)
}

/** 问题码 → 中文；`overlap:3-5` 这类带参数的取前缀 */
export function issueLabel(code: string): string {
  const key = code.split(':')[0]
  return ISSUE_LABELS[key] ?? code
}

export function issueText(issues: string[]): string {
  return issues.map(issueLabel).join(' / ')
}

/** [ [11,13], [15,15] ] → "11-13, 15" */
export function rangeText(ranges: [number, number][]): string {
  if (!ranges.length) return '无'
  return ranges
    .map(([a, b]) => (a >= b ? `${a}` : `${a}-${b}`))
    .join(', ')
}

/** 服务端返回的 number[][] → 安全的 [number, number][] */
export function toRanges(raw: number[][] | undefined): [number, number][] {
  if (!raw) return []
  const out: [number, number][] = []
  for (const r of raw) {
    const a = Number(r?.[0])
    const b = Number(r?.[1] ?? r?.[0])
    if (Number.isFinite(a) && Number.isFinite(b)) out.push([a, b])
  }
  return out
}

export function statusTone(status: string): string {
  switch (status) {
    case 'done':
      return 'text-emerald-600'
    case 'running':
      return 'text-blue-600'
    case 'error':
      return 'text-red-600'
    case 'queued':
      return 'text-muted-foreground'
    default:
      return 'text-muted-foreground'
  }
}

export function errText(e: unknown): string {
  return friendlyError(e)
}

export function extOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i + 1).toLowerCase() : ''
}

export const SCAN_EXTS = ['tif', 'tiff', 'pdf', 'png', 'jpg', 'jpeg', 'bmp', 'webp']

export function isScanFile(name: string): boolean {
  return SCAN_EXTS.includes(extOf(name))
}
