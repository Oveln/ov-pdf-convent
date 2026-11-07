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
