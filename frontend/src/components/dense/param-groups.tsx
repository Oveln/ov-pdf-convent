import { useId } from 'react'

import {
  ORIENTATION_ITEMS,
  SAME_NAME_ITEMS,
} from '@/lib/orientation'
import type {
  OrientationChoice,
  SameNameChoice,
} from '@/lib/orientation'

/** 页面方向单选组（五选一）：原生 radio（方向键即可切换），参数对话框内紧凑排布 */
export function OrientationGroup({
  value,
  onChange,
}: {
  value: OrientationChoice
  onChange: (v: OrientationChoice) => void
}) {
  const name = useId()
  return (
    <fieldset role="radiogroup" aria-label="页面方向" className="flex flex-wrap gap-x-4 gap-y-1">
      <legend className="sr-only">页面方向</legend>
      {ORIENTATION_ITEMS.map((it) => (
        <label
          key={it.value}
          className="flex cursor-pointer items-center gap-1.5"
          title={it.title}
        >
          <input
            type="radio"
            name={name}
            className="accent-primary size-3.5"
            checked={value === it.value}
            onChange={() => onChange(it.value)}
          />
          <span className="text-[12px]">{it.label}</span>
        </label>
      ))}
    </fieldset>
  )
}

/** 同名处理单选组（跳过 / 覆盖 / 自动加后缀；转换页措辞见 convert） */
export function SameNameGroup({
  value,
  onChange,
  convert,
}: {
  value: SameNameChoice
  onChange: (v: SameNameChoice) => void
  /** 转换页措辞 */
  convert?: boolean
}) {
  const name = useId()
  return (
    <fieldset role="radiogroup" aria-label="同名处理" className="flex flex-wrap gap-x-4 gap-y-1">
      <legend className="sr-only">同名处理</legend>
      {SAME_NAME_ITEMS.map((it) => (
        <label
          key={it.value}
          className="flex cursor-pointer items-center gap-1.5"
          title={convert ? it.convertTitle : it.title}
        >
          <input
            type="radio"
            name={name}
            className="accent-primary size-3.5"
            checked={value === it.value}
            onChange={() => onChange(it.value)}
          />
          <span className="text-[12px]">{convert ? it.convertLabel : it.label}</span>
        </label>
      ))}
    </fieldset>
  )
}
