<script setup>
// 整个应用的外壳:没登录显示登录页;登录后 = 顶栏(选知识库 + 切标签) + 当前标签的内容。
import { onMounted } from 'vue'
import { api } from './api'
import { store, boot, loadKbs, notify } from './store'
import LoginView from './components/LoginView.vue'
import ChatPanel from './components/ChatPanel.vue'
import FilesPanel from './components/FilesPanel.vue'
import MemoryPanel from './components/MemoryPanel.vue'
import OpsPanel from './components/OpsPanel.vue'
import PdfReader from './components/PdfReader.vue'
import DialogHost from './components/DialogHost.vue'
import { askText, askConfirm } from './dialog'

const tabs = [['chat', '对话'], ['files', '文档'], ['memory', '记忆与项目'], ['ops', '运维']]

onMounted(boot)

async function createKb(e) {
  const name = await askText(e.currentTarget, '新知识库名称')
  if (!name) return
  try {
    const kb = await api('/knowledge-bases', { method: 'POST', json: { name } })
    await loadKbs()
    store.kbId = kb.id
  } catch (e) { notify(e.message) }
}

async function deleteKb(e) {
  const kb = store.kbs.find((k) => k.id === store.kbId)
  if (!kb || !(await askConfirm(e.currentTarget, `删除知识库「${kb.name}」及其全部文档、会话?不可恢复。`))) return
  try {
    await api(`/knowledge-bases/${kb.id}`, { method: 'DELETE' })
    await loadKbs()
  } catch (e) { notify(e.message) }
}

async function logout() {
  await api('/auth/logout', { method: 'POST' })
  store.user = null
}
</script>

<template>
  <div v-if="!store.ready" class="center muted">加载中…</div>
  <LoginView v-else-if="!store.user" />
  <div v-else class="shell">
    <header class="topbar">
      <strong class="brand">mini-rag</strong>
      <select v-model="store.kbId" title="当前知识库">
        <option v-for="k in store.kbs" :key="k.id" :value="k.id">{{ k.name }}({{ k.document_count }})</option>
      </select>
      <button class="ghost" @click="createKb">+ 新建</button>
      <button v-if="store.kbId" class="ghost danger" @click="deleteKb">删除</button>
      <nav class="tabs">
        <button v-for="[key, label] in tabs" :key="key" :class="{ active: store.tab === key }"
                @click="store.tab = key">{{ label }}</button>
      </nav>
      <span class="spacer" />
      <span class="muted">{{ store.user.email }}</span>
      <button class="ghost" @click="logout">退出</button>
    </header>

    <main class="content">
      <div class="panel">
        <div v-if="!store.kbId && store.tab !== 'memory' && store.tab !== 'ops'" class="center muted">
          还没有知识库,点上方「+ 新建」开始。
        </div>
        <template v-else>
          <!-- v-show 而不是 v-if:切换标签时保留对话进度,不丢失正在流式输出的内容 -->
          <ChatPanel v-show="store.tab === 'chat'" />
          <FilesPanel v-if="store.tab === 'files'" />
          <MemoryPanel v-if="store.tab === 'memory'" />
          <OpsPanel v-if="store.tab === 'ops'" />
        </template>
      </div>
      <!-- 右侧停靠的 PDF 阅读器(对话 | PDF 分栏) -->
      <PdfReader v-if="store.reader" />
    </main>
    <DialogHost />
    <div v-if="store.toast" class="toast">{{ store.toast }}</div>
  </div>
</template>
