import { useEffect, useState } from 'react'
import type { ElectronDesktopInfo } from '@/lib/desktop-bridge'
import type { ReactNode } from 'react'
import { FolderOpen } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from 'cn'

const SECTIONS = [
  { id: 'start', label: '第一次使用' },
  { id: 'split', label: '分件合并' },
  { id: 'convert', label: '通用转换' },
  { id: 'tasks', label: '任务与结果' },
  { id: 'update', label: '更新软件' },
  { id: 'data', label: '数据与日志' },
  { id: 'faq', label: '常见故障' },
] as const

type SectionId = (typeof SECTIONS)[number]['id']

function H2({ children, className }: { children: ReactNode; className?: string }) {
  return <h2 className={cn('mb-1.5 text-[14px] font-semibold tracking-tight', className)}>{children}</h2>
}

function P({ children, className }: { children: ReactNode; className?: string }) {
  return <p className={cn('text-foreground/90 mb-1.5 text-[12px] leading-[1.7]', className)}>{children}</p>
}

function UL({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <ul className={cn('text-foreground/90 mb-2 list-disc space-y-0.5 pl-5 text-[12px] leading-[1.7]', className)}>
      {children}
    </ul>
  )
}

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="bg-muted text-foreground rounded-[3px] px-1 py-px font-mono text-[11px]">{children}</code>
  )
}

/** 帮助：左侧锚点目录（180px sticky）+ 右侧纯文本正文 */
export interface HelpPageProps {
  /** /api/system 的 app_version；缺失时显示「开发版」 */
  appVersion?: string
  buildChannel?: string
  frozen?: boolean
  /** 打开当前输出根目录 */
  onOpenOutput?: () => void
}

