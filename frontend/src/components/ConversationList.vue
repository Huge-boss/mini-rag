<script setup>
// 左侧会话栏(参考 Antigravity / Codex 的样式):
//   + 新对话
//   项目            [+]       ← 每个项目是一个"文件夹",可折叠;文件夹右侧的 + 表示在该项目里开新对话
//     ▾ 项目 A      [+]
//         会话标题 ......... 3小时
//   对话                      ← 没归属任何项目的会话,按最近更新排序
//     新对话(草稿,发出第一条消息后才真正保存)
//     会话标题 ............. 9天
import { ref, computed, watch, onMounted } from 'vue'
import { api } from '../api'
import { store, notify, loadProjects } from '../store'
import { askText, askConfirm } from '../dialog'
import { timeAgo, fullTime } from '../time'

const props = defineProps({ activeId: String, draft: Boolean })
const emit = defineEmits(['select', 'new'])

const items = ref([])
const folded = ref({}) // 项目 id → 是否折叠

async function refresh() {
  if (!store.kbId) return
  items.value = (await api(`/knowledge-bases/${store.kbId}/conversations?page_size=100`)).items
}

const projects = computed(() =>
  store.projects.map((p) => ({ ...p, convs: items.value.filter((c) => c.project_id === p.id) })))
const loose = computed(() =>
  items.value.filter((c) => !c.project_id || !store.projects.some((p) => p.id === c.project_id)))

async function addProject(e) {
  const name = await askText(e.currentTarget, '新项目名称')
  if (!name) return
  try {
    await api('/projects', { method: 'POST', json: { name } })
    loadProjects()
  } catch (err) { notify(err.message) }
}

async function remove(c, e) {
  if (!(await askConfirm(e.currentTarget, `删除会话「${c.title || '新对话'}」?`))) return
  try {
    await api(`/conversations/${c.id}`, { method: 'DELETE' })
    if (c.id === props.activeId) emit('new') // 删的是正在看的会话:回到空白新会话
    refresh()
  } catch (err) { notify(err.message) }
}

watch(() => store.kbId, refresh)
onMounted(refresh)
defineExpose({ refresh })
</script>

<template>
  <aside class="convs">
    <button class="new-chat" @click="emit('new')">+ 新对话</button>

    <div class="sec-head">
      <span>项目</span>
      <button class="ghost" title="新建项目" @click="addProject($event)">+</button>
    </div>
    <ul>
      <template v-for="p in projects" :key="p.id">
        <li class="folder" @click="folded[p.id] = !folded[p.id]">
          <svg class="ico" viewBox="0 0 16 16" width="14" height="14"><path d="M1.5 3.5h4l1.5 1.5h7.5v7.5h-13z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round" /></svg>
          <span class="ellipsis grow">{{ p.name }}</span>
          <button class="ghost add" title="在此项目中新对话" @click.stop="emit('new', p.id)">+</button>
        </li>
        <template v-if="!folded[p.id]">
          <li v-for="c in p.convs" :key="c.id" class="conv nested" :class="{ active: c.id === activeId }"
              :title="fullTime(c.updated_at)" @click="emit('select', c.id)">
            <span class="ellipsis grow">{{ c.title || '新对话' }}</span>
            <span class="time">{{ timeAgo(c.updated_at) }}</span>
            <button class="ghost del" title="删除" @click.stop="remove(c, $event)">×</button>
          </li>
          <li v-if="!p.convs.length" class="muted nested hint">暂无对话</li>
        </template>
      </template>
      <li v-if="!projects.length" class="muted hint">还没有项目,点右上 + 新建</li>
    </ul>

    <div class="sec-head"><span>对话</span></div>
    <ul class="grow">
      <li v-if="draft" class="conv active"><span class="ellipsis grow">新对话</span></li>
      <li v-for="c in loose" :key="c.id" class="conv" :class="{ active: c.id === activeId }"
          :title="fullTime(c.updated_at)" @click="emit('select', c.id)">
        <span class="ellipsis grow">{{ c.title || '新对话' }}</span>
        <span class="time">{{ timeAgo(c.updated_at) }}</span>
        <button class="ghost del" title="删除" @click.stop="remove(c, $event)">×</button>
      </li>
    </ul>
  </aside>
</template>
