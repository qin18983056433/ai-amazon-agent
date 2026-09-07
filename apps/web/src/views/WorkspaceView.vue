<script setup lang="ts">
const cards = [
  { title: '日报中心', description: '查看推送状态、历史记录和补发入口，统一管理日报自动化流程。', to: '/workspace/daily-report', accent: 'Report Center' },
  { title: 'Listing生成', description: '从关键词、卖点和结构化输入快速生成 Listing 草稿。', to: '/listing', accent: 'Listing' },
  { title: '评论分析建议', description: '把反馈、评价和问题拆成可执行的改进建议。', to: '/workspace/review-insights', accent: 'Insights' },
  { title: '文生图', description: '生成或整理视觉内容，支持参考图与风格提示。', to: '/workspace/text-to-image', accent: 'Vision' },
  { title: '视频生成', description: '基于 4 份 ComfyUI 工作流进行文生视频、图生视频、首尾帧和图文音频合成。', to: '/workspace/video-generation', accent: 'Motion' },
  { title: '广告优化', description: '围绕目标指标给出投放与优化建议。', to: '/workspace/ad-optimizer', accent: 'Ads' },
  { title: '市场调研', description: '汇总市场趋势、竞品动态与消费者洞察，为业务决策提供调研入口。', to: '/workspace/market-research', accent: 'Research' },
  { title: '财务分析', description: '聚合经营数据、成本利润与财务指标，为经营复盘提供分析入口。', to: '/workspace/financial-analysis', accent: 'Finance' },
]
</script>

<template>
  <main class="workspace-shell">
    <section class="hero reveal">
      <div class="hero-copy">
        <p class="eyebrow">Unified Workbench</p>
        <h1>乐萍电商工作台</h1>
        <p>
          这里是企业级 AI 控制台的总入口。每个模块都对应一条明确的业务流，支持从数据准备、内容生成到复核执行的一站式操作。
        </p>
      </div>
      <div class="hero-panel">
        <div class="panel-header">
          <span></span><span></span><span></span>
          <strong>Command Layer</strong>
        </div>
        <div class="hero-metrics">
          <div>
            <b>08</b>
            <span>核心入口</span>
          </div>
          <div>
            <b>1</b>
            <span>统一工作区</span>
          </div>
          <div>
            <b>24/7</b>
            <span>智能待命</span>
          </div>
        </div>
      </div>
    </section>

    <section class="grid reveal">
      <RouterLink v-for="card in cards" :key="card.title" class="card" :to="card.to">
        <span class="card-tag">{{ card.accent }}</span>
        <strong>{{ card.title }}</strong>
        <p>{{ card.description }}</p>
        <span class="card-link">打开 →</span>
      </RouterLink>
    </section>
  </main>
</template>

<style scoped>
.workspace-shell {
  --bg: #070b18;
  --surface: rgba(15, 23, 42, 0.78);
  --border: rgba(148, 163, 184, 0.18);
  --border-hover: rgba(96, 165, 250, 0.55);
  --text: #f8fafc;
  --text-secondary: #cbd5e1;
  --text-tertiary: #94a3b8;
  --accent: #60a5fa;
  --accent-2: #a78bfa;
  min-height: calc(100vh - 84px);
  padding: 34px 24px 56px;
  color: var(--text);
  background:
    radial-gradient(circle at 10% 0%, rgba(96, 165, 250, 0.2), transparent 30%),
    radial-gradient(circle at 90% 0%, rgba(167, 139, 250, 0.18), transparent 32%),
    linear-gradient(180deg, #070b18 0%, #0f172a 58%, #08111f 100%);
}
.hero,
.grid {
  width: min(1360px, 100%);
  margin-inline: auto;
}
.hero {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(320px, 380px);
  gap: 1.25rem;
  align-items: stretch;
}
.hero-copy,
.hero-panel,
.card {
  border: 1px solid var(--border);
  border-radius: 28px;
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.88), rgba(15, 23, 42, 0.6));
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.24);
}
.hero-copy {
  padding: 1.5rem;
}
.hero-panel {
  padding: 1rem;
}
.eyebrow {
  margin: 0 0 0.75rem;
  color: #93c5fd;
  font-size: 0.78rem;
  font-weight: 900;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
h1 {
  margin: 0 0 1rem;
  font-size: clamp(2.5rem, 5vw, 4.6rem);
  line-height: 1;
  letter-spacing: -0.06em;
}
p {
  color: var(--text-secondary);
  line-height: 1.8;
}
.panel-header {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin-bottom: 1rem;
  color: var(--text-tertiary);
}
.panel-header span {
  width: 10px;
  height: 10px;
  border-radius: 99px;
  background: var(--border-hover);
}
.panel-header strong {
  margin-left: auto;
  color: var(--text-secondary);
  font-size: 0.82rem;
}
.hero-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.75rem;
}
.hero-metrics div {
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 20px;
  background: rgba(2, 6, 23, 0.34);
}
.hero-metrics b {
  display: block;
  margin-bottom: 0.25rem;
  font-size: 1.5rem;
}
.hero-metrics span {
  color: var(--text-tertiary);
  font-size: 0.86rem;
}
.grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.85rem;
  margin-top: 1rem;
}
.card {
  display: grid;
  min-height: 150px;
  gap: 0.5rem;
  padding: 1rem;
  color: inherit;
  text-decoration: none;
  transition: transform 0.22s ease, border-color 0.22s ease;
}
.card:hover {
  transform: translateY(-4px);
  border-color: var(--border-hover);
}
.card-tag {
  color: #93c5fd;
  font-size: 0.78rem;
  font-weight: 900;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}
.card strong {
  font-size: 1.15rem;
}
.card-link {
  color: #93c5fd;
  font-weight: 900;
}
.reveal {
  animation: fadeUp 0.7s ease both;
}
@keyframes fadeUp {
  from {
    opacity: 0;
    transform: translateY(20px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
@media (max-width: 920px) {
  .hero {
    grid-template-columns: 1fr;
  }
  .card {
    min-height: 140px;
  }
  .grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 640px) {
  .workspace-shell {
    padding: 32px 14px 48px;
  }
  .hero-metrics,
  .grid {
    grid-template-columns: 1fr;
  }
  .card {
    min-height: 0;
  }
}
</style>
