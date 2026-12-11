<script setup>
import { api, thumbUrl } from '../api'
import { openReader, notify } from '../store'
import { askText, askConfirm } from '../dialog'

const props = defineProps({ doc: Object, folders: Array })
const emit = defineEmits(['changed'])

const statusText = { draft: '等待索引', indexing: '处理中', ready: '已就绪', failed: '失败' }

async function run(fn) {
  try { await fn(); emit('changed') } catch (e) { notify(e.message) }
}
const patch = (json) => run(() => api(`/documents/${props.doc.id}`, { method: 'PATCH', json }))

async function rename(e) {
  const title = await askText(e.currentTarget, '新文件名(不含 .pdf)', props.doc.title)
  if (title && title !== props.doc.title) patch({ title })
}
async function remove(e) {
  if (await askConfirm(e.currentTarget, `删除「${props.doc.title}」?将自动重建索引。`)) {
    run(() => api(`/documents/${props.doc.id}`, { method: 'DELETE' }))
  }
}
</script>

<template>
  <div class="doc">
    <div class="thumb" @click="openReader(doc.id, doc.title)">
      <img v-if="doc.has_thumbnail" :src="thumbUrl(doc.id)" alt="" />
      <span v-else class="muted">PDF</span>
    </div>
    <div class="ellipsis" :title="doc.title">{{ doc.title }}</div>
    <span class="badge" :class="doc.status">{{ statusText[doc.status] || doc.status }}</span>
    <div class="row">
      <button class="ghost" @click="rename($event)">改名</button>
      <!-- 移动只改元数据,不会触发重建索引 -->
      <select :value="doc.folder_id || 'root'" @change="patch({ folder_id: $event.target.value })">
        <option value="root">根目录</option>
        <option v-for="f in folders" :key="f.id" :value="f.id">{{ f.path }}</option>
      </select>
      <button class="ghost danger" @click="remove($event)">删除</button>
    </div>
  </div>
</template>
