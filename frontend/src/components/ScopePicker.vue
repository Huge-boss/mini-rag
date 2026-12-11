<script setup>
// 提问范围:整个知识库 / 某个文件夹 / 某个文档。会话一旦创建就锁定(locked)。
import { ref, watch, onMounted } from 'vue'
import { api } from '../api'
import { store } from '../store'

const model = defineModel() // 'kb' | 'folder:ID' | 'file:ID'
defineProps({ locked: Boolean })

const folders = ref([])
const docs = ref([])

async function load() {
  if (!store.kbId) return
  ;[folders.value, docs.value] = await Promise.all([
    api(`/knowledge-bases/${store.kbId}/folders`),
    api(`/knowledge-bases/${store.kbId}/documents`),
  ])
}
watch(() => store.kbId, load)
watch(() => store.tab, (t) => t === 'chat' && load()) // 从文档页切回来时刷新
onMounted(load)
</script>

<template>
  <select v-model="model" :disabled="locked" :title="locked ? '会话范围已锁定' : '提问范围'">
    <option value="kb">整个知识库</option>
    <optgroup v-if="folders.length" label="文件夹">
      <option v-for="f in folders" :key="f.id" :value="`folder:${f.id}`">{{ f.path }}</option>
    </optgroup>
    <optgroup v-if="docs.length" label="单个文档">
      <option v-for="d in docs" :key="d.id" :value="`file:${d.id}`">{{ d.title }}</option>
    </optgroup>
  </select>
</template>
