/** 与后端约定的数据结构。字段名严格对齐 docs/设计/分件合并设计.md，勿改。 */

export interface FileState {
  name: string
  status: string
  pages: number
  pages_done: number
  outputs: string[]
  stage_ms: Record<string, number>
  error: string
  /** 第二步建议（后端可选字段）：有就显示成第二行小字 */
  hint?: string
}

/** 分件合并任务的统计摘要 */
export interface ArchiveStat {
  volumes: number
  items: number
  pages: number
  /** 按卷惰性执行时的失败卷数（成功卷才计入 volumes/items/pages） */
  failed_volumes?: number
}

/** 失败卷：任务详情用；列表接口只给 volume_failure_count */
export interface VolumeFailure {
  volume_id: number
  volume: string
  reason: string
  kind: string
  declared_pages: number | null
  actual_pages: number | null
  stage: string
  affected_item_ids: string[]
  files?: string[]
  /** 第二步建议（后端可选字段）：有就显示成第二行小字 */
  hint?: string
}

export interface StorageProfile {
  kind: 'hdd' | 'ssd' | 'unknown' | string
  seek_penalty: boolean
  source: 'device' | 'override' | 'fallback' | string
}

export interface ReaderInfo {
  mode: 'single' | 'parallel' | string
  concurrency: number
}

export interface TaskSummary {
  id: string
  target: string
  status: string
  engine: string
  files: FileState[]
  pages_done: number
  pages_total: number
  created: number
  finished: number
  error: string
  out_dir: string
  archive?: ArchiveStat | null
  result?: string
  storage?: StorageProfile
  readers?: ReaderInfo
  volume_failure_count?: number
  volume_failures?: VolumeFailure[]
  /** 下一步建议（后端可选字段）：有就显示成第二行小字 */
  hint?: string
}

/** WS `file_update` 增量事件：只带一件的状态，前端按行合并进已有 TaskSummary */
export interface FileUpdateEvent {
  task_id: string
  name: string
  status: string
  pages: number
  pages_done: number
  outputs: string[]
  stage_ms: Record<string, number>
  error: string
  hint?: string
}

export interface MetricsSnap {
  pages_per_sec: number
  total_pages: number
  queue_depth: number
  cpu_percent: number
  mem_percent: number
  engine: string
  device: string
  stage_avg_ms: Record<string, number>
  series: { cpu: number[]; tput: number[] }
}

export interface SystemInfo {
  /** 版本号（唯一来源 backend/app/version.py）；老版本/接口异常时可能缺失 */
  app_version?: string
  /** stable / dev 等渠道 */
  build_channel?: string
  /** 是否打包态（安装版/绿色版为 true，源码运行为 false） */
  frozen?: boolean
  pid?: number
  started_at?: string
  uptime_seconds?: number
  engine_setting: string
  engine_ready: string
  device: string
  onnx_providers: string[]
  /** 并行 worker 数（分件合并按件、直接合并按组并行；每线程一个引擎实例） */
  workers: number
  default_dpi: number
  engine_packs?: unknown
}

export interface BoxLine {
  page: number
  x0: number
  y0: number
  x1: number
  y1: number
  text: string
  score: number
}

/* ---------------- 分件合并 ---------------- */

/**
 * 分件表一行。start/end/pages/issues 由后端回填；
 * start/end 是卷内页码（按案卷目录分卷时每卷从 1 起算），g_start/g_end 是全局页号。
 */
export interface SheetRow {
  /** 导入时在首个工作表中的行号，编辑和排序时保留 */
  source_row?: number
  idx: number
  volume_no: string
  file_no: string
  page_spec: string
  title: string
  extra: string
  start: number
  end: number
  pages: number
  /** 该件在扁平页流里的真实起止页（1 基；服务端回填，本地兜底也按同规则换算） */
  g_start?: number
  g_end?: number
  issues: string[]
}

/** 逐卷对账明细（/api/sheet/validate、/api/tasks/preview 的 volumes[]） */
export interface VolumeCheck {
  /** 案卷级档号（卷没出现在表里时 = 目录名） */
  name: string
  /** 案卷目录实际页数 */
  actual_pages: number | null
  declared_pages?: number | null
  binding?: string
  reason?: string
  /** 表里该卷引用到的最大页 */
  required_pages: number
  /** 目录页数 ≥ 表引用最大页 */
  ok: boolean
  /** 卷尾未纳入分件表的页数（只提示，不算错误） */
  extra_pages: number
  /** 表里该卷的行数 */
  rows: number
  /** 是否绑定到了某个目录 */
  used: boolean
  /** 表里有、根目录下没有同名目录 */
  missing?: boolean
}

