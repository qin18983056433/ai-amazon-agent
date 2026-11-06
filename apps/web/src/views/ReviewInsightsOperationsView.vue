<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { abandonReviewJob, cancelReviewJob, createReviewJob, createReviewJobs, downloadReviewFile, getCompletedMarketResearchJobs, getMarketResearchSegments, getMarketSegmentAsins, getReviewJob, listReviewJobs, pauseReviewJob, retryReviewJob, type MarketResearchJobSummary, type ReviewJobOptions, type ReviewJobStatus, type ReviewModelChoice } from '../api/reviewIntelligenceJobs'
import AiAssistantOrb from '../components/AiAssistantOrb.vue'
import { generateAlexQuestions, getAlexQuestions, type AlexQuestionItem } from '../api/reviewIntelligenceJobs'
import { fetchMe } from '../api/auth'

const options = reactive<ReviewJobOptions>({
  source_mode: 'mcp', marketplace: 'US', product_asin: '', competitor_asins: [], file_asins: [], analysis_mode: 'FULL', model_choice: 'local_qwen',
  time_window: '36m', start_date: null, end_date: null, include_missing_dates: true, max_reviews_per_asin: 500, variant_mode: 'separate_children',
  fetch_product_detail: true, auto_competitors: 0, fetch_keyword_overview: false, fetch_keyword_detail: false,
  competitor_children: false, fetch_sales_trend: false, sales_trend_months: 12, keyword_enrichment_limit: 20,
  max_batch_tokens: 50000, max_reviews_per_batch: 50, concurrency: 4, timeout_seconds: 300, max_attempts: 2,
  mcp_requests_per_minute: 40,
  cache_mode: 'prefer', cache_ttl_hours: 720, checkpoint_pages: 5, dynamic_scheduling: true, execution_owner: 'local_skill_worker', hermes_rescue: true,
  market_job_id: '', market_segment: '', market_top_n: 20, market_analysis_mode: 'manual'
})
const MODEL_OPTIONS: Array<{ value: ReviewModelChoice; label: string; short: string; adminOnly?: boolean }> = [
  { value: 'local_qwen', label: 'Qwen 3.8 27B（本地）', short: 'Qwen 27B' },
  { value: 'deepseek_v4_1_flash', label: 'DeepSeek V4.1 Flash', short: 'DeepSeek V4.1' },
  { value: 'gpt_6_1_sol', label: 'GPT 6.1 Sol（管理员）', short: 'GPT 6.1', adminOnly: true },
]
const isAdmin = ref(false)
const selectedModels = ref<ReviewModelChoice[]>(['local_qwen'])
const batchJobs = ref<Array<{ model: ReviewModelChoice; job: ReviewJobStatus }>>([])
const batchId = ref('')
const competitorText = ref('')
const files = ref<File[]>([])
const route = useRoute()
const isEmbed = computed(() => String(route.query.embed || '') === '1')
const availableModelOptions = computed(() => MODEL_OPTIONS.filter(item => isAdmin.value || !item.adminOnly))
const selectedModelLabels = computed(() => availableModelOptions.value
  .filter(item => selectedModels.value.includes(item.value))
  .map(item => item.short))
const selectedModelSummary = computed(() => {
  if (!selectedModelLabels.value.length) return '请选择分析模型'
  return selectedModelLabels.value.length === 1
    ? selectedModelLabels.value[0]
    : `已选 ${selectedModelLabels.value.length} 个：${selectedModelLabels.value.join(' / ')}`
})
const submissionModels = computed<ReviewModelChoice[]>(() => {
  if (!isAdmin.value) return [options.model_choice]
  return selectedModels.value.filter(model => availableModelOptions.value.some(item => item.value === model))
})
function modelLabel(value: string | undefined) {
  return MODEL_OPTIONS.find(item => item.value === value)?.short || value || '未知模型'
}
function jobStatusLabel(value: string) {
  return ({
    queued: '排队中', running: '分析中', completed: '已完成', failed: '失败',
    paused: '已暂停', cancelled: '已取消', abandoned: '已放弃',
  } as Record<string, string>)[value] || value
}

// 持久化：刷新不丢配置
let STORAGE_KEY = ''
function restoreConfig() {
try {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (saved) {
    const parsed = JSON.parse(saved)
    Object.assign(options, parsed.options || {})
    competitorText.value = parsed.competitorText || ''
    // 历史页面状态不能让新任务静默强刷 MCP 或恢复已下线模型。
    options.cache_mode = 'prefer'
    options.cache_ttl_hours = 720
    // 子 ASIN 是型号筛选的基础，始终固定展开，不允许旧配置关闭。
    options.variant_mode = 'separate_children'
    if (['deepseek_v4_flash', 'deepseek_v4_pro'].includes(String(options.model_choice))) {
      options.model_choice = 'deepseek_v4_1_flash'
    }
    const allowedModels = new Set(availableModelOptions.value.map(item => item.value))
    if (!allowedModels.has(options.model_choice)) options.model_choice = 'local_qwen'
    const restoredModels = Array.isArray(parsed.selectedModels)
      ? parsed.selectedModels.filter((model: unknown): model is ReviewModelChoice => allowedModels.has(model as ReviewModelChoice))
      : []
    selectedModels.value = restoredModels.length
      ? restoredModels
      : allowedModels.has(options.model_choice) ? [options.model_choice] : ['local_qwen']
    if (isAdmin.value) options.model_choice = selectedModels.value[0] || options.model_choice
  }
} catch { /* ignore */ }
}
watch([options, competitorText, selectedModels], () => {
  if (!STORAGE_KEY) return
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      options: { ...options }, competitorText: competitorText.value, selectedModels: selectedModels.value,
    }))
  } catch { /* ignore */ }
}, { deep: true })
watch(selectedModels, (models) => {
  if (isAdmin.value && models.length) options.model_choice = models[0]
}, { deep: true })
const job = ref<ReviewJobStatus | null>(null)
const error = ref('')
const ignoredAsins = ref<string[]>([])
const busy = ref(false)
const resuming = ref(false)
const resumeModelChoice = ref<ReviewJobOptions['model_choice']>('local_qwen')
const resumeExecutionOwner = ref<ReviewJobOptions['execution_owner']>('local_skill_worker')
const enrichmentDrawer = ref(false)
const resumeDefaultsJobId = ref('')
const advanced = ref(false)

// 市场调研选择
const marketJobs = ref<MarketResearchJobSummary[]>([])
const marketSegments = ref<string[]>([])
const marketAsins = ref<string[]>([])
const lastMarketImportedAsins = ref<string[]>([])
const marketImportMessage = ref('')
const activeMarketJob = computed(() => marketJobs.value.find(item => String(item.job_id || item.id) === String(options.market_job_id || '')))
const targetAsinCount = computed(() => {
  const backendCount = Number((job.value?.metrics as any)?.total_asin_count || 0)
  if (backendCount > 0) return backendCount
  if (options.market_analysis_mode === 'market' && marketAsins.value.length > 0) return marketAsins.value.length
  return 1 + (options.competitor_asins || []).length
})

// 问答集：两个模型出题 + 去重；生成后自动写入总报表「问答集」表，人工问答与自动问答共用同一份题
const questionSet = ref<AlexQuestionItem[]>([])
const generatingQuestions = ref(false)
const generalQuestionCount = computed(() => questionSet.value.filter((item) => item?.类型 === '通用').length)

async function loadQuestionSet() {
  if (!job.value?.job_id) { questionSet.value = []; return }
  try {
    const result = await getAlexQuestions(job.value.job_id)
    questionSet.value = Array.isArray(result?.items) ? result.items : []
  } catch {
    questionSet.value = []
  }
}

async function generateQuestionSet() {
  if (!job.value?.job_id || generatingQuestions.value) return
  generatingQuestions.value = true
  try {
    const result = await generateAlexQuestions(job.value.job_id)
    questionSet.value = Array.isArray(result?.items) ? result.items : []
    job.value = await getReviewJob(job.value.job_id)
  } catch (e: any) {
    window.alert(`问答集生成失败：${String(e?.message || e || '')}`)
  } finally {
    generatingQuestions.value = false
  }
}

onMounted(() => { loadQuestionSet() })
watch(() => job.value?.job_id, () => { loadQuestionSet() })

async function loadMarketJobs() {
  try {
    marketJobs.value = await getCompletedMarketResearchJobs()
    const routeJobId = String(route.query.market_job_id || '').trim()
    const preferred = marketJobs.value.find(item => String(item.job_id || item.id) === routeJobId) || marketJobs.value[0]
    if (preferred) {
      options.market_job_id = String(preferred.job_id || preferred.id)
      await loadMarketSegments()
    }
  } catch (e) {
    console.error('加载市场调研任务失败', e)
  }
}

async function loadMarketSegments() {
  marketSegments.value = []
  marketAsins.value = []
  marketImportMessage.value = ''
  if (!options.market_job_id) return
  try {
    marketSegments.value = await getMarketResearchSegments(options.market_job_id)
    if (options.market_segment && marketSegments.value.includes(options.market_segment)) {
      await loadMarketAsins()
    } else {
      options.market_segment = ''
    }
  } catch (e) {
    console.error('加载细分市场失败', e)
  }
}

async function loadMarketAsins() {
  if (!options.market_job_id || !options.market_segment) return
  marketImportMessage.value = '正在读取该市场的 ASIN…'
  try {
    const items = await getMarketSegmentAsins(options.market_job_id, options.market_segment)
    marketAsins.value = items
      .map((item: unknown) => typeof item === 'string' ? item : String((item as { asin?: unknown })?.asin || ''))
      .map((asin: string) => asin.trim().toUpperCase())
      .filter((asin: string) => /^[A-Z0-9]{10}$/.test(asin))
    if (!marketAsins.value.length) {
      marketImportMessage.value = '该细分市场暂无 ASIN 样本，不会覆盖上方的人工输入。'
      return
    }
    // 市场分析不区分产品/竞品：首个 ASIN 仅用于兼容现有任务入口，其余全部同等纳入分析。
    options.product_asin = marketAsins.value[0]
    competitorText.value = marketAsins.value.slice(1).join(', ')
    lastMarketImportedAsins.value = [...marketAsins.value]
    options.market_analysis_mode = 'market'
    marketImportMessage.value = `已导入 ${marketAsins.value.length} 个 ASIN，可直接继续评论分析。`
  } catch (e) {
    marketImportMessage.value = '读取该市场 ASIN 失败，请稍后重试。'
    console.error('加载市场 ASIN 失败', e)
  }
}

watch(() => options.market_segment, (segment) => {
  const imported = new Set(lastMarketImportedAsins.value)
  if (imported.has(options.product_asin.trim().toUpperCase())) options.product_asin = ''
  competitorText.value = normalizeAsins(competitorText.value).filter(asin => !imported.has(asin)).join(', ')
  lastMarketImportedAsins.value = []
  marketAsins.value = []
  marketImportMessage.value = ''
  options.market_analysis_mode = segment ? 'market' : 'manual'
  if (segment) void loadMarketAsins()
})

// 细分市场只属于「细分市场 / ASIN 自动抓取」入口：切到评论文件导入（mixed/xlsx）时清空，
// 避免残留的 market_job_id/segment 让后端仍按细分条件过滤。
watch(() => options.source_mode, (mode) => {
  if (mode === 'mcp') return
  if (!options.market_job_id && !options.market_segment) return
  options.market_job_id = ''
  options.market_segment = ''   // 触发上面的 watcher：market_analysis_mode → 'manual'
  marketSegments.value = []
  marketImportMessage.value = ''
})

