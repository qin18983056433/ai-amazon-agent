<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import MarketResearchJobPanel from '../components/MarketResearchJobPanel.vue'
import MarketResearchUploadField from '../components/MarketResearchUploadField.vue'
import {
  createOperationsResearch,
  getMarketResearchJob,
  listMarketResearchJobs,
  type MarketResearchJob,
  type UploadedResearchFile,
} from '../api/marketResearch'

const marketOptions = [
  { code: 'US', label: '美国站' }, { code: 'JP', label: '日本站' }, { code: 'UK', label: '英国站' },
  { code: 'DE', label: '德国站' }, { code: 'FR', label: '法国站' }, { code: 'CA', label: '加拿大站' },
]
const form = reactive({
  productName: '', marketplaces: ['US'] as string[], periodEnd: 'latest',
  keywords: {} as Record<string, string>, categoryIds: {} as Record<string, string>,
  competitors: {} as Record<string, string>, attributes: '', exclusions: '',
  maxAsins: 300, trendMonths: 24,
})
const currentJob = ref<MarketResearchJob | null>(null)
const uploadedFiles = ref<UploadedResearchFile[]>([])
const history = ref<MarketResearchJob[]>([])
const submitting = ref(false)
const error = ref('')
let pollTimer: ReturnType<typeof setInterval> | null = null
const finalStatuses = new Set(['completed', 'partial', 'needs_input', 'failed'])

function splitValues(value: string): string[] {
  return value.split(/[\n,，;；]+/).map((item) => item.trim()).filter(Boolean)
}
function toggleMarket(code: string) {
  const index = form.marketplaces.indexOf(code)
  if (index >= 0) {
    if (form.marketplaces.length > 1) form.marketplaces.splice(index, 1)
  } else form.marketplaces.push(code)
}
function stopPolling() { if (pollTimer) clearInterval(pollTimer); pollTimer = null }
async function refreshJob() {
  if (!currentJob.value) return
  try {
    currentJob.value = await getMarketResearchJob(currentJob.value.id)
    if (finalStatuses.has(currentJob.value.status)) { stopPolling(); await loadHistory() }
  } catch (err) { error.value = err instanceof Error ? err.message : '任务状态获取失败' }
}
function startPolling() { stopPolling(); pollTimer = setInterval(() => void refreshJob(), 5000) }
async function submit() {
  if (!form.productName.trim()) { error.value = '请输入产品名称'; return }
  submitting.value = true; error.value = ''
  try {
    const keywords: Record<string, string[]> = {}
    const categoryIds: Record<string, string> = {}
    const competitorAsins: Record<string, string[]> = {}
    for (const market of form.marketplaces) {
      const keywordValues = splitValues(form.keywords[market] || '')
      const competitorValues = splitValues(form.competitors[market] || '').map((item) => item.toUpperCase())
      if (keywordValues.length) keywords[market] = keywordValues
      if ((form.categoryIds[market] || '').trim()) categoryIds[market] = form.categoryIds[market].trim()
      if (competitorValues.length) competitorAsins[market] = competitorValues
    }
    currentJob.value = await createOperationsResearch({
      product_name: form.productName.trim(), marketplaces: form.marketplaces, period_end: form.periodEnd,
      keywords, category_ids: categoryIds, competitor_asins: competitorAsins,
      attribute_dimensions: splitValues(form.attributes), exclusion_rules: splitValues(form.exclusions),
      max_asins_per_market: form.maxAsins, trend_months: form.trendMonths,
      input_mode: uploadedFiles.value.length ? 'hybrid' : 'mcp_only',
      input_files: uploadedFiles.value.map(({ file_id, role }) => ({ file_id, role })),
    })
    startPolling(); await loadHistory()
  } catch (err) { error.value = err instanceof Error ? err.message : '任务创建失败' }
  finally { submitting.value = false }
}
async function loadHistory() {
  try { history.value = await listMarketResearchJobs('operations') } catch { /* 主表单仍可使用 */ }
}
function openHistory(job: MarketResearchJob) {
  currentJob.value = job; error.value = ''
  if (!finalStatuses.has(job.status)) startPolling(); else stopPolling()
  window.scrollTo({ top: 0, behavior: 'smooth' })
}
onMounted(() => void loadHistory())
onUnmounted(stopPolling)
</script>

