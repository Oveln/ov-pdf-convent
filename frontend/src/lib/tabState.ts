/**
 * 页签状态缓存：切页签时页面组件会被卸载（`App.tsx` 里是条件渲染），
 * 这里用模块级 Map 兜住「页面存活期间」的状态，让「选好的文件 / 导入的分件表」不因切页签丢失。
 *
 * 两级存储：
 * 1. 模块级 Map —— 页面存活期间不丢，可以放 File 这类不可序列化的对象（`pickedFiles`）；
 * 2. sessionStorage 镜像 —— 只存可序列化的标量/数组，F5 刷新后也能恢复（允许丢的部分见调用方白名单）。
 *
 * 设置页改「默认命名模板 / 默认布局 / 默认每卷合并 / DPI / 质量」后，`prefs` 会 bump 版本号；
 * 版本号一变，旧缓存整体作废 —— 否则页面会一直用改设置之前读到的默认值（bug：设置不生效）。
 */

const PREFS_REV_KEY = 'ov.prefs_rev'
const MIRROR_PREFIX = 'ov.tab.'

export type TabKey = 'split' | 'convert'

interface Slot {
  rev: number
  data: Record<string, unknown>
}

/** 页面存活期间的真身（含 File 等不可序列化值） */
const mem = new Map<string, Slot>()

function storage(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage
  } catch {
    /* 隐私模式下访问 localStorage 也可能抛 */
    return null
  }
}

function session(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage
  } catch {
    return null
  }
}

/** 当前默认参数版本号（0 = 从未改过设置） */
export function prefsRev(): number {
  const ls = storage()
  if (!ls) return 0
  const n = Number(ls.getItem(PREFS_REV_KEY) ?? '0')
  return Number.isFinite(n) ? n : 0
}

/** 改完默认参数后调用：让旧缓存作废，页面按新默认值重建 */
export function bumpPrefsRev(): number {
  const next = prefsRev() + 1
  const ls = storage()
  if (ls) {
    try {
      ls.setItem(PREFS_REV_KEY, String(next))
    } catch {
      /* 配额满 / 隐私模式：忽略，内存缓存仍会在下次挂载时重读默认值 */
    }
  }
  return next
}

function readMirror(tab: TabKey): Slot | null {
  const ss = session()
  if (!ss) return null
  try {
    const raw = ss.getItem(MIRROR_PREFIX + tab)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Slot
    if (!parsed || typeof parsed !== 'object' || typeof parsed.data !== 'object' || !parsed.data) {
      return null
    }
    return { rev: Number(parsed.rev) || 0, data: parsed.data }
  } catch {
    return null
  }
}

/** 读回某页签的缓存；版本号不匹配（改过设置）或没有缓存时返回 null */
export function loadTab(tab: TabKey): Record<string, unknown> | null {
  const hit = mem.get(tab)
  const rev = prefsRev()
  if (hit) return hit.rev === rev ? hit.data : null
  const mirror = readMirror(tab)
  if (!mirror || mirror.rev !== rev) return null
  mem.set(tab, mirror)
  return mirror.data
}

/**
 * 写回某页签的缓存。
 * `persist` 列出允许进 sessionStorage 的键（只说可序列化的：字符串/数字/数组/纯对象）。
 */
export function saveTab(
  tab: TabKey,
  data: Record<string, unknown>,
  persist: readonly string[] = [],
): void {
  const rev = prefsRev()
  mem.set(tab, { rev, data })
  if (persist.length === 0) return
  const ss = session()
  if (!ss) return
  const slice: Record<string, unknown> = {}
  for (const k of persist) {
    if (data[k] !== undefined) slice[k] = data[k]
  }
  try {
    ss.setItem(MIRROR_PREFIX + tab, JSON.stringify({ rev, data: slice }))
  } catch {
    /* 配额满：镜像写不进去就算了，内存缓存仍然有效 */
  }
}

/** 主动忘掉某页签的缓存（清空面板时用） */
export function clearTab(tab: TabKey): void {
  mem.delete(tab)
  const ss = session()
  if (!ss) return
  try {
    ss.removeItem(MIRROR_PREFIX + tab)
  } catch {
    /* 同上，忽略 */
  }
}
