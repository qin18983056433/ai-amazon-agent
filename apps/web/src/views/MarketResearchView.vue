<template>
  <main class="research-workspace">
    <div class="research-container">
      <div class="research-topline">
        <RouterLink class="research-back" to="/workspace">← 返回工作台</RouterLink>
        <span class="research-badge">Market Research</span>
      </div>

      <section class="research-hero hub-hero">
        <div>
          <p class="eyebrow">Research Command Center</p>
          <h1>市场调研</h1>
          <p>按业务目标进入独立工作流。运营调研关注现有市场的趋势与竞争变化，选品调研关注新品表现与市场准入条件。</p>
        </div>
        <div class="source-stack"><span>Hermes Agent</span><span>SellerSprite MCP</span><span>Xiyou MCP</span></div>
      </section>

      <section class="module-grid">
        <RouterLink class="module-choice operations" to="/workspace/market-research/operations">
          <span class="choice-index">01</span>
          <div>
            <p>Operations Research</p>
            <h2>市场调研－运营</h2>
            <span>市场规模与趋势 · 竞争格局 · 品牌 · 价格带 · 评分评论 · 属性结构</span>
          </div>
          <strong>进入工作区 →</strong>
        </RouterLink>
        <RouterLink class="module-choice selection" to="/workspace/market-research/product-selection">
          <span class="choice-index">02</span>
          <div>
            <p>Product Selection</p>
            <h2>市场调研－选品</h2>
            <span>品牌集中度 · 价格与 Review 效率 · 评分结构 · 新品表现 · 市场准入结论</span>
          </div>
          <strong>进入工作区 →</strong>
        </RouterLink>
      </section>

      <aside class="scope-note">
        <strong>数据口径</strong>
        <p>美国、英国等站点优先使用 Xiyou 类目数据；日本站部分类目能力不可用时回退 SellerSprite 样本数据，页面会明确标注样本范围。</p>
      </aside>
    </div>
  </main>
</template>

<style>
@import '../styles/market-research.css';
.hub-hero { min-height: 250px; }
.module-grid { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 18px; margin-top: 18px; }
.module-choice { position: relative; display: grid; min-height: 270px; gap: 24px; padding: 28px; color: inherit; text-decoration: none; transition: transform .22s ease, border-color .22s ease; }
.module-choice:hover { transform: translateY(-4px); border-color: rgba(34,211,238,.5); }
.choice-index { color: #64748b; font-size: 13px; font-weight: 900; letter-spacing: .12em; }
.module-choice p { margin: 0 0 9px; color: #67e8f9; font-size: 12px; font-weight: 900; letter-spacing: .1em; text-transform: uppercase; }
.module-choice h2 { margin: 0 0 12px; font-size: clamp(24px,3vw,34px); }
.module-choice div > span { color: #94a3b8; line-height: 1.7; }
.module-choice > strong { align-self: end; color: #a5f3fc; }
.selection { background: linear-gradient(180deg,rgba(30,27,75,.82),rgba(15,23,42,.67)); }
.scope-note { margin-top: 18px; border: 1px solid rgba(148,163,184,.14); border-radius: 18px; padding: 16px 18px; color: #cbd5e1; background: rgba(2,6,23,.28); }
.scope-note p { margin: 6px 0 0; color: #94a3b8; line-height: 1.7; }
@media (max-width:760px){.module-grid{grid-template-columns:1fr}.module-choice{min-height:230px;padding:22px}}
</style>
