<script setup>
// 文档卡片(参考图4):大缩略图 + 标题 + 状态/所在文件夹标签;操作收进 ··· 菜单,不再挤一排按钮。
import { ref } from 'vue'
import { api, thumbUrl } from '../api'
import { openReader, notify } from '../store'
import { askText, askConfirm } from '../dialog'

const props = defineProps({ doc: Object, folders: Array })
const emit = defineEmits(['changed'])
const menu = ref(false)

const statusText = { draft: '等待索引', indexing: '处理中', ready: '已就绪', failed: '失败' }
const folderLabel = () => {
  if (!props.doc.folder_id) return '根目录'
  return props.folders.find((f) => f.id === props.doc.folder_id)?.name || '文件夹'
}

async function run(fn) {
  try { await fn(); emit('changed') } catch (e) { notify(e.message) }
}
const patch = (json) => run(() => api(`/documents/${props.doc.id}`, { method: 'PATCH', json }))

async function rename(e) {
  menu.value = false
  const title = await askText(e.currentTarget, '新文件名(不含 .pdf)', props.doc.title)
  if (title && title !== props.doc.title) patch({ title })
}
async function moveTo(folderId) {
  menu.value = false
  if ((props.doc.folder_id || 'root') === folderId) return
  patch({ folder_id: folderId })
}
async function remove(e) {
  menu.value = false
  if (await askConfirm(e.currentTarget, `删除「${props.doc.title}」?将自动重建索引。`)) {
    run(() => api(`/documents/${props.doc.id}`, { method: 'DELETE' }))
  }
}
</script>

<template>
  <div class="doc" @mouseleave="menu = false">
    <div class="thumb" @click="openReader(doc.id, doc.title)">
      <img v-if="doc.has_thumbnail" :src="thumbUrl(doc.id)" alt="" />
      <span v-else class="muted">PDF</span>
    </div>
    <div class="doc-body">
      <div class="ellipsis doc-title" :title="doc.title">{{ doc.title }}</div>
      <div class="doc-meta">
        <span class="badge" :class="doc.status">{{ statusText[doc.status] || doc.status }}</span>
        <span class="tag">{{ folderLabel() }}</span>
        <span class="spacer" />
        <button class="ghost more" title="更多" @click.stop="menu = !menu">···</button>
      </div>
    </div>
    <div v-if="menu" class="doc-menu" @click.stop>
      <button @click="rename($event)">重命名</button>
      <div class="menu-label">移动到</div>
      <button :class="{ on: !doc.folder_id }" @click="moveTo('root')">根目录</button>
      <button v-for="f in folders" :key="f.id" :class="{ on: doc.folder_id === f.id }"
              @click="moveTo(f.id)">{{ f.path }}</button>
      <button class="danger" @click="remove($event)">删除</button>
    </div>
  </div>
</template>
