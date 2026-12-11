<script setup>
// 对话页:左边会话列表,右边消息流 + 输入框。
// 核心就是 send():把问题 POST 给 /chat/stream,按事件类型把内容拼进最后一条助手消息。
import { ref, watch, nextTick } from 'vue'
import { api, streamChat } from '../api'
import { store, notify } from '../store'
import ConversationList from './ConversationList.vue'
import MessageItem from './MessageItem.vue'
import ScopePicker from './ScopePicker.vue'

const convId = ref(null)       // null = 还没开始的新会话
const messages = ref([])
const input = ref('')
const mode = ref('fast')       // fast | deep
const scope = ref('kb')        // 'kb' | 'folder:ID' | 'file:ID' (会话创建后锁定)
const projectId = ref('')
const sending = ref(false)
const list = ref(null)
const scroller = ref(null)
let abort = null

// 刷新页面后回到"上次看的那个会话":每个知识库各记一个会话 id 在浏览器里。
// 主动点"新对话"= 记成空,下次刷新就是空白新对话。
const memKey = () => `mini-rag-conv:${store.kbId}`
function remember(id) {
  if (!store.kbId) return
  if (id) localStorage.setItem(memKey(), id)
  else localStorage.removeItem(memKey())
}

async function restore() {
  const saved = localStorage.getItem(memKey()) // 先读出来:reset 会把当前状态清空
  reset()
  if (!saved) return
  try {
    await openConversation(saved)
  } catch {
    remember(null) // 会话已被删除/不属于当前用户:退回空白新对话
  }
}
watch(() => store.kbId, restore, { immediate: true })

function reset(pid) {
  abort?.abort()
  convId.value = null
  messages.value = []
  scope.value = 'kb'
  projectId.value = typeof pid === 'string' ? pid : ''
}

// 新对话:convId 为空 = 草稿(第一条消息发出后才会在服务端创建)。projectId 可选:在某个项目里开新对话
function newChat(pid) {
  reset(pid)
  remember(null)
}

async function openConversation(id) {
  abort?.abort()
  const c = await api(`/conversations/${id}`)
  convId.value = id
  remember(id)
  messages.value = c.messages
  projectId.value = c.project_id || ''
  scope.value = c.scope_type === 'kb' ? 'kb' : `${c.scope_type}:${c.scope_id}`
  scrollDown()
}

async function moveToProject() {
  if (!convId.value) return // 新会话:发第一条消息时随请求带上
  await api(`/conversations/${convId.value}/project`, { method: 'PATCH', json: { project_id: projectId.value || null } })
  list.value?.refresh()
}

function scrollDown() {
  nextTick(() => scroller.value && (scroller.value.scrollTop = scroller.value.scrollHeight))
}

// 服务端推来的每个事件,更新到当前这条助手消息上
function onEvent(ev, msg) {
  if (ev.event === 'meta' && !convId.value) {
    convId.value = ev.conversation_id
    remember(convId.value)
    list.value?.refresh()
  } else if (ev.event === 'thinking_chunk') msg.thinking += ev.content
  else if (ev.event === 'tool_running') msg.tools.push(ev.content)
  else if (ev.event === 'answer_chunk') {
    msg.content += ev.content || ''
    if (ev.finished) Object.assign(msg, { id: ev.message_id, citations: ev.citations || [] })
  } else if (ev.event === 'error') msg.error = ev.content
  scrollDown()
}

async function send() {
  const question = input.value.trim()
  if (!question || sending.value) return
  input.value = ''
  messages.value.push({ role: 'user', content: question })
  messages.value.push({ role: 'assistant', content: '', thinking: '', tools: [], citations: [], streaming: true })
  const msg = messages.value[messages.value.length - 1] // 取响应式代理,后面改它才会刷新界面

  const [scopeType, scopeId] = scope.value.split(':')
  const payload = { kb_id: store.kbId, question, chat_mode: mode.value,
                    conversation_id: convId.value, project_id: projectId.value || null }
  if (!convId.value && scopeType === 'folder') payload.folder_id = scopeId
  if (!convId.value && scopeType === 'file') payload.document_id = scopeId

  sending.value = true
  abort = new AbortController()
  try {
    await streamChat(payload, (ev) => onEvent(ev, msg), abort.signal)
  } catch (e) {
    if (e.name !== 'AbortError') msg.error = e.message // 限流 429 等在开流前就会抛出
  } finally {
    msg.streaming = false
    sending.value = false
    list.value?.refresh()
  }
}

function onKey(e) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send() }
}
</script>

<template>
  <div class="chat">
    <ConversationList ref="list" :active-id="convId" :draft="!convId" @select="openConversation" @new="newChat" />
    <section class="chat-main">
      <div ref="scroller" class="messages">
        <p v-if="!messages.length" class="muted center">向当前知识库提问吧。</p>
        <MessageItem v-for="(m, i) in messages" :key="m.id || i" :msg="m" />
      </div>

      <!-- 输入卡片(参考 DeepSeek / ChatGPT):文本框在上,范围/模式/项目的选项在下方左侧,发送键在右下 -->
      <div class="composer-wrap">
        <div class="composer">
          <textarea v-model="input" rows="2" placeholder="向知识库提问,Enter 发送,Shift+Enter 换行" @keydown="onKey" />
          <div class="composer-bar">
            <ScopePicker v-model="scope" :locked="!!convId" @new-chat="newChat" />
            <button class="pill toggle" :class="{ on: mode === 'deep' }"
                    title="深度模式会先展示思考过程" @click="mode = mode === 'deep' ? 'fast' : 'deep'">深度思考</button>
            <select v-model="projectId" class="pill" @change="moveToProject" title="归属项目(项目记忆会注入回答)">
              <option value="">无项目</option>
              <option v-for="p in store.projects" :key="p.id" :value="p.id">{{ p.name }}</option>
            </select>
            <span class="spacer" />
            <button v-if="sending" class="send stop" title="停止" @click="abort?.abort()">■</button>
            <button v-else class="send" :disabled="!input.trim()" title="发送" @click="send">↑</button>
          </div>
        </div>
      </div>    </section>
  </div>
</template>

