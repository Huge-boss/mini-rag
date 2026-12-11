// 替代浏览器自带的 prompt() / confirm():那两个会在浏览器顶部弹出,离操作的按钮很远。
// 这里的做法:在被点击的按钮旁边弹出一个小浮层(DialogHost.vue 负责画),用法和 prompt/confirm 一样,返回 Promise。
//
//   const name = await askText(event.currentTarget, '新文件夹名称')   // 取消 → null
//   if (await askConfirm(event.currentTarget, '确定删除?')) ...        // 取消 → false
import { reactive } from 'vue'

export const dialog = reactive({ open: false, kind: '', message: '', value: '', x: 0, y: 0, resolve: null })

const W = 300 // 浮层宽度
const H = 170 // 浮层大致高度(用来判断是向下还是向上弹出)

function place(anchor) {
  const r = anchor?.getBoundingClientRect?.()
  if (!r) return { x: window.innerWidth / 2 - W / 2, y: window.innerHeight / 3 } // 没有锚点就居中偏上
  const x = Math.min(Math.max(r.left, 8), window.innerWidth - W - 8)
  const below = r.bottom + 6
  const y = below + H > window.innerHeight ? Math.max(r.top - H - 6, 8) : below // 下面放不下就向上弹
  return { x, y }
}

function open(kind, anchor, message, value) {
  dialog.resolve?.(kind === 'text' ? null : false) // 已有的浮层先当作取消
  return new Promise((resolve) => Object.assign(dialog, { open: true, kind, message, value, resolve, ...place(anchor) }))
}

export const askText = (anchor, message, value = '') => open('text', anchor, message, value)
export const askConfirm = (anchor, message) => open('confirm', anchor, message, '')

export function closeDialog(result) {
  const resolve = dialog.resolve
  dialog.open = false
  dialog.resolve = null
  resolve?.(result)
}
