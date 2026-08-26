<template>
  <main class="placeholder-shell research-theme">
    <section class="placeholder-card">
      <div class="topline">
        <RouterLink class="back-link" to="/workspace">← 返回工作台</RouterLink>
        <span class="module-tag">Market Research</span>
      </div>
      <div class="content">
        <p class="eyebrow">Research Workspace</p>
        <h1>市场调研</h1>
        <p class="description">市场趋势、竞品分析与消费者洞察功能将在这里逐步接入。</p>
        <div class="empty-state">
          <span class="empty-icon">研</span>
          <strong>页面已准备就绪</strong>
          <p>当前为功能占位页，后续内容可在不影响工作台入口的情况下独立开发。</p>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
@import '../styles/workspace-placeholder.css';
.research-theme { --page-accent: #22d3ee; --page-accent-rgb: 34, 211, 238; }
</style>
