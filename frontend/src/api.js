// 和后端说话的全部代码:普通请求 api(),流式问答 streamChat()。
const BASE = '/api/v1'

export class ApiError extends Error {
  constructor(status, body) {
    super(body?.message || `请求失败 (${status})`)
    this.status = status
    this.code = body?.error_code // 后端统一错误格式 {error_code, message, details}
    this.details = body?.details
  }
}

// json: 发 JSON;form: 发 FormData(上传文件用)
export async function api(path, { method = 'GET', json, form } = {}) {
  const res = await fetch(BASE + path, {
    method,
    credentials: 'include', // 带上登录 cookie
    headers: json ? { 'Content-Type': 'application/json' } : undefined,
    body: json ? JSON.stringify(json) : form,
  })
  if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => null))
  return res.json()
}

// SSE:后端每个事件是 "data: {json}\n\n"。逐块读、按空行切开、解析后交给 onEvent。
export async function streamChat(payload, onEvent, signal) {
  const res = await fetch(BASE + '/chat/stream', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
  if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => null))

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let i
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, i)
      buf = buf.slice(i + 2)
      if (frame.startsWith('data: ')) onEvent(JSON.parse(frame.slice(6)))
    }
  }
}

// 取 PDF 原始字节,交给 pdf.js 自己画。不用浏览器自带的 PDF 查看器:
// IDM 之类的下载工具会把"PDF 类型的页面/iframe 请求"当成下载拦走,连 blob: 地址也可能被它截胡。
export async function pdfBytes(docId) {
  const res = await fetch(`${BASE}/documents/${docId}/file?raw=true`, { credentials: 'include' })
  if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => null))
  return res.arrayBuffer()
}
export const thumbUrl = (docId) => `${BASE}/documents/${docId}/thumbnail`
