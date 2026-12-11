<script setup>
// 记忆与项目:
// - 记忆 = 跨会话记住的用户偏好/事实,每次回答前注入 prompt(也会在对话结束后由 LLM 自动提取)
// - 项目 = 把会话归类;项目级记忆只在该项目的会话里生效
import { ref, onMounted } from 'vue'
import { api } from '../api'
import { store, notify, loadProjects } from '../store'
import { askText, askConfirm } from '../dialog'

const memories = ref([])
const text = ref('')
const scopeProject = ref('') // '' = 用户级记忆

const load = async () => { memories.value = await api('/memories') }
onMounted(load)

async function addMemory() {
  if (!text.value.trim()) return
  try {
    await api('/memories', { method: 'POST', json: { content: text.value, project_id: scopeProject.value || null } })
    text.value = ''
    load()
  } catch (e) { notify(e.message) }
}
async function removeMemory(m) {
  await api(`/memories/${m.id}`, { method: 'DELETE' })
  load()
}

async function addProject(e) {
  const name = await askText(e.currentTarget, '项目名称')
  if (!name) return
  try {
    await api('/projects', { method: 'POST', json: { name } })
    loadProjects()
  } catch (e) { notify(e.message) }
}
async function removeProject(p, e) {
  if (!(await askConfirm(e.currentTarget, `删除项目「${p.name}」?其下会话保留,项目记忆会被删除。`))) return
  await api(`/projects/${p.id}`, { method: 'DELETE' })
  await Promise.all([loadProjects(), load()])
}
const projectName = (id) => store.projects.find((p) => p.id === id)?.name
</script>

<template>
  <div class="two-col">
    <section class="card">
      <h3>项目</h3>
      <ul class="plain-list">
        <li v-for="p in store.projects" :key="p.id">
          <span class="grow">{{ p.name }}</span>
          <button class="ghost danger" @click="removeProject(p, $event)">删除</button>
        </li>
      </ul>
      <p v-if="!store.projects.length" class="muted">还没有项目</p>
      <button @click="addProject($event)">+ 新建项目</button>
    </section>

    <section class="card">
      <h3>长期记忆</h3>
      <div class="row">
        <input v-model="text" class="grow" placeholder="例如:我偏好简洁的回答" @keyup.enter="addMemory" />
        <select v-model="scopeProject">
          <option value="">用户级</option>
          <option v-for="p in store.projects" :key="p.id" :value="p.id">项目:{{ p.name }}</option>
        </select>
        <button class="primary" @click="addMemory">添加</button>
      </div>
      <ul class="plain-list">
        <li v-for="m in memories" :key="m.id">
          <span class="chip">{{ m.project_id ? projectName(m.project_id) || '项目' : '用户级' }}</span>
          <span class="grow">{{ m.content }}</span>
          <button class="ghost danger" @click="removeMemory(m)">删除</button>
        </li>
      </ul>
      <p v-if="!memories.length" class="muted">暂无记忆。聊天后系统也会自动提取。</p>
    </section>
  </div>
</template>