<template>
  <main class="research-workspace">
    <div class="research-container">
      <div class="research-topline"><RouterLink class="research-back" to="/workspace/market-research">← 市场调研</RouterLink><span class="research-badge">Operations</span></div>
      <section class="research-hero">
        <div><p class="eyebrow">Market Operations Research</p><h1>市场调研－运营</h1><p>跟踪已有品类的市场需求、竞争结构和属性变化。结论保留数据来源、样本范围与人工复核项。</p></div>
        <div class="source-stack"><span>market-operations-research</span><span>异步任务</span><span>可审计 JSON</span></div>
      </section>
      <div class="research-layout">
        <div>
          <section class="form-panel">
            <div class="panel-title"><h2>创建运营调研</h2><p>类目不明确时 Hermes 会先返回候选项，不会直接消耗类目资源积分。</p></div>
            <form @submit.prevent="submit">
              <div class="field-grid">
                <div class="field full"><label>产品名称 *</label><input v-model="form.productName" maxlength="255" placeholder="例如：办公椅轮、草地钉" /></div>
                <div class="field full"><label>目标站点 *</label><div class="market-picker"><button v-for="market in marketOptions" :key="market.code" type="button" class="market-chip" :class="{active:form.marketplaces.includes(market.code)}" @click="toggleMarket(market.code)">{{ market.label }}</button></div></div>
                <div class="field"><label>数据截止月份</label><input v-model="form.periodEnd" placeholder="latest 或 2026-07" /><small>默认使用最新完整月份</small></div>
                <div class="field"><label>趋势月份</label><select v-model.number="form.trendMonths"><option :value="12">12 个月</option><option :value="24">24 个月</option><option :value="36">36 个月</option></select></div>
                <div class="field"><label>每站最大 ASIN</label><select v-model.number="form.maxAsins"><option :value="100">100</option><option :value="300">300</option><option :value="500">500</option></select></div>
                <div class="field"><label>重点属性（可选）</label><input v-model="form.attributes" placeholder="材质、尺寸、数量、形状" /></div>
                <div class="field full"><label>排除规则（可选）</label><textarea v-model="form.exclusions" placeholder="每行一条，例如：排除仅售配件的商品"></textarea></div>
                <div class="field full"><MarketResearchUploadField v-model="uploadedFiles" research-type="operations" /></div>
                <div v-for="market in form.marketplaces" :key="market" class="field full market-fields">
                  <header><strong>{{ marketOptions.find(item=>item.code===market)?.label }}</strong><span>{{ market === 'JP' ? '可能使用 SellerSprite 样本数据' : '优先使用 Xiyou 类目数据' }}</span></header>
                  <div class="field-grid">
                    <div class="field"><label>关键词</label><input v-model="form.keywords[market]" placeholder="可用逗号分隔" /></div>
                    <div class="field"><label>已知类目 ID</label><input v-model="form.categoryIds[market]" placeholder="没有可留空，由 Hermes 搜索" /></div>
                    <div class="field full"><label>竞品 ASIN</label><textarea v-model="form.competitors[market]" placeholder="每行或逗号分隔"></textarea></div>
                  </div>
                </div>
              </div>
              <button class="submit-button" type="submit" :disabled="submitting">{{ submitting ? '正在创建…' : '开始运营调研' }}</button>
              <p v-if="error" class="form-error">{{ error }}</p>
            </form>
          </section>
          <MarketResearchJobPanel :job="currentJob" />
        </div>
        <aside class="history-panel"><div class="panel-title"><h2>最近任务</h2><p>任务在后台执行，重新进入页面仍可查看。</p></div><div class="history-list"><button v-for="job in history" :key="job.id" class="history-item" @click="openHistory(job)"><strong>{{ job.product_name }}</strong><span>{{ job.status }} · {{ new Date(job.created_at).toLocaleString('zh-CN') }}</span></button><p v-if="!history.length" class="empty-history">暂无运营调研任务</p></div></aside>
      </div>
    </div>
  </main>
</template>

<style>@import '../styles/market-research.css';</style>
