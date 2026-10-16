<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchMe, type CurrentUser } from '../api/auth'

const user = ref<CurrentUser | null>(null)
const cards = [
  { key: 'market_competitor', title: '市场调研与竞对分析', accent: 'Research', description: '运营市场调研、选品市场分析与竞品证据归档。', to: '/workspace/market-research', developed: true },
  { key: 'review_demand', title: '评论与需求', accent: 'Demand', description: '评论聚合、消费者需求与痛点洞察工作区。', to: '/workspace/review-insights', developed: true },
  { key: 'offsite_product', title: '站外与产品改进', accent: 'Product', description: '站外趋势、产品机会与迭代建议。', developed: false },
  { key: 'listing_draft', title: 'Listing 粗稿', accent: 'Draft', description: '从基础资料、评论、关键词和市场证据生成 Listing 草稿。', to: '/listing', developed: true },
  { key: 'keyword_promotion', title: '关键词库与推广计划', accent: 'Keywords', description: '关键词资产、分层策略与推广计划。', developed: false },
  { key: 'visual', title: '视觉', accent: 'Visual', description: '统一进入图片生成和视频生成工作台。', to: '/workspace/visual', developed: true },
  { key: 'listing_final', title: 'Listing 终稿', accent: 'Final', description: '复核、合规校验与最终发布版本管理。', developed: false },
  { key: 'advertising', title: '广告', accent: 'Ads', description: '广告结构、投放执行与持续优化。', developed: false },
  { key: 'reports', title: '报告', accent: 'Reports', description: '查看本人日报、半月报和历史报告。', to: '/workspace/daily-report', developed: true },
  { key: 'logistics_automation', title: '后勤流程自动化', accent: 'Automation', description: '后勤协作、单据与重复流程自动化。', developed: false },
]

function canAccess(key: string): boolean {
  return Boolean(user.value && (user.value.is_superuser || user.value.module_permissions?.[key] !== false))
}

onMounted(async () => { user.value = await fetchMe().catch(() => null) })
</script>

<template>
  <main class="workspace-shell">
    <section class="hero reveal">
      <div><p class="eyebrow">Unified Workbench</p><h1>乐萍电商工作台</h1><p>十个业务模块统一入口。已上线模块会高亮显示，筹备中的模块保持暗色。</p></div>
      <aside><b>10</b><span>业务模块</span><b>4</b><span>当前已上线</span></aside>
    </section>

    <section class="grid reveal">
      <template v-for="(card, index) in cards" :key="card.key">
        <RouterLink v-if="card.developed && canAccess(card.key)" class="card active" :to="card.to || '/workspace'">
          <span class="card-index">{{ String(index + 1).padStart(2, '0') }}</span><span class="card-tag">{{ card.accent }}</span><strong>{{ card.title }}</strong><p>{{ card.description }}</p><span class="card-link">进入模块 →</span>
        </RouterLink>
        <article v-else class="card disabled" :class="{ denied: card.developed && !canAccess(card.key) }">
          <span class="card-index">{{ String(index + 1).padStart(2, '0') }}</span><span class="card-tag">{{ card.accent }}</span><strong>{{ card.title }}</strong><p>{{ card.description }}</p><span class="card-link">{{ card.developed ? '当前账号无权限' : '功能筹备中' }}</span>
        </article>
      </template>
    </section>
  </main>
</template>

<style scoped>
.workspace-shell{--border:rgba(148,163,184,.17);min-height:calc(100vh - 84px);padding:34px 24px 60px;color:#f8fafc;background:radial-gradient(circle at 8% 0,rgba(59,130,246,.17),transparent 30%),radial-gradient(circle at 92% 0,rgba(139,92,246,.15),transparent 30%),#070b18}.hero,.grid{width:min(1480px,100%);margin:auto}.hero{display:flex;align-items:end;justify-content:space-between;gap:24px;border:1px solid var(--border);border-radius:26px;padding:24px;background:rgba(15,23,42,.72)}.eyebrow{margin:0 0 8px;color:#93c5fd;font-size:12px;font-weight:900;letter-spacing:.15em;text-transform:uppercase}h1{margin:0 0 10px;font-size:clamp(36px,6vw,68px);letter-spacing:-.055em}.hero p{margin:0;color:#cbd5e1}.hero aside{display:grid;grid-template-columns:auto auto;gap:5px 12px;align-items:baseline}.hero aside b{font-size:24px}.hero aside span{color:#94a3b8;font-size:13px}.grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin-top:14px}.card{position:relative;display:grid;min-height:190px;box-sizing:border-box;align-content:start;gap:8px;border:1px solid var(--border);border-radius:20px;padding:16px;color:#f8fafc;text-decoration:none}.card.active{background:linear-gradient(155deg,rgba(30,41,59,.94),rgba(15,23,42,.72));box-shadow:0 18px 45px rgba(0,0,0,.16);transition:.2s ease}.card.active:hover{transform:translateY(-4px);border-color:rgba(96,165,250,.55);box-shadow:0 24px 60px rgba(37,99,235,.13)}.card.disabled{color:#64748b;background:rgba(15,23,42,.34);filter:saturate(.35)}.card.denied{border-color:rgba(248,113,113,.15)}.card-index{position:absolute;top:13px;right:14px;color:#475569;font-size:12px;font-weight:900}.card-tag{color:#93c5fd;font-size:10px;font-weight:900;letter-spacing:.12em;text-transform:uppercase}.disabled .card-tag{color:#475569}.card strong{max-width:90%;font-size:1.08rem;line-height:1.35}.card p{margin:0;color:#94a3b8;font-size:.84rem;line-height:1.55}.disabled p{color:#475569}.card-link{align-self:end;margin-top:auto;color:#93c5fd;font-size:.82rem;font-weight:900}.disabled .card-link{color:#64748b}.reveal{animation:fadeUp .55s ease both}@keyframes fadeUp{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:none}}@media(max-width:1180px){.grid{grid-template-columns:repeat(3,minmax(0,1fr))}}@media(max-width:760px){.workspace-shell{padding:24px 14px 48px}.hero{align-items:start;flex-direction:column}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.card{min-height:170px}}@media(max-width:480px){.grid{grid-template-columns:1fr}.card{min-height:150px}}
</style>
