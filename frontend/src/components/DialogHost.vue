<script setup>
// 全局只挂一个(在 App.vue):把 dialog.js 里的状态画成"锚点旁边的小浮层"。
import { ref, watch, nextTick } from 'vue'
import { dialog, closeDialog } from '../dialog'

const input = ref(null)

watch(() => dialog.open, async (open) => {
  if (open && dialog.kind === 'text') {
    await nextTick()
    input.value?.focus()
    input.value?.select()
  }
})

const ok = () => closeDialog(dialog.kind === 'text' ? dialog.value.trim() || null : true)
const cancel = () => closeDialog(dialog.kind === 'text' ? null : false)
</script>

<template>
  <div v-if="dialog.open" class="pop-mask" @pointerdown.self="cancel" @keydown.esc="cancel">
    <div class="pop" :style="{ left: dialog.x + 'px', top: dialog.y + 'px' }">
      <div class="pop-msg">{{ dialog.message }}</div>
      <!-- isComposing:中文输入法选词时按 Enter 不应该提交 -->
      <input v-if="dialog.kind === 'text'" ref="input" v-model="dialog.value"
             @keydown.enter="(e) => !e.isComposing && ok()" @keydown.esc="cancel" />
      <div class="row pop-actions">
        <button class="ghost" @click="cancel">取消</button>
        <button class="primary" :class="{ danger: dialog.kind === 'confirm' }" @click="ok">确定</button>
      </div>
    </div>
  </div>
</template>
