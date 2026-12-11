import { marked } from 'marked'
import DOMPurify from 'dompurify'

// 模型输出的 Markdown → 安全的 HTML(DOMPurify 去掉脚本等危险内容)
export const renderMarkdown = (text) => DOMPurify.sanitize(marked.parse(text || '', { breaks: true }))
