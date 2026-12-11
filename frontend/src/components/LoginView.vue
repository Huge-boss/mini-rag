<script setup>
import { ref } from 'vue'
import { api } from '../api'
import { boot } from '../store'

const mode = ref('login') // login | register
const email = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)

async function submit() {
  error.value = ''
  busy.value = true
  try {
    await api(`/auth/${mode.value}`, { method: 'POST', json: { email: email.value, password: password.value } })
    await boot() // 登录成功后拉取用户和知识库,App 会自动切到主界面
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="center">
    <form class="card login" @submit.prevent="submit">
      <h2>mini-rag</h2>
      <p class="muted">{{ mode === 'login' ? '登录' : '注册新账号' }}</p>
      <input v-model="email" type="email" placeholder="邮箱" required autocomplete="username" />
      <input v-model="password" type="password" placeholder="密码(8~128 位)" required minlength="8" maxlength="128"
             autocomplete="current-password" />
      <p v-if="error" class="error">{{ error }}</p>
      <button class="primary" :disabled="busy">{{ mode === 'login' ? '登录' : '注册并登录' }}</button>
      <a href="#" @click.prevent="mode = mode === 'login' ? 'register' : 'login'">
        {{ mode === 'login' ? '没有账号?去注册' : '已有账号?去登录' }}
      </a>
    </form>
  </div>
</template>
