import { Modal } from '@/components/ui/modal'

import type { EditableRow } from './model'

/** 选中件详情（设计 §3.1）：自定义字段、原始行号、全局页号、源文件明细、完整输出路径。 */
export function FileDetailDialog({
  open,
  onClose,
  row,
  outPath,
  sourcePath,
}: {
  open: boolean
  onClose: () => void
  row: EditableRow | null
  /** 试算输出路径（panel.ts sheetRows 计算；无表数据时为空） */
  outPath?: string
  /** 命中的源文件相对路径（服务端校验 / 全局页号定位；可能多个或未命中） */
  sourcePath?: string
}) {
  return (
    <Modal open={open} onClose={onClose} title={row ? `选中件详情：${row.file_no || '未命名件'}` : '选中件详情'} width="min(620px,94vw)">
      {row ? (
        <div className="space-y-2.5 text-[12px]">
          <dl className="grid grid-cols-[7em_1fr] gap-x-2 gap-y-1.5">
            <dt className="text-muted-foreground">原始行号</dt>
            <dd className="num">表第 {row.source_row ?? row.idx + 1} 行</dd>
            <dt className="text-muted-foreground">卷</dt>
            <dd className="mono truncate" title={row.volume_no || '（未分卷）'}>
              {row.volume_no || '（未分卷）'}
            </dd>
            <dt className="text-muted-foreground">件档号</dt>
            <dd className="mono truncate">{row.file_no || '（空）'}</dd>
            <dt className="text-muted-foreground">题名</dt>
            <dd className="truncate" title={row.title || '（空）'}>
              {row.title || '（空）'}
            </dd>
            <dt className="text-muted-foreground">卷内页码</dt>
            <dd className="num">
              {row.pages > 0 ? `${row.start}-${row.end}（${row.pages} 页）` : row.page_spec || '—'}
              {row.g_start !== undefined && row.g_end !== undefined && row.g_start >= 1
                ? ` · 全局页流 ${row.g_start}-${row.g_end}`
                : ''}
            </dd>
            <dt className="text-muted-foreground">自定义</dt>
            <dd className="truncate" title={row.extra || '（空）'}>
              {row.extra || '（空）'}
            </dd>
            <dt className="text-muted-foreground">源文件</dt>
            <dd className="mono break-all" title={sourcePath || '校验通过或命中后显示'}>
              {sourcePath || '校验通过或命中后显示'}
            </dd>
            <dt className="text-muted-foreground">计划输出</dt>
            <dd className="mono break-all" title={outPath || '核对输出后显示试算路径'}>
              {outPath || '核对输出后显示试算路径'}
            </dd>
          </dl>
          {row.issues.length > 0 && (
            <ul className="text-[12px] text-amber-600">
              {row.issues.map((code, i) => (
                <li key={i} className="list-inside list-disc">
                  {code}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <p className="text-muted-foreground text-[12px]">没有选中的件。</p>
      )}
    </Modal>
  )
}