export interface SheetValidation {
  problems?: {
    code: string
    severity: string
    message: string
    hint: string
    idx?: number | null
    source_row?: number | null
    volume_no?: string
  }[]
  page_basis?: string
  declared_pages?: number | null
  blocked?: string[]
  advisory?: string
  provisional?: boolean
  can_submit?: boolean
  verified?: boolean
  rows: SheetRow[]
  total_pages: number | null
  covered_pages: number
  uncovered: number[][]
  overlaps: number[][]
  ok: boolean
  /** 阻塞项问题码（去重，影响 ok）；纯元数据提示在 advisories */
  blocking_issues?: string[]
  /** 提示项问题码（去重，如 empty_title，不影响 ok） */
  advisories?: string[]
  /** 页号模式：volume=卷内页码（按案卷目录分卷），global=全局页码 */
  mode?: 'global' | 'volume'
  /** 逐卷对账明细（按案卷目录分卷时给出） */
  volumes?: VolumeCheck[]
  /** 服务端提示（如卷页数不足、目录缺失） */
  warnings?: string[]
}

export interface SplitOptions {
  rows: SheetRow[]
  dpi: number
  jpeg_quality: number
  layout: 'by_volume' | 'flat'
  merge_volume: boolean
  name_pattern: string
  export_catalog: boolean
}

export const ISSUE_LABELS: Record<string, string> = {
  start_lt_1: '起始页小于 1',
  start_gt_total: '超出总页数',
  end_gt_total: '终止页超出总页数',
  end_lt_start: '终止页小于起始页',
  overlap: '与其它件重叠',
  dup_file_no: '档号重复',
  empty_title: '题名为空',
  page_spec_unparsed: '页号无法解析',
  volume_page_out: '超出本卷页数',
  volume_binding: '卷号与目录不匹配',
  declaration_incomplete: '末件缺终止页',
  invalid_page_spec: '请核对起止页',
  uncovered: '前面有未覆盖页',
}

/** 阻塞项问题码（与后端 BLOCKING_CODES 一致）：影响校验 ok；其余（empty_title）只提示 */
export const BLOCKING_ISSUE_CODES: ReadonlySet<string> = new Set(
  Object.keys(ISSUE_LABELS).filter((code) => code !== 'empty_title'),
)

export const TARGET_LABELS: Record<string, string> = {
  split_merge: '分件合并',
  direct_merge: '直接合并',
  image2pdf: '图像 → 双层 PDF（OCR）',
  pdf2png: 'PDF → PNG',
  pdf2jpg: 'PDF → JPG',
  pdf2tiff: 'PDF → TIFF',
  tiff2png: 'TIFF → PNG',
  png2tiff: 'PNG → TIFF',
}

export const STATUS_LABELS: Record<string, string> = {
  queued: '排队中',
  running: '进行中',
  done: '已完成',
  error: '失败',
  cancelled: '已取消',
  pending: '等待',
}

/* ---------------- 批量合并面板（docs/对标与对齐/操作流对齐-云鼎兰台.md §3） ---------------- */

/** POST /api/scan 的单文件 */
export interface ScanFile {
  page_basis?: string
  path: string
  name: string
  rel: string
  /** PDF/TIFF 在 defer_pages 模式下为 null（页数由后端 scan_progress 补齐） */
  pages: number | null
  size: number
  /** 文件修改时间（浮点秒，server stat 带回）；随 snapshot 回传供服务端复核 */
  mtime: number
  kind: string
}

/** POST /api/scan 按目录聚合（直接合并用） */
export interface ScanFolder {
  path: string
  name: string
  files: number
  pages: number
  rel: string
}

