<template>
  <main class="placeholder-shell finance-theme">
    <section class="placeholder-card">
      <div class="topline">
        <RouterLink class="back-link" to="/workspace">← 返回工作台</RouterLink>
        <span class="module-tag">Financial Analysis</span>
      </div>
      <div class="content">
        <p class="eyebrow">Finance Workspace</p>
        <h1>财务分析</h1>
        <p class="description">经营数据、成本利润与财务指标分析功能将在这里逐步接入。</p>
        <div class="empty-state">
          <span class="empty-icon">财</span>
          <strong>页面已准备就绪</strong>
          <p>当前为功能占位页，后续内容可在不影响工作台入口的情况下独立开发。</p>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
@import '../styles/workspace-placeholder.css';
.finance-theme { --page-accent: #fbbf24; --page-accent-rgb: 251, 191, 36; }
</style>
