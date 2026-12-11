import { marked } from 'marked'
import DOMPurify from 'dompurify'

// 模型输出的 Markdown → 安全的 HTML(DOMPurify 去掉脚本等危险内容)。
// 传入 citations 时,正文里的 [1] / [1][3] / [1,3] 会变成"来源胶囊"(文件名 + 其余来源数),点击跳到 PDF 对应页。
export function renderMarkdown(text, citations) {
  const html = DOMPurify.sanitize(marked.parse(text || '', { breaks: true }))
  return citations?.length ? withCitePills(html, citations) : html
}

// 连续的 [n] 标记算一组:[1][3] 或 [1, 3] 或 [1] [3]
const GROUP = /\[\d{1,3}(?:\s*[,，]\s*\d{1,3})*\](?:\s*\[\d{1,3}(?:\s*[,，]\s*\d{1,3})*\])*/g

function withCitePills(html, citations) {
  const root = document.createElement('div')
  root.innerHTML = html
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  const nodes = []
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!n.parentElement.closest('pre, code, a')) nodes.push(n)
  }
  for (const node of nodes) {
    const text = node.nodeValue
    if (text.search(GROUP) < 0) continue // search 不受 g 标志的 lastIndex 影响(用 test 会让后面的 matchAll 漏掉开头)
    const frag = document.createDocumentFragment()
    let last = 0
    for (const m of text.matchAll(GROUP)) {
      // 只认真实存在的编号(1..citations.length),去重;一个都不认就保持原文
      const nums = [...new Set([...m[0].matchAll(/\d+/g)].map((x) => Number(x[0])))]
        .filter((n) => n >= 1 && n <= citations.length)
      if (!nums.length) continue
      frag.append(text.slice(last, m.index), pill(nums, citations))
      last = m.index + m[0].length
    }
    frag.append(text.slice(last))
    node.replaceWith(frag)
  }
  return root.innerHTML
}

function pill(nums, citations) {
  const el = document.createElement('span')
  el.className = 'cite'
  el.dataset.n = nums.join(',')
  const first = citations[nums[0] - 1]
  const name = first.source || '来源'
  el.textContent = name.length > 14 ? name.slice(0, 14) + '…' : name
  if (nums.length > 1) {
    const more = document.createElement('i')
    more.textContent = `+${nums.length - 1}`
    el.append(more)
  }
  el.title = nums.map((n) => `[${n}] ${citations[n - 1].source} · p${citations[n - 1].page_no}\n${citations[n - 1].snippet}`).join('\n\n')
  return el
}



