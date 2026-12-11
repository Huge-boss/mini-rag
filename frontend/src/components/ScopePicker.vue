<script setup>
// 提问范围:整个知识库 / 某个文件夹 / 某个文档。
// 会话一旦创建就锁定(后端约定,续聊不能换范围)——锁定时显示当前范围 +「新对话」入口,不再是灰掉的死下拉框。
import { ref, computed, watch, onMounted } from 'vue'
import { api } from '../api'
import { store } from '../store'

const model = defineModel() // 'kb' | 'folder:ID' | 'file:ID'
const props = defineProps({ locked: Boolean })
const emit = defineEmits(['new-chat'])

const folders = ref([])
const docs = ref([])

async function load() {
  if (!store.kbId) return
  const [fl, dl] = await Promise.all([
    api(`/knowledge-bases/${store.kbId}/folders`),
    api(`/knowledge-bases/${store.kbId}/documents`),
  ])
  folders.value = fl.items || fl
  docs.value = dl
}
watch(() => store.kbId, load)
watch(() => store.tab, (t) => t === 'chat' && load())
onMounted(load)

const label = computed(() => {
  const v = model.value || 'kb'
  if (v === 'kb') return '整个知识库'
  if (v.startsWith('folder:')) {
    const id = v.slice(7)
    return folders.value.find((f) => f.id === id)?.name || '文件夹'
  }
  if (v.startsWith('file:')) {
    const id = v.slice(5)
    const t = docs.value.find((d) => d.id === id)?.title || '文档'
    return t.length > 14 ? t.slice(0, 14) + '…' : t
  }
  return '范围'
})
</script>

<template>
  <!-- 已锁定:显示只读胶囊;点一下开新对话才能换范围 -->
  <button v-if="locked" type="button" class="pill locked" :title="`当前范围「${label}」已锁定,点此开新对话以更换`"
          @click="emit('new-chat')">
    🔒 {{ label }}
  </button>
  <select v-else v-model="model" class="pill" title="提问范围:整库 / 文件夹 / 单个文档">
    <option value="kb">整个知识库</option>
    <optgroup v-if="folders.length" label="文件夹">
      <option v-for="f in folders" :key="f.id" :value="`folder:${f.id}`">{{ f.path }}</option>
    </optgroup>
    <optgroup v-if="docs.length" label="单个文档">
      <option v-for="d in docs" :key="d.id" :value="`file:${d.id}`">{{ d.title }}</option>
    </optgroup>
  </select>
</template>
