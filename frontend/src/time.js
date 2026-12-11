// 后端存的是 UTC 时间,但 SQLite 取出来不带时区标记(如 "2026-12-10T10:00:00"),
// 直接 new Date() 会被当成本地时间,差 8 小时。所以没有时区标记时补上 Z。
export function parseTime(s) {
  return new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(s) ? s : s + 'Z')
}

// 侧栏用的简短相对时间:刚刚 / 5分钟 / 3小时 / 9天 / 11-02
export function timeAgo(s) {
  const sec = (Date.now() - parseTime(s).getTime()) / 1000
  if (sec < 60) return '刚刚'
  if (sec < 3600) return `${Math.floor(sec / 60)}分钟`
  if (sec < 86400) return `${Math.floor(sec / 3600)}小时`
  if (sec < 86400 * 30) return `${Math.floor(sec / 86400)}天`
  const d = parseTime(s)
  return `${d.getMonth() + 1}-${d.getDate()}`
}

export const fullTime = (s) => parseTime(s).toLocaleString()
