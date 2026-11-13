/**
 * 本机偏好读写（localStorage，键统一前缀 `ov.`）。
 * 设置页写入，分件合并页 / 通用转换页读取；输出目录不在这里（走服务端 /api/config）。
 *
 * 写入「作业默认参数」（DPI / 质量 / 命名模板 / 布局 / 每卷合并）后会 bump 默认参数版本号，
 * 让页签状态缓存作废 —— 否则切页签回来的页面还在用改设置之前的默认值（设置看起来不生效）。
 */
import { bumpPrefsRev } from '@/lib/tabState'

const PREFIX = 'ov.'

export const PREF = {
  dpi: 'dpi',
  quality: 'jpeg_quality',
  namePattern: 'name_pattern',
  layout: 'layout',
  mergeVolume: 'merge_volume',
  theme: 'theme',
} as const

/** 影响作业默认值的键：改这些要让页面按新默认值重建 */
const JOB_PREF_KEYS: readonly string[] = [
  PREF.dpi,
  PREF.quality,
  PREF.namePattern,
  PREF.layout,
  PREF.mergeVolume,
]

export function readPref(key: string, fallback: string): string {
  try {
    const v = window.localStorage.getItem(PREFIX + key)
    return v === null || v === '' ? fallback : v
  } catch {
    return fallback
  }
}

export function writePref(key: string, value: string): void {
  try {
    window.localStorage.setItem(PREFIX + key, value)
  } catch {
    /* 隐私模式 / 配额满：忽略，不影响主流程 */
  }
  if (JOB_PREF_KEYS.includes(key)) bumpPrefsRev()
}

export function readNumPref(key: string, fallback: number): number {
  const n = Number(readPref(key, String(fallback)))
  return Number.isFinite(n) && n > 0 ? n : fallback
}

export function readBoolPref(key: string, fallback: boolean): boolean {
  return readPref(key, fallback ? '1' : '0') === '1'
}

export function writeBoolPref(key: string, value: boolean): void {
  writePref(key, value ? '1' : '0')
}

/** 分件合并产物命名模板默认值（与后端 catalog.DEFAULT_NAME_PATTERN 一致） */
export const NAME_PATTERN_DEFAULT = '{title}'
/** 旧版默认值：缓存/偏好里恰好等于它视为「从没手动改过」，读取时一次性升级 */
const NAME_PATTERN_LEGACY = '{file_no}_{title}'

/** 读默认命名模板偏好；存量值等于旧默认时升级为新默认（显式改过的其它模板不受影响） */
export function readNamePatternPref(): string {
  const v = readPref(PREF.namePattern, NAME_PATTERN_DEFAULT)
  if (v === NAME_PATTERN_LEGACY) {
    writePref(PREF.namePattern, NAME_PATTERN_DEFAULT) // bumpPrefsRev：页签缓存按新默认重建
    return NAME_PATTERN_DEFAULT
  }
  return v
}
