<script setup lang="ts">
const points = ['分析关键词效率', '优化投放建议', '支持后续智能体联动']
</script>

<template>
  <main class="page-shell">
    <section class="page-card">
      <p class="eyebrow">Ad Optimizer</p>
      <h1>广告优化</h1>
      <p>这里用于围绕投放效率和转化目标输出优化建议，后续可以直接接入智能体白名单动作或数据看板。</p>
      <ul>
        <li v-for="point in points" :key="point">{{ point }}</li>
      </ul>
      <RouterLink class="btn" to="/agent">让乐萍智能体优化 →</RouterLink>
    </section>
  </main>
</template>

<style scoped>
.page-shell { min-height: calc(100vh - 84px); padding: 48px 24px; background: linear-gradient(180deg, #070b18, #0f172a 58%, #08111f); color: #f8fafc; }
.page-card { width: min(1180px, 100%); margin-inline: auto; padding: 2rem; border: 1px solid rgba(148,163,184,.18); border-radius: 28px; background: rgba(15,23,42,.72); }
.eyebrow { color: #93c5fd; letter-spacing: .14em; text-transform: uppercase; font-size: .78rem; font-weight: 900; }
h1 { margin: .4rem 0 1rem; font-size: clamp(2.4rem, 5vw, 4rem); }
p, li { color: #cbd5e1; line-height: 1.8; }
.btn { display: inline-flex; margin-top: 1rem; color: #93c5fd; font-weight: 900; text-decoration: none; }
</style>
