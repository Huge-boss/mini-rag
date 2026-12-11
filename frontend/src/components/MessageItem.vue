<script setup>
// 一条消息。布局参考 Codex / ChatGPT:
//   用户消息 = 右侧气泡;助手消息 = 左侧通栏正文(Markdown) + 思考过程 + 工具提示 + 引用 + 反馈 + 检索详情
import { ref } from 'vue'
import { api } from '../api'
import { openReader, notify } from '../store'
import { renderMarkdown } from '../markdown'

const props = defineProps({ msg: Object })
const rating = ref(props.msg.my_feedback || null)
const hits = ref(null) // 检索详情:本次回答检索到了哪些块、距离多少

async function vote(r) {
  try {
    await api('/feedback', { method: 'POST', json: { message_id: props.msg.id, rating: r } })
    rating.value = r
  } catch (e) { notify(e.message) }
}

// 正文里的来源胶囊(markdown.js 生成,v-html 里没法绑 @click,所以在外层做事件委托):点击打开第一个来源对应的 PDF 页
function onMarkdownClick(e) {
  const pill = e.target.closest?.('.cite')
  if (!pill) return
  const c = props.msg.citations?.[Number(pill.dataset.n.split(',')[0]) - 1]
  if (c) openReader(c.document_id, c.source, c.page_no || 1)
}

async function toggleHits() {
  if (hits.value) return (hits.value = null)
  try {
    hits.value = (await api(`/messages/${props.msg.id}/retrieval`)).hit_chunks
  } catch { notify('这条回答没有检索记录(拒答或只用了工具)') }
}
</script>

<template>
  <div class="msg" :class="msg.role">
    <div class="body">
      <div v-if="msg.role === 'user'" class="plain">{{ msg.content }}</div>

      <template v-else>
        <details v-if="msg.thinking" :open="msg.streaming" class="thinking">
          <summary>思考过程</summary>
          <pre>{{ msg.thinking }}</pre>
        </details>
        <div v-if="msg.tools?.length" class="tools">
          <span v-for="(t, i) in msg.tools" :key="i" class="chip">{{ t }}</span>
        </div>

        <div class="markdown" @click="onMarkdownClick" v-html="renderMarkdown(msg.content, msg.citations)" />
        <span v-if="msg.streaming && !msg.content" class="muted">思考中…</span>
        <p v-if="msg.error" class="error">{{ msg.error }}</p>

        <div v-if="msg.citations?.length" class="cites">
          <button v-for="(c, i) in msg.citations" :key="c.chunk_id" class="chip link"
                  :title="c.snippet" @click="openReader(c.document_id, c.source, c.page_no || 1)">
            [{{ i + 1 }}] {{ c.source }} · p{{ c.page_no }}
          </button>
        </div>

        <div v-if="msg.id" class="actions">
          <button class="ghost" :class="{ on: rating === 'like' }" @click="vote('like')">有用</button>
          <button class="ghost" :class="{ on: rating === 'dislike' }" @click="vote('dislike')">没用</button>
          <button class="ghost" @click="toggleHits">{{ hits ? '收起检索详情' : '检索详情' }}</button>
        </div>
        <ul v-if="hits" class="hits">
          <li v-for="h in hits" :key="h.chunk_id">
            <b>{{ h.source }} p{{ h.page_no }}</b>
            <span class="muted"> 距离 {{ h.distance?.toFixed(3) }}(越小越相似)</span>
            <div>{{ h.snippet }}</div>
          </li>
        </ul>
      </template>
    </div>
  </div>
</template>