// 自动从市场调研任务同步站点，不用手动选
watch(activeMarketJob, (job) => {
  if (job?.marketplace || job?.site) {
    options.marketplace = String(job.marketplace || job.site).toUpperCase()
  }
})
let pollTimer: number | undefined
let failedPollCount = 0
let terminalSyncDone = false
let lastBatchRefreshAt = 0
let JOB_STORAGE_KEY = ''

const needsFiles = computed(() => options.source_mode !== 'mcp')
const canStart = computed(() => !busy.value && submissionModels.value.length > 0)
const estimatedMcpRequests = computed(() => Math.ceil(options.max_reviews_per_asin / 10) * (1 + normalizeAsins(competitorText.value).length))
const hermesStageReviews = computed(() => Array.isArray(job.value?.metrics?.hermes_stage_reviews) ? job.value!.metrics.hermes_stage_reviews.slice(-6) : [])
const hermesStageLabels: Record<string, string> = {
  data_acquisition: '数据获取', cleaning_and_planning: '清洗与规划', model_analysis: '模型分析',
  aggregation: '标签归并', report_generation: '报告生成', final_quality_gate: '最终质检',
}
const sourceLabels = { mcp: '细分市场 / ASIN 自动抓取', mixed: '评论文件导入（可 MCP 补全）' }
const downloadLabels: Record<string, string> = {
  report_xlsx: '下载中文业务报告', raw_xlsx: '下载原始数据表', markdown: '下载分析总结 MD',
  hermes_diagnostic: '下载 Hermes 故障诊断', hermes_patch_advice: '下载 Hermes 补丁建议',
}
const modelLoadAdvice = computed(() => {
  const models = submissionModels.value
  if (models.length > 1) return `已选 ${models.length} 个模型：提交后会分别创建独立任务并进入各自通道，可并行执行后对比报告。`
  if (models[0] === 'deepseek_v4_1_flash') return 'DeepSeek V4.1 Flash：用于批量评论提取，已关闭思考以提升速度和结构化成功率。'
  if (models[0] === 'gpt_6_1_sol' || models[0] === 'gpt_5_6_sol') return 'GPT 6.1 Sol：使用云端通道，管理员专享，适合与本地/DeepSeek 结果做对照。'
  if (options.max_reviews_per_batch > 40) return '性能模式：Flash 可按 50 条运行；Pro和本地模型会自动采用更保守的批次。'
  if (options.max_reviews_per_batch <= 15 && options.concurrency <= 1) return '稳定模式：当前 Qwen 27B 推荐 15 条/批、1 并发；系统提供 32K 输出预算，截断时自动升至 48K。'
  return '均衡模式：建议观察首次任务的超时和重试情况。'
})
const overviewGroups = computed(() => {
  const summary = job.value?.summary as any
  if (!summary) return []
  const source = (key: string) => Array.isArray(summary[key]) ? summary[key] : []
  const profile = source('consumer_profile')
  const rateOf = (item: any) => Number(item?.rate ?? item?.占比 ?? item?.category_rate ?? item?.mention_rate ?? 0)
  const countOf = (item: any) => Number(item?.count ?? item?.mention_count ?? item?.提及次数 ?? 0)
  const profileGroup = (key: string, title: string, icon: string) => {
    const rows = profile.filter((item: any) => String(item?.dimension || item?.画像维度 || '').trim() === key || String(item?.dimension || item?.画像维度 || '').trim() === `使用${key}`)
    const merged = new Map<string, any>()
    rows.forEach((item: any) => {
      const name = String(item?.name || item?.描述 || item?.label || '暂无可用数据').trim()
      const current = merged.get(name)
      if (!current) merged.set(name, { ...item, name, count: countOf(item), fine_labels: item.fine_labels || [] })
      else {
        current.count = countOf(current) + countOf(item)
        current.fine_labels = [...(Array.isArray(current.fine_labels) ? current.fine_labels : []), ...(Array.isArray(item.fine_labels) ? item.fine_labels : [])]
      }
    })
    const mergedRows = [...merged.values()]
    const total = mergedRows.reduce((sum, item) => sum + countOf(item), 0)
    mergedRows.forEach(item => { item.rate = total > 0 ? countOf(item) / total : 0 })
    return { key: `profile-${key}`, title, icon, tone: 'persona', items: mergedRows.sort((a: any, b: any) => rateOf(b) - rateOf(a) || countOf(b) - countOf(a)) }
  }
  const sorted = (items: any[]) => [...items].sort((a, b) => rateOf(b) - rateOf(a) || countOf(b) - countOf(a))
  const mergeMotives = (items: any[]) => {
    const merged = new Map<string, any>()
    items.forEach((item: any) => {
      const name = String(item?.name || item?.描述 || item?.label || item?.购买动机 || '').trim()
      if (!name) return
      const current = merged.get(name)
      if (!current) merged.set(name, { ...item, name, count: countOf(item), fine_labels: item.fine_labels || [] })
      else {
        current.count = countOf(current) + countOf(item)
        current.fine_labels = [...(Array.isArray(current.fine_labels) ? current.fine_labels : []), ...(Array.isArray(item.fine_labels) ? item.fine_labels : [])]
      }
    })
    const rows = [...merged.values()]
    const total = rows.reduce((sum, item) => sum + countOf(item), 0)
    rows.forEach(item => { item.rate = total > 0 ? countOf(item) / total : 0 })
    return sorted(rows)
  }
  const groups = [
    ...(profile.length ? [profileGroup('人物特征', '人物特征', '♙'), profileGroup('时刻', '使用时刻', '◷'), profileGroup('地点', '使用地点', '⌖'), profileGroup('行为', '行为', '↗'), { key: 'scene', title: '使用场景', icon: '⌖', tone: 'scene', items: sorted(source('top_scenes')) }] : [
      { key: 'persona', title: '消费者画像', icon: '♙', tone: 'persona', items: source('top_personas') },
      { key: 'scene', title: '使用场景', icon: '⌖', tone: 'scene', items: source('top_scenes') },
    ]),
    { key: 'unmet', title: '未满足的需求', icon: '↗', tone: 'unmet', items: sorted(source('top_unmet')) },
    { key: 'selling', title: '好评', icon: '＋', tone: 'selling', items: sorted(source('top_selling')) },
    { key: 'pain', title: '差评', icon: '−', tone: 'pain', items: sorted(source('top_pains')) },
    { key: 'difference', title: '购买动机', icon: '▣', tone: 'difference', items: mergeMotives(source('purchase_motives')) },
  ]
  // 购买动机必须有真实来源（问答/评论需求洞察或有效对比数据）；
  // 没有数据时不渲染空板块，避免把比较结果误当成购买动机。
  return groups.filter(group => group.key !== 'difference' || group.items.length > 0)
})
const overviewExpanded = ref<Record<string, boolean>>({})
const overviewExpansionKey = (key: string) => (key.startsWith('profile-') ? 'profile-all' : key)
const overviewExpandedVisible = (group: any) => group.items.slice(0, overviewExpanded.value[overviewExpansionKey(group.key)] ? 10 : 5)
const toggleOverview = (key: string) => {
  const target = overviewExpansionKey(key)
  overviewExpanded.value = { ...overviewExpanded.value, [target]: !overviewExpanded.value[target] }
}
const overviewPercent = (item: any) => `${(Number(item?.rate || 0) * 100).toFixed(2)}%`
const profileOverviewGroups = computed(() => overviewGroups.value.filter(group => group.key.startsWith('profile-')))
const nonProfileOverviewGroups = computed(() => overviewGroups.value.filter(group => !group.key.startsWith('profile-')))
const overviewReason = (item: any) => {
  const fine = Array.isArray(item?.fine_labels)
    ? item.fine_labels.filter((entry: any) => entry?.name).map((entry: any) => `${entry.name}（${entry.count || 0}次）`).join('、')
    : ''
  return String(item?.overall_reason || item?.reason || item?.summary || item?.description || (fine ? `涉及细标签：${fine}` : ''))
}
const overviewMotiveReason = (item: any) => {
  const fine = Array.isArray(item?.fine_labels)
    ? item.fine_labels.filter((entry: any) => entry?.name || entry?.fine_label_zh || entry?.fine_label_en).sort((a: any, b: any) => Number(b?.count || b?.mention_count || 0) - Number(a?.count || a?.mention_count || 0)).slice(0, 5).map((entry: any) => `${entry.name || entry.fine_label_zh || entry.fine_label_en}（${entry.count || entry.mention_count || 0}次）`).join('、')
    : String(item?.fine_labels || item?.细标签 || '')
  return fine ? `细标签：${fine}` : String(item?.description || item?.summary || item?.reason || '暂无细标签描述')
}

