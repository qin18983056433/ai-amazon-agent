<script setup lang="ts">
const points = [
  '拆分高频问题',
  '整理改进建议',
  '形成复盘和跟进动作',
]
</script>

<template>
  <main class="page-shell">
    <section class="page-card">
      <p class="eyebrow">Review Insights</p>
      <h1>评论分析建议</h1>
      <p>这里用于把用户反馈和评论整理成分析结论，便于快速发现问题、制定优化动作并跟踪完成情况。</p>
      <ul>
        <li v-for="point in points" :key="point">{{ point }}</li>
      </ul>
      <RouterLink class="btn" to="/agent">让乐萍智能体分析 →</RouterLink>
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
