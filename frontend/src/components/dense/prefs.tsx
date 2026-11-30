/**
 * 本机偏好读写（localStorage，键统一前缀 `ov.`）。
 * 设置页写入，分件合并页 / 通用转换页读取；输出目录不在这里（走服务端 /api/config）。
 *
 * 写入「作业默认参数」（DPI / 质量）后会 bump 默认参数版本号，
 * 让页签状态缓存作废 —— 否则切页签回来的页面还在用改设置之前的默认值（设置看起来不生效）。
 */
import { bumpPrefsRev } from '@/lib/tabState'

const PREFIX = 'ov.'

export const PREF = {
  dpi: 'dpi',
  quality: 'jpeg_quality',
  theme: 'theme',
} as const

/** 影响作业默认值的键：改这些要让页面按新默认值重建 */
const JOB_PREF_KEYS: readonly string[] = [
  PREF.dpi,
  PREF.quality,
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

/** 分件合并产物命名模板默认值（与后端 catalog.DEFAULT_NAME_PATTERN 一致） */
export const NAME_PATTERN_DEFAULT = '{file_no}'

/** 已退役的全局命名模板键：只用于存量值一次性迁移，B 方案下不参与新作业默认值 */
const LEGACY_NAME_PATTERN_KEY = 'name_pattern'
/** 旧全局键的迁移版本键（与作业偏好版本 `ov.prefs_rev` 无关，迁移不 bump 后者） */
const NAME_PATTERN_MIGRATION_KEY = 'name_pattern_migration_rev'
/** 本轮迁移版本；>= 该值表示存量值已升级过，不再重复判断 */
export const NAME_PATTERN_MIGRATION_REV = 1

/** 历史缺省模板：旧版前后端都用过这两个值，只有精确命中才升级 */
const LEGACY_NAME_PATTERNS: readonly string[] = ['{file_no}_{title}', '{title}']

/**
 * 历史命名模板迁移：精确命中旧默认才换成新默认，其它字符串原样返回。
 * 纯函数 —— 不 trim、不解析占位符、不写存储、不 bump 默认版本。
 */
export function migrateNamePattern(value: string): string {
  return LEGACY_NAME_PATTERNS.includes(value) ? NAME_PATTERN_DEFAULT : value
}

/**
 * 旧全局键 `ov.name_pattern` 的一次性存量迁移（B 方案：迁移后旧键仍不参与新作业默认值）。
 *
 * 只改值本身与其迁移版本，不调用会 bump 的用户设置写入路径 —— 否则用户的行表 / 自定义模板
 * 缓存会整页失效。无标记/旧版本才做历史值判断；先成功写值，再写完成标记。
 * 返回当前有效值（键缺失时为新默认），供需要读取全局默认的调用方使用。
 */
export function migrateLegacyNamePatternPref(): string {
  let current = NAME_PATTERN_DEFAULT
  try {
    const ls = window.localStorage
    const raw = ls.getItem(PREFIX + LEGACY_NAME_PATTERN_KEY)
    current = raw === null ? NAME_PATTERN_DEFAULT : migrateNamePattern(raw)
    const rev = Number(ls.getItem(PREFIX + NAME_PATTERN_MIGRATION_KEY) ?? '0')
    if (Number.isFinite(rev) && rev >= NAME_PATTERN_MIGRATION_REV) return current
    if (raw !== null && current !== raw) ls.setItem(PREFIX + LEGACY_NAME_PATTERN_KEY, current)
    ls.setItem(PREFIX + NAME_PATTERN_MIGRATION_KEY, String(NAME_PATTERN_MIGRATION_REV))
  } catch {
    /* 隐私模式 / 配额满：写不进去就下次再试，当前会话仍返回可用值 */
  }
  return current
}