export function HelpPage({ appVersion, buildChannel, frozen, onOpenOutput }: HelpPageProps) {
  const [active, setActive] = useState<SectionId>('start')
  const [desktopInfo, setDesktopInfo] = useState<ElectronDesktopInfo | null>(null)
  useEffect(() => {
    let alive = true
    void window.ovDesktop?.getInfo().then(info => { if (alive) setDesktopInfo(info) }).catch(() => {})
    return () => { alive = false }
  }, [])

  const go = (id: SectionId) => {
    setActive(id)
    document.getElementById(`help-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const version = (appVersion ?? '').trim()
  const channel = (buildChannel ?? '').trim()
  const versionText = version
    ? `版本 ${version}${channel && channel !== 'stable' ? `（${channel}）` : ''}`
    : '开发版（源码运行）'

  return (
    <div className="flex min-h-0 flex-1">
      <nav aria-label="帮助目录" className="w-[180px] shrink-0 overflow-auto border-r py-2">
        <div className="sec-title px-3 pb-1">目录</div>
        {SECTIONS.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => go(s.id)}
            className={cn(
              'flex h-7 w-full items-center border-l-2 px-3 text-left text-[12px] transition-colors',
              active === s.id
                ? 'border-primary bg-primary/5 text-foreground font-medium'
                : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground border-transparent',
            )}
          >
            {s.label}
          </button>
        ))}
      </nav>

      <div className="min-w-0 flex-1 overflow-auto">
        <article className="px-5 py-4">
          {desktopInfo && <div data-testid="desktop-runtime-info" className="wb-runtime-info">
            <h2>Electron 桌面版 <span>{desktopInfo.version}</span></h2>
            <p>桌面宿主管理本地处理服务，文件选择直接使用系统对话框。</p>
            <dl><dt>程序数据</dt><dd>{desktopInfo.dataDir}</dd><dt>处理日志</dt><dd>{desktopInfo.logDir}</dd><dt>桌面日志</dt><dd>{desktopInfo.mainLogDir}</dd></dl>
          </div>}
          <section id="help-start" className="scroll-mt-2 border-b pb-3">
            <H2>第一次使用：三步上手</H2>
            <P>
              <b>1 选原图像文件夹 → 2 选输出文件夹 → 3 看清单点「开始」</b>。第一次建议先点一次「预览」
              核对会产出什么（不写盘、不做 OCR），确认没问题再开始。
            </P>
            <UL>
              <li>
                <b>原图像存储文件夹</b>：扫描件（TIF / PDF / PNG / JPG / BMP / WebP）所在目录。点「选择」
                用系统对话框挑目录，或直接输入路径后点「扫描」；把文件夹拖到程序图标 / 快捷方式上也能直达。
              </li>
              <li>
                <b>输出根目录</b>：产物存放位置。每次运行会在它下面新建
                <Code>{'<时间戳>_<任务号>'}</Code> 子目录，跑多次也不会互相覆盖；状态栏「输出」显示当前值。
              </li>
              <li>
                <b>合并清单</b>：扫描完成后自动列出将产出哪些文件。<b>分件合并</b>还要先导入 Excel
                分件表（或点「按页流自动分件」再逐行补档号）。
              </li>
              <li>
                <b>开始</b>后可在「任务中心 → 任务队列」看进度；完成后行内即可打开文件夹、预览、打包下载。
              </li>
            </UL>
            <P>
              顶栏若显示<b>「离线」</b>：表示本地服务连接断开（软件正在启动或刚重启），一般等 2–5 秒自动恢复；
              一直不恢复就关掉窗口重新打开。
            </P>
          </section>

          <section id="help-split" className="scroll-mt-2 border-y py-3">
            <H2>批量合并（直接合并 / 分件合并）</H2>
            <P>
              操作顺序与云鼎兰台一致：<b>选原图像存储文件夹 → 选输出根目录 → 看合并清单 → 预览 → 开始</b>。
              工具条上切换「直接合并 / 分件合并」两种模式，右侧是预览 / 开始 / 停止，清单、元数据和日志从「文件操作」导出；任务运行中「开始」暂时禁用（防止重复提交整批），结束或停止后恢复。
              输出根目录只是「根」：每次运行会在它下面新建 <Code>{'<时间戳>_<任务号>'}</Code> 子目录，产物落在
              <Code>{'<输出根目录>/<时间戳>_<任务号>/'}</Code> 里，跑多次也不会互相覆盖。
            </P>

            <P className="mt-2 font-medium">两种模式</P>
            <UL>
              <li>
                <b>直接合并</b>：一个文件夹（或一棵目录树）里的扫描图，按目录各合成一份文件（PDF 或 TIFF），末层文件夹名即档号。
              </li>
              <li>
                <b>分件合并</b>：一条连续页流按《分件表》切成一件件，再按文件级档号命名归档。
              </li>
            </UL>

            <P className="mt-2 font-medium">选项</P>
            <UL>
              <li>
                <b>输出格式</b>：<Code>双层PDF（可搜索）</Code> = 图像层 + 隐形文本层，能搜索能复制；
                <Code>普通PDF（仅图像）</Code> = 只有图像，<b>不做 OCR，快一个数量级</b>；
                <Code>多页TIF</Code> = 每件一个多页 TIFF（全黑白 G4，否则 LZW），同样不做 OCR。
                后两者没有文本层，结果页也就没有绿/红文本框。
              </li>
              <li>
                <b>保持文件夹结构</b>：输出按源目录层级落盘；末层文件夹名 = 完全档号。
              </li>
              <li>
                <b>加文件夹名为前缀（多层级）</b>：用各级文件夹名 + 连接符拼成输出名，例如 <Code>001_002_0001.pdf</Code>。
              </li>
              <li>
                <b>页面方向（参数对话框）</b>：默认<b>不转</b>（完全不动方向，图纸、已校正的扫描件用这个）；
                文书（文档类扫描件）建议选<b>自动转正</b>（按文字方向把侧躺页转正）。也可整批固定转
                90° / 180° / 270°。
              </li>
              <li>
                <b>同名处理（参数对话框）</b>：<b>跳过</b>（目标已存在就跳过，不重复 OCR，二次跑很快）、
                <b>覆盖</b>（直接覆盖旧文件）或<b>自动加后缀</b>（同名自动加 <Code>_2</Code>、<Code>_3</Code> 另存）。
              </li>
              <li>
                <b>生成元数据</b>：每个输出目录额外产一份 <Code>_元数据.xlsx</Code>（文件名 / 页数 / 起始页 / 结束页）。
              </li>
            </UL>

            <P className="mt-2 font-medium">分件合并的专属选项</P>
            <UL>
              <li>
                <b>Excel 分件表</b>：点「导入分件表」选中 xlsx / xls，行会读进下方表格，可继续编辑再开始。
              </li>
              <li>
                <b>5 个列位置</b>：案卷级档号 / 文件级档号 / 页号 / 题名 / 自定义各在第几列（1 基）。
                默认已按模板填好（1 / 2 / 3 / 4 / 5）；填 0 = 按表头关键字自动识别，列序不同的表格先在这里改。
              </li>
              <li>
                <b>终止页号分隔符</b>：页号写成 <Code>4-10</Code> 时的分隔符，默认 <Code>-</Code>。
              </li>
            </UL>

            <P className="mt-2 font-medium">页号规则</P>
            <UL>
              <li>
                <b>案卷级档号 = 原图根目录下的一级子目录名</b>，软件按它定位该案的图片目录；
                <b>页号是该案卷目录内第几张图片到第几张图片（卷内页码，每卷从 1 起算）</b>；
                文件级档号只用于生成文件名，不参与切片。
              </li>
              <li>
                单值 <Code>4</Code> 表示该件在本卷内的<b>起始页</b>，终止页 = 同卷下一条的起始页 − 1；
                卷末条 = 本卷目录的页数。
              </li>
              <li>
                区间 <Code>4-10</Code> 表示显式起止页（含 4 与 10，共 7 页），不再受下一条影响。
              </li>
              <li>
                校验按<b>案卷目录实际页数</b>逐卷对账：某卷目录页数少于表引用的最大页，该卷会标
                <b>「超出本卷页数」</b>并阻止开始；卷尾没排进分件表的页只提示多出，不算空洞。
              </li>
              <li>
                若整张表页号是<b>连续递增</b>（不按卷重排），软件会自动按「全局页号」理解：末条终止页 = 页流总页数。
                两种模式自动判定，无需手动切换。
              </li>
              <li>重叠、空洞、超页都会在状态列与顶部汇总里标出。</li>
            </UL>

            <P className="mt-2 font-medium">档号命名与输出结构</P>
            <P>
              默认命名模板 <Code>{'{file_no}'}</Code>（可在「参数」对话框改成
              <Code>{'{title}'}</Code>、<Code>{'{file_no}_{title}'}</Code> 等），渲染后做文件名安全化（{' '}
              <Code>\ / : * ? &quot; &lt; &gt; |</Code> 替换为 <Code>_</Code>），再去掉空字段与多余下划线。
              件号为空时实际文件名为 <Code>未命名</Code>（同目录重名按需加 <Code>_2</Code> 后缀）。
            </P>
            <pre className="bg-muted/60 text-foreground/90 mb-2 overflow-auto rounded-[3px] border px-2 py-1.5 font-mono text-[11px] leading-[1.6]">
{`out/
  <volume_no>/<file_no>.pdf              每件一份双层 PDF（默认命名 {file_no}）
  <volume_no>/<volume_no>_案卷.pdf      参数里选「每卷合并」时产出（带每件书签）
  _卷内目录.xlsx                        参数里选「导出目录」时产出
  _分件清单.xlsx                        输出清单（始终产出）
  _元数据.xlsx                          参数里选「生成元数据」时每个输出目录一份`}
            </pre>
            <P>
              布局选「平铺」时，所有件的 PDF 直接落在 <Code>out/</Code> 根目录；选「按案卷」时按案卷级档号建子目录。
            </P>
          </section>

          <section id="help-convert" className="scroll-mt-2 border-b py-3">
            <H2>通用转换</H2>
            <P>
              与「批量合并」同一套操作流：先填路径行（原图像存储文件夹 / 输出根目录），方向与 DPI 常驻顶部工具条，
              其余参数收在「转换选项」折叠区（默认收起，标题旁显示当前参数摘要，点标题展开），
              中间是待转换清单（直接显示每份产物的落盘位置，任务运行时状态列实时回填），
              右侧是预览 / 开始转换 / 停止，清单和日志从「文件操作」导出（任务运行中「开始转换」暂时禁用）。
            </P>
            <UL>
              <li>
                <b>图像 → PDF</b>：方向选它以后，「转换选项」里多出「输出格式」——<b>双层PDF（可搜索）</b> 做 OCR；
                <b>普通PDF（仅图像）</b> 跳过 OCR，速度快很多，但没有文本层、不能搜索。勾选「合并为一个 PDF」时整批合成一份，
                文件名取源文件夹名。
              </li>
              <li>
                <b>PDF → PNG / JPG / TIFF</b>：按页渲染成图片。PNG/JPG 默认<b>每份 PDF 单独建一个同名文件夹</b>
                逐页落盘（<Code>原名\p001.png</Code>、<Code>原名\p002.png</Code>…，单页 PDF 也一样），
                与「分件合并」按件/按卷分目录对称；勾选「压缩成 ZIP」才打包成 <Code>原名.png.zip</Code>
                （解压后同样是 <Code>原名\p001.png</Code>…，多份 zip 解到同一处不会撞名）。
                TIFF 始终合成一个多页文件。
              </li>
              <li>
                <b>TIFF ↔ PNG</b>：多页 TIFF 拆分，或把多张 PNG 合成一个 TIFF。
              </li>
            </UL>
            <P>
              落盘规则：<b>保持源目录结构 + 原文件名，只换扩展名</b>。例如
              <Code>扫描A\项目01\001-002-0001\p01.png</Code> → <Code>输出\项目01\001-002-0001\p01.tiff</Code>；
              逐页出图（PDF→PNG/JPG、TIFF→PNG）则在原文件名上再套一层同名文件夹，页名统一 <Code>p001</Code>、<Code>p002</Code>…；
              取消「保持文件夹结构」才会把全部产物平铺到输出根（同名自动加 <Code>_2</Code>，不会互相覆盖）。
            </P>
            <P>
              DPI 建议 300（扫描件识别更准），JPEG 质量 50–95 作用于全部页面模式（黑白页转灰度后同样有损压缩，这是档案扫描的常规做法；TIFF 输出的黑白页仍为 CCITT G4）。文件类型会自动推荐方向
              （有 PDF 就推荐 PDF → PNG，否则推荐图像 → PDF），手动选过之后不再覆盖。
            </P>
            <P>
              「预览」不写盘、不做 OCR，只算出会产出哪些文件、是否命中已存在；勾「跳过已存在」时二次运行会整批跳过（状态=跳过），
              勾「覆盖」则优先生成新文件。添加文件支持点「选择文件」「选择文件夹」，也支持把文件/文件夹拖到窗口任意位置。
            </P>
          </section>

          <section id="help-tasks" className="scroll-mt-2 border-b py-3">
            <H2>任务与结果</H2>
            <P>侧栏「任务中心」内有「任务队列 / 输出文件」两个视图。队列显示类型、状态、进度、页数、文件·输出、耗时分布和操作。</P>
            <UL>
              <li>工具条筛选 chips（全部 / 进行中 / 已结束，带计数），右侧搜索框按任务 id 或文件名过滤。</li>
              <li>进度列为细进度条 + 已完成/总页数；状态徽标：完成、进行中、失败、排队/取消。</li>
              <li>耗时分布把各阶段耗时聚合为短文本，例如「OCR 12.3s · 解码 1.1s」。</li>
              <li>操作列：取消、预览、打开文件夹、打包下载、从列表移除；双击任务行进入结果页。</li>
              <li>取消 / 从列表移除要「再点一次」确认：首次点击按钮变红，<b>4 秒内</b>再点才生效（超时自动撤销）。</li>
              <li>
                历史默认只显示最近 20 条已结束任务，底部「展开全部历史」可展开。清理已结束默认只动列表、不删文件；勾选「同时删除输出文件」才会连带删除输出目录。
              </li>
            </UL>
            <P>
              「任务中心 → 输出文件」左侧是文件树（批次 → 案卷 → 文件），右侧是 PDF 分页预览与文本层框：绿框表示识别可靠，红框建议人工复核。
            </P>
          </section>

          <section id="help-update" className="scroll-mt-2 border-b py-3">
            <H2>更新软件（离线，不联网检查更新）</H2>
            <P>
              本软件完全离线运行，<b>不会联网检查更新</b>。需要新版本时由管理员把新版安装包/绿色包发给你：
            </P>
            <UL>
              <li>
                <b>安装版</b>：先等当前任务结束 → 关闭程序 → 运行新版安装包，<b>直接覆盖安装</b>即可；
                设置、输出目录、已安装的引擎包都会保留。
              </li>
              <li>
                <b>绿色版</b>：关闭程序 → 解压新包 → 覆盖旧目录（保留程序目录下的 <Code>data\</Code> 与
                <Code>logs\</Code>）。
              </li>
              <li>
                当前版本：窗口右下角状态栏「版本」；本页最下方也会显示。升级后版本号应随之变化。
              </li>
              <li>卸载只会删除程序文件，<Code>data\</Code>、<Code>logs\</Code> 不删；要彻底清理请手动删除。</li>
            </UL>
          </section>

          <section id="help-data" className="scroll-mt-2 border-b py-3">
            <H2>数据、日志与排障位置</H2>
            <UL>
              <li>
                <b>程序数据</b>：<Code>{desktopInfo?.dataDir ?? 'data'}</Code> —— <Code>config.json</Code>（输出目录/引擎/GPU 设备）、
                <Code>runtimes\</Code>（引擎包）、<Code>tmp\</Code>。
              </li>
              <li>
                <b>运行日志</b>：<Code>{desktopInfo?.logDir ?? 'logs'}</Code> —— <Code>app.log</Code>（启动与运行日志）、
                <Code>crash.log</Code>（崩溃信息，双击没反应时先看它）。
              </li>
              <li>
                <b>单个任务的日志</b>：任务队列行右侧「导出运行日志」按钮（失败任务的最后几行通常就是失败原因）；
                分件合并 / 通用转换的「文件操作」中也有「导出日志」。
              </li>
              <li>
                排障顺序：先看 <Code>app.log</Code> / <Code>crash.log</Code> → 失败任务在任务页「导出运行日志」看最后几行 →
                仍解决不了，把整个 <Code>logs\</Code> 文件夹打包发给技术支持（里面不含档案原文）。
              </li>
            </UL>
          </section>

          <section id="help-faq" className="scroll-mt-2 pt-3">
            <H2>常见故障</H2>

            <P className="font-medium">双击没反应 / 窗口一闪就没？</P>
            <P>
              先把整个程序文件夹加入杀毒软件信任（首次启动被拦截最常见），再看程序目录
              <Code>logs\app.log</Code> 与 <Code>logs\crash.log</Code>；仍打不开就把整个
              <Code>logs\</Code> 文件夹发给技术支持。
            </P>

            <P className="mt-2 font-medium">提示缺少文件或启动报错？</P>
            <P>
              多半是目录版没拷完整（只拷了 exe）。目录版必须<b>整个文件夹一起拷贝</b>，
              程序目录里要同时有 <Code>OV-Workbench.exe</Code> 与 <Code>resources\</Code> 等内容；
              单文件版首次启动要自解压，稍等即可。
            </P>

            <P className="mt-2 font-medium">任务失败，怎么知道原因？</P>
            <UL>
              <li>任务队列的「文件 · 输出」列会直接显示<b>中文原因</b>（如「图片文件损坏」「输出目录不可用」）。</li>
              <li>点该行右侧的「导出运行日志」，最后几行就是失败原因与位置。</li>
              <li>
                常见原因：文件损坏/0 字节（重新扫描该页）、路径不存在（检查 U 盘/移动硬盘是否插好）、
                输出目录不可写（换目录或提前建好）、磁盘满（清理后重试）。
              </li>
            </UL>

            <P className="mt-2 font-medium">识别慢怎么办？</P>
            <P>
              单页耗时主要在 OCR。分件合并与直接合并现在按「件 / 组」并行处理（设置页「并行线程数」可调，默认 4），
              每个线程各用一个识别引擎，多件可以同时推进。增加线程会提高内存与显存需求，并不总是更快；先比较同批文件的吞吐，再决定是否调整。
              状态栏显示页/秒与 CPU 占用；这两个值都不代表 GPU 使用率。设置页可查看下次选择的运行库、最近加载记录和本机显卡。
            </P>

            <P className="mt-2 font-medium">页数对不上？</P>
            <UL>
              <li>页流顺序 = 目录扫描顺序（文件名自然排序）；先在清单里核对它与纸档案一致。</li>
              <li>PDF 的页码从 1 开始；多页 TIFF 每页各算一页；页流总页数取各文件页数之和。</li>
              <li>看顶部汇总：覆盖页数少于总页数说明有空洞，多于总页数说明有重叠，按提示改页号即可。</li>
            </UL>

            <P className="mt-2 font-medium">档号重复？</P>
            <P>
              同一个文件级档号在一张分件表里只能出现一次，重复行会标出「档号重复」。同名产物不会再互相覆盖：同一批里第二次出现的
              同名输出会自动加 <Code>_2</Code>、<Code>_3</Code> 后缀。不过归档时仍建议先把档号改对，避免出现意料之外的文件名。
            </P>

            <P className="mt-2 font-medium">输出文件为什么很小？</P>
            <P>黑白扫描页同样走 JPEG（二值转灰度，档案扫描常规做法，体积约为 PNG 的 1/8），只有超宽坏页按页回退 PNG 无损；TIFF 输出的黑白页仍为 CCITT G4，所以体积小但字仍然清晰。</P>
          </section>

          <footer className="text-muted-foreground mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 border-t pt-2 text-[11px]">
            <span>
              {versionText} · {frozen ? '便携版（打包态）' : '源码运行'}
            </span>
            <span className="text-border">|</span>
            <span>离线运行，更新 = 运行新版安装包覆盖安装（绿色版解压覆盖），不联网检查更新。</span>
            {onOpenOutput && (
              <Button size="xs" variant="ghost" className="h-6 px-1.5" onClick={onOpenOutput}>
                <FolderOpen className="size-3.5" />
                打开输出文件夹
              </Button>
            )}
          </footer>
        </article>
      </div>
    </div>
  )
}
