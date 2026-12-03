import type { ReactNode } from 'react'
import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'

/**
 * 破坏性 / 二次确认对话框（设计 §8：破坏性确认进对话框，不在页面上做 4 秒内双击）。
 * message 支持多行文本（\n 换行）；children 作为附加控件（如勾选项）渲染在 message 之下。
 */
export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = '确认',
  destructive,
  onConfirm,
  onClose,
  children,
}: {
  open: boolean
  title: string
  message: string
  confirmLabel?: string
  /** 确认按钮用危险色（删除 / 停止等不可逆操作） */
  destructive?: boolean
  onConfirm: () => void
  onClose: () => void
  children?: ReactNode
}) {
  if (!open) return null
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      width="min(440px, 92vw)"
      footer={
        <>
          <Button variant="outline" size="sm" onClick={onClose}>
            取消
          </Button>
          <Button
            variant={destructive ? 'destructive' : 'default'}
            size="sm"
            onClick={() => {
              onClose()
              onConfirm()
            }}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="text-[13px] leading-relaxed whitespace-pre-wrap">{message}</div>
      {children}
    </Modal>
  )
}
