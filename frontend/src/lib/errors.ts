/**
 * 错误提示统一出口：把常见的英文异常 / 网络异常换成档案用户能操作的中文。
 *
 * 后端错误（``{"detail": "..."}``）已经是中文四要素提示，这里只兜底两类：
 * 1. 连不上本地服务（窗口关了 / 正在重启 / 端口被占）；
 * 2. 浏览器 fetch 抛出的英文原文（Failed to fetch、Internal Server Error 等）。
 */
const NETWORK_PATTERNS = [
  /failed to fetch/i,
  /networkerror/i,
  /network request failed/i,
  /load failed/i,
  /fetch failed/i,
  /err_connection/i,
  /econnrefused/i,
]

const HAS_ZH = /[\u4e00-\u9fff]/
const ENDS = /[。！？]$/

/** 补一个中文句号：错误提示统一以句号收尾（已经有的不动） */
export function withStop(text: string): string {
  const body = text.trim()
  if (!body || ENDS.test(body)) return body
  return body + '。'
}

/** Error / 字符串 / 其它 → 一行可读中文（空值也给兜底建议） */
export function friendlyError(e: unknown): string {
  const raw = e instanceof Error ? e.message : e === undefined || e === null ? '' : String(e)
  const text = raw.trim()
  if (!text) {
    return '操作没有完成：请重试；反复失败时请在任务队列导出日志并发给技术支持。'
  }
  if (NETWORK_PATTERNS.some((re) => re.test(text))) {
    return '连不上本地服务（软件可能已退出或正在重启）：本次操作没有完成。请重新打开 OV 双层 PDF 转换器；窗口开着时请等几秒再试。'
  }
  if (/internal server error/i.test(text)) {
    return '程序内部处理失败：本次操作没有完成。请重试；若反复出现，请在任务队列导出日志并发给技术支持。'
  }
  // 后端 detail 已经是中文四要素文案：原样透出，不再包「请求被拒绝」等外壳。
  if (HAS_ZH.test(text)) return withStop(text)
  if (/^HTTP\s*5\d\d/i.test(text) || /^50\d\s/.test(text)) {
    return `服务器处理失败（${text}）：本次操作没有完成。请重试；反复出现请导出任务日志排查。`
  }
  if (/^HTTP\s*4\d\d/i.test(text) || /^40\d\s/.test(text)) {
    return `请求被拒绝（${text}）：本次操作没有完成。请检查填写内容后重试。`
  }
  return withStop(text)
}

/**
 * 统一的操作失败 toast：``{对象}：{操作}没有完成。{原因与下一步}``。
 *
 * 后端文案已经带对象（任务不存在、分件表校验未通过…）时不再重复包一层「失败：」，
 * 直接用 ``friendlyError`` 透出即可。
 */
export function stepFailed(subject: string, action: string, e: unknown): string {
  return withStop(`${subject}：${action}没有完成`) + friendlyError(e)
}
