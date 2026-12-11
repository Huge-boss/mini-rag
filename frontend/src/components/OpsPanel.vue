<script setup>
// 运维页:系统运行在什么模式、我的使用统计、最近一次评估结果。
import { ref, onMounted } from 'vue'
import { api } from '../api'

const health = ref(null)
const usage = ref(null)
const evalResult = ref(null)

onMounted(async () => {
  health.value = await fetch('/healthz').then((r) => r.json()).catch(() => null)
  usage.value = await api('/ops/usage')
  evalResult.value = await api('/ops/eval/latest')
})

const pct = (x) => `${(x * 100).toFixed(1)}%`
</script>

<template>
  <div class="ops">
    <section v-if="health" class="card">
      <h3>运行模式</h3>
      <p class="muted">"配置了才启用,没配置就降级",这里能看到当前各模块用的是哪一种实现。</p>
      <div class="stats">
        <div><b>{{ health.db }}</b><span>数据库</span></div>
        <div><b>{{ health.storage }}</b><span>文件存储</span></div>
        <div><b>{{ health.tasks }}</b><span>索引任务</span></div>
        <div><b>{{ health.cache }}</b><span>缓存/限流</span></div>
      </div>
    </section>

    <section v-if="usage" class="card">
      <h3>我的使用情况</h3>
      <div class="stats">
        <div><b>{{ usage.total_requests }}</b><span>问答次数</span></div>
        <div><b>{{ usage.avg_latency_ms }} ms</b><span>平均耗时</span></div>
        <div><b>{{ pct(usage.refusal_rate) }}</b><span>拒答率</span></div>
        <div><b>{{ usage.feedback.like }} / {{ usage.feedback.dislike }}</b><span>有用 / 没用</span></div>
      </div>
      <p class="muted">
        模式:<span v-for="(n, k) in usage.by_mode" :key="k" class="chip">{{ k }} {{ n }}</span>
        错误:<span v-for="(n, k) in usage.by_error" :key="k" class="chip">{{ k }} {{ n }}</span>
        <span v-if="!Object.keys(usage.by_error).length">无</span>
      </p>
    </section>

    <section class="card">
      <h3>评估(Golden 20)</h3>
      <p v-if="!evalResult?.available" class="muted">
        还没有评估结果。在项目根目录运行 <code>python eval/run_eval.py</code> 生成。
      </p>
      <template v-else>
        <p>
          <b>{{ evalResult.passed }}/{{ evalResult.total }}</b> 通过({{ pct(evalResult.pass_rate) }})
          <span class="muted"> · {{ evalResult.file }}</span>
        </p>
        <table>
          <thead><tr><th>id</th><th>类型</th><th>问题</th><th>top1 距离</th><th>结果</th></tr></thead>
          <tbody>
            <tr v-for="r in evalResult.rows" :key="r.id" :class="{ bad: r.pass !== 'True' }">
              <td>{{ r.id }}</td><td>{{ r.category }}</td><td>{{ r.question }}</td>
              <td>{{ r.top1_distance }}</td><td>{{ r.pass === 'True' ? '通过' : r.reason }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </section>
  </div>
</template>
