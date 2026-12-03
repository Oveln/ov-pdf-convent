import { useEffect, useRef, type ReactNode } from 'react'

import { X } from 'lucide-react'

import { cn } from 'cn'

/**
 * 轻量对话框（项目未引入 dialog 组件库，手写实现设计 §8 弹窗规则）：
 * - 遮罩点击 / Esc / 右上角 × 关闭；
 * - 打开时焦点进面板、关闭时焦点还给触发元素（键盘可达）；
 * - body 滚动锁定；面板超出高度内部滚动。
 * footer 放主操作（如「应用」）与「取消」。
 */
export interface ModalProps {
  open: boolean
  onClose: () => void
  title: ReactNode
  /** 面板宽度（CSS width 值），默认 min(560px, 92vw) */
  width?: string
  children: ReactNode
  footer?: ReactNode
}

export function Modal({ open, onClose, title, width, children, footer }: ModalProps) {
  const panelRef = useRef<HTMLDivElement>(null)
  const restoreRef = useRef<HTMLElement | null>(null)
  // 用 ref 转发 onClose，避免父组件的内联闭包让 effect 每次渲染重跑（反复抢焦点）
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!open) return
    restoreRef.current = document.activeElement as HTMLElement | null
    panelRef.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onCloseRef.current()
      }
    }
    document.addEventListener('keydown', onKey)
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = prevOverflow
      restoreRef.current?.focus?.()
    }
  }, [open])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50" role="presentation">
      <div
        aria-hidden="true"
        className="absolute inset-0 bg-black/40"
        onClick={onClose}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        tabIndex={-1}
        style={{ width: width ?? 'min(560px, 92vw)' }}
        className={cn(
          'bg-card text-card-foreground outline-border absolute left-1/2 top-1/2 flex max-h-[88vh] w-full',
          '-translate-x-1/2 -translate-y-1/2 flex-col rounded-[6px] border shadow-lg outline-1',
        )}
      >
        <div className="flex shrink-0 items-center justify-between gap-2 border-b px-3 py-2">
          <h2 className="truncate text-[13px] font-semibold tracking-tight">{title}</h2>
          <button
            type="button"
            aria-label="关闭"
            className="text-muted-foreground hover:bg-muted hover:text-foreground -mr-1 rounded-[4px] p-1"
            onClick={onClose}
          >
            <X className="size-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-2 text-[12px]">
          {children}
        </div>
        {footer && (
          <div className="flex shrink-0 items-center justify-end gap-2 border-t px-3 py-2">
            {footer}
          </div>
        )}
      </div>
    </div>
  )
}
