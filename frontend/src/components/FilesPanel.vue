<script setup>
// 文档页:左边文件夹,右边文档卡片。上传 → 后端异步建索引 → IndexBanner 轮询进度。
import { ref, watch, onMounted } from 'vue'
import { api } from '../api'
import { store, notify, loadKbs } from '../store'
import DocCard from './DocCard.vue'
import IndexBanner from './IndexBanner.vue'
import { askText, askConfirm } from '../dialog'

const folders = ref([])
const docs = ref([])
const folderId = ref('root') // all | root | 文件夹 id
const q = ref('')
const conflict = ref(null)   // 同名冲突时弹窗: {name, resolve}
const fileInput = ref(null)

async function load() {
  const kb = store.kbId
  const qs = new URLSearchParams()
  if (folderId.value !== 'all') qs.set('folder_id', folderId.value)
  if (q.value) qs.set('q', q.value)
  folders.value = await api(`/knowledge-bases/${kb}/folders`)
  docs.value = await api(`/knowledge-bases/${kb}/documents?${qs}`)
  loadKbs() // 顶栏的文档数跟着更新
}
watch([() => store.kbId, folderId], load)
onMounted(load)

// ── 文件夹 ──
const realFolder = () => (folderId.value === 'all' || folderId.value === 'root' ? null : folderId.value)

async function folderAction(kind, e) {
  const anchor = e.currentTarget // 浮层弹在被点的按钮旁边(await 之后 currentTarget 会失效,所以先取出来)
  const f = folders.value.find((x) => x.id === folderId.value)
  try {
    if (kind === 'create') {
      const name = await askText(anchor, '新文件夹名称' + (f ? `(建在 ${f.path} 下)` : ''))
      if (name) await api(`/knowledge-bases/${store.kbId}/folders`, { method: 'POST', json: { name, parent_id: realFolder() } })
    } else if (kind === 'rename' && f) {
      const name = await askText(anchor, '新名称', f.name)
      if (name) await api(`/knowledge-bases/${store.kbId}/folders/${f.id}`, { method: 'PATCH', json: { name } })
    } else if (kind === 'delete' && f && (await askConfirm(anchor, `删除文件夹「${f.path}」?(必须为空)`))) {
      await api(`/knowledge-bases/${store.kbId}/folders/${f.id}`, { method: 'DELETE' })
      folderId.value = 'root'
    }
    load()
  } catch (e) { notify(e.message) }
}

// ── 上传:逐个文件上传;遇到同名(409)就问用户 替换 / 自动改名 / 跳过 ──
const askConflict = (name) => new Promise((resolve) => (conflict.value = { name, resolve }))
const answer = (choice) => { conflict.value.resolve(choice); conflict.value = null }

async function upload(files) {
  for (const file of files) {
    let mode = 'create', replaceId = null
    for (;;) {
      const form = new FormData()
      form.append('files', file)
      form.append('on_conflict', mode)
      if (realFolder()) form.append('folder_id', realFolder())
      if (replaceId) form.append('replace_document_id', replaceId)
      try {
        await api(`/knowledge-bases/${store.kbId}/documents`, { method: 'POST', form })
        break
      } catch (e) {
        if (e.code !== 'NAME_CONFLICT') { notify(`${file.name}:${e.message}`); break }
        const choice = await askConflict(file.name)
        if (choice === 'skip') break
        mode = choice
        replaceId = e.details?.existing_document_id
      }
    }
  }
  fileInput.value.value = ''
  load()
}
</script>

<template>
  <div class="files">
    <aside class="folders">
      <ul>
        <li :class="{ active: folderId === 'all' }" @click="folderId = 'all'">全部文档</li>
        <li :class="{ active: folderId === 'root' }" @click="folderId = 'root'">根目录</li>
        <li v-for="f in folders" :key="f.id" :class="{ active: folderId === f.id }" @click="folderId = f.id">
          {{ f.path }}
        </li>
      </ul>
      <div class="row">
        <button class="ghost" @click="folderAction('create', $event)">新建</button>
        <button class="ghost" :disabled="!realFolder()" @click="folderAction('rename', $event)">改名</button>
        <button class="ghost danger" :disabled="!realFolder()" @click="folderAction('delete', $event)">删除</button>
      </div>
    </aside>

    <section class="docs">
      <IndexBanner :kb-id="store.kbId" @refresh="load" />
      <div class="row">
        <button class="primary" @click="fileInput.click()">上传 PDF</button>
        <input ref="fileInput" type="file" accept=".pdf" multiple hidden @change="upload([...$event.target.files])" />
        <input v-model="q" class="grow" placeholder="按文件名搜索" @keyup.enter="load" />
      </div>
      <div class="grid">
        <DocCard v-for="d in docs" :key="d.id" :doc="d" :folders="folders" @changed="load" />
      </div>
      <p v-if="!docs.length" class="muted center">这里还没有文档。</p>
    </section>

    <div v-if="conflict" class="modal">
      <div class="card">
        <p>当前位置已有同名文档「{{ conflict.name }}」,怎么处理?</p>
        <div class="row">
          <button class="primary" @click="answer('replace')">替换原文档</button>
          <button @click="answer('auto_rename')">保留两份(自动改名)</button>
          <button class="ghost" @click="answer('skip')">跳过</button>
        </div>
      </div>
    </div>
  </div>
</template>
