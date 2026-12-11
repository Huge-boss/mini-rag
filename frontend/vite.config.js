import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发时前端在 5173,把 /api 和 /healthz 代理到后端 8000。
// 这样浏览器看到的是同源请求,登录 cookie 不用处理跨域。
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/healthz': 'http://127.0.0.1:8000',
    },
  },
})
