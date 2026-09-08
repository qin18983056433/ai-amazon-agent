<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { fetchAdminFeedback, fetchAdminUsage, updateFeedbackStatus, type FeedbackItem, type UsageSummary } from '../api/productAnalytics'

const days = ref(30)
const feedbackStatus = ref('')
const usage = ref<UsageSummary | null>(null)
const feedback = ref<FeedbackItem[]>([])
const loading = ref(false)
const error = ref('')

const moduleLabels: Record<string, string> = {
  home: '首页', workspace: '工作台', daily_report: '日报中心', listing: 'Listing 生成',
  review_insights: '评论分析', text_to_image: '文生图', video_generation: '视频生成',
  ad_optimizer: '广告优化', market_research: '市场调研', financial_analysis: '财务分析',
  agent: '乐萍智能体', admin: '管理后台', other: '其他',
  market_competitor: '市场调研与竞对分析', review_demand: '评论与需求', offsite_product: '站外与产品改进',
  listing_draft: 'Listing 粗稿', keyword_promotion: '关键词库与推广计划', visual: '视觉',
  listing_final: 'Listing 终稿', advertising: '广告', reports: '报告', logistics_automation: '后勤流程自动化',
}
const categoryLabels: Record<string, string> = { problem: '问题', suggestion: '建议', complaint: '吐槽', other: '其他' }
const statusLabels: Record<string, string> = { new: '待处理', reviewing: '处理中', resolved: '已解决', closed: '已关闭' }

const groupedUsers = computed(() => {
  const users = new Map<string, { username: string; pageViews: number; requests: number }>()
  for (const item of usage.value?.items || []) {
    const row = users.get(item.username) || { username: item.username, pageViews: 0, requests: 0 }
    row.pageViews += item.page_view_count
    row.requests += item.api_request_count
    users.set(item.username, row)
  }
  return [...users.values()].sort((a, b) => b.requests - a.requests || b.pageViews - a.pageViews)
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [usageResult, feedbackResult] = await Promise.all([fetchAdminUsage(days.value), fetchAdminFeedback(feedbackStatus.value)])
    usage.value = usageResult
    feedback.value = feedbackResult
  } catch (err) {
    error.value = err instanceof Error ? err.message : '数据加载失败'
  } finally {
    loading.value = false
  }
}

async function changeStatus(item: FeedbackItem, status: string) {
  try {
    const updated = await updateFeedbackStatus(item.id, status)
    feedback.value = feedback.value.map((row) => row.id === updated.id ? updated : row)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '状态更新失败'
  }
}

function formatTime(value: string) {
  return value ? new Date(value).toLocaleString('zh-CN') : '--'
}

onMounted(load)
</script>

<template>
  <main class="analytics-shell">
    <section class="analytics-head">
      <div><p class="eyebrow">Product Analytics</p><h1>使用统计与用户反馈</h1><p>页面访问代表模块使用频率；API 请求包含生成、查询与轮询，两类指标分开显示。</p></div>
      <RouterLink class="back-link" to="/workspace">返回工作台</RouterLink>
    </section>

    <div class="toolbar">
      <label>统计周期<select v-model.number="days" @change="load"><option :value="7">近 7 天</option><option :value="30">近 30 天</option><option :value="90">近 90 天</option><option :value="366">近一年</option></select></label>
      <label>反馈状态<select v-model="feedbackStatus" @change="load"><option value="">全部</option><option value="new">待处理</option><option value="reviewing">处理中</option><option value="resolved">已解决</option><option value="closed">已关闭</option></select></label>
      <button type="button" @click="load">刷新</button>
    </div>
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="loading" class="muted">正在加载统计数据…</p>

    <section class="metric-grid">
      <article><span>活跃用户</span><strong>{{ usage?.active_users ?? 0 }}</strong></article>
      <article><span>页面访问</span><strong>{{ usage?.total_page_views ?? 0 }}</strong></article>
      <article><span>API 请求</span><strong>{{ usage?.total_api_requests ?? 0 }}</strong></article>
      <article><span>待处理反馈</span><strong>{{ feedback.filter(item => item.status === 'new').length }}</strong></article>
    </section>

    <section class="panel">
      <div class="panel-title"><h2>用户概览</h2><span>按 API 请求量排序</span></div>
      <div class="table-wrap"><table><thead><tr><th>用户</th><th>页面访问</th><th>API 请求</th></tr></thead><tbody><tr v-for="item in groupedUsers" :key="item.username"><td>{{ item.username }}</td><td>{{ item.pageViews }}</td><td>{{ item.requests }}</td></tr><tr v-if="!groupedUsers.length"><td colspan="3">暂无数据</td></tr></tbody></table></div>
    </section>

    <section class="panel">
      <div class="panel-title"><h2>用户 × 模块</h2><span>成功与失败请求分开统计</span></div>
      <div class="table-wrap"><table><thead><tr><th>用户</th><th>模块</th><th>访问</th><th>请求</th><th>成功</th><th>失败</th><th>最近使用</th></tr></thead><tbody><tr v-for="item in usage?.items || []" :key="`${item.user_id}-${item.module_key}`"><td>{{ item.username }}</td><td>{{ moduleLabels[item.module_key] || item.module_key }}</td><td>{{ item.page_view_count }}</td><td>{{ item.api_request_count }}</td><td>{{ item.api_success_count }}</td><td>{{ item.api_failure_count }}</td><td>{{ formatTime(item.last_used_at) }}</td></tr><tr v-if="!usage?.items.length"><td colspan="7">暂无数据</td></tr></tbody></table></div>
    </section>

    <section class="panel">
      <div class="panel-title"><h2>反馈与吐槽</h2><span>最近 100 条</span></div>
      <div class="feedback-list">
        <article v-for="item in feedback" :key="item.id" class="feedback-card">
          <div class="feedback-meta"><strong>{{ item.username }}</strong><span>{{ categoryLabels[item.category] || item.category }}</span><span>{{ moduleLabels[item.module_key] || item.module_key }}</span><time>{{ formatTime(item.created_at) }}</time></div>
          <p>{{ item.message }}</p><small>{{ item.page_path }} · {{ item.viewport || '未知视口' }}</small>
          <select :value="item.status" @change="changeStatus(item, ($event.target as HTMLSelectElement).value)"><option value="new">待处理</option><option value="reviewing">处理中</option><option value="resolved">已解决</option><option value="closed">已关闭</option></select>
          <b>{{ statusLabels[item.status] || item.status }}</b>
        </article>
        <p v-if="!feedback.length" class="muted">暂无反馈。</p>
      </div>
    </section>
  </main>
