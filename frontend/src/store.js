// 全局状态:只放"多个组件都要看"的东西。组件自己的状态留在组件里。
import { reactive, watch } from 'vue'
import { api } from './api'

const KB_KEY = 'mini-rag-kb'

export const store = reactive({
  ready: false,   // 启动时的登录检查是否完成
  user: null,
  kbs: [],
  kbId: null,     // 当前选中的知识库
  projects: [],
  tab: 'chat',    // chat | files | memory | ops
  reader: null,   // 正在阅读的 PDF: {docId, title, page}
  toast: '',
})

export async function boot() {
  try {
    store.user = await api('/users/me')
  } catch {
    store.user = null
  }
  store.ready = true
  if (store.user) await Promise.all([loadKbs(), loadProjects()])
}

export async function loadKbs() {
  store.kbs = await api('/knowledge-bases')
  // 第一次进入时恢复上次选的知识库(刷新后不会跳回第一个)
  if (!store.kbId) store.kbId = localStorage.getItem(KB_KEY)
  if (!store.kbs.some((k) => k.id === store.kbId)) store.kbId = store.kbs[0]?.id || null
  if (store.kbId) localStorage.setItem(KB_KEY, store.kbId)
}

watch(() => store.kbId, (id) => id && localStorage.setItem(KB_KEY, id)) // 下拉框/新建/删除切换后都会记住

export async function loadProjects() {
  store.projects = await api('/projects')
}

export function openReader(docId, title, page = 1) {
  store.reader = { docId, title, page, nonce: Date.now() } // nonce:同一页重复点击也能刷新
}

export function notify(msg) {
  store.toast = msg
  setTimeout(() => store.toast === msg && (store.toast = ''), 3500)
}
