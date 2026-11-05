/**
 * 本机偏好读写（localStorage，键统一前缀 `ov.`）。
 * 设置页写入，分件合并页 / 通用转换页读取；输出目录不在这里（走服务端 /api/config）。
 */

const PREFIX = 'ov.'

export const PREF = {
  dpi: 'dpi',
  quality: 'jpeg_quality',
  namePattern: 'name_pattern',
  layout: 'layout',
  mergeVolume: 'merge_volume',
  theme: 'theme',
} as const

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
