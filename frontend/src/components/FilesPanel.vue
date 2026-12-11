<script setup>
// 文档页:左侧文件夹树(参考图3:层级缩进 + 数量 + ··· 菜单),右侧文档卡片。
// 「根目录」是虚拟节点(folder_id=null 的文档),不可改名/删除;真实文件夹挂在它下面。
import { ref, computed, watch, onMounted } from 'vue'
import { api } from '../api'
import { store, notify, loadKbs } from '../store'
import DocCard from './DocCard.vue'
import IndexBanner from './IndexBanner.vue'
import { askText, askConfirm } from '../dialog'

const folders = ref([])
const rootCount = ref(0)
const totalCount = ref(0)
const docs = ref([])
const folderId = ref('root') // all | root | 文件夹 id
const q = ref('')
const conflict = ref(null)
const fileInput = ref(null)
const menu = ref(null) // { id, x, y } 当前打开的 ··· 菜单

async function load() {
  const kb = store.kbId
  const qs = new URLSearchParams()
  if (folderId.value !== 'all') qs.set('folder_id', folderId.value)
  if (q.value) qs.set('q', q.value)
  const [fl, dl] = await Promise.all([
    api(`/knowledge-bases/${kb}/folders`),
    api(`/knowledge-bases/${kb}/documents?${qs}`),
  ])
  folders.value = fl.items || fl // 兼容旧接口(数组)
  rootCount.value = fl.root_count ?? 0
  totalCount.value = fl.total_count ?? 0
  docs.value = dl
  loadKbs()
}
watch([() => store.kbId, folderId], load)
onMounted(load)

const realFolder = () => (folderId.value === 'all' || folderId.value === 'root' ? null : folderId.value)

// 按 parent_id 拼成可渲染的树行(根目录下的一级文件夹缩进 1 级,子文件夹再缩进)
const treeRows = computed(() => {
  const byParent = new Map()
  for (const f of folders.value) {
    const k = f.parent_id || 'root'
    if (!byParent.has(k)) byParent.set(k, [])
    byParent.get(k).push(f)
  }
  const rows = []
  const walk = (parentKey, depth) => {
    for (const f of byParent.get(parentKey) || []) {
      rows.push({ ...f, depth })
      walk(f.id, depth + 1)
    }
  }
  walk('root', 1)
  return rows
})

const currentTitle = computed(() => {
  if (folderId.value === 'all') return '全部文档'
  if (folderId.value === 'root') return '根目录'
  return folders.value.find((f) => f.id === folderId.value)?.name || '文档'
})

function openMenu(e, id) {
  e.stopPropagation()
  const r = e.currentTarget.getBoundingClientRect()
  menu.value = { id, x: r.right - 160, y: r.bottom + 4 }
}
function closeMenu() { menu.value = null }

async function createFolder(parentId, e) {
  closeMenu()
  const anchor = e?.currentTarget || e?.target
  const parent = folders.value.find((x) => x.id === parentId)
  const name = await askText(anchor, '新文件夹名称' + (parent ? `(建在 ${parent.name} 下)` : '(建在根目录下)'))
  if (!name) return
  try {
    await api(`/knowledge-bases/${store.kbId}/folders`, {
      method: 'POST', json: { name, parent_id: parentId || null },
    })
    load()
  } catch (err) { notify(err.message) }
}

async function renameFolder(id, e) {
  closeMenu()
  const f = folders.value.find((x) => x.id === id)
  if (!f) return
  const name = await askText(e?.target, '新名称', f.name)
  if (!name || name === f.name) return
  try {
    await api(`/knowledge-bases/${store.kbId}/folders/${id}`, { method: 'PATCH', json: { name } })
    load()
  } catch (err) { notify(err.message) }
}

async function deleteFolder(id, e) {
  closeMenu()
  const f = folders.value.find((x) => x.id === id)
  if (!f) return
  if (!(await askConfirm(e?.target, `删除文件夹「${f.path}」?(必须为空)`))) return
  try {
    await api(`/knowledge-bases/${store.kbId}/folders/${id}`, { method: 'DELETE' })
    if (folderId.value === id) folderId.value = 'root'
    load()
  } catch (err) { notify(err.message) }
}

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
  <div class="files" @click="closeMenu">
    <aside class="folders">
      <div class="sec-head">
        <span>文件夹</span>
        <button class="ghost" title="在根目录新建文件夹" @click.stop="createFolder(null, $event)">+</button>
      </div>
      <ul>
        <li :class="{ active: folderId === 'all' }" @click="folderId = 'all'">
          <span class="ellipsis grow">全部文档</span>
          <span class="count">{{ totalCount }}</span>
        </li>
        <!-- 根目录:虚拟节点,不可改名/删除;真实文件夹缩进挂在它下面 -->
        <li :class="{ active: folderId === 'root' }" @click="folderId = 'root'">
          <span class="ellipsis grow">根目录</span>
          <span class="count">{{ rootCount }}</span>
        </li>
        <li v-for="f in treeRows" :key="f.id" class="child" :class="{ active: folderId === f.id }"
            :style="{ paddingLeft: (12 + f.depth * 16) + 'px' }" @click="folderId = f.id">
          <span class="tree-mark" aria-hidden="true">└</span>
          <span class="ellipsis grow">{{ f.name }}</span>
          <span class="count">{{ f.doc_count }}</span>
          <button class="ghost more" title="更多" @click="openMenu($event, f.id)">···</button>
        </li>
      </ul>
    </aside>

    <section class="docs">
      <div class="docs-head">
        <div>
          <h2>{{ currentTitle }} <span class="muted">({{ docs.length }})</span></h2>
          <p class="muted crumb">{{ folderId === 'all' ? '知识库全部文档' : folderId === 'root' ? '未归入任何文件夹的文档' : folders.find(f => f.id === folderId)?.path }}</p>
        </div>
        <button class="primary" @click="fileInput.click()">+ 上传 PDF</button>
        <input ref="fileInput" type="file" accept=".pdf" multiple hidden @change="upload([...$event.target.files])" />
      </div>
      <IndexBanner :kb-id="store.kbId" @refresh="load" />
      <input v-model="q" class="search" placeholder="按文件名搜索…" @keyup.enter="load" />
      <div class="grid">
        <DocCard v-for="d in docs" :key="d.id" :doc="d" :folders="folders" @changed="load" />
      </div>
      <p v-if="!docs.length" class="muted center">这里还没有文档。</p>
    </section>

    <!-- 文件夹 ··· 菜单(锚定在按钮旁) -->
    <div v-if="menu" class="folder-menu" :style="{ left: menu.x + 'px', top: menu.y + 'px' }" @click.stop>
      <button @click="createFolder(menu.id, $event)">创建子文件夹</button>
      <button @click="renameFolder(menu.id, $event)">重命名</button>
      <button class="danger" @click="deleteFolder(menu.id, $event)">删除</button>
    </div>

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
