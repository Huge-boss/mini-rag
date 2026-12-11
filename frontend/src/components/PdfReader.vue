<script setup>
// 在线阅读:停靠在页面右侧,中间有可拖动的分隔条(和 helper 的"对话 | PDF"分栏一致)。
// 用 pdf.js 把"一页"画到 canvas 上:点引用直接显示引用所在页,可翻页、缩放。
// (没有用浏览器自带的 PDF 查看器,原因见 api.js 里 pdfBytes 的注释。)
import { ref, shallowRef, watch, nextTick, onBeforeUnmount } from 'vue'
import { store } from '../store'
import { pdfBytes } from '../api'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

const KEY = 'mini-rag-reader-width-v2' // 阅读器宽度记在浏览器里,下次打开保持
// 默认占窗口一半:页面越大,小字越清楚(560px 宽只有 0.87 倍,9pt 的字只有 8 像素高)
const width = ref(Number(localStorage.getItem(KEY)) || Math.max(560, Math.round(window.innerWidth * 0.5)))
const dragging = ref(false)

const docs = new Map()      // docId → 已加载的 PDF(同一文档换页不用重新下载)
const doc = shallowRef(null)
const page = ref(1)
const total = ref(0)
const zoom = ref(1)
const loading = ref(false)
const error = ref('')
const canvas = ref(null)
const body = ref(null)
let renderTask = null

// 渲染方式:pdf.js(默认,不会被 IDM 拦截)/ 浏览器自带查看器(字体最清晰,和 helper 一样用 iframe)
const native = ref(localStorage.getItem('mini-rag-reader-native') === '1')
const nativeSrc = () => `/api/v1/documents/${store.reader.docId}/file#page=${store.reader.page || 1}&view=FitH`
function toggleNative() {
  native.value = !native.value
  localStorage.setItem('mini-rag-reader-native', native.value ? '1' : '0')
  if (!native.value) open(store.reader)
}

async function open(r) {
  error.value = ''
  if (native.value) return // 原生模式由 iframe 自己加载
  try {
    if (!docs.has(r.docId)) {
      loading.value = true
      doc.value = null
      const pdfjs = await import('pdfjs-dist') // 动态加载:不看 PDF 时不增加首屏体积
      pdfjs.GlobalWorkerOptions.workerSrc = workerUrl
      docs.set(r.docId, await pdfjs.getDocument({ data: await pdfBytes(r.docId) }).promise)
    }
    doc.value = docs.get(r.docId)
    total.value = doc.value.numPages
    page.value = Math.min(Math.max(r.page || 1, 1), total.value)
    await nextTick()
    await render()
  } catch (e) {
    error.value = e.message || String(e)
  } finally {
    loading.value = false
  }
}

async function render() {
  if (!doc.value || !canvas.value) return
  renderTask?.cancel() // 快速连续翻页时,取消还没画完的上一页
  const p = await doc.value.getPage(page.value)
  const fit = (body.value.clientWidth - 24) / p.getViewport({ scale: 1 }).width // 默认按宽度适配
  // 清晰度的关键:画布像素 = 屏幕物理像素,一一对应(devicePixelRatio 就是 Windows 的缩放比,如 1.25/1.5)。
  // 画大了再由浏览器缩小(例如固定 2 倍)遇到非整数缩放比会插值发糊;所以这里按设备像素精确渲染。
  // 画布像素总量封顶 ~1600 万,避免超大页面/放大时撑爆内存。
  let dpr = window.devicePixelRatio || 1
  const base = p.getViewport({ scale: fit * zoom.value })
  dpr = Math.min(dpr, Math.sqrt(16e6 / (base.width * base.height)))
  const vp = p.getViewport({ scale: fit * zoom.value * dpr })
  const el = canvas.value
  el.width = Math.round(vp.width)
  el.height = Math.round(vp.height)
  el.style.width = `${el.width / dpr}px`
  el.style.height = `${el.height / dpr}px`
  renderTask = p.render({ canvasContext: el.getContext('2d'), viewport: vp })
  try {
    await renderTask.promise
  } catch (e) {
    if (e?.name !== 'RenderingCancelledException') throw e
  }
  body.value.scrollTop = 0
}

