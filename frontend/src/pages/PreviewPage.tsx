import { useEffect, useRef, useState } from 'react'
import type { SyntheticEvent } from 'react'
import {
  ChevronsLeft,
  ChevronsRight,
  Download,
  FolderOpen,
  Layers,
  LoaderCircle,
  Minus,
  PackageOpen,
  Plus,
} from 'lucide-react'
import { toast } from 'sonner'

import { Button, buttonVariants } from '@/components/ui/button'
import { api } from '@/lib/api'
import type { BoxLine } from '@/lib/types'
import { cn } from 'cn'

export interface PreviewPaneProps {
  /** 任务 id */
  taskId: string
  /** 输出文件名（api.boxes / previewUrl 的 file 参数） */
  file: string
  /** 0 基页码 */
  page: number
  onPageChange: (page: number) => void
  /** 件页数（来自 FileState.pages）：/api/boxes 返回 page_count 时以服务端为准 */
  pageCount?: number
  /** 任务是否仍在排队/运行：运行中「打包」只会包含已完成的件，先禁用防误归档 */
  taskActive?: boolean
}

/** 嵌入式预览：PDF 页面图 + 文本层框叠加 + 分页/缩放工具条（供 ResultsPage 右栏使用） */
export function PreviewPane({ taskId, file, page, onPageChange, pageCount: pageCountProp, taskActive = false }: PreviewPaneProps) {
  const boxRef = useRef<HTMLDivElement>(null)
  const fitRef = useRef(true)
  const [lines, setLines] = useState<BoxLine[]>([])
  const [serverCount, setServerCount] = useState<number | null>(null)
  const count = Math.max(1, serverCount ?? pageCountProp ?? 1)
  const [showLayer, setShowLayer] = useState(true)
  const [zoom, setZoom] = useState(1)
  const [natW, setNatW] = useState(0)
  const [pageText, setPageText] = useState(String(page + 1))
  const [failed, setFailed] = useState(false)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    setPageText(String(page + 1))
  }, [page])

  // 换文件即重新适应宽度
  useEffect(() => {
    fitRef.current = true
    setZoom(1)
    setNatW(0)
    setFailed(false)
    setServerCount(null)
  }, [taskId, file])

  useEffect(() => {
    if (!taskId || !file) {
      setLines([])
      return
    }
    let alive = true
    setLoading(true)
    api
      .boxes(taskId, file, page)
      .then((r) => {
        if (!alive) return
        setLines(Array.isArray(r.lines) ? r.lines : [])
        if (r.page_count) setServerCount(Math.max(1, r.page_count))
      })
      .catch(() => {
        if (alive) setLines([])
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [taskId, file, page, showLayer])

  const clampPage = (p: number) => Math.min(count - 1, Math.max(0, p))

  const commitPage = () => {
    const n = Number(pageText.trim())
    if (!Number.isFinite(n)) {
      setPageText(String(page + 1))
      return
    }
    const next = clampPage(Math.round(n) - 1)
    setPageText(String(next + 1))
    if (next !== page) onPageChange(next)
  }

  const applyZoom = (z: number) => {
    fitRef.current = false
    setZoom(Math.min(3, Math.max(0.2, Math.round(z * 100) / 100)))
  }

  const onImgLoad = (e: SyntheticEvent<HTMLImageElement>) => {
    const natural = e.currentTarget.naturalWidth
    setNatW(natural)
    setFailed(false)
    if (fitRef.current && natural > 0 && boxRef.current) {
      const avail = boxRef.current.clientWidth - 20
      if (avail > 0) setZoom(Math.min(1, avail / natural))
      fitRef.current = false
    }
  }

  const displayW = natW > 0 ? Math.round(natW * zoom) : undefined
  const url = api.previewUrl(taskId, file, page)

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="tb gap-1">
        <span className="text-muted-foreground max-w-[22vw] truncate text-[11px]" title={file}>
          {file}
        </span>
        <span className="text-border">|</span>

        <Button
          size="icon-xs"
          variant="ghost"
          title="上一页"
          disabled={page <= 0}
          onClick={() => onPageChange(clampPage(page - 1))}
        >
          <ChevronsLeft className="size-4" />
        </Button>
        <input
          className="cell-input num w-12 shrink-0 text-center"
          value={pageText}
          onChange={(e) => setPageText(e.target.value)}
          onBlur={commitPage}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commitPage()
          }}
          title="输入页码后回车"
        />
        <span className="num text-muted-foreground shrink-0 text-[11px]">/ {count}</span>
        <Button
          size="icon-xs"
          variant="ghost"
          title="下一页"
          disabled={page >= count - 1}
          onClick={() => onPageChange(clampPage(page + 1))}
        >
          <ChevronsRight className="size-4" />
        </Button>

        <span className="text-border">|</span>

        <Button size="icon-xs" variant="ghost" title="缩小" onClick={() => applyZoom(zoom / 1.25)}>
          <Minus className="size-4" />
        </Button>
        <span className="num text-muted-foreground w-10 shrink-0 text-center text-[11px]">
          {Math.round(zoom * 100)}%
        </span>
        <Button size="icon-xs" variant="ghost" title="放大" onClick={() => applyZoom(zoom * 1.25)}>
          <Plus className="size-4" />
        </Button>
        <Button
          size="icon-xs"
          variant="ghost"
          title="恢复适应宽度"
          onClick={() => {
            fitRef.current = true
            if (boxRef.current && natW > 0) {
              const avail = boxRef.current.clientWidth - 20
              setZoom(avail > 0 ? Math.min(1, avail / natW) : 1)
            } else {
              setZoom(1)
            }
          }}
        >
          <Layers className="size-4" />
        </Button>

        <label className="ml-1 flex shrink-0 items-center gap-1 text-[11px]">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={showLayer}
            onChange={(e) => setShowLayer(e.target.checked)}
          />
          文本层
        </label>

        <div className="ml-auto flex shrink-0 items-center gap-1">
          {loading && <LoaderCircle className="text-muted-foreground size-4 animate-spin" />}
          <Button size="xs" variant="ghost" onClick={() => api.openFolder(taskId).catch(() => toast.error('没有打开输出文件夹：请确认输出目录仍存在后重试。'))}>
            <FolderOpen className="size-4" />
            打开文件夹
          </Button>
          <a
            className={cn(buttonVariants({ variant: 'ghost', size: 'xs' }), 'h-6 px-1.5')}
            href={api.fileUrl(taskId, file)}
            download
            title="下载当前 PDF"
          >
            <Download className="size-4" />
            下载
          </a>
          {taskActive ? (
            <Button
              size="xs"
              variant="ghost"
              disabled
              title="任务还在运行：打包只会包含已完成的件，等结束再打包"
            >
              <PackageOpen className="size-4" />
              打包
            </Button>
          ) : (
            <a
              className={cn(buttonVariants({ variant: 'ghost', size: 'xs' }), 'h-6 px-1.5')}
              href={api.allUrl(taskId)}
              title="打包下载本任务全部输出"
            >
              <PackageOpen className="size-4" />
              打包
            </a>
          )}
        </div>
      </div>

      <div ref={boxRef} className="flex min-h-0 flex-1 justify-center overflow-auto bg-muted/30 p-2">
        {failed ? (
          <div className="text-muted-foreground flex flex-col items-center justify-center gap-2 text-[12px]">
            <div>预览加载失败：文件可能已被清理</div>
            <Button
              size="xs"
              variant="outline"
              title="在资源管理器里打开本任务的输出文件夹"
              onClick={() =>
                api.openFolder(taskId).catch(() => toast.error('没有打开输出文件夹：请确认输出目录仍存在后重试。'))
              }
            >
              <FolderOpen className="size-4" />
              打开输出文件夹
            </Button>
          </div>
        ) : (
          <div className="relative self-start" style={{ width: displayW }}>
            <img
              key={url}
              src={url}
              alt={`${file} 第 ${page + 1} 页`}
              className={cn('block', natW === 0 && 'max-w-full')}
              style={displayW ? { width: '100%' } : undefined}
              onLoad={onImgLoad}
              onError={() => setFailed(true)}
            />
            {showLayer && (
              <div className="pointer-events-none absolute inset-0">
                {lines.map((b, i) => {
                  const low = b.score < 0.7
                  return (
                    <div
                      key={`${b.page}-${i}`}
                      title={`${b.text}（${b.score.toFixed(2)}）`}
                      className={cn(
                        'absolute border',
                        low
                          ? 'border-red-500 bg-red-500/10'
                          : 'border-emerald-500/70 bg-emerald-500/5',
                      )}
                      style={{
                        left: `${b.x0 * 100}%`,
                        top: `${b.y0 * 100}%`,
                        width: `${(b.x1 - b.x0) * 100}%`,
                        height: `${(b.y1 - b.y0) * 100}%`,
                      }}
                    />
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