export interface ScanResult {
  scan_id?: string
  state?: 'scanning' | 'sorting' | 'ready' | 'truncated' | 'error' | 'cancelled'
  total_files?: number
  total_folders?: number
  page_size?: number
  offset?: number
  view?: 'files' | 'folders'
  error?: string
  page_policy?: string
  page_basis?: string
  complete?: boolean
  truncated?: boolean
  skipped_dirs?: { path: string; reason: string }[]
  folder: string
  files: ScanFile[]
  total_pages: number | null
  folders: ScanFolder[]
  /** defer_pages 模式：PDF/TIFF 页数还在后台统计 */
  pages_pending?: boolean
  generation?: number
  /** defer_pages 模式：待统计页数的文件数 */
  pending_count?: number
}

/** 前端快照（提交/预览时随请求回传）：服务端按 size+mtime 复核后复用页数 */
export interface SnapshotFile {
  path: string
  size: number
  mtime: number
  pages: number
}

/** POST /api/tasks/preview 的分组（dry-run，不写盘） */
export interface PreviewGroup {
  name: string
  volume_no: string
  file_no: string
  pages: number
  files: number
  out_path: string
  /** new | skip | overwrite */
  status: string
  issues: string[]
  /** 该件在扁平页流里的真实起止页（按案卷目录分卷时由服务端给出） */
  g_start?: number
  g_end?: number
}

export interface PreviewResult {
  declared_total_pages?: number | null
  page_basis?: string
  provisional?: boolean
  groups: PreviewGroup[]
  total_groups: number
  total_pages: number | null
  skipped: number
  warnings: string[]
  /** 输出根（预览按它算 out_path；未显式指定时为服务端默认输出目录） */
  out_root?: string
  output_dir_explicit?: boolean
  /** 页号模式：volume=卷内页码（按案卷目录分卷），global=全局页码 */
  mode?: 'global' | 'volume'
  /** 逐卷对账明细（按案卷目录分卷时给出） */
  volumes?: VolumeCheck[]
}

/** 分件表列位置（1 基；0 = 自动识别表头） */
export interface SheetColumns {
  volume_no: number
  file_no: number
  page_spec: number
  title: number
  extra: number
}

/**
 * 客户既有模板（= 站内「下载模板」空白表）的固定列位：
 * (案卷级)档号 / (文件级)档号 / 页号 / 题名 / (自定义)数据 依次在第 1..5 列。
 * 分件合并页列号输入框的默认值即按它给；0 仍是「自动识别表头」。
 */
export const TEMPLATE_COLUMNS: SheetColumns = {
  volume_no: 1,
  file_no: 2,
  page_spec: 3,
  title: 4,
  extra: 5,
}

/** 产物格式（§6.0）：searchable=双层PDF，pdf=仅图像，tif=多页TIF（后两者不做 OCR） */
export type OutputFormat = 'searchable' | 'pdf' | 'tif'

export const OUTPUT_FORMAT_LABELS: Record<OutputFormat, string> = {
  searchable: '双层PDF（可搜索）',
  pdf: '普通PDF（仅图像）',
  tif: '多页TIF',
}

/** 产物扩展名：tif → .tif，其余 → .pdf */
export function outputExt(format: OutputFormat): string {
  return format === 'tif' ? '.tif' : '.pdf'
}

/** 直接合并 / 分件合并共用的合并选项 */
export interface MergeOptions {
  /** 自动转正：按 EXIF 方向标签 + 文字方向把侧躺/倒置的图转正（默认开） */
  auto_rotate?: boolean
  /** 人工兜底：整批先顺时针再转这个角度（0/90/180/270），在自动转正之前生效 */
  rotate_deg?: number
  keep_structure: boolean
  prefix_folders: boolean
  connect_char: string
  skip_existing: boolean
  overwrite: boolean
  export_meta: boolean
  output_format: OutputFormat
  dpi: number
  jpeg_quality: number
}

/** 分件合并 options（在 SplitOptions 基础上扩展，§3.4） */
export interface SplitMergeOptions extends MergeOptions {
  page_policy?: string
  rows: SheetRow[]
  layout: 'by_volume' | 'flat'
  merge_volume: boolean
  name_pattern: string
  export_catalog: boolean
  columns: SheetColumns
  page_sep: string
  /** 分件表 xlsx 绝对路径（API / 脚本入口用；界面导入走 options.rows） */
  excel?: string
}

/** 批量合并面板的表格行状态文案（§4） */
export const MERGE_STATUS_LABELS: Record<string, string> = {
  pending: '待处理',
  running: '处理中',
  done: '已完成',
  skipped: '跳过',
  error: '失败',
  cancelled: '已取消',
}