function go(n) {
  page.value = Math.min(Math.max(Number(n) || 1, 1), total.value)
  store.reader.page = page.value
  render()
}
function setZoom(delta) {
  zoom.value = Math.min(Math.max(+(zoom.value + delta).toFixed(2), 0.5), 3)
  render()
}

watch(() => store.reader, (r) => r && open(r), { immediate: true }) // nonce 变化也会触发:重复点同一引用会重新跳转
// 窗口大小 / 浏览器缩放变化(devicePixelRatio 会跟着变)后重画,保持一一对应
let timer
const onResize = () => { clearTimeout(timer); timer = setTimeout(render, 200) }
window.addEventListener('resize', onResize)
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  renderTask?.cancel()
  docs.forEach((d) => d.destroy())
})

// 拖动分隔条。和 helper 的做法一致,并补上两处防"卡 + 松手后还在拖":
//  1) setPointerCapture:鼠标移到 iframe(浏览器 PDF 查看器)上方时,事件仍然发给分隔条,松手一定能收到 pointerup
//  2) 拖动期间给阅读器加 .dragging,CSS 里让 iframe 不接收鼠标(否则 iframe 会吞掉事件,表现为"松不开、一直在拖")
//  3) 用 requestAnimationFrame 合并 move,每帧最多改一次宽度
function startDrag(e) {
  const el = e.currentTarget
  el.setPointerCapture?.(e.pointerId)
  dragging.value = true
  document.body.style.cursor = 'col-resize'
  const startX = e.clientX
  const startW = width.value
  let nextW = startW
  let raf = 0
  const move = (ev) => {
    // 分隔条向左拖 = PDF 变宽
    nextW = Math.min(Math.max(startW - (ev.clientX - startX), 320), window.innerWidth * 0.7)
    if (!raf) raf = requestAnimationFrame(() => { raf = 0; width.value = nextW })
  }
  const up = () => {
    cancelAnimationFrame(raf)
    width.value = nextW
    dragging.value = false
    document.body.style.cursor = ''
    el.releasePointerCapture?.(e.pointerId)
    el.removeEventListener('pointermove', move)
    el.removeEventListener('pointerup', up)
    el.removeEventListener('pointercancel', up)
    el.removeEventListener('lostpointercapture', up)
    window.removeEventListener('blur', up)
    localStorage.setItem(KEY, String(Math.round(width.value)))
    render() // 宽度变了,按新宽度重画(原生查看器模式下 canvas 不存在,会直接返回)
  }
  el.addEventListener('pointermove', move)
  el.addEventListener('pointerup', up)
  el.addEventListener('pointercancel', up)
  el.addEventListener('lostpointercapture', up)
  window.addEventListener('blur', up)
}
</script>

<template>
  <div class="splitter" :class="{ dragging }" title="拖动调整宽度" @pointerdown.prevent="startDrag" />
  <aside class="reader" :class="{ dragging }" :style="{ width: width + 'px' }">
    <div class="reader-head">
      <strong class="ellipsis" :title="store.reader.title">{{ store.reader.title }}</strong>
      <button class="ghost" :title="native ? '改用 pdf.js 渲染(不会被 IDM 拦截)' : '改用浏览器自带查看器(更清晰,但 IDM 可能拦截)'"
              @click="toggleNative">{{ native ? '用 pdf.js' : '用原生查看器' }}</button>
      <button class="ghost" @click="store.reader = null">关闭</button>
    </div>
    <iframe v-if="native" :key="store.reader.docId + ':' + store.reader.page + ':' + store.reader.nonce"
            class="reader-frame" :src="nativeSrc()" title="文件预览" />
    <template v-else>
    <div v-if="doc" class="reader-tools">
      <button :disabled="page <= 1" @click="go(page - 1)">上一页</button>
      <input :value="page" class="page-input" @change="go($event.target.value)" /> / {{ total }}
      <button :disabled="page >= total" @click="go(page + 1)">下一页</button>
      <span class="spacer" />
      <button @click="setZoom(-0.25)">−</button>
      <span class="muted">{{ Math.round(zoom * 100) }}%</span>
      <button @click="setZoom(0.25)">+</button>
    </div>
    <p v-if="error" class="error pad">加载失败:{{ error }}</p>
    <p v-else-if="loading" class="muted pad">正在加载 PDF…</p>
    <div ref="body" class="reader-body"><canvas v-show="doc && !error" ref="canvas" /></div>
    </template>
  </aside>
</template>

