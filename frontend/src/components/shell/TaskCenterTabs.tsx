import type { KeyboardEvent } from 'react'

interface Props { value: 'tasks' | 'results'; onChange: (value: 'tasks' | 'results') => void }
const VIEWS = [{ key: 'tasks', label: '任务队列' }, { key: 'results', label: '输出文件' }] as const
export function TaskCenterTabs({ value, onChange }: Props) {
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? 1 : value === 'tasks' ? 1 : 0
    onChange(VIEWS[index].key)
    const next = event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[index]
    next?.focus()
  }
  return <div className="wb-task-tabs" role="tablist" aria-label="任务中心视图">
    {VIEWS.map(view => <button type="button" role="tab" key={view.key} id={'task-view-' + view.key}
      aria-selected={value === view.key} aria-controls="task-center-panel" tabIndex={value === view.key ? 0 : -1}
      onKeyDown={onKeyDown} onClick={() => onChange(view.key)}>{view.label}</button>)}
  </div>
}
