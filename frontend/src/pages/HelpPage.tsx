import { useState } from 'react'
import type { ReactNode } from 'react'

import { cn } from 'cn'

const SECTIONS = [
  { id: 'split', label: '分件合并' },
  { id: 'convert', label: '通用转换' },
  { id: 'tasks', label: '任务与结果' },
  { id: 'faq', label: '常见问题' },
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
export function HelpPage() {
  const [active, setActive] = useState<SectionId>('split')

  const go = (id: SectionId) => {
    setActive(id)
    document.getElementById(`help-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  return (
    <div className="flex min-h-0 flex-1">
      <nav className="w-[180px] shrink-0 overflow-auto border-r py-2">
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
        <article className="px-4 py-3">
          <section id="help-split" className="scroll-mt-2 border-b pb-3">
            <H2>批量合并（直接合并 / 分件合并）</H2>
            <P>
              操作顺序与云鼎兰台一致：<b>选原图像存储文件夹 → 选输出根目录 → 看合并清单 → 预览 → 开始</b>。
              工具条上切换「直接合并 / 分件合并」两种模式，右侧依次是 预览 / 开始 / 停止 / 结束 / 导出清单 / 导出日志。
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
                <b>跳过合并文件</b>：目标已存在就跳过（不重复 OCR，二次跑很快）；<b>合并覆盖</b>则直接覆盖。两个都不勾时自动加 <Code>_2</Code> 后缀。
              </li>
              <li>
                <b>生成元数据</b>：每个输出目录额外产一份 <Code>_元数据.xlsx</Code>（文件名 / 页数 / 起始页 / 结束页）。
              </li>
            </UL>

            <P className="mt-2 font-medium">分件合并的专属选项</P>
            <UL>
              <li>
                <b>Excel 分件表</b>：桌面窗口里用「选择」直接选 xlsx 路径；浏览器模式用「导入分件表」把行读进来。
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
                单值 <Code>4</Code> 表示该件的<b>起始页</b>，终止页 = 同表下一条的起始页 − 1。
              </li>
              <li>
                区间 <Code>4-10</Code> 表示显式起止页（含 4 与 10，共 7 页），不再受下一条影响。
              </li>
              <li>
                页号按<b>卷内页码</b>填写（每卷从 1 起算，档案卷内目录就是这样编号的）：某卷末条写单值时，
                该卷页数由「总页数 − 其它已知卷」推出；各卷按表内顺序在扫描页流中首尾相接。
              </li>
              <li>
                若整张表页号是<b>连续递增</b>（不按卷重排），软件会自动按「全局页号」理解：末条终止页 = 页流总页数。
                两种模式自动判定，无需手动切换。
              </li>
              <li>重叠、空洞、超页都会在状态列与顶部汇总里标出。</li>
            </UL>

            <P className="mt-2 font-medium">档号命名与输出结构</P>
            <P>
              默认命名模板 <Code>{'{file_no}_{title}'}</Code>，渲染后做文件名安全化（<Code>\ / : * ? &quot; &lt; &gt; |</Code>{' '}
              替换为 <Code>_</Code>），再去掉空字段与多余下划线。
            </P>
            <pre className="bg-muted/60 text-foreground/90 mb-2 overflow-auto rounded-[3px] border px-2 py-1.5 font-mono text-[11px] leading-[1.6]">
{`out/
  <volume_no>/<file_no>_<title>.pdf     每件一份双层 PDF
  <volume_no>/<volume_no>_案卷.pdf      勾选「每卷合并」时产出（带每件书签）
  _卷内目录.xlsx                        勾选「导出目录」时产出
  _分件清单.xlsx                        输出清单（始终产出）
  _元数据.xlsx                          勾选「生成元数据」时每个输出目录一份`}
            </pre>
            <P>
              布局选「平铺」时，所有件的 PDF 直接落在 <Code>out/</Code> 根目录；选「按案卷」时按案卷级档号建子目录。
            </P>
          </section>

          <section id="help-convert" className="scroll-mt-2 border-b py-3">
            <H2>通用转换</H2>
            <P>
              与「批量合并」同一套操作流：先填路径行（原图像存储文件夹 / 输出根目录），再在选项行选方向与格式，
              中间是待转换清单（直接显示每份产物的落盘位置），右侧是预览 / 开始转换 / 停止 / 结束 / 导出清单 / 导出日志。
            </P>
            <UL>
              <li>
                <b>图像 → PDF</b>：方向选它以后，选项行多出「输出格式」——<b>双层PDF（可搜索）</b> 做 OCR；
                <b>普通PDF（仅图像）</b> 跳过 OCR，速度快很多，但没有文本层、不能搜索。勾选「合并为一个 PDF」时整批合成一份，
                文件名取源文件夹名。
              </li>
              <li>
                <b>PDF → PNG / JPG / TIFF</b>：按页渲染成图片。PNG/JPG 单页直接是 <Code>原名.png</Code>；
                多页源默认<b>逐页落盘到输出文件夹</b>（<Code>原名_p001.png</Code>、<Code>_p002.png</Code>…），
                勾选「压缩成 ZIP」才打包成 <Code>原名.png.zip</Code>。TIFF 始终合成一个多页文件。
              </li>
              <li>
                <b>TIFF ↔ PNG</b>：多页 TIFF 拆分，或把多张 PNG 合成一个 TIFF。
              </li>
            </UL>
            <P>
              落盘规则：<b>保持源目录结构 + 原文件名，只换扩展名</b>。例如
              <Code>扫描A\项目01\001-002-0001\p01.png</Code> → <Code>输出\项目01\001-002-0001\p01.tiff</Code>；
              取消「保持文件夹结构」才会把全部产物平铺到输出根（同名自动加 <Code>_2</Code>，不会互相覆盖）。
            </P>
            <P>
              DPI 建议 300（扫描件识别更准），JPEG 质量 50–95 只作用于彩色/灰度页，黑白页自动走无损压缩。文件类型会自动推荐方向
              （有 PDF 就推荐 PDF → PNG，否则推荐图像 → PDF），手动选过之后不再覆盖。
            </P>
            <P>
              「预览」不写盘、不做 OCR，只算出会产出哪些文件、是否命中已存在；勾「跳过已存在」时二次运行会整批跳过（状态=跳过），
              勾「覆盖」则优先生成新文件。添加文件支持点「选择文件」「选择文件夹」，也支持把文件/文件夹拖到窗口任意位置。
            </P>
          </section>

          <section id="help-tasks" className="scroll-mt-2 border-b py-3">
            <H2>任务与结果</H2>
            <P>任务队列是密集表格：类型、状态、进度、页数、文件·输出、耗时分布、操作。</P>
            <UL>
              <li>工具条筛选 chips（全部 / 进行中 / 已结束，带计数），右侧搜索框按任务 id 或文件名过滤。</li>
              <li>进度列为细进度条 + 已完成/总页数；状态徽标：完成、进行中、失败、排队/取消。</li>
              <li>耗时分布把各阶段耗时聚合为短文本，例如「OCR 12.3s · 解码 1.1s」。</li>
              <li>操作列：取消、预览、打开文件夹、打包下载、从列表移除；双击任务行进入结果页。</li>
              <li>
                历史默认只显示最近 20 条已结束任务，底部「展开全部历史」可展开。清理已结束默认只动列表、不删文件；勾选「同时删除输出文件」才会连带删除输出目录与上传临时件。
              </li>
            </UL>
            <P>
              结果页左侧是文件树（批次 → 案卷 → 文件），右侧是 PDF 分页预览与文本层框：绿框表示识别可靠，红框建议人工复核。
            </P>
          </section>

          <section id="help-faq" className="scroll-mt-2 pt-3">
            <H2>常见问题</H2>

            <P className="font-medium">识别慢怎么办？</P>
            <P>
              单页耗时主要在 OCR，队列里 OCR 是串行执行的（保护引擎），文件多时会排队。想快就降低 DPI（如 200）；想准就保持 300
              以上。状态栏能看到吞吐（页/秒）与 CPU 占用，曲线高说明正在满负荷工作，属正常现象。
            </P>

            <P className="mt-2 font-medium">页数对不上？</P>
            <UL>
              <li>页流顺序 = 上传列表的顺序（可用上移/下移调整），先确认列表顺序与纸档案一致。</li>
              <li>PDF 的页码从 1 开始；多页 TIFF 每页各算一页；页流总页数取各文件页数之和。</li>
              <li>看顶部汇总：覆盖页数少于总页数说明有空洞，多于总页数说明有重叠，按提示改页号即可。</li>
            </UL>

            <P className="mt-2 font-medium">档号重复？</P>
            <P>
              同一个文件级档号在一张分件表里只能出现一次，重复行会标出「档号重复」。按案卷布局时同名输出会互相覆盖，先改档号再执行；
              平铺布局虽然不会覆盖，但归档时同样会混淆。
            </P>

            <P className="mt-2 font-medium">输出文件为什么很小？</P>
            <P>黑白扫描页自动用无损压缩（CCITT G4 / PNG），灰彩页才用 JPEG，所以体积小但字仍然清晰。</P>
          </section>
        </article>
      </div>
    </div>
  )
}
