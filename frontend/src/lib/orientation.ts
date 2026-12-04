/* =====================================================================
 * 页面方向五选一（设计 §12 / §12.1）与同名处理单选（设计 §3.6 / §4.5）
 * 纯映射与常量（组件在 components/dense/param-groups.tsx）。
 * 后端语义不变：{ auto_rotate, rotate_deg } 与 { skip_existing, overwrite }。
 * ===================================================================== */

/** 五个固定选项；none = 完全不动方向（默认），auto = 自动转正，degN = 固定角度 */
export type OrientationChoice = 'none' | 'auto' | 'deg90' | 'deg180' | 'deg270'

export const ORIENTATION_ITEMS: {
  value: OrientationChoice
  label: string
  title: string
}[] = [
  { value: 'none', label: '不转', title: '完全不动方向：图纸、已校正的扫描件用这个（默认）' },
  {
    value: 'auto',
    label: '自动转正',
    title: '按文字方向判侧躺 90/270 并转正：文书类建议；图纸类扫描件可能误判',
  },
  { value: 'deg90', label: '顺时针 90°', title: '整批顺时针旋转 90°，不再自动判向' },
  { value: 'deg180', label: '180°', title: '整批旋转 180°，不再自动判向' },
  { value: 'deg270', label: '顺时针 270°', title: '整批顺时针旋转 270°，不再自动判向' },
]

const CHOICE_BY_DEG: Record<number, OrientationChoice> = {
  90: 'deg90',
  180: 'deg180',
  270: 'deg270',
}

/** {auto_rotate, rotate_deg} → 五选一取值。缺省 auto_rotate 按 false（§12.1）；
 *  历史 auto_rotate:true + rotate_deg≠0 的矛盾组合按 rotate_deg 显示固定角度项
 *  （固定角度优先，避免读出不存在于界面的状态）。 */
export function orientationFrom(
  autoRotate: boolean | undefined,
  rotateDeg: number | undefined,
): OrientationChoice {
  const deg = rotateDeg ?? 0
  if (deg !== 0) return CHOICE_BY_DEG[deg] ?? 'none'
  return autoRotate === true ? 'auto' : 'none'
}

/** 五选一取值 → {auto_rotate, rotate_deg}（选固定角度时自动关掉自动转正） */
export function orientationPatch(choice: OrientationChoice): {
  auto_rotate: boolean
  rotate_deg: number
} {
  switch (choice) {
    case 'auto':
      return { auto_rotate: true, rotate_deg: 0 }
    case 'none':
      return { auto_rotate: false, rotate_deg: 0 }
    case 'deg90':
      return { auto_rotate: false, rotate_deg: 90 }
    case 'deg180':
      return { auto_rotate: false, rotate_deg: 180 }
    case 'deg270':
      return { auto_rotate: false, rotate_deg: 270 }
  }
}

export function orientationLabel(choice: OrientationChoice): string {
  return ORIENTATION_ITEMS.find((it) => it.value === choice)?.label ?? '不转'
}

/* =====================================================================
 * 同名处理单选（设计 §3.6 / §4.5）
 * 后端语义不变：{ skip_existing, overwrite }。三个互斥档位映射：
 *   skip      = (true,  false)
 *   overwrite = (false, true)
 *   suffix    = (false, false)   （两个都不勾 → 同名自动加 _2/_3 后缀）
 * 读取历史 (true, true) 矛盾组合按 overwrite（覆盖优先）。
 * ===================================================================== */

export type SameNameChoice = 'skip' | 'overwrite' | 'suffix'

export function sameNameFrom(
  skipExisting: boolean | undefined,
  overwrite: boolean | undefined,
): SameNameChoice {
  if (overwrite) return 'overwrite'
  return skipExisting ? 'skip' : 'suffix'
}

export function sameNamePatch(choice: SameNameChoice): {
  skip_existing: boolean
  overwrite: boolean
} {
  switch (choice) {
    case 'skip':
      return { skip_existing: true, overwrite: false }
    case 'overwrite':
      return { skip_existing: false, overwrite: true }
    case 'suffix':
      return { skip_existing: false, overwrite: false }
  }
}

/** 三个档位的文案：合并页与转换页措辞不同（转换端没有「自动加后缀」概念） */
export const SAME_NAME_ITEMS: {
  value: SameNameChoice
  label: string
  title: string
  convertLabel: string
  convertTitle: string
}[] = [
  {
    value: 'skip',
    label: '跳过',
    title: '输出已存在则跳过（不重复 OCR，状态=跳过），二次跑很快',
    convertLabel: '跳过',
    convertTitle: '产物已存在则跳过（状态=跳过），不重新生成',
  },
  {
    value: 'overwrite',
    label: '覆盖',
    title: '输出已存在则直接覆盖（旧文件被替换，不可恢复）',
    convertLabel: '覆盖',
    convertTitle: '产物已存在则直接覆盖（旧文件被替换，不可恢复）',
  },
  {
    value: 'suffix',
    label: '自动加后缀',
    title: '同名输出不覆盖也不跳过：自动加 _2、_3 后缀另存',
    convertLabel: '按原规则处理',
    convertTitle: '不做特殊处理，沿用系统既有规则（平铺输出时同名自动加 _2 后缀）',
  },
]

export function sameNameLabel(choice: SameNameChoice, convert: boolean): string {
  const it = SAME_NAME_ITEMS.find((i) => i.value === choice)
  if (!it) return '跳过'
  return convert ? it.convertLabel : it.label
}