</template>

<style scoped>
.analytics-shell { min-height: calc(100vh - 84px); padding: 38px 24px 64px; color:#f8fafc; background: radial-gradient(circle at 10% 0%,rgba(59,130,246,.18),transparent 28%),#070b18; }
.analytics-head,.toolbar,.metric-grid,.panel { width:min(1400px,100%); margin-inline:auto; }
.analytics-head { display:flex; justify-content:space-between; gap:1rem; align-items:start; }
.eyebrow { color:#93c5fd; font-size:.78rem; font-weight:900; letter-spacing:.13em; text-transform:uppercase; }
h1 { margin:.3rem 0 .8rem; font-size:clamp(2rem,4vw,3.5rem); } h2,p { margin-top:0; } .analytics-head p,.muted { color:#94a3b8; }
.back-link,.toolbar button { border:1px solid rgba(148,163,184,.24); border-radius:999px; padding:.7rem 1rem; color:#e2e8f0; background:rgba(15,23,42,.8); text-decoration:none; font:inherit; cursor:pointer; }
.toolbar { display:flex; gap:.8rem; align-items:end; margin-top:1.2rem; padding:1rem; border:1px solid rgba(148,163,184,.16); border-radius:20px; background:rgba(15,23,42,.72); }
.toolbar label { display:grid; gap:.35rem; color:#cbd5e1; font-size:.84rem; }.toolbar select,.feedback-card select { border:1px solid rgba(148,163,184,.24); border-radius:10px; padding:.6rem; color:#fff; background:#111827; }
.metric-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:.9rem; margin-top:1rem; }.metric-grid article,.panel { border:1px solid rgba(148,163,184,.16); border-radius:22px; background:rgba(15,23,42,.76); }.metric-grid article { padding:1.2rem; }.metric-grid span { display:block; color:#94a3b8; }.metric-grid strong { display:block; margin-top:.35rem; font-size:2rem; }
.panel { margin-top:1rem; padding:1.1rem; }.panel-title { display:flex; justify-content:space-between; align-items:center; }.panel-title h2 { margin:0; }.panel-title span { color:#94a3b8; font-size:.85rem; }.table-wrap { overflow:auto; margin-top:1rem; }table { width:100%; border-collapse:collapse; min-width:680px; }th,td { padding:.8rem; border-bottom:1px solid rgba(148,163,184,.12); text-align:left; }th { color:#93c5fd; font-size:.8rem; }td { color:#e2e8f0; }
.feedback-list { display:grid; gap:.8rem; margin-top:1rem; }.feedback-card { position:relative; padding:1rem; border:1px solid rgba(148,163,184,.14); border-radius:16px; background:rgba(2,6,23,.4); }.feedback-meta { display:flex; flex-wrap:wrap; gap:.55rem; align-items:center; }.feedback-meta span { padding:.2rem .5rem; border-radius:999px; color:#bfdbfe; background:rgba(59,130,246,.13); font-size:.78rem; }.feedback-meta time { margin-left:auto; color:#94a3b8; font-size:.8rem; }.feedback-card p { margin:.8rem 0; color:#e2e8f0; white-space:pre-wrap; }.feedback-card small { display:block; margin-bottom:.7rem; color:#64748b; }.feedback-card b { margin-left:.6rem; color:#93c5fd; font-size:.8rem; }.error { width:min(1400px,100%); margin:1rem auto; color:#fca5a5; }
@media(max-width:900px){.metric-grid{grid-template-columns:repeat(2,1fr)}.analytics-head{flex-direction:column}.toolbar{align-items:stretch;flex-direction:column}.toolbar label,.toolbar button{width:100%;box-sizing:border-box}}
@media(max-width:560px){.analytics-shell{padding:28px 14px 48px}.metric-grid{grid-template-columns:1fr 1fr}.feedback-meta time{width:100%;margin-left:0}}
</style>
