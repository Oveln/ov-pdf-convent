import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import type { ScanResult } from '@/lib/types'
import { GroupTable } from './GroupTable'
import { directRows } from './panel'
import type { RowOpts } from './panel'

/** Pagination stays independent of the task input and its revision. */
export function IndexedTable({ scan, options }: { scan: ScanResult; options: RowOpts }) {
  const [page, setPage] = useState(scan)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const offset = page.offset ?? 0
  const size = page.page_size ?? 200
  const view = page.view ?? 'folders'
  const total = (view === 'files' ? page.total_files : page.total_folders) ?? 0
  const pages = Math.max(1, Math.ceil(total / size))
  const current = Math.floor(offset / size) + 1
  const load = async (number: number, nextView = view) => {
    if (busy || !scan.scan_id) return
    setBusy(true)
    setError('')
    try {
      setPage(await api.indexPage(scan.scan_id, (number - 1) * size, nextView))
    } catch (e) {
      setError(String(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b px-3 py-1 text-xs">
        <Button size="xs" disabled={busy || view === 'folders'} onClick={() => void load(1, 'folders')}>合并目录</Button>
        <Button size="xs" disabled={busy || view === 'files'} onClick={() => void load(1, 'files')}>源文件</Button>
        <span>共 {total} 项</span>
        <Button size="xs" variant="outline" disabled={busy || current <= 1} onClick={() => void load(current - 1)}>上一页</Button>
        <form key={view + current} onSubmit={(e) => {
          e.preventDefault()
          void load(Number(new FormData(e.currentTarget).get('page')))
        }}>
          <input name="page" type="number" aria-label="跳转页码" className="w-16 rounded border px-1" min={1} max={pages} required defaultValue={current} disabled={busy} />
          <span> / {pages} 页 </span>
          <button type="submit" disabled={busy}>跳转</button>
        </form>
        <Button size="xs" variant="outline" disabled={busy || current >= pages} onClick={() => void load(current + 1)}>下一页</Button>
        {error && <span role="alert" className="text-destructive">{error}</span>}
      </div>
      {view === 'folders' ? (
        <GroupTable key={offset} rows={directRows(page.folders, options)} offset={offset} busy={busy} empty="无目录" />
      ) : (
        <div className="dt-wrap" key={offset}>
          <table className="dt">
            <thead><tr><th>序号</th><th>源文件相对路径</th><th>页数</th><th>大小（字节）</th></tr></thead>
            <tbody>{page.files.map((f, i) => (
              <tr key={f.path}><td>{offset + i + 1}</td><td title={f.path}>{f.rel}</td><td>{f.pages}</td><td>{f.size}</td></tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}
