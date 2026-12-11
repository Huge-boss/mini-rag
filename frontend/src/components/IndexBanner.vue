<script setup>
// 索引状态条:每 2 秒问一次后端"最近的索引任务怎么样了"。
// 任务进行中、以及任务刚结束时,通知父组件刷新文档列表(文档状态 draft → indexing → ready)。
import { ref, onMounted, onUnmounted } from 'vue'
import { api } from '../api'
import { notify } from '../store'

const props = defineProps({ kbId: String })
const emit = defineEmits(['refresh'])

const status = ref(null)
let timer = null
let lastKey = null // "任务id:状态",用来发现"任务刚结束"(任务可能快到两次轮询之间就跑完)

const busy = () => ['queued', 'running'].includes(status.value?.latest_job?.status)

async function poll() {
  if (!props.kbId) return
  try {
    status.value = await api(`/knowledge-bases/${props.kbId}/index-status`)
  } catch { return }
  const j = status.value.latest_job
  const key = j && `${j.id}:${j.status}`
  if (busy() || (lastKey !== null && key !== lastKey)) emit('refresh')
  lastKey = key ?? ''
}

async function reindex() {
  try {
    await api(`/knowledge-bases/${props.kbId}/reindex`, { method: 'POST' })
    poll()
  } catch (e) { notify(e.message) }
}

onMounted(() => { poll(); timer = setInterval(poll, 2000) })
onUnmounted(() => clearInterval(timer))

const d = () => status.value?.latest_job?.diff_summary
</script>

<template>
  <div v-if="status" class="banner" :class="status.latest_job?.status">
    <template v-if="busy()">索引进行中… {{ status.latest_job.progress }}%</template>
    <template v-else-if="status.latest_job?.status === 'failed'">
      上次索引失败:{{ status.latest_job.error_message }}
    </template>
    <template v-else-if="status.active_version">
      当前索引 v{{ status.active_version }}
      <span v-if="d()" class="muted">
        (上次:新增 {{ d().added }} · 修改 {{ d().modified }} · 删除 {{ d().deleted }} · 未变 {{ d().unchanged }},
        只有新增/修改的文档会重新向量化)
      </span>
    </template>
    <template v-else>尚未建立索引</template>
    <button class="ghost" :disabled="busy()" @click="reindex">重建索引</button>
  </div>
</template>