function onFiles(event: Event) {
  files.value = Array.from((event.target as HTMLInputElement).files || [])
}
function normalizeAsins(value: string) {
  return [...new Set(value.split(/[\s,，;；、]+/).map(x => x.trim().toUpperCase()).filter(Boolean))]
}
function syncResumeDefaults(value: ReviewJobStatus) {
  if (!['failed', 'paused'].includes(value.status) || resumeDefaultsJobId.value === value.job_id) return
  const model = value.metrics?.model_choice
  const owner = value.metrics?.resume_execution_owner || value.executor
  const normalizedModel = ['deepseek_v4_flash', 'deepseek_v4_pro'].includes(String(model)) ? 'deepseek_v4_1_flash' : model
  if (availableModelOptions.value.some(item => item.value === normalizedModel)) {
    resumeModelChoice.value = normalizedModel as ReviewJobOptions['model_choice']
  }
  if (owner === 'hermes' || owner === 'local_skill_worker') resumeExecutionOwner.value = owner
  resumeDefaultsJobId.value = value.job_id
}
async function refresh() {
  if (!job.value) return
  try {
    job.value = await getReviewJob(job.value.job_id)
    const batchIndex = batchJobs.value.findIndex(item => item.job.job_id === job.value?.job_id)
    if (batchIndex >= 0) {
      batchJobs.value[batchIndex] = { ...batchJobs.value[batchIndex], job: job.value }
    }
    syncResumeDefaults(job.value)
    localStorage.setItem(JOB_STORAGE_KEY, job.value.job_id)
    if (['completed', 'cancelled', 'abandoned', 'paused'].includes(job.value.status)) {
      busy.value = false
      if (pollTimer) window.clearInterval(pollTimer)
      pollTimer = undefined
      failedPollCount = 0
      // 终态再做一次延迟同步，覆盖报告生成刚完成但状态先落盘的竞态。
      if (!terminalSyncDone) {
        terminalSyncDone = true
        window.setTimeout(() => { void refresh() }, 500)
      }
    } else if (job.value.status === 'failed') {
      busy.value = false
      failedPollCount += 1
      if (failedPollCount >= 200 && pollTimer) {
        window.clearInterval(pollTimer)
        pollTimer = undefined
      }
    } else {
      failedPollCount = 0
      terminalSyncDone = false
    }
    void refreshBatchJobs()
  } catch (e) { error.value = e instanceof Error ? e.message : '读取任务状态失败' }
}
async function refreshBatchJobs() {
  if (batchJobs.value.length < 2 || Date.now() - lastBatchRefreshAt < 8000) return
  lastBatchRefreshAt = Date.now()
  batchJobs.value = await Promise.all(batchJobs.value.map(async (entry) => {
    try {
      return { ...entry, job: await getReviewJob(entry.job.job_id) }
    } catch {
      return entry
    }
  }))
}
async function openBatchJob(item: { model: ReviewModelChoice; job: ReviewJobStatus }) {
  error.value = ''
  try {
    const next = await getReviewJob(item.job.job_id)
    job.value = next
    const index = batchJobs.value.findIndex(entry => entry.job.job_id === next.job_id)
    if (index >= 0) batchJobs.value[index] = { ...batchJobs.value[index], job: next }
    localStorage.setItem(JOB_STORAGE_KEY, next.job_id)
    syncResumeDefaults(next)
    terminalSyncDone = false
    failedPollCount = 0
    busy.value = !['completed', 'failed', 'cancelled', 'abandoned', 'paused'].includes(next.status)
    if (busy.value) {
      startPolling()
    } else if (pollTimer) {
      window.clearInterval(pollTimer)
      pollTimer = undefined
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '打开模型任务失败'
  }
}

async function restoreBatchGroup() {
  const batch = String((job.value?.metrics as Record<string, unknown> | undefined)?.batch_id || '')
  if (!batch) return
  batchId.value = batch
  if (batchJobs.value.length > 1) return
  try {
    const items = await listReviewJobs(200)
    const siblings = items.filter(item => item.batch_id === batch)
    if (siblings.length < 2) return
    const entries = await Promise.all(siblings.map(async item => ({
      model: (item.model_choice || 'local_qwen') as ReviewModelChoice,
      job: await getReviewJob(item.job_id),
    })))
    batchJobs.value = entries
  } catch {
    batchJobs.value = []
  }
}
function onBatchSwitch(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  const entry = batchJobs.value.find(item => item.job.job_id === value)
  if (entry) void openBatchJob(entry)
}

function startPolling() {
  if (pollTimer) window.clearInterval(pollTimer)
  pollTimer = window.setInterval(refresh, 1500)
}
async function start() {
  error.value = ''
  const models = submissionModels.value
  if (!models.length) {
    error.value = '请至少勾选 1 个分析模型。'
    return
  }
  // ASIN 不设数量与位置限制：产品框 + 竞品框合并清洗，格式不对的忽略并在页面提示（不阻断）；
  // 产品 ASIN 留空时自动取第一个，所以「只贴一串 ASIN」也能直接跑，1 个或 100 个都行。
  const rawTokens = normalizeAsins([options.product_asin, competitorText.value].join(','))
  const validAsins = rawTokens.filter(asin => /^[A-Z0-9]{10}$/.test(asin))
  ignoredAsins.value = rawTokens.filter(asin => !/^[A-Z0-9]{10}$/.test(asin))
  const fileOnlyMode = options.source_mode !== 'mcp' && files.value.length > 0
  if (!validAsins.length && !fileOnlyMode) {
    error.value = '请至少输入 1 个 10 位 ASIN（产品、竞品都行；数量不限）。'
    return
  }
  // 只上传文件时允许 ASIN 留空，由后端从文件里的 ASIN 列自动识别
  const duplicated = validAsins.length !== rawTokens.length
  options.product_asin = validAsins[0] || ''
  competitorText.value = validAsins.slice(1).join(', ')
  if (duplicated && ignoredAsins.value.length) {
    console.warn('已忽略非 10 位 ASIN：', ignoredAsins.value)
  }
  if (options.source_mode === 'xlsx' && files.value.length === 0) {
    error.value = 'XLSX 模式需要评论文件。页面刷新后浏览器不会保留本地文件，请重新选择 XLSX / CSV。'
    return
  }
  busy.value = true
  options.product_asin = options.product_asin.trim().toUpperCase()
  if (options.time_window === 'custom' && (!options.start_date || !options.end_date || options.start_date > options.end_date)) {
    busy.value = false
    error.value = '自定义时间范围需要填写有效的开始日期和结束日期。'
    return
  }
  if (options.time_window !== 'custom') {
    options.start_date = null
    options.end_date = null
  }
  options.competitor_asins = normalizeAsins(competitorText.value).filter(asin => /^[A-Z0-9]{10}$/.test(asin))
  const selectedAsins = [options.product_asin, ...options.competitor_asins]
  const imported = new Set(lastMarketImportedAsins.value)
  // 手动改过输入后，不得继续携带旧细分市场条件。
  if (!options.market_segment || !imported.size || selectedAsins.length !== imported.size || selectedAsins.some(asin => !imported.has(asin))) {
    options.market_analysis_mode = 'manual'
  }
  // 商品详情是人工 ASIN 模式的固定步骤；市场调研模式直接使用市场属性，
  // 不额外调用西柚详情或模型补充。
  // 页面配置固定为开启；后端会在市场模式下跳过西柚详情调用。
  options.fetch_product_detail = true
  options.file_asins = [options.product_asin, ...options.competitor_asins].slice(0, files.value.length)
  try {
    if (models.length > 1) {
      const batch = await createReviewJobs({ ...options, model_choice: models[0] }, models, files.value)
      batchId.value = batch.batch_id
      batchJobs.value = batch.jobs.map((created, index) => ({
        model: (created.metrics?.model_choice as ReviewModelChoice | undefined) || models[index],
        job: created,
      }))
      lastBatchRefreshAt = Date.now()
      job.value = batch.jobs[0]
    } else {
      batchId.value = ''
      batchJobs.value = []
      lastBatchRefreshAt = 0
      job.value = await createReviewJob({ ...options, model_choice: models[0] }, files.value)
    }
    // “强制刷新”只对本次提交生效，避免下一次测试因持久化配置重复消耗 MCP。
    if (options.cache_mode === 'refresh') options.cache_mode = 'prefer'
    localStorage.setItem(JOB_STORAGE_KEY, job.value.job_id)
    failedPollCount = 0
  terminalSyncDone = false
    startPolling()
  } catch (e) {
    busy.value = false
    error.value = e instanceof Error ? e.message : '创建分析任务失败'
  }
}
async function cancelQueued() {
  if (!job.value) return
  try {
    job.value = await cancelReviewJob(job.value.job_id)
    busy.value = false
    if (pollTimer) window.clearInterval(pollTimer)
    pollTimer = undefined
  } catch (e) {
    error.value = e instanceof Error ? e.message : '取消排队失败'
  }
}
async function pauseRunning() {
  if (!job.value || job.value.status !== 'running') return
  error.value = ''
  try {
    job.value = await pauseReviewJob(job.value.job_id)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '暂停任务失败'
  }
}
async function abandonCurrent() {
  if (!job.value || ['completed', 'cancelled', 'abandoned'].includes(job.value.status)) return
  if (!window.confirm('确认放弃这个任务？执行进程会停止，任务不可续跑；缓存和日志仍会保留。')) return
  error.value = ''
  try {
    job.value = await abandonReviewJob(job.value.job_id)
    busy.value = false
    if (pollTimer) window.clearInterval(pollTimer)
    pollTimer = undefined
  } catch (e) {
    error.value = e instanceof Error ? e.message : '放弃任务失败'
  }
}
async function resumeFromCheckpoint() {
  if (!job.value || resuming.value) return
  resuming.value = true
  error.value = ''
  try {
    job.value = await retryReviewJob(job.value.job_id, resumeModelChoice.value, resumeExecutionOwner.value)
    busy.value = true
    failedPollCount = 0
    startPolling()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '断点续跑失败'
  } finally {
    resuming.value = false
  }
}
function barWidth(value: number) { return `${Math.max(5, Math.min(100, value * 100))}%` }
async function download(path: string) {
  error.value = ''
  try { await downloadReviewFile(path) }
  catch (e) { error.value = e instanceof Error ? e.message : '下载失败' }
}
onMounted(async () => {
  try {
    const user = await fetchMe()
    isAdmin.value = Boolean(user.is_superuser)
    STORAGE_KEY = `review-config-v3:user:${user.id}`
    JOB_STORAGE_KEY = `review-intelligence:last-job-id:user:${user.id}`
    restoreConfig()
  } catch {
    error.value = '登录状态无效，请重新登录'
    return
  }
  await loadMarketJobs()
  // 支持用网址直接打开某个任务：/workspace/review-insights/operations?job=<任务编号>
  // 页面原来只认 localStorage 里那一个 id，新跑完的任务得靠改浏览器存储才能显示。
  const queryJobId = String(route.query.job || route.query.review_job_id || '').trim()
  if (queryJobId) {
    // 历史记录的"查看"：允许跨用户打开
    try {
      job.value = await getReviewJob(queryJobId)
      syncResumeDefaults(job.value)
      await restoreBatchGroup()
      busy.value = !['completed', 'failed', 'cancelled', 'abandoned', 'paused'].includes(job.value.status)
      if (!['completed', 'cancelled', 'abandoned', 'paused'].includes(job.value.status)) startPolling()
      const mine = await listReviewJobs(200, true).catch(() => [])
      if (mine.some(item => item.job_id === queryJobId)) localStorage.setItem(JOB_STORAGE_KEY, queryJobId)
      else localStorage.removeItem(JOB_STORAGE_KEY)
    } catch {
      job.value = null
      error.value = `找不到任务 ${queryJobId}，可能已被删除`
    }
    return
  }
  // 普通打开：只展示当前用户自己的任务
  let mineJobs: Awaited<ReturnType<typeof listReviewJobs>> = []
  try { mineJobs = await listReviewJobs(200, true) } catch { mineJobs = [] }
  // 优先展示正在排队/运行的任务，避免刷新或切页后进度被历史任务顶掉；
  // 没有运行中的任务时，才回退到最近一次跑完的任务。
  const candidate =
    mineJobs.find(item => ['queued', 'running'].includes(String(item.status)))
    || mineJobs.find(item => ['completed', 'completed_partial'].includes(String(item.status)))
  if (!candidate) {
    job.value = null
    localStorage.removeItem(JOB_STORAGE_KEY)
    return
  }
  try {
    job.value = await getReviewJob(candidate.job_id)
    localStorage.setItem(JOB_STORAGE_KEY, candidate.job_id)
    syncResumeDefaults(job.value)
    await restoreBatchGroup()
    busy.value = !['completed', 'failed', 'cancelled', 'abandoned', 'paused'].includes(job.value.status)
    if (!['completed', 'cancelled', 'abandoned', 'paused'].includes(job.value.status)) startPolling()
  } catch {
    job.value = null
    localStorage.removeItem(JOB_STORAGE_KEY)
  }
})
onBeforeUnmount(() => { if (pollTimer) window.clearInterval(pollTimer) })
</script>

<template>
  <main class="review-page" :class="{ 'embed-mode': isEmbed }">
    <div class="review-topline">
      <RouterLink class="review-back" to="/workspace/review-insights">← 返回评论分析</RouterLink>
      <span class="review-badge">Review Intelligence</span>
    </div>
    <header class="hero">
      <div><p class="eyebrow">REVIEW INTELLIGENCE SKILL</p><h1>亚马逊评论洞察</h1><p>导入评论或输入 ASIN，由所选接管方式运行同一套 Skill，完成标签归一、产品竞品对比和中文业务报告。</p></div>
      <span class="status-dot">文件任务</span>
    </header>

    <section class="panel input-panel">
      <div class="section-title"><div><span>01</span><h2>数据来源</h2></div><small>选择分析入口</small></div>

      <!-- 数据入口切换 -->
      <div class="segmented">
        <button v-for="(_, mode) in sourceLabels" :key="mode" :class="{ active: options.source_mode === mode }" @click="options.source_mode = mode">{{ sourceLabels[mode] }}</button>
      </div>
      <label v-if="needsFiles" class="drop-zone">
        <input type="file" multiple accept=".xlsx,.csv" @change="onFiles" />
        <b>上传 XLSX / CSV 评论文件（可选）</b>
        <span>{{ files.length ? `已选择 ${files.length} 个文件：${files.map(f => f.name).join('、')}` : '不传文件也可以：评论会按 ASIN 从 RAG 库/MCP 自动取（库里已有的直接复用，没有的现抓并入库）；传了文件就只分析文件里的评论（不再从 RAG/MCP 补）' }}</span>
      </label>

      <!-- 产品 ASIN 输入 -->
      <div class="asin-input-section">
        <label class="full-width">
          <span>产品 ASIN（可留空，数量不限）</span>
          <input v-model="options.product_asin" placeholder="例如 B0XXXXXXXX（可留空，会自动取下方 ASIN 列表的第一个）" class="asin-input" />
        </label>
        <label class="full-width">
          <span>竞品 ASIN / 手动补充（数量不限，1 个或上百个都行）</span>
          <input v-model="competitorText" placeholder="用逗号、空格或换行分隔，可一次粘贴多个 ASIN" class="asin-input" />
        </label>
      </div>

      <!-- 市场调研快捷导入（仅「细分市场 / ASIN 自动抓取」入口；评论文件导入不出现） -->
      <div v-if="options.source_mode === 'mcp'" class="market-research-card">
        <div class="market-header">
          <h3>当前市场（市场调研导入）</h3>
          <span class="market-badge">可选</span>
        </div>
        <p class="market-desc">先选市场调研任务，再选细分市场；选定后自动读取该细分的 ASIN 列表并进入正常评论分析流程，不选则使用下方手动输入的 ASIN。</p>
        <p v-if="activeMarketJob" class="market-source">当前任务：{{ activeMarketJob.product_name || activeMarketJob.name || '最新已完成的市场调研' }}（{{ String(activeMarketJob.created_at || '').slice(0, 10) || '—' }}）</p>
        <div class="market-select-row">
          <select v-model="options.market_job_id" :disabled="!marketJobs.length" @change="loadMarketSegments()">
            <option value="">{{ marketJobs.length ? '选择市场调研任务' : '暂无可用的市场调研结果' }}</option>
            <option v-for="job in marketJobs" :key="String(job.job_id || job.id)" :value="String(job.job_id || job.id)">
              {{ job.product_name || job.name || job.job_id }}（{{ String(job.created_at || '').slice(0, 10) }}）
            </option>
          </select>
          <select v-model="options.market_segment" :disabled="!options.market_job_id">
            <option value="">{{ options.market_job_id ? '选择细分市场' : '请先选择市场调研任务' }}</option>
            <option v-for="seg in marketSegments" :key="seg" :value="seg">{{ seg }}</option>
          </select>
          <select v-model="options.market_top_n" :disabled="!options.market_segment">
            <option :value="0">全部 ASIN</option>
            <option :value="10">Top 10 ASIN</option>
            <option :value="20">Top 20 ASIN（推荐）</option>
            <option :value="30">Top 30 ASIN</option>
          </select>
        </div>
        <p v-if="marketImportMessage" class="market-asin-count">{{ marketImportMessage }}</p>
      </div>

      <!-- 分析设置两列 -->
      <div class="form-two-col">
        <div class="form-col">
          <h3>基础设置</h3>
          <label><span>站点</span><select v-model="options.marketplace"><option>US</option><option>UK</option><option>DE</option><option>JP</option><option>CA</option></select></label>
          <div class="model-field">
            <span>分析模型<em v-if="isAdmin">管理员可多选</em></span>
            <details v-if="isAdmin" class="model-multiselect">
              <summary>{{ selectedModelSummary }}</summary>
              <div class="model-options">
                <label v-for="item in availableModelOptions" :key="item.value" class="model-option">
                  <input v-model="selectedModels" type="checkbox" :value="item.value" />
                  <b>{{ item.label }}</b>
                </label>
              </div>
            </details>
            <select v-else v-model="options.model_choice">
              <option v-for="item in availableModelOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
            <small v-if="isAdmin">可勾选 1–3 个；一次提交会按模型分别创建任务并排队，报告各自独立。</small>
          </div>
          <label><span>每个 ASIN 最大评论量</span><select v-model="options.max_reviews_per_asin"><option :value="50">50（快速测试）</option><option :value="100">100</option><option :value="300">300</option><option :value="500">500（默认）</option><option :value="1000">1000</option></select></label>
        </div>
        <div class="form-col">
          <h3>时间与接管</h3>
          <label><span>时间范围</span><select v-model="options.time_window"><option value="30d">近 30 天</option><option value="3m">近 3 个月</option><option value="6m">近 6 个月</option><option value="12m">近 12 个月</option><option value="18m">近 18 个月</option><option value="24m">近 2 年</option><option value="36m">近 3 年</option><option value="custom">自定义日期</option><option value="all">全部</option></select></label>
          <label v-if="options.time_window === 'custom'"><span>开始日期</span><input v-model="options.start_date" type="date" /></label>
          <label v-if="options.time_window === 'custom'"><span>结束日期</span><input v-model="options.end_date" type="date" /></label>
          <label><span>任务接管</span><select v-model="options.execution_owner"><option value="local_skill_worker">本地 Skill Worker（默认）</option><option value="hermes">Hermes 智能体</option></select></label>
        </div>
      </div>
      <p v-if="options.source_mode !== 'xlsx'" class="quota-note">按每页10条估算，本次最多约 {{ estimatedMcpRequests }} 次评论 MCP 请求；空页、初始化和限流重试可能额外消耗额度。</p>
      <div class="auto-variant-note"><b>子 ASIN 已固定展开</b><small>系统会通过西柚读取父体与子体关系，再按子 ASIN 归属评论，运营可继续按型号、尺寸、颜色和包装数量筛选。</small></div>
      <div class="enrichment-entry">
        <div><b>西柚数据补充</b><small>{{ options.market_analysis_mode === 'market' ? '市场调研属性已导入，不额外补充商品详情' : '人工 ASIN 自动获取商品详情；其他补充项按需开启' }}</small></div>
        <button type="button" class="secondary-action" @click="enrichmentDrawer = true">配置西柚补充</button>
      </div>



      <Teleport to="body">
        <div v-if="enrichmentDrawer" class="drawer-mask" @click.self="enrichmentDrawer = false">
          <div class="enrichment-drawer">
            <div class="drawer-head"><b>西柚数据补充</b><button class="drawer-close" @click="enrichmentDrawer = false">×</button></div>
            <div class="enrichment-grid">
              <label class="check"><input v-model="options.fetch_keyword_overview" type="checkbox" />补充关键词概览</label>
              <label class="check"><input v-model="options.fetch_keyword_detail" type="checkbox" />补充关键词详情与 ABA 趋势</label>
              <label class="check"><input v-model="options.fetch_sales_trend" type="checkbox" />补充销量与市场趋势</label>
              <label v-if="options.fetch_sales_trend"><span>销量趋势周期</span><select v-model="options.sales_trend_months"><option :value="6">近 6 个月</option><option :value="12">近 12 个月（默认）</option><option :value="14">近 14 个月</option></select><small>卖家精灵该工具最多返回约 14 个月；类目趋势在西柚能解析类目标识时补充</small></label>
              <label v-if="options.fetch_keyword_detail"><span>补全关键词总数</span><select v-model="options.keyword_enrichment_limit"><option :value="10">Top 10</option><option :value="20">Top 20（默认）</option><option :value="30">Top 30</option><option :value="40">Top 40</option></select><small>总量会在产品和竞品 ASIN 之间分配</small></label>
            </div>
          </div>
        </div>
      </Teleport>

      <button class="advanced-toggle" @click="advanced = !advanced">{{ advanced ? '收起' : '展开' }}性能与缓存设置</button>
      <div v-if="advanced" class="advanced-panel">
        <div class="parameter-group">
          <h3>分析性能</h3>
          <div class="advanced-grid">
            <label><span>分析模式</span><select v-model="options.analysis_mode"><option value="FULL">完整分析</option><option value="FAST">快速分析</option></select></label>
            <label><span>每批评论数</span><input v-model.number="options.max_reviews_per_batch" type="number" min="1" max="50" /><small>Flash默认50；Pro和本地模型会由后端自动下调</small></label>
            <label><span>并发批次数上限</span><input v-model.number="options.concurrency" type="number" min="1" max="4" /><small>系统会依据模型负载自动下调</small></label>
            <label><span>单批超时（秒）</span><input v-model.number="options.timeout_seconds" type="number" min="10" max="1800" /></label>
            <label class="check"><input v-model="options.dynamic_scheduling" type="checkbox" />动态调整批次与并发</label>
            <label class="check"><input v-model="options.include_missing_dates" type="checkbox" />保留缺少日期的评论</label>
          </div>
          <p class="model-load-advice"><b>模型负载建议</b>{{ modelLoadAdvice }} 单批超时保持 300 秒；连续失败时系统会缩小批次并降低并发。</p>
        </div>
        <div v-if="options.source_mode !== 'xlsx'" class="parameter-group">
          <h3>卖家精灵评论抓取</h3>
          <div class="advanced-grid">
            <label><span>MCP 每分钟请求上限</span><select v-model="options.mcp_requests_per_minute"><option :value="20">20（保守）</option><option :value="40">40（默认）</option><option :value="60">60</option><option :value="80">80</option></select></label>
            <label><span>缓存策略</span><select v-model="options.cache_mode"><option value="prefer">优先复用缓存（默认）</option><option value="refresh">强制刷新MCP数据</option></select></label>
            <label><span>缓存有效期（小时）</span><input v-model.number="options.cache_ttl_hours" type="number" min="1" max="720" /></label>
            <label><span>断点检查间隔（页）</span><input v-model.number="options.checkpoint_pages" type="number" min="1" max="20" /></label>
          </div>
        </div>
      </div>
      <div v-if="error" class="error">{{ error }}</div>
      <div v-if="ignoredAsins.length" class="start-hint">已忽略 {{ ignoredAsins.length }} 个非 10 位 ASIN：{{ ignoredAsins.slice(0, 10).join('、') }}{{ ignoredAsins.length > 10 ? ' 等' : '' }}（其余 ASIN 照常分析，数量不限）</div>
      <button class="primary" :disabled="!canStart" @click="start">{{ busy ? '分析进行中…' : (submissionModels.length > 1 ? `开始 ${submissionModels.length} 个模型任务` : '开始评论分析') }}</button>
      <small v-if="!busy && needsFiles && files.length === 0" class="start-hint">不传文件也能开始：评论会按 ASIN 从 RAG 库/MCP 自动取；上传文件则优先用文件、缺的走 MCP 补抓。</small>
    </section>


    <section v-if="job" class="panel progress-panel">
      <div class="section-title"><div><span>02</span><h2>Skill 执行进度</h2></div><div class="progress-actions"><select v-if="batchJobs.length > 1" class="batch-switch" :value="job?.job_id" @change="onBatchSwitch" title="切换模型任务"><option v-for="item in batchJobs" :key="item.job.job_id" :value="item.job.job_id">{{ modelLabel(item.model) }} · {{ jobStatusLabel(item.job.status) }} · {{ item.job.progress }}%</option></select><button v-if="job.status === 'running'" type="button" @click="pauseRunning">暂停任务</button><button v-if="!['completed', 'cancelled', 'abandoned'].includes(job.status)" class="danger-button" type="button" @click="abandonCurrent">放弃任务</button><button type="button" @click="refresh">刷新状态</button><b>{{ job.progress }}%</b></div></div>
      <div class="progress-track"><i :style="{ width: `${job.progress}%` }"></i></div>
      <p>{{ job.message }}</p>
      <div v-if="job.status === 'queued' && job.stage === 'queued'" class="queue-state">
        <span>队列通道：{{ job.metrics?.queue_lane === 'deepseek' ? 'DeepSeek' : job.metrics?.queue_lane === 'cloud' ? 'GPT 云模型' : '本地模型' }}</span>
        <span>当前位置：{{ job.metrics?.queue_position || '计算中' }}</span>
        <span>通道并行上限：{{ job.metrics?.queue_lane_limit || '-' }}</span>
        <span>预计等待：约 {{ job.metrics?.estimated_wait_minutes || 0 }} 分钟</span>
        <button type="button" @click="cancelQueued">取消排队</button>
      </div>
      <div v-if="job.metrics?.source_rows" class="funnel">
        <span>原始 <b>{{ job.metrics.source_rows }}</b></span><i>→</i><span>有效 <b>{{ job.metrics.valid_reviews }}</b></span><i>→</i><span>时间范围内 <b>{{ job.metrics.in_time_window }}</b></span><i>→</i><span>去重后 <b>{{ job.metrics.deduplicated_reviews }}</b></span><template v-if="job.metrics.segment_excluded"><i>→</i><span>细分条件剔除 <b>{{ job.metrics.segment_excluded }}</b></span></template><i>→</i><span>已分析 <b>{{ job.processed }} / {{ job.metrics.selected_reviews }}</b></span>
      </div>
      <small v-if="job.stage === 'fetching_mcp'" class="cache-note">当前 ASIN {{ job.metrics?.fetch_asin || '当前 ASIN' }}：已获取 {{ job.metrics?.fetched_reviews || job.processed || 0 }} / {{ job.metrics?.fetch_total ?? job.total ?? '未知总数' }} 条评论（仅表示当前 ASIN） · </small>
      <small v-else-if="job.metrics?.time_window" class="cache-note"><template v-if="job.metrics.time_window === 'all'">筛选范围：全部历史评论（截至 {{ job.metrics.time_end || '任务执行日' }}）</template><template v-else>筛选范围：{{ job.metrics.time_window }}<template v-if="job.metrics.time_start || job.metrics.time_end">（{{ job.metrics.time_start || '最早' }} 至 {{ job.metrics.time_end }}）</template></template> · 排除超期 {{ job.metrics.out_of_range_reviews || 0 }} 条 · 日期缺失 {{ job.metrics.missing_date_reviews || 0 }} 条</small>
      <small v-else-if="job.stage === 'planning'" class="cache-note">正在解析全部输入文件并规划批次（目标 ASIN {{ targetAsinCount || '统计中' }} 个）· 当前输入文件已准备 {{ job.processed }}/{{ job.total }} 条评论 · </small>
      <small v-else-if="job.total">全任务模型分析进度：{{ job.processed }} / {{ job.total }} 条评论 · </small><small>执行通道：{{ ['local_skill_worker', 'codex', 'codex_cli'].includes(job.executor || '') ? '本地 Skill Worker' : (job.executor === 'hermes' ? 'Hermes 智能体' : (job.executor || '等待分配')) }} · 任务编号：{{ job.job_id }}</small>
      <small v-if="job.metrics?.cache_hit" class="cache-note"> · 已命中缓存，本次新增评论MCP请求 {{ job.metrics.new_mcp_requests || 0 }} 次</small>
      <div v-if="hermesStageReviews.length" class="hermes-stage-list">
        <b>Hermes 阶段监督</b>
        <span v-for="(review, index) in hermesStageReviews" :key="`${review.stage}-${index}`">
          {{ hermesStageLabels[review.stage] || review.stage }}：{{ review.action === 'continue' ? '通过' : review.action === 'adjust_runtime' ? '已调整参数' : '已暂停' }}<small v-if="review.reason"> · {{ review.reason }}</small>
        </span>
      </div>
      <div v-if="job.status === 'failed'" class="error">{{ job.error }}</div>
      <div v-if="job.status === 'failed' && Object.keys(job.downloads || {}).length" class="downloads"><button v-for="(path, kind) in job.downloads" :key="kind" type="button" @click="download(path)">{{ downloadLabels[kind] || kind }}</button></div>
      <div v-if="job.status === 'abandoned'" class="abandoned-note">该任务已放弃，不会继续调度或产生模型调用；缓存与日志仍保留。</div>
      <div v-if="['failed', 'paused'].includes(job.status)" class="resume-box"><div><p>复用 MCP、原始评论和所有成功阶段，从断点继续。</p><small>不切换时使用原模型；切换后仅处理失败或未完成部分。归并阶段换模型不会重新分析评论，模型来源会写入报告。</small></div><label><span>续跑模型</span><select v-model="resumeModelChoice"><option v-for="item in availableModelOptions" :key="item.value" :value="item.value">{{ item.label }}</option></select></label><label><span>接管方式</span><select v-model="resumeExecutionOwner"><option value="local_skill_worker">本地 Skill Worker（默认）</option><option value="hermes">Hermes 智能体（本地运行 Skill）</option></select></label><button type="button" :disabled="resuming" @click="resumeFromCheckpoint">{{ resuming ? '正在恢复…' : '从断点续跑' }}</button></div>
    </section>

    <section v-if="job?.status === 'completed' && job.summary" class="results">
      <div class="section-title"><div><span>03</span><h2>结果一览</h2></div><small>完整结果请下载工作簿</small></div>
      <div class="question-set-bar">
        <div class="question-set-text">
          <strong>问答集（购买前调研问题）</strong>
          <small>两个模型出题 + 去重；生成后自动写入本任务总报表的「问答集」表。人工照此去问 Rufus/Alex，自动问答也复用这同一份题目。</small>
        </div>
        <button type="button" class="question-set-btn" :disabled="generatingQuestions" @click="generateQuestionSet">
          {{ generatingQuestions ? '生成中（约 1~3 分钟）' : (questionSet.length ? `重新生成（现有 ${questionSet.length} 题）` : '生成问答集') }}
        </button>
        <span v-if="questionSet.length" class="question-set-count">共 {{ questionSet.length }} 题 · 通用 {{ generalQuestionCount }} / 产品特殊 {{ questionSet.length - generalQuestionCount }}</span>
      </div>
      <div class="kpis">
        <article><small>原始评论</small><strong>{{ job.summary.kpis.raw_reviews }}</strong></article>
        <article><small>有效评论</small><strong>{{ job.summary.kpis.effective_reviews }}</strong></article>
      </div>
      <div class="result-overview-grid">
        <article v-if="profileOverviewGroups.length" class="result-card result-card-persona profile-overview-card">
          <header><span class="result-icon">♙</span><h3>消费者画像</h3><button v-if="profileOverviewGroups.some(group => group.items.length > 5)" class="result-more" :class="{ expanded: overviewExpanded['profile-all'] }" type="button" @click="toggleOverview('profile-all')">{{ overviewExpanded['profile-all'] ? "收起" : "更多" }}</button></header>
          <div class="profile-overview-grid">
            <section v-for="group in profileOverviewGroups" :key="group.key" class="profile-subcard">
              <h4><span class="result-icon">{{ group.icon }}</span>{{ group.title }}</h4>
              <div v-for="(item, index) in overviewExpandedVisible(group)" :key="`${group.key}-${item.name}-${index}`" class="result-row">
                <strong :title="item.name">{{ item.name }}</strong>
                <div class="result-rate"><span>{{ overviewPercent(item) }}</span><i><em :style="{ width: barWidth(item.rate || 0) }"></em></i></div>
              </div>
              <div v-if="!group.items.length" class="result-empty">暂无可用数据</div>
            </section>
          </div>
        </article>
        <article v-for="group in nonProfileOverviewGroups" :key="group.key" class="result-card" :class="`result-card-${group.tone}`">
          <header><span class="result-icon">{{ group.icon }}</span><h3>{{ group.title }}</h3><button v-if="group.items.length > 5" class="result-more" :class="{ expanded: overviewExpanded[group.key] }" type="button" @click="toggleOverview(group.key)">{{ overviewExpanded[group.key] ? "收起" : "更多" }}</button></header>
          <div class="result-card-head"><span>描述</span><span>占比</span><span>原因</span></div>
          <div v-for="(item, index) in overviewExpandedVisible(group)" :key="`${group.key}-${item.name}-${index}`" class="result-row">
            <strong :title="item.name">{{ item.name }}</strong>
            <div class="result-rate"><span>{{ overviewPercent(item) }}</span><i><em :style="{ width: barWidth(item.rate || 0) }"></em></i></div>
            <p :title="group.key === 'difference' ? overviewMotiveReason(item) : overviewReason(item)">{{ group.key === 'difference' ? overviewMotiveReason(item) : overviewReason(item) }}</p>
          </div>
          <div v-if="!group.items.length" class="result-empty">暂无可用数据</div>
        </article>
      </div>
      <div class="downloads"><button v-for="(path, kind) in job.downloads" :key="kind" type="button" @click="download(path)">{{ downloadLabels[kind] || kind }}</button></div>
    </section>
  </main>
  <AiAssistantOrb :job-id="job?.job_id ?? ''" @report-refreshed="refresh" />
</template>

<style scoped>
.review-page{max-width:1240px;margin:0 auto;padding:34px 28px 70px;color:#17202b}.hero{display:flex;justify-content:space-between;gap:30px;align-items:flex-end;margin-bottom:24px}.eyebrow{font-size:12px;letter-spacing:.18em;color:#0a7b6c;font-weight:800}.hero h1{font-size:38px;margin:8px 0}.hero p{color:#687382;margin:0;max-width:760px;line-height:1.7}.status-dot{background:#e8f6f2;color:#087565;border-radius:99px;padding:9px 14px;font-size:13px;white-space:nowrap}.panel,.results{background:#fff;border:1px solid #e5e9ed;border-radius:18px;padding:26px;box-shadow:0 8px 30px rgba(27,42,56,.05);margin-bottom:20px}.section-title{display:flex;align-items:center;justify-content:space-between;margin-bottom:20px}.section-title>div{display:flex;align-items:center;gap:10px}.section-title span{display:grid;place-items:center;width:28px;height:28px;background:#142d3c;color:#fff;border-radius:8px;font-size:12px}.section-title h2{font-size:20px;margin:0}.section-title small{color:#8a949e}.segmented{display:flex;gap:8px;background:#f4f6f7;padding:5px;border-radius:12px;margin-bottom:22px;width:max-content;flex-wrap:nowrap}.segmented button{border:0;background:transparent;padding:10px 17px;border-radius:9px;color:#63707c;cursor:pointer;white-space:nowrap}.segmented button.active{background:#fff;color:#087565;box-shadow:0 2px 8px #dfe5e7;font-weight:700}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}.advanced-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}.form-grid label>span,.advanced-grid label>span{display:block;font-size:12px;font-weight:600;margin-bottom:6px;color:#94a3b8;letter-spacing:.02em}input,select{box-sizing:border-box;width:100%;border:1px solid rgba(148,163,184,.25);border-radius:12px;padding:12px 14px;background:rgba(2,6,23,.5);color:#f8fafc;font-size:14px;transition:border-color .2s,box-shadow .2s}.drop-zone{display:flex;flex-direction:column;align-items:center;gap:7px;border:1px dashed #91afa9;background:#f5fbf9;padding:24px;border-radius:13px;margin-top:18px;cursor:pointer}.drop-zone input{display:none}.drop-zone span{font-size:12px;color:#76827e}.advanced-toggle{border:0;background:transparent;color:#087565;font-weight:700;margin:18px 0 10px;cursor:pointer}.advanced-grid{background:#f7f9fa;border-radius:12px;padding:16px}.check{display:flex;align-items:center;gap:8px;font-size:13px}.check input{width:auto}.primary{display:block;margin:22px 0 0 auto;background:#0b7769;color:#fff;border:0;border-radius:11px;padding:12px 28px;font-weight:800;cursor:pointer}.primary:disabled{opacity:.45;cursor:not-allowed}.error{margin-top:14px;background:#fff0f0;color:#a12c2c;padding:11px 13px;border-radius:9px}.progress-track{height:10px;background:#e8edef;border-radius:99px;overflow:hidden}.progress-track i{display:block;height:100%;background:linear-gradient(90deg,#0b7769,#58bca9);transition:width .4s}.progress-panel p{margin-bottom:5px}.progress-panel small{color:#8a949e}.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}.kpis article{background:#f7f9f9;border-radius:14px;padding:18px}.kpis small{display:block;color:#71808b}.kpis strong{display:block;font-size:30px;margin-top:8px}.chart-grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px;margin-top:18px}.chart{border:1px solid #e7ebed;border-radius:14px;padding:17px;min-height:190px}.chart h3{font-size:15px;margin:0 0 16px}.bar{display:grid;grid-template-columns:95px 1fr 32px;align-items:center;gap:8px;font-size:12px;margin:11px 0}.bar>span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.bar i{height:8px;background:#ec856a;border-radius:5px}
.bar.green i{background:#3da891}
.bar.orange i{background:#f59e0b}
.bar.teal i{background:#0ea5e9}
.bar.purple i{background:#8b5cf6}
.chart-grid.five-col{grid-template-columns:repeat(5,1fr)}
@media(max-width:1200px){.chart-grid.five-col{grid-template-columns:1fr 1fr}}.bar b{text-align:right}.difference{display:flex;justify-content:space-between;border-bottom:1px solid #edf0f1;padding:10px 0;font-size:13px}.difference b{color:#087565}.difference b.negative{color:#c45555}.result-more{margin-left:auto;display:inline-flex;align-items:center;gap:4px;padding:0;border:0;background:transparent;color:#93c5fd;font-size:11px;font-weight:600;cursor:pointer;white-space:nowrap}.result-more::after{content:'\25BE';font-size:9px;line-height:1;opacity:.8;transition:transform .2s}.result-more.expanded::after{transform:rotate(180deg)}.result-more:hover{color:#dbeafe;text-decoration:underline}.downloads{display:flex;flex-wrap:wrap;gap:10px;margin-top:20px}.downloads button{border:0;text-decoration:none;background:#142d3c;color:#fff;padding:11px 15px;border-radius:9px;font-size:13px;font-weight:700;cursor:pointer}@media(max-width:900px){.form-grid,.advanced-grid,.chart-grid{grid-template-columns:1fr 1fr}.hero{align-items:flex-start}.kpis{grid-template-columns:1fr 1fr}}@media(max-width:620px){.review-page{padding:20px 14px}.hero{display:block}.status-dot{display:inline-block;margin-top:14px}.form-grid,.advanced-grid,.chart-grid{grid-template-columns:1fr}.segmented{width:100%;overflow:auto}.kpis{grid-template-columns:1fr 1fr}}
.review-page{min-height:calc(100vh - 84px);max-width:none;margin:0;padding:40px max(24px,calc((100vw - 1180px)/2)) 70px;color:#f8fafc;background:radial-gradient(circle at 12% 0%,rgba(96,165,250,.16),transparent 30%),linear-gradient(180deg,#070b18 0%,#0f172a 58%,#08111f 100%)}
.hero h1,.section-title h2,.chart h3,.kpis strong{color:#f8fafc}.hero p,.progress-panel p{color:#cbd5e1}.eyebrow{color:#93c5fd}.status-dot{border:1px solid rgba(52,211,153,.3);background:rgba(6,95,70,.22);color:#6ee7b7}
.panel,.results{border:1px solid rgba(148,163,184,.15);border-radius:20px;background:linear-gradient(180deg,rgba(15,23,42,.85),rgba(15,23,42,.65));box-shadow:0 20px 60px rgba(0,0,0,.25);padding:28px}
.section-title span{background:linear-gradient(135deg,#2563eb,#7c3aed)}.section-title small,.progress-panel small,.kpis small,.chart p{color:#94a3b8}
.segmented,.advanced-grid,.kpis article{background:rgba(2,6,23,.38)}.segmented button{color:#94a3b8}.segmented button.active{background:rgba(59,130,246,.18);color:#bfdbfe;box-shadow:inset 0 0 0 1px rgba(96,165,250,.35)}
.form-grid label>span,.advanced-grid label>span,.check{color:#e2e8f0}input,select{border-color:rgba(148,163,184,.25);background:rgba(2,6,23,.5);color:#f8fafc;border-radius:12px;padding:12px 14px;font-size:14px;transition:border-color .2s,box-shadow .2s}input:focus,select:focus{outline:none;border-color:#8b5cf6;box-shadow:0 0 0 3px rgba(139,92,246,.15)}input::placeholder{color:#64748b}.drop-zone{border-color:rgba(96,165,250,.48);background:rgba(30,58,138,.16)}.drop-zone span{color:#94a3b8}.advanced-toggle{color:#93c5fd}
.primary{background:linear-gradient(135deg,#2563eb,#7c3aed)}.error{border:1px solid rgba(248,113,113,.35);background:rgba(127,29,29,.22);color:#fecaca}.progress-track{background:rgba(148,163,184,.18)}.progress-track i{background:linear-gradient(90deg,#2563eb,#8b5cf6)}
.quota-note{margin:12px 0 0;padding:10px 12px;border:1px solid rgba(251,191,36,.25);border-radius:10px;background:rgba(120,53,15,.16);color:#fde68a;font-size:13px}
.auto-variant-note{grid-column:1/-1;display:flex;flex-direction:column;justify-content:center;gap:5px;padding:14px 16px;border:1px solid rgba(52,211,153,.25);border-radius:12px;background:rgba(6,95,70,.14)}.auto-variant-note b{color:#a7f3d0;font-size:13px}.auto-variant-note small{color:#94a3b8;line-height:1.45}
.advanced-grid label small{display:block;margin-top:6px;color:#94a3b8;font-size:11px;line-height:1.5}.model-load-advice{grid-column:1/-1;margin:0;padding:11px 13px;border:1px solid rgba(96,165,250,.25);border-radius:10px;background:rgba(30,58,138,.14);color:#bfdbfe;font-size:12px;line-height:1.6}.model-load-advice b{margin-right:8px;color:#f8fafc}
.chart{border-color:rgba(148,163,184,.16);background:rgba(2,6,23,.24)}.difference{border-color:rgba(148,163,184,.13)}.difference b{color:#6ee7b7}.difference b.negative{color:#fca5a5}.downloads button{border:1px solid rgba(96,165,250,.35);background:rgba(30,58,138,.3);color:#dbeafe}
.batch-switch{width:auto;max-width:280px;}.progress-actions{display:flex;align-items:center;gap:12px}.progress-actions button{border:1px solid rgba(148,163,184,.3);background:rgba(15,23,42,.55);color:#cbd5e1;border-radius:8px;padding:7px 11px;cursor:pointer}
.progress-actions .danger-button{border-color:rgba(248,113,113,.5);color:#fecaca;background:rgba(127,29,29,.22)}.abandoned-note{margin-top:12px;padding:12px;border:1px solid rgba(248,113,113,.35);border-radius:10px;background:rgba(127,29,29,.18);color:#fecaca}
.funnel{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:12px 0;color:#cbd5e1;font-size:13px}.funnel span{padding:7px 10px;border:1px solid rgba(96,165,250,.2);border-radius:8px;background:rgba(30,58,138,.12)}.funnel b{color:#f8fafc}.funnel i{color:#64748b;font-style:normal}.cache-note{color:#6ee7b7!important}
.hermes-stage-list{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px;padding:12px;border:1px solid rgba(139,92,246,.3);border-radius:10px;background:rgba(76,29,149,.12)}.hermes-stage-list>b{width:100%;color:#ddd6fe}.hermes-stage-list>span{padding:6px 9px;border-radius:7px;background:rgba(30,41,59,.7);color:#c4b5fd;font-size:12px}.hermes-stage-list small{color:#94a3b8}
.queue-state{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:12px 0;color:#bfdbfe;font-size:13px}.queue-state span{padding:7px 10px;border:1px solid rgba(96,165,250,.25);border-radius:8px;background:rgba(30,58,138,.16)}.queue-state button{border:1px solid rgba(248,113,113,.35);background:rgba(127,29,29,.2);color:#fecaca;border-radius:8px;padding:7px 11px;cursor:pointer}
.resume-box{display:grid;grid-template-columns:minmax(260px,1fr) minmax(240px,320px) auto;align-items:end;gap:16px;margin-top:12px;padding:12px;border:1px solid rgba(96,165,250,.25);border-radius:10px;background:rgba(30,58,138,.14)}.resume-box p{margin:0 0 5px}.resume-box small{color:#94a3b8}.resume-box label span{display:block;margin-bottom:6px;color:#cbd5e1;font-size:12px}.resume-box button{border:0;border-radius:8px;padding:11px 14px;background:#2563eb;color:#fff;cursor:pointer}.resume-box button:disabled{opacity:.5}@media(max-width:760px){.resume-box{grid-template-columns:1fr}.resume-box button{width:100%}}
.config-section{margin-top:18px;padding:16px;border:1px solid rgba(148,163,184,.18);border-radius:14px;background:rgba(2,6,23,.22)}
.config-heading{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}.config-heading>div{display:flex;align-items:baseline;gap:10px}.config-heading b{color:#f8fafc}.config-heading small{color:#94a3b8}.config-heading>span{padding:4px 8px;border-radius:99px;background:rgba(30,58,138,.35);color:#bfdbfe;font-size:11px}
.enrichment-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}.enrichment-grid label>span{display:block;margin-bottom:7px;color:#e2e8f0;font-size:13px;font-weight:700}.enrichment-grid label small{display:block;margin-top:6px;color:#94a3b8;font-size:11px}
.advanced-panel{display:grid;gap:14px}.parameter-group{padding:18px;border-radius:14px;background:rgba(2,6,23,.35);border:1px solid rgba(148,163,184,.12)}.parameter-group h3{margin:0 0 14px;color:#f8fafc;font-size:14px}.parameter-group .advanced-grid{padding:0;background:transparent}.parameter-group .model-load-advice{margin-top:14px}
@media(max-width:900px){.enrichment-grid{grid-template-columns:1fr 1fr}}@media(max-width:620px){.enrichment-grid{grid-template-columns:1fr}.config-heading>div{display:grid;gap:3px}}

.drawer-mask{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:9999;display:flex;justify-content:flex-end;backdrop-filter:blur(2px);}
.enrichment-drawer{width:480px;max-width:92vw;background:#1a2332;height:100vh;padding:24px;overflow-y:auto;box-shadow:-8px 0 32px rgba(0,0,0,.4);animation:slideIn .25s ease;}
@keyframes slideIn{from{transform:translateX(100%);}to{transform:translateX(0);}}
.drawer-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;padding-bottom:12px;border-bottom:1px solid rgba(148,163,184,.15);}
.drawer-head b{font-size:15px;color:#e2e8f0;}
.drawer-close{background:none;border:none;color:#94a3b8;font-size:24px;cursor:pointer;line-height:1;padding:0 4px;}
.drawer-close:hover{color:#e2e8f0;}
.enrichment-row{display:flex;align-items:center;gap:10px;margin:14px 0;padding:10px 14px;background:rgba(139,92,246,.06);border:1px solid rgba(139,92,246,.18);border-radius:10px;}
.enrichment-label{color:#c4b5fd;font-weight:600;font-size:13px;}
.enrichment-row small{flex:1;color:#94a3b8;font-size:12px;}
.enrichment-open{background:linear-gradient(135deg,#8b5cf6,#7c3aed);color:#fff;border:none;padding:6px 16px;border-radius:8px;cursor:pointer;font-size:12px;font-weight:600;transition:opacity .15s;}
.alex-auto-box{display:flex;align-items:center;gap:12px;margin:16px 0;padding:14px 16px;background:rgba(139,92,246,.08);border:1px solid rgba(139,92,246,.25);border-radius:10px;}
.alex-auto-box b{color:#e2e8f0;}
.alex-auto-box small{color:#94a3b8;font-size:12px;}
.alex-auto-box button{background:linear-gradient(135deg,#8b5cf6,#7c3aed);color:#fff;border:none;padding:6px 16px;border-radius:8px;cursor:pointer;font-size:12px;font-weight:600;}
.alex-auto-box button:disabled{opacity:.5;cursor:not-allowed;}
.alex-auto-box span{color:#22d3ee;font-size:12px;}
.enrichment-open:hover{opacity:.85;}
.enrichment-drawer .enrichment-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;}
.enrichment-drawer .enrichment-grid label{display:flex;flex-direction:column;gap:4px;padding:10px;background:rgba(148,163,184,.06);border-radius:8px;border:1px solid rgba(148,163,184,.08);}
.enrichment-drawer .enrichment-grid label.check{flex-direction:row;align-items:center;gap:8px;}
.enrichment-drawer .enrichment-grid span{font-size:12px;color:#94a3b8;}
.enrichment-drawer .enrichment-grid small{font-size:10px;color:#64748b;line-height:1.4;}
.enrichment-drawer .enrichment-grid select,.enrichment-drawer .enrichment-grid input[type=checkbox]{accent-color:#8b5cf6;}

/* === 精美 UI 增强 === */
input,select{transition:border-color .2s,box-shadow .2s;background:rgba(2,6,23,.58);}
input:focus,select:focus{outline:none;border-color:#8b5cf6;box-shadow:0 0 0 3px rgba(139,92,246,.15);}
.primary{transition:transform .15s,box-shadow .2s;box-shadow:0 4px 20px rgba(124,58,237,.35);}
.primary:hover{transform:translateY(-1px);box-shadow:0 6px 24px rgba(124,58,237,.45);}
.panel,.results{backdrop-filter:blur(12px);}
.kpis article{transition:transform .15s,border-color .2s;border:1px solid transparent;}
.kpis article:hover{transform:translateY(-2px);border-color:rgba(139,92,246,.3);}
.chart{transition:border-color .2s;}
.chart:hover{border-color:rgba(139,92,246,.3);}
.bar i{transition:width .6s ease;border-radius:99px;}
.result-overview-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-top:18px}
.result-card{min-width:0;border:1px solid rgba(148,163,184,.16);border-radius:14px;background:rgba(2,6,23,.28);overflow:hidden}
.result-card header{display:flex;align-items:center;gap:9px;padding:15px 16px;border-bottom:1px solid rgba(148,163,184,.13)}
.result-card header h3{margin:0;font-size:15px;color:#f8fafc}.result-icon{display:grid;place-items:center;width:22px;height:22px;color:#93c5fd;font-size:18px}.result-card-menu{margin-left:auto;color:#64748b;font-size:15px}
.profile-overview-card{grid-column:1/-1}.profile-overview-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;background:rgba(148,163,184,.12)}.profile-subcard{min-width:0;background:rgba(2,6,23,.24)}.profile-subcard h4{display:flex;align-items:center;gap:7px;margin:0;padding:13px 16px;color:#e2e8f0;font-size:13px;border-bottom:1px solid rgba(148,163,184,.12)}.profile-subcard h4 .result-icon{font-size:15px;width:18px;height:18px}.profile-subcard .result-row{grid-template-columns:minmax(90px,1fr) 84px;}.profile-subcard .result-row p{grid-column:1/-1;padding-left:2px}.profile-subcard .result-card-head{display:none}
.result-card-head,.result-row{display:grid;grid-template-columns:minmax(120px,1fr) 94px minmax(180px,1.8fr);gap:12px;align-items:start}
.result-card-head{padding:10px 16px;color:#cbd5e1;font-size:12px;font-weight:700}.result-row{padding:10px 16px;border-top:1px solid rgba(148,163,184,.1);font-size:12px}.result-row strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#e2e8f0;font-weight:600}.result-row p{margin:0;white-space:normal;overflow-wrap:anywhere;word-break:break-word;color:#cbd5e1;line-height:1.65;min-width:0}.result-rate{display:flex;align-items:center;gap:6px;color:#cbd5e1}.result-rate>span{width:46px;text-align:right}.result-rate i{display:block;height:7px;flex:1;background:rgba(96,165,250,.18);border-radius:99px;overflow:hidden}.result-rate em{display:block;height:100%;background:#60a5fa;border-radius:99px}.result-card-selling .result-icon{color:#34d399}.result-card-selling .result-rate em{background:#22c55e}.result-card-pain .result-icon{color:#fb7185}.result-card-pain .result-rate em{background:#fb7185}.result-card-unmet .result-icon{color:#fbbf24}.result-card-unmet .result-rate em{background:#f59e0b}.result-card-difference .result-icon{color:#c4b5fd}.result-card-difference .result-rate em{background:#8b5cf6}
@media(max-width:860px){.result-overview-grid{grid-template-columns:1fr}.result-card-head,.result-row{grid-template-columns:minmax(110px,1fr) 86px minmax(130px,1.4fr)}}
@media(max-width:860px){.profile-overview-grid{grid-template-columns:1fr 1fr}}
@media(max-width:560px){.profile-overview-grid{grid-template-columns:1fr}}
@media(max-width:560px){.result-card-head{display:none}.result-row{grid-template-columns:1fr 86px;gap:8px}.result-row p{grid-column:1/-1;padding-left:2px}.result-rate{justify-content:flex-end}}
.downloads button{transition:transform .15s,background .2s;}
.downloads button:hover{transform:translateY(-1px);}
.question-set-bar{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-top:14px;padding:12px 16px;border:1px solid rgba(139,92,246,.28);border-radius:12px;background:rgba(139,92,246,.08)}
.question-set-text{display:flex;flex-direction:column;gap:3px;min-width:260px;flex:1}
.question-set-text strong{color:#e2e8f0;font-size:13.5px}
.question-set-text small{color:#94a3b8;font-size:11.5px;line-height:1.5}
.question-set-btn{background:linear-gradient(135deg,#8b5cf6,#7c3aed);color:#fff;border:none;padding:8px 18px;border-radius:9px;cursor:pointer;font-size:13px;white-space:nowrap}
.question-set-btn:disabled{opacity:.55;cursor:not-allowed}
.question-set-count{color:#22d3ee;font-size:12px;white-space:nowrap}
.drop-zone{transition:border-color .2s,background .2s;}
.drop-zone:hover{border-color:#8b5cf6;background:rgba(139,92,246,.08);}
.segmented button{transition:background .15s,color .15s;}
.alex-auto-box{transition:border-color .2s;}
.alex-auto-box:hover{border-color:rgba(139,92,246,.5);}


/* === 高级感表单 === */
.asin-input-section{margin:20px 0;}
.asin-input-section .full-width{display:block;margin-bottom:16px;}
.asin-input-section .full-width span{display:block;margin-bottom:6px;font-size:13px;color:#64748b;font-weight:500;}
.asin-input{width:100%;padding:14px 16px;border:1px solid #e2e8f0;border-radius:8px;font-size:15px;box-sizing:border-box;transition:all 0.2s;}
.asin-input:focus{outline:none;border-color:#2563eb;box-shadow:0 0 0 3px rgba(37,99,235,0.15);}
.market-research-card{margin:20px 0;padding:16px;border:1px solid rgba(148,163,184,.18);border-radius:14px;background:rgba(2,6,23,.32);}
.enrichment-entry{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-top:18px;padding:16px 18px;border:1px solid rgba(96,165,250,.24);border-radius:14px;background:linear-gradient(135deg,rgba(30,58,138,.25),rgba(15,23,42,.65));}
.enrichment-entry b{display:block;color:#e2e8f0;font-size:14px;}
.enrichment-entry small{display:block;margin-top:4px;color:#94a3b8;font-size:12px;}
.secondary-action{border:1px solid rgba(129,140,248,.5);border-radius:10px;padding:9px 14px;background:rgba(79,70,229,.22);color:#c7d2fe;font-weight:700;cursor:pointer;white-space:nowrap;}
.secondary-action:hover{background:rgba(99,102,241,.35);border-color:#818cf8;}
.market-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;}
.market-header h3{margin:0;font-size:15px;color:#e2e8f0;font-weight:600;}
.market-badge{padding:3px 10px;background:rgba(30,58,138,.35);color:#bfdbfe;border-radius:12px;font-size:12px;font-weight:500;}
.market-desc{margin:0 0 16px 0;font-size:13px;color:#94a3b8;}
.market-select-row{display:flex;gap:12px;margin:12px 0;flex-wrap:nowrap}
.market-select-row select{width:100%;padding:12px;border:1px solid #e2e8f0;border-radius:8px;font-size:14px;background:#fff;}
.market-source{margin:8px 0 12px;color:#94a3b8;font-size:13px;}
.market-asin-count{margin:0;color:#6ee7b7;font-weight:500;font-size:14px;}
.form-two-col{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:20px;}
.form-col{padding:24px;background:linear-gradient(145deg,rgba(30,41,59,.5),rgba(15,23,42,.7));border:1px solid rgba(148,163,184,.1);border-radius:18px;box-shadow:0 8px 32px rgba(0,0,0,.15);backdrop-filter:blur(10px);}
.form-col h3{margin:0 0 18px;font-size:11px;color:#a78bfa;font-weight:700;letter-spacing:.12em;text-transform:uppercase;display:flex;align-items:center;gap:10px;}
.form-col h3::before{content:'';width:20px;height:2px;background:linear-gradient(90deg,#8b5cf6,transparent);border-radius:2px;}
.form-col label{margin-bottom:14px;display:block;}
.form-col label:last-child{margin-bottom:0;}
.form-col label>span{display:block;font-size:11px;color:#7c8da3;margin-bottom:6px;font-weight:500;letter-spacing:.02em;}
.form-col input,.form-col select{width:100%;border-radius:10px;border:1px solid rgba(148,163,184,.15);background:rgba(2,6,23,.4);color:#f1f5f9;padding:11px 14px;font-size:13px;transition:all .2s ease;}
.form-col input:hover,.form-col select:hover{border-color:rgba(148,163,184,.3);}
.form-col input:focus,.form-col select:focus{outline:none;border-color:#8b5cf6;box-shadow:0 0 0 3px rgba(139,92,246,.12),0 4px 16px rgba(139,92,246,.1);}
.form-col label small{display:block;margin-top:5px;color:#64748b;font-size:10.5px;line-height:1.5;}
.auto-variant-note{margin-top:16px;padding:16px 20px;border-radius:14px;background:linear-gradient(135deg,rgba(16,185,129,.08),rgba(16,185,129,.02));border:1px solid rgba(16,185,129,.18);display:flex;gap:14px;align-items:center;}
.auto-variant-note::before{content:'◆';flex:0 0 auto;width:28px;height:28px;border-radius:8px;background:linear-gradient(135deg,rgba(16,185,129,.2),rgba(16,185,129,.05));color:#34d399;display:grid;place-items:center;font-size:11px;margin-top:0;}
.auto-variant-note b{color:#6ee7b7;font-size:13px;display:block;margin-bottom:3px;letter-spacing:.02em;}
.auto-variant-note small{color:#7c8da3;font-size:12px;line-height:1.5;}
.enrichment-row{margin-top:16px;padding:16px 20px;border-radius:14px;background:linear-gradient(135deg,rgba(139,92,246,.08),rgba(99,102,241,.03));border:1px solid rgba(139,92,246,.2);display:flex;align-items:center;gap:14px;transition:all .2s;}
.enrichment-row:hover{border-color:rgba(139,92,246,.35);box-shadow:0 4px 20px rgba(139,92,246,.1);}
.enrichment-label{color:#c4b5fd;font-weight:700;font-size:13px;letter-spacing:.02em;}
.enrichment-row small{flex:1;color:#7c8da3;font-size:12px;}
.enrichment-open{background:linear-gradient(135deg,#8b5cf6,#6366f1);color:#fff;border:none;padding:8px 18px;border-radius:10px;cursor:pointer;font-size:12px;font-weight:600;box-shadow:0 4px 14px rgba(139,92,246,.3);transition:all .2s;}
.enrichment-open:hover{transform:translateY(-1px);box-shadow:0 6px 20px rgba(139,92,246,.4);}

.enrichment-inline{display:flex;align-items:center;justify-content:space-between;padding:12px 14px;background:rgba(37,99,235,.06);border:1px solid rgba(37,99,235,.15);border-radius:10px;margin-bottom:0;}
.enrichment-inline span{color:#c4b5fd;font-size:12px;font-weight:600;}
.enrichment-inline .enrichment-open{padding:6px 16px;font-size:12px;background:linear-gradient(135deg,#2563eb,#7c3aed);box-shadow:0 3px 10px rgba(37,99,235,.3);}

/* --- 精简商用布局：统一颜色、减少嵌套卡片和视觉噪声 --- */
.review-page{--ri-bg:#070d1b;--ri-surface:#0d1728;--ri-surface-2:#111e32;--ri-line:rgba(148,163,184,.16);--ri-text:#e6edf7;--ri-muted:#8291a8;--ri-blue:#4f8cff;--ri-teal:#36c2a2;background:var(--ri-bg);padding-top:32px;}
.hero{max-width:1120px;margin:0 auto 22px;align-items:center;}
.hero h1{font-size:32px;letter-spacing:-.03em;margin:6px 0 8px;}
.hero p{font-size:13px;line-height:1.55;color:var(--ri-muted);}
.eyebrow{font-size:10px;color:#8db5ff;letter-spacing:.16em;}
.status-dot{padding:7px 11px;font-size:11px;background:rgba(54,194,162,.1);color:#77e0c5;}
.panel,.results{max-width:1120px;margin:0 auto 16px;padding:22px;border-radius:16px;border:1px solid var(--ri-line);background:var(--ri-surface);box-shadow:0 12px 34px rgba(0,0,0,.16);}
.section-title{margin-bottom:16px;}
.section-title h2{font-size:17px;letter-spacing:-.01em;}
.section-title small{font-size:11px;color:var(--ri-muted);}
.section-title span{width:24px;height:24px;border-radius:7px;background:rgba(79,140,255,.18);color:#a9c8ff;font-size:10px;}
.asin-input-section{display:grid;grid-template-columns:1fr 1.35fr;gap:12px;margin:14px 0;}
.asin-input-section .full-width{margin:0;}
.asin-input-section .full-width span,.form-col label>span{font-size:11px;color:var(--ri-muted);margin-bottom:6px;}
input,select,.asin-input,.form-col input,.form-col select{min-height:40px;padding:10px 12px;border-radius:9px;border:1px solid var(--ri-line);background:#091321;color:var(--ri-text);font-size:13px;}
input:focus,select:focus,.asin-input:focus{border-color:rgba(79,140,255,.75);box-shadow:0 0 0 3px rgba(79,140,255,.12);}
.segmented{margin-bottom:14px;background:#091321;border:1px solid var(--ri-line);padding:3px;border-radius:9px;}
.segmented button{padding:8px 13px;font-size:12px;}
.segmented button.active{background:rgba(79,140,255,.16);color:#b8d1ff;box-shadow:none;}
.market-research-card{margin:14px 0;padding:16px;background:var(--ri-surface-2);border:1px solid var(--ri-line);border-radius:12px;}
.market-header h3{color:#c7d8f5;font-size:13px;}
.market-badge{background:rgba(79,140,255,.13);color:#9ec1ff;padding:3px 8px;}
.market-desc{color:var(--ri-muted);font-size:11px;margin-bottom:11px;}
.market-select-row{gap:8px;margin-bottom:10px;}
.market-select-row select{background:#091321;border-color:var(--ri-line);}
.market-source{color:var(--ri-muted);}
.market-asin-count{font-size:12px;color:#6ed8b7;}
.form-two-col{gap:12px;margin-top:14px;}
.form-col{padding:16px;background:var(--ri-surface-2);border:1px solid var(--ri-line);border-radius:12px;box-shadow:none;}
.form-col h3{font-size:10px;color:#a8c5fa;margin-bottom:12px;letter-spacing:.14em;}
.form-col label{margin-bottom:10px;}
.auto-variant-note{margin-top:13px;padding:11px 13px;border-radius:10px;border-color:rgba(54,194,162,.2);background:rgba(54,194,162,.07);}
.auto-variant-note::before{width:22px;height:22px;border-radius:6px;background:rgba(54,194,162,.14);color:#6ee7c6;}
.auto-variant-note b{font-size:12px;color:#8be5cc;}
.auto-variant-note small{font-size:11px;color:var(--ri-muted);}
.enrichment-entry{margin-top:12px;padding:12px 14px;border-radius:10px;border-color:var(--ri-line);background:#0a1525;}
.enrichment-entry b{font-size:12px;}
.enrichment-entry small{font-size:11px;color:var(--ri-muted);}
.secondary-action{padding:8px 11px;border-radius:8px;background:rgba(79,140,255,.12);border-color:rgba(79,140,255,.35);color:#b7d0ff;font-size:12px;}
.advanced-toggle{margin:14px 0 7px;color:#9dbfff;font-size:12px;}
.advanced-panel{gap:10px;}
.parameter-group{padding:14px;border-radius:11px;background:#0a1525;border-color:var(--ri-line);}
.parameter-group h3{font-size:12px;margin-bottom:10px;}
.advanced-grid{padding:0;gap:10px;background:transparent;}
.advanced-grid label>span{font-size:11px;color:var(--ri-muted);}
.drop-zone{margin-top:13px;padding:18px;border-color:rgba(79,140,255,.36);background:rgba(79,140,255,.05);}
.quota-note{margin:10px 0 0;padding:8px 10px;font-size:11px;border-color:rgba(245,190,75,.22);background:rgba(120,80,15,.12);color:#e7cb83;}
.primary{margin-top:16px;padding:11px 22px;border-radius:9px;background:var(--ri-blue);box-shadow:0 5px 16px rgba(79,140,255,.22);font-size:13px;}
.primary:hover{box-shadow:0 7px 20px rgba(79,140,255,.3);}
.progress-panel .section-title{margin-bottom:12px;}
.progress-track{height:7px;}
.progress-track i{background:linear-gradient(90deg,var(--ri-blue),var(--ri-teal));}
.kpis{gap:10px;}
.kpis article{padding:14px;background:#0a1525;border:1px solid var(--ri-line);}
.kpis strong{font-size:25px;}
.chart-grid{gap:10px;margin-top:13px;}
.chart{min-height:160px;padding:14px;background:#0a1525;border-color:var(--ri-line);}
.chart h3{font-size:13px;margin-bottom:12px;}
.bar{grid-template-columns:82px 1fr 28px;gap:7px;margin:9px 0;font-size:11px;}
.bar i{height:6px;background:#e18b73;}
.bar.teal i{background:var(--ri-teal);}
.difference{padding:8px 0;font-size:12px;}
.downloads{gap:7px;margin-top:14px;}
.downloads button{padding:8px 11px;border-radius:8px;background:rgba(79,140,255,.12);border-color:rgba(79,140,255,.3);font-size:11px;}
@media(max-width:760px){.hero,.panel,.results{margin-left:14px;margin-right:14px}.asin-input-section,.form-two-col,.chart-grid{grid-template-columns:1fr}.panel,.results{padding:16px}.hero{display:block}.status-dot{display:inline-block;margin-top:12px}.kpis{grid-template-columns:1fr 1fr}}
.review-page.embed-mode .hero,
.review-page.embed-mode .input-panel,
.review-page.embed-mode .progress-panel,
.review-page.embed-mode .review-topline { display: none !important; }
.review-page.embed-mode { padding-top: 8px; }
.review-topline { display: flex; align-items: center; justify-content: space-between; gap: 16px; max-width: 1120px; margin: 0 auto 14px; }
.review-back { color: #cbd5e1; font-weight: 800; text-decoration: none; }
.review-back:hover { color: #6ee7b7; }
.review-badge { border: 1px solid rgba(52,211,153,.35); border-radius: 999px; padding: 7px 12px; color: #6ee7b7; background: rgba(6,95,70,.2); font-size: 12px; font-weight: 900; letter-spacing: .08em; }
@media (max-width: 760px) { .review-topline { align-items: flex-start; flex-direction: column; } }
.model-field{margin-bottom:10px;}
.model-field>span{display:block;margin-bottom:6px;color:var(--ri-muted);font-size:11px;font-weight:500;letter-spacing:.02em;}
.model-field>span em{margin-left:6px;color:#93b7f5;font-size:10px;font-style:normal;font-weight:600;vertical-align:middle;}
.model-field>small{display:block;margin-top:5px;color:#64748b;font-size:10.5px;line-height:1.5;}
.model-multiselect{position:relative;width:100%;}
.model-multiselect summary{box-sizing:border-box;position:relative;display:flex;align-items:center;width:100%;height:40px;min-height:40px;padding:0 24px 0 12px;border:1px solid var(--ri-line);border-radius:9px;background-color:#091321;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='5' viewBox='0 0 8 5'%3E%3Cpath d='M1 1L4 4L7 1' fill='none' stroke='%23f8fafc' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 5px center;background-size:8px 5px;color:var(--ri-text);font-family:inherit;font-size:13px;font-weight:400;line-height:1.2;cursor:pointer;list-style:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.model-multiselect summary::-webkit-details-marker{display:none;}
.model-multiselect summary:hover{border-color:rgba(148,163,184,.3);}
.model-multiselect[open] summary{border-color:rgba(79,140,255,.75);box-shadow:0 0 0 3px rgba(79,140,255,.12);}
.model-options{position:absolute;z-index:20;left:0;right:0;top:calc(100% + 4px);display:grid;gap:2px;padding:4px;border:1px solid var(--ri-line);border-radius:9px;background:#091321;box-shadow:0 10px 24px rgba(0,0,0,.35);}
.form-col .model-option{display:flex;flex-direction:row;align-items:center;gap:8px;margin:0;padding:7px 9px;border-radius:6px;cursor:pointer;}
.form-col .model-option:hover{background:rgba(79,140,255,.1);}
.form-col .model-option input{width:14px;height:14px;min-height:0;margin:0;padding:0;accent-color:#4f8cff;}
.model-option b{color:#dbe7fb;font-size:12px;font-weight:600;}
.batch-model-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;}
.batch-model-card{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px;border:1px solid var(--ri-line);border-radius:11px;background:#0a1525;}
.batch-model-card.active{border-color:rgba(79,140,255,.55);background:rgba(79,140,255,.1);}
.batch-model-card>div{min-width:0;display:grid;gap:4px;}
.batch-model-card b{color:#e6edf7;font-size:12.5px;}
.batch-model-card small{color:var(--ri-muted);font-size:10.5px;}
.batch-model-card button{border:1px solid rgba(79,140,255,.35);border-radius:7px;padding:6px 9px;background:rgba(79,140,255,.12);color:#b7d0ff;font-size:11px;cursor:pointer;white-space:nowrap;}
.batch-model-card button:hover{background:rgba(79,140,255,.22);}
@media(max-width:760px){.batch-model-grid{grid-template-columns:1fr;}}
</style>
