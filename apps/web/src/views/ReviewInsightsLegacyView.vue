<!-- Legacy 评论分析页面：已从正式入口停用，仅保留旧功能代码供回溯。 -->
<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  approveMarketBuckets,
  createMarketAnalysis,
  fetchReviewsByAsins,
  getAnalysisResults,
  getMarketAsinsSynthesis,
  getMarketJob,
  getMarketResult,
  getMarketSynthesis,
  getRecentAnalysis,
  uploadReviewsBatch,
} from '../api/reviewIntelligence'

const targetAsin = ref('')
const competitors = ref('')
const msg = ref('')
const msgOk = ref(true)
const loading = ref(false)
const overview = ref<any>(null)
const clusters = ref<any[]>([])
const profiles = ref<any[]>([])
const marketSyn = ref<any>(null)
const marketJobId = ref<string | null>(null)
const detail = ref<any>(null)
let pollTimer: number | undefined
let synthesisPolled = false
const asinsSyn = ref<any[]>([])
// 市场分析进度面板（独立于顶部 msg，避免每 2 秒闪动文字）
const progress = ref({ stage: '', done: 0, total: 0, waited: 0 })

// 数据准备：MCP 拉取 / 多文件上传
const fileList = ref<File[]>([])
const fileAsins = ref<string[]>([])
const prepResults = ref<any[]>([])
const prepLoading = ref(false)

// 新文件型 Skill（开发阶段由 Codex 执行，后续由 Hermes 接管）
const skillMode = ref<'FULL' | 'FAST' | 'INCREMENTAL'>('FULL')
const timeWindow = ref<'30d' | '3m' | '6m' | '12m' | '18m' | '24m' | '36m' | 'custom' | 'all'>('12m')
const customStartDate = ref('')
const customEndDate = ref('')
const includeMissingDates = ref(true)
const showAdvancedSkillParams = ref(false)
const fastMaxReviewsPerAsin = ref(200)
const maxBatchTokens = ref(12000)
const maxReviewsPerBatch = ref(50)
const concurrency = ref(1)
const timeoutSeconds = ref(120)
const maxAttempts = ref(2)
const maxOutputTokens = ref(4000)
const minimumMentions = ref(2)
const minimumModelConfidence = ref(0.7)
const evidenceSamplesPerLabel = ref(3)
const outputTimeTrend = ref(true)
const outputKanoFabe = ref(true)
const outputAsinSheets = ref(true)
const outputMcpSheets = ref(true)
const skillResult = ref<any>(null)
const skillResultName = ref('')

// 单 ASIN 详情下钻
const asinInput = ref('')
const asinDetail = ref<any>(null)
const asinLoading = ref(false)

// 场景表：排序 / 筛选
const sortKey = ref<'total' | 'coverage' | 'scenario'>('total')
const sortAsc = ref(false)
const filterText = ref('')
// 场景分桶：提案 / 确认 / 展示切换
const selectedBuckets = ref<string[]>([])
const bucketSaving = ref(false)

const TYPE_TEXT: Record<string, string> = {
  persona: '人群',
  scenario: '场景',
  pain_point: '痛点',
  selling_point: '卖点',
  unmet_need: '未满足需求',
}
const PREDICATE_TEXT: Record<string, string> = {
  has_persona: '具有人群特征',
  reports_pain_point: '反馈痛点',
  praises_selling_point: '认可卖点',
  uses_in_scenario: '用于场景',
  has_unmet_need: '存在未满足需求',
  experience_contains_item: '体验包含结论',
}
const STAGE_TEXT: Record<string, string> = {
  preparing: '准备中',
  analyzing: '正在分析各 ASIN',
  market_synthesis: '正在生成市场归纳',
  completed: '已完成',
}
const COMPARE_TYPES: Array<[string, string]> = [
  ['personas', '人群'],
  ['scenarios', '场景'],
  ['pain_points', '痛点'],
  ['selling_points', '卖点'],
  ['unmet_needs', '未满足需求'],
]

const roleText = (role: string) => (role === 'target' ? 'Target' : 'Competitor')
const typeText = (t: string) => TYPE_TEXT[t] || t
const predicateText = (p: string) => PREDICATE_TEXT[p] || p

function asinFromFilename(name: string): string {
  const stem = name.replace(/\.[^.]+$/, '')
  const first = (stem.split('-')[0] || '').trim()
  return /^B0[A-Z0-9]{8}$/i.test(first) ? first.toUpperCase() : ''
}

function scenarioKeywords(cluster: any): string {
  const seen: string[] = []
  ;(cluster.evidence_refs || []).forEach((ref: any) => {
    ;(ref.raw_values || []).forEach((v: string) => {
      if (v && !seen.includes(v)) seen.push(v)
    })
  })
  if (seen.length < 3 && cluster.scenario && !seen.includes(cluster.scenario)) {
    seen.push(cluster.scenario)
  }
  return seen.slice(0, 6).join(' / ')
}

function topList(list: any[] | undefined, n = 3): string {
  return (list || [])
    .slice(0, n)
    .map((x) => `${x.label}（${x.total_review_count}）`)
    .join('，') || '（无）'
}

function rowCount(x: any): number {
  return x.review_count ?? x.total_review_count ?? 0
}

function topInsights(list: any[] | undefined, n = 3): string {
  return (list || [])
    .slice(0, n)
    .map((x) => `${x.label}（${rowCount(x)}）`)
    .join('，') || '（无）'
}

function variantText(dist?: Record<string, number> | null): string {
  if (!dist || !Object.keys(dist).length) return '（无型号）'
  return Object.entries(dist).map(([k, v]) => `${k}×${v}`).join('，')
}

function variantFromList(list?: any[]): string {
  return (list || []).map((x) => `${x.variant}×${x.review_count}`).join('，') || '—'
}

function byAsinText(list?: any[]): string {
  if (!list || !list.length) return ''
  return '｜' + list.map((x) => `${x.asin}×${x.review_count}`).join(' ')
}

function topCompare(list: any[] | undefined): string {
  return (list || [])
    .slice(0, 2)
    .map((x) => `${x.label}(${x.review_count})`)
    .join('，') || '—'
}

const bucketProposal = computed<any[]>(
  () => marketSyn.value?.scenario_bucket_proposal || [],
)

const approvedBuckets = computed<any[]>(() => {
  const approved: string[] = marketSyn.value?.scenario_bucket_approved || []
  if (!approved.length) return []
  const byLabel = new Map(
    bucketProposal.value.map((b: any) => [b.bucket_label, b]),
  )
  return approved.map((l) => byLabel.get(l)).filter(Boolean)
})

function clusterReviewIds(c: any): string[] {
  return ((c.evidence_refs || []) as any[])
    .map((r: any) => r.review_id)
    .filter(Boolean)
}

function profileHits(reviewIds: string[]): any[] {
  const pool = new Set(reviewIds)
  if (!pool.size) return []
  return (marketSyn.value?.audience_profiles || [])
    .map((p: any) => ({
      label: p.label,
      summary: p.summary || '',
      evidence_quotes: p.evidence_quotes || [],
      demographics: p.demographics || null,
      review_count: (p.review_ids || []).filter((id: string) => pool.has(id))
        .length,
    }))
    .filter((x: any) => x.review_count > 0)
    .sort(
      (a: any, b: any) =>
        b.review_count - a.review_count ||
        String(a.label).localeCompare(String(b.label), 'zh'),
    )
}

function demographicsBrief(d: any): string {
  if (!d) return ''
  const parts: string[] = []
  if (d.age_range) parts.push(`${d.age_range}`)
  if (d.gender) parts.push(d.gender)
  if (d.race_ethnicity) parts.push(d.race_ethnicity)
  if (d.attire) parts.push(`穿搭: ${d.attire}`)
  return parts.join(' · ')
}

function profilesText(profiles: any[]): string {
  if (!profiles.length) return '（无）'
  return profiles
    .slice(0, 1)
    .map((p) => `${p.label}（${p.review_count}）`)
    .join('，')
}

const tableRows = computed<any[]>(() => {
  const approved = approvedBuckets.value
  if (approved.length) {
    return approved.map((b: any) => {
      const reviewIds: string[] = b.review_ids || []
      const profiles = profileHits(reviewIds)
      return {
        key: 'bucket:' + b.bucket_label,
        scenario: b.bucket_label,
        keywords: (b.fine_scenarios || []).join(' / '),
        personas: b.personas || [],
        pain_points: b.pain_points || [],
        selling_points: b.selling_points || [],
        unmet_needs: b.unmet_needs || [],
        total_review_count: b.review_count || 0,
        asin_coverage_count: b.asin_coverage_count || 0,
        profiles,
        detail: {
          scenario: b.bucket_label,
          keywords: (b.fine_scenarios || []).join(' / '),
          personas: b.personas || [],
          pain_points: b.pain_points || [],
          selling_points: b.selling_points || [],
          unmet_needs: b.unmet_needs || [],
          by_asin: [],
          evidence_refs: [],
          profiles,
          is_bucket: true,
          fine_scenarios: b.fine_scenarios || [],
          review_count: b.review_count || 0,
        },
      }
    })
  }
  return clusters.value.map((c: any) => {
    const reviewIds = clusterReviewIds(c)
    const profiles = profileHits(reviewIds)
    return {
      key: 'cluster:' + c.scenario,
      scenario: c.scenario,
      keywords: scenarioKeywords(c),
      personas: c.personas || [],
      pain_points: c.pain_points || [],
      selling_points: c.selling_points || [],
      unmet_needs: c.unmet_needs || [],
      total_review_count: c.total_review_count || 0,
      asin_coverage_count: c.asin_coverage_count || 0,
      profiles,
      detail: { ...c, profiles },
    }
  })
})

const sortedRows = computed(() => {
  let list = tableRows.value
  const ft = filterText.value.trim().toLowerCase()
  if (ft) {
    list = list.filter(
      (r) =>
        r.scenario.toLowerCase().includes(ft) ||
        r.keywords.toLowerCase().includes(ft),
    )
  }
  const dir = sortAsc.value ? 1 : -1
  const sorted = [...list]
  if (sortKey.value === 'scenario') {
    sorted.sort((a, b) => a.scenario.localeCompare(b.scenario, 'zh') * dir)
  } else if (sortKey.value === 'coverage') {
    sorted.sort((a, b) => (a.asin_coverage_count - b.asin_coverage_count) * dir)
  } else {
    sorted.sort((a, b) => (a.total_review_count - b.total_review_count) * dir)
  }
  return sorted
})

const progressBarWidth = computed(() => {
  const p = progress.value
  if (!p.total) return 0
  if (p.stage === '正在分析各 ASIN') {
    return Math.round((p.done / p.total) * 100)
  }
  if (p.stage === '正在生成市场归纳') return 85
  return 50
})

function setMsg(text: string, ok: boolean) {
  msg.value = text
  msgOk.value = ok
}

function marketAsins(): string[] {
  const list = [
    targetAsin.value.trim(),
    ...competitors.value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean),
  ]
  return [...new Set(list.filter(Boolean))]
}

function onFiles(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  fileList.value = files
  fileAsins.value = files.map((f) => asinFromFilename(f.name))
  prepResults.value = []
}

async function fetchMcp() {
  const asins = marketAsins()
  if (!asins.length) { setMsg('请先输入目标 / 竞品 ASIN', false); return }
  prepLoading.value = true
  setMsg('MCP 拉取中…（卖家精灵，宁多勿少，可能需要几分钟）', true)
  try {
    prepResults.value = await fetchReviewsByAsins(asins)
    const ok = prepResults.value.filter((r) => r.status === 'ok').length
    setMsg(`MCP 拉取完成：${ok}/${asins.length} 个成功`, ok > 0)
  } catch (e: any) {
    setMsg('MCP 拉取失败: ' + (e?.message || e), false)
  } finally {
    prepLoading.value = false
  }
}

async function uploadFiles() {
  if (!fileList.value.length) { setMsg('请先选择 xlsx 文件', false); return }
  prepLoading.value = true
  setMsg('上传中…', true)
  try {
    prepResults.value = await uploadReviewsBatch(fileList.value, fileAsins.value)
    const okAsins = prepResults.value.filter((r) => r.status === 'ok').map((r) => r.asin)
    if (okAsins.length) {
      targetAsin.value = okAsins[0]
      competitors.value = okAsins.slice(1).join(',')
      setMsg(`上传完成：${okAsins.length}/${fileList.value.length} 个成功（已填充市场 ASIN，可继续“开始市场分析”）`, true)
    } else {
      setMsg('上传失败，请检查文件与 ASIN', false)
    }
  } catch (e: any) {
    setMsg('上传失败: ' + (e?.message || e), false)
  } finally {
    prepLoading.value = false
  }
}

function exportSkillTask() {
  const asins = marketAsins()
  if (!targetAsin.value.trim() || asins.length < 2) {
    setMsg('请先填写目标 ASIN 和至少 1 个竞品 ASIN', false)
    return
  }
  if (timeWindow.value === 'custom' && (!customStartDate.value || !customEndDate.value || customStartDate.value > customEndDate.value)) {
    setMsg('自定义时间范围需要填写有效的开始和结束日期', false)
    return
  }
  const task = {
    schema_version: 'review-skill-task-v2',
    created_at: new Date().toISOString(),
    analysis_mode: skillMode.value,
    time_filter: {
      window: timeWindow.value,
      start_date: timeWindow.value === 'custom' ? customStartDate.value || null : null,
      end_date: timeWindow.value === 'custom' ? customEndDate.value || null : null,
      include_missing_dates: includeMissingDates.value,
    },
    performance: {
      fast_max_reviews_per_asin: fastMaxReviewsPerAsin.value,
      max_batch_tokens: maxBatchTokens.value,
      max_reviews_per_batch: maxReviewsPerBatch.value,
      concurrency: concurrency.value,
      timeout_seconds: timeoutSeconds.value,
      max_attempts: maxAttempts.value,
      max_output_tokens: maxOutputTokens.value,
    },
    quality: {
      deduplication: 'exact_with_original_occurrence_weight',
      minimum_mentions: minimumMentions.value,
      minimum_model_confidence: minimumModelConfidence.value,
      evidence_samples_per_label: evidenceSamplesPerLabel.value,
      require_original_review_trace: true,
    },
    product_asin: targetAsin.value.trim().toUpperCase(),
    competitor_asins: asins.slice(1).map((x) => x.toUpperCase()),
    review_files: fileList.value.map((file, index) => ({
      filename: file.name,
      asin: (fileAsins.value[index] || '').trim().toUpperCase(),
      size: file.size,
    })),
    requested_outputs: {
      files: ['中文分析结果.json', '亚马逊评论洞察分析报告.xlsx'],
      time_trend: outputTimeTrend.value,
      kano_fabe_summary: outputKanoFabe.value,
      per_asin_sheets: outputAsinSheets.value,
      mcp_raw_sheets: outputMcpSheets.value,
      overall_summary_sheets: true,
      evidence_sheet: true,
    },
    execution_owner: 'codex-development',
  }
  const blob = new Blob([JSON.stringify(task, null, 2)], { type: 'application/json;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `评论分析任务单-${task.product_asin}.json`
  a.click()
  URL.revokeObjectURL(a.href)
  setMsg('Skill 任务单已导出：请连同评论表交给 Codex 执行', true)
}

async function importSkillResult(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    const parsed = JSON.parse(await file.text())
    if (!Array.isArray(parsed.aggregates) || !Array.isArray(parsed.evidence)) {
      throw new Error('不是 review-intelligence 中文分析结果')
    }
    skillResult.value = parsed
    skillResultName.value = file.name
    setMsg(`Skill 结果已导入：${parsed.评论总数 || 0} 条评论，${parsed.aggregates.length} 个标签`, true)
  } catch (err: any) {
    skillResult.value = null
    setMsg('结果导入失败: ' + (err?.message || err), false)
  } finally {
    input.value = ''
  }
}

async function start() {
  const asins = marketAsins()
  if (!targetAsin.value.trim()) { setMsg('请输入目标 ASIN', false); return }
  if (asins.length < 2 || asins.length > 5) {
    setMsg('ASIN 总数需在 2~5 之间（1 个目标 + 1~4 个竞品）', false)
    return
  }
  loading.value = true
  synthesisPolled = false
  setMsg('市场分析已启动，轮询中…', true)
  try {
    const job = await createMarketAnalysis({
      target_asin: targetAsin.value.trim(),
      competitor_asins: competitors.value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean),
    })
    poll(job.id)
  } catch (e: any) {
    setMsg('启动失败: ' + (e?.message || e), false)
    loading.value = false
  }
}

function poll(id: string) {
  if (pollTimer) window.clearInterval(pollTimer)
  const startedAt = Date.now()
  const tick = async () => {
    try {
      const job = await getMarketJob(id)
      if (job.status === 'completed' || job.status === 'failed') {
        if (pollTimer) window.clearInterval(pollTimer)
        pollTimer = undefined
        loading.value = false
        progress.value = { stage: '', done: 0, total: 0, waited: 0 }
        if (job.status === 'failed') { setMsg('市场分析失败', false); return }
        await loadResult(id)
        return
      }
      const done = Object.keys(job.asin_job_map || {}).length
      const total = marketAsins().length
      const stageText = STAGE_TEXT[job.stage || ''] || job.stage || '分析中'
      const waited = Math.round((Date.now() - startedAt) / 1000)
      progress.value = { stage: stageText, done, total, waited }
      // 速览先行：分析各 ASIN 阶段最多请求一次（review_synthesis 关闭时无数据，避免无效轮询）。
      if (job.status === 'running' && job.stage === 'analyzing' && !synthesisPolled) {
        synthesisPolled = true
        try {
          const rows = await getMarketAsinsSynthesis(id)
          const ready = rows.filter((r: any) => r.synthesis)
          if (ready.length) {
            asinsSyn.value = ready
          }
        } catch {
          // 接口暂不可用则忽略
        }
      }
    } catch (e: any) {
      if (pollTimer) window.clearInterval(pollTimer)
      pollTimer = undefined
      loading.value = false
      progress.value = { stage: '', done: 0, total: 0, waited: 0 }
      setMsg('轮询失败: ' + (e?.message || e), false)
    }
  }
  pollTimer = window.setInterval(tick, 2000)
}

async function loadResult(id: string) {
  try {
    const market: any = await getMarketResult(id)
    marketJobId.value = id
    overview.value = market.market_overview
    clusters.value = market.use_case_clusters || []
    profiles.value = market.asin_profiles || []
    marketSyn.value = market.synthesis || null
    asinsSyn.value = []
    const approved: string[] = marketSyn.value?.scenario_bucket_approved || []
    const proposal: any[] = marketSyn.value?.scenario_bucket_proposal || []
    selectedBuckets.value = approved.length
      ? approved
      : proposal.map((b) => b.bucket_label)
    setMsg('分析完成', true)
  } catch (e: any) {
    setMsg('获取结果失败: ' + (e?.message || e), false)
  }
}

async function confirmBuckets() {
  if (!marketJobId.value || !selectedBuckets.value.length) {
    setMsg('请先勾选要确认的场景桶', false)
    return
  }
  bucketSaving.value = true
  try {
    await approveMarketBuckets(marketJobId.value, selectedBuckets.value)
    await loadResult(marketJobId.value)
    setMsg('分桶已确认，表格已切换为按桶展示', true)
  } catch (e: any) {
    setMsg('分桶确认失败: ' + (e?.message || e), false)
  } finally {
    bucketSaving.value = false
  }
}

function detailKeywords(d: any): string {
  return d.keywords || scenarioKeywords(d)
}

async function openAsinDetail(asin?: string) {
  const value = (asin || asinInput.value).trim()
  if (!value) { setMsg('请输入要查看详情的 ASIN', false); return }
  asinLoading.value = true
  asinDetail.value = null
  try {
    const job = await getRecentAnalysis(value)
    const results = await getAnalysisResults(job.id)
    asinDetail.value = { asin: value, job, ...results }
    setMsg(`已加载 ${value} 的单 ASIN 分析详情`, true)
  } catch (e: any) {
    setMsg('加载详情失败: ' + (e?.message || e), false)
  } finally {
    asinLoading.value = false
  }
}

function exportCsv() {
  const rows: string[][] = [
    ['场景', '场景关键词/用户表达', '人群受众', '提及评论数', 'ASIN覆盖', '主要痛点', '主要卖点', '未满足需求', '人物画像一览'],
  ]
  sortedRows.value.forEach((r) => {
    rows.push([
      r.scenario,
      r.keywords,
      topInsights(r.personas, 3),
      String(r.total_review_count),
      `${r.asin_coverage_count}/${overview.value?.asin_count ?? ''}`,
      topInsights(r.pain_points, 3),
      topInsights(r.selling_points, 3),
      topInsights(r.unmet_needs, 3),
      profilesText(r.profiles),
    ])
  })
  const csv =
    '\uFEFF' +
    rows.map((r) => r.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(',')).join('\r\n')
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `review-scenarios-${overview.value?.target_asin || 'market'}.csv`
  a.click()
  URL.revokeObjectURL(a.href)
}
</script>

<template>
  <main class="page-shell">
    <section class="page-card">
      <div class="topline">
        <RouterLink class="back-link" to="/workspace">← 返回工作台</RouterLink>
        <span class="module-tag">Review Insights</span>
      </div>
      <p class="eyebrow">Review Intelligence · Multi-ASIN</p>
      <h1>评论场景分析</h1>
      <p class="description">
        以使用场景为主轴的评论洞察：目标 ASIN + 竞品，聚合人群、痛点、卖点、未满足需求与原始评论证据。
      </p>

      <h2>数据准备（MCP / xlsx 备选通道）</h2>
      <div class="prep">
        <div class="control">
          <input v-model="targetAsin" placeholder="目标 ASIN，如 B07SYG6QFJ" maxlength="10" />
          <input v-model="competitors" placeholder="竞品 ASIN，逗号分隔（1~4 个）" />
          <button :disabled="prepLoading" @click="fetchMcp">MCP 拉取评论</button>
        </div>
        <p class="hint">MCP 拉取要求卖家精灵账号已开通 review 模块权限；未授权时请改用 xlsx 上传。</p>
        <div class="upload-row">
          <input type="file" accept=".xlsx" multiple @change="onFiles" />
          <button :disabled="prepLoading" @click="uploadFiles">上传多 ASIN xlsx</button>
        </div>
        <div v-if="fileList.length" class="file-list">
          <div v-for="(f, i) in fileList" :key="f.name + i" class="file-row">
            <span class="muted">{{ f.name }}</span>
            <input v-model="fileAsins[i]" placeholder="ASIN（可自动识别，也可手动改）" maxlength="10" />
          </div>
        </div>
        <div v-if="prepResults.length" class="prep-results">
          <div v-for="(r, i) in prepResults" :key="i" class="prep-item" :class="r.status">
            <span>{{ r.asin || r.filename }}</span>
            <span v-if="r.status === 'ok'">成功：新增 {{ r.inserted }} / 重复 {{ r.duplicate }} / 快照 {{ r.snapshotted }}</span>
            <span v-else class="err">失败：{{ r.error }}</span>
          </div>
        </div>
      </div>

      <h2>Review Intelligence Skill（文件模式）</h2>
      <div class="skill-panel">
        <div class="skill-param-grid">
          <label>分析模式
            <select v-model="skillMode">
              <option value="FULL">FULL 全量</option>
              <option value="FAST">FAST 抽样</option>
              <option value="INCREMENTAL">INCREMENTAL 增量</option>
            </select>
          </label>
          <label>评论时间范围
            <select v-model="timeWindow">
              <option value="30d">最近30天</option><option value="3m">最近3个月</option>
              <option value="6m">最近6个月</option><option value="12m">最近12个月（推荐）</option>
              <option value="18m">最近18个月</option><option value="24m">最近24个月</option>
              <option value="36m">最近36个月</option><option value="custom">自定义日期</option>
              <option value="all">全部时间</option>
            </select>
          </label>
          <template v-if="timeWindow === 'custom'">
            <label>开始日期<input v-model="customStartDate" type="date" /></label>
            <label>结束日期<input v-model="customEndDate" type="date" /></label>
          </template>
          <label class="check-label"><input v-model="includeMissingDates" type="checkbox" />纳入日期缺失评论</label>
        </div>
        <button type="button" class="advanced-toggle" @click="showAdvancedSkillParams = !showAdvancedSkillParams">
          {{ showAdvancedSkillParams ? '收起高级参数' : '展开全部高级参数' }}
        </button>
        <div v-if="showAdvancedSkillParams" class="advanced-params">
          <fieldset><legend>性能与批处理</legend><div class="skill-param-grid">
            <label>FAST 每 ASIN 上限<input v-model.number="fastMaxReviewsPerAsin" type="number" min="1" /></label>
            <label>每批 Token 上限<input v-model.number="maxBatchTokens" type="number" min="1000" step="1000" /></label>
            <label>每批评论上限<input v-model.number="maxReviewsPerBatch" type="number" min="1" /></label>
            <label>并发数<input v-model.number="concurrency" type="number" min="1" max="32" /></label>
            <label>单批超时（秒）<input v-model.number="timeoutSeconds" type="number" min="10" /></label>
            <label>最大尝试次数<input v-model.number="maxAttempts" type="number" min="1" max="10" /></label>
            <label>模型输出 Token 上限<input v-model.number="maxOutputTokens" type="number" min="500" step="500" /></label>
          </div></fieldset>
          <fieldset><legend>质量与证据</legend><div class="skill-param-grid">
            <label>最低提及数<input v-model.number="minimumMentions" type="number" min="1" /></label>
            <label>最低模型置信度<input v-model.number="minimumModelConfidence" type="number" min="0" max="1" step="0.05" /></label>
            <label>每标签证据样例数<input v-model.number="evidenceSamplesPerLabel" type="number" min="1" max="20" /></label>
            <span class="readonly-param">去重：精确去重并保留原始出现次数</span>
          </div></fieldset>
          <fieldset><legend>输出数据表</legend><div class="output-checks">
            <label><input v-model="outputMcpSheets" type="checkbox" />MCP 原始数据表</label>
            <label><input v-model="outputAsinSheets" type="checkbox" />每个 ASIN 独立分析表</label>
            <label><input v-model="outputTimeTrend" type="checkbox" />时间趋势表</label>
            <label><input v-model="outputKanoFabe" type="checkbox" />KANO / FABE 整体总结</label>
            <span>整体汇总表与证据明细表固定输出</span>
          </div></fieldset>
        </div>
        <div class="control">
          <button type="button" @click="exportSkillTask">导出中文 Skill 任务单</button>
          <label class="result-import">导入分析结果 JSON
            <input type="file" accept=".json,application/json" @change="importSkillResult" />
          </label>
        </div>
        <p class="hint">默认分析最近12个月；时间过滤发生在模型调用前。重复评论仅分析一次，但统计保留原始出现次数。所有结论可下钻到原评论。</p>
        <div v-if="skillResult" class="skill-result">
          <div class="skill-summary">
            <span>结果文件：{{ skillResultName }}</span>
            <span>评论 {{ skillResult.评论总数 || 0 }}</span>
            <span>场景 {{ skillResult.场景数 || 0 }}</span>
            <span>证据 {{ skillResult.evidence?.length || 0 }}</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>标签类型</th><th>归一标签</th><th>产品提及率</th><th>竞品平均提及率</th><th>方向</th></tr></thead>
              <tbody>
                <tr v-for="(row, index) in (skillResult.comparison || []).slice(0, 30)" :key="index">
                  <td>{{ row.type_zh }}</td><td>{{ row.canonical_zh }}</td>
                  <td>{{ ((row.product_rate || 0) * 100).toFixed(1) }}%</td>
                  <td>{{ ((row.competitor_average_rate || 0) * 100).toFixed(1) }}%</td>
                  <td>{{ row.direction }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div class="control">
        <button :disabled="loading" @click="start">
          {{ loading ? '分析中…' : '开始市场分析' }}
        </button>
      </div>
      <div v-if="loading && progress.stage" class="progress-panel">
        <div class="progress-row">
          <span class="progress-stage">{{ progress.stage }}</span>
          <span v-if="progress.stage === '正在分析各 ASIN'" class="progress-count">
            已完成 {{ progress.done }}/{{ progress.total }} ASIN
          </span>
          <span class="progress-wait">已等待 {{ progress.waited }} 秒</span>
        </div>
        <div class="progress-bar">
          <div class="progress-fill" :style="{ width: progressBarWidth + '%' }"></div>
        </div>
        <p class="hint">分析完成后自动展示结果；期间可先看下方已完成的 ASIN 速览。</p>
      </div>
      <p class="msg" :class="msgOk ? 'ok' : 'err'">{{ msg }}</p>

      <template v-if="marketSyn">
        <h2>市场全量归纳洞察（证据支持，LLM 通读全部 ASIN 评论）</h2>
        <p v-if="!overview" class="hint">速览先行：归纳已完成先展示，其余分析完成后自动刷新。</p>
        <div class="synth">
          <div v-for="([key, label]) in [['audiences','人群受众'],['pain_points','主要痛点'],['selling_points','主要卖点'],['unmet_needs','未满足需求']]" :key="key">
            <b>{{ label }}：</b>
            <span v-if="(marketSyn[key] || []).length">
              <span v-for="a in marketSyn[key]" :key="a.label" class="synth-chip" :title="(a.evidence_quotes || []).join(' | ')">
                {{ a.label }}（{{ a.review_count }}条{{ byAsinText(a.by_asin) }}）
              </span>
            </span>
            <span v-else class="muted">（暂无证据支持）</span>
          </div>
        </div>
      </template>

      <template v-if="asinsSyn.length">
        <h2>各 ASIN 速览（先行）</h2>
        <p class="hint">市场分析进行中：已完成 ASIN 的归纳结果先展示，其余分析完成后自动刷新。</p>
        <div v-for="r in asinsSyn" :key="r.asin" class="asin-syn-card">
          <b>{{ r.asin }}（{{ roleText(r.role) }}）</b>
          <div class="synth">
            <div v-for="([key, label]) in [['audiences','人群受众'],['pain_points','主要痛点'],['selling_points','主要卖点'],['unmet_needs','未满足需求']]" :key="key">
              <b>{{ label }}：</b>
              <span v-if="(r.synthesis[key] || []).length">
                <span v-for="a in r.synthesis[key]" :key="a.label" class="synth-chip" :title="(a.evidence_quotes || []).join(' | ')">
                  {{ a.label }}（{{ a.review_count }}条）
                </span>
              </span>
              <span v-else class="muted">（暂无）</span>
            </div>
          </div>
        </div>
      </template>

      <template v-if="overview">
        <div class="overview">
          <div><span>目标 ASIN</span><b>{{ overview.target_asin }}</b></div>
          <div><span>ASIN 数量</span><b>{{ overview.asin_count }}</b></div>
          <div><span>评论总数</span><b>{{ overview.total_reviews }}</b></div>
          <div><span>有效评论</span><b>{{ overview.total_valid_reviews }}</b></div>
          <div class="wide"><span>参与 ASIN</span><b>{{ overview.asins.join('，') }}</b></div>
        </div>

      <h2>场景市场总结</h2>
        <p class="hint">点击任意行查看场景详情、By ASIN 与原始评论证据。覆盖 X/Y 的 Y 为参与分析的 ASIN 总数。</p>
        <div v-if="bucketProposal.length" class="bucket-panel">
          <h3>场景分桶提案（LLM 归并建议）</h3>
          <p class="hint">
            未确认前表格保持细场景直出；确认后按桶展示，仅影响本表展示，不修改底层统计。
            同一细场景只归入一个桶；人物画像由系统按命中评论关联到桶。
          </p>
          <div class="bucket-list">
            <label v-for="b in bucketProposal" :key="b.bucket_label" class="bucket-option">
              <input type="checkbox" :value="b.bucket_label" v-model="selectedBuckets" />
              <span class="bucket-name">{{ b.bucket_label }}</span>
              <span class="muted">{{ b.review_count }}条 · 覆盖 {{ b.asin_coverage_count }}/{{ overview.asin_count }}</span>
              <span class="kw bucket-fine">{{ (b.fine_scenarios || []).join(' / ') }}</span>
            </label>
          </div>
          <div class="control">
            <button :disabled="bucketSaving || !selectedBuckets.length" @click="confirmBuckets">
              {{ bucketSaving ? '确认中…' : '确认所选分桶' }}
            </button>
            <span v-if="approvedBuckets.length" class="muted">
              当前已按 {{ approvedBuckets.length }} 个桶展示：{{ approvedBuckets.map((b) => b.bucket_label).join('、') }}
            </span>
          </div>
        </div>
        <div class="control">
          <input v-model="filterText" placeholder="筛选场景 / 关键词…" />
          <select v-model="sortKey">
            <option value="total">按评论数排序</option>
            <option value="coverage">按 ASIN 覆盖排序</option>
            <option value="scenario">按场景名排序</option>
          </select>
          <button @click="sortAsc = !sortAsc">{{ sortAsc ? '升序' : '降序' }}</button>
          <button @click="exportCsv">导出 CSV</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>场景</th><th>场景关键词 / 用户表达</th><th>人群受众</th>
                <th>提及评论数</th><th>ASIN 覆盖</th><th>主要痛点</th><th>主要卖点</th><th>未满足需求</th>
                <th>人物画像一览</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in sortedRows" :key="r.key" class="clickable" @click="detail = r.detail">
                <td><strong>{{ r.scenario }}</strong></td>
                <td class="kw">{{ r.keywords }}</td>
                <td>{{ topInsights(r.personas, 3) }}</td>
                <td>{{ r.total_review_count }}</td>
                <td>{{ r.asin_coverage_count }}/{{ overview.asin_count }}</td>
                <td>{{ topInsights(r.pain_points, 3) }}</td>
                <td>{{ topInsights(r.selling_points, 3) }}</td>
                <td>{{ topInsights(r.unmet_needs, 3) }}</td>
                <td class="profile-cell">
                  <div v-if="(r.profiles || []).length">
                    <div v-for="(p, i) in r.profiles.slice(0, 1)" :key="i" class="profile-row" :title="p.summary || ''">
                      <span class="profile-name">{{ p.label }}（{{ p.review_count }}）</span>
                      <span v-if="demographicsBrief(p.demographics)" class="muted profile-demo">{{ demographicsBrief(p.demographics) }}</span>
                    </div>
                  </div>
                  <span v-else>（无）</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="profiles.length" class="compare">
          <h2>Target vs Competitor 对比</h2>
          <p class="hint">点击 ASIN 表头可查看该商品的单 ASIN 详情。</p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>维度</th>
                  <th v-for="p in profiles" :key="p.asin" :class="p.role === 'target' ? 'target-col clickable-col' : 'clickable-col'" @click="openAsinDetail(p.asin)">
                    {{ p.asin }}（{{ roleText(p.role) }}）
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="([key, label]) in COMPARE_TYPES" :key="key">
                  <td>{{ label }}</td>
                  <td v-for="p in profiles" :key="p.asin">{{ topCompare(p[key]) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>

      <template v-if="detail">
        <h2>场景详情：{{ detail.scenario }}</h2>
        <div class="detail-sec"><h3>场景关键词 / 用户表达</h3><div class="kw">{{ detailKeywords(detail) }}</div></div>
        <div v-if="detail.fine_scenarios && detail.fine_scenarios.length" class="detail-sec">
          <h3>细场景（桶内归并）</h3>
          <p><span v-for="s in detail.fine_scenarios" :key="s" class="asin-chip">{{ s }}</span></p>
        </div>
        <div class="detail-sec">
          <h3>人物画像一览</h3>
          <div v-if="(detail.profiles || []).length" class="ev-list">
            <div v-for="(p, i) in detail.profiles.slice(0, 1)" :key="i" class="ev-item">
              <div class="ev-quote">{{ p.label }}（{{ p.review_count }}条）</div>
              <div class="muted">{{ p.summary }}</div>
              <div v-if="p.demographics" class="demo-box">
                <span class="demo-tag">AI 推测</span>
                <span v-if="p.demographics.age_range">年龄 {{ p.demographics.age_range }} ·</span>
                <span v-if="p.demographics.gender">性别 {{ p.demographics.gender }} ·</span>
                <span v-if="p.demographics.race_ethnicity">种族 {{ p.demographics.race_ethnicity }} ·</span>
                <span v-if="p.demographics.attire">穿搭 {{ p.demographics.attire }}</span>
                <div v-if="p.demographics.basis" class="muted">判断依据: {{ p.demographics.basis }}</div>
                <div class="muted">注：人口画像为模型推测（低置信度），评论数据无此信息，仅作运营参考，不作为事实依据。</div>
              </div>
              <div v-if="(p.evidence_quotes || []).length" class="muted">引文: {{ p.evidence_quotes.slice(0, 2).join(' / ') }}</div>
            </div>
          </div>
          <p v-else>（无）</p>
        </div>
        <div class="detail-sec"><h3>主要人群</h3><p>{{ topInsights(detail.personas, 5) }}</p></div>
        <div class="detail-sec"><h3>主要痛点</h3><p>{{ topInsights(detail.pain_points, 5) }}</p></div>
        <div class="detail-sec"><h3>主要卖点</h3><p>{{ topInsights(detail.selling_points, 5) }}</p></div>
        <div class="detail-sec"><h3>未满足需求</h3><p>{{ topInsights(detail.unmet_needs, 5) }}</p></div>
        <div v-if="!detail.is_bucket" class="detail-sec">
          <h3>By ASIN</h3>
          <p v-if="(detail.by_asin || []).length">
            <span v-for="b in detail.by_asin" :key="b.asin" class="asin-chip clickable-chip" @click="openAsinDetail(b.asin)">
              {{ b.asin }}（{{ roleText(b.role) }}）: {{ b.review_count }} 条评论
            </span>
          </p>
          <p v-else>（无）</p>
        </div>
        <div v-if="!detail.is_bucket" class="detail-sec">
          <h3>Evidence（原始评论证据）</h3>
          <div v-if="(detail.evidence_refs || []).length" class="ev-list">
            <div v-for="(ref, i) in detail.evidence_refs" :key="i" class="ev-item">
              <div class="ev-quote">{{ (ref.evidence_quotes || []).join(' / ') }}</div>
              <div class="muted">{{ ref.asin }} · {{ roleText(ref.role) }} · review {{ String(ref.review_id).slice(0, 8) }} · 原始表达: {{ (ref.raw_values || []).join(' / ') }}</div>
            </div>
          </div>
          <p v-else>（无）</p>
        </div>
      </template>

      <h2>单 ASIN 详情下钻（VOC / 组合洞察 / 结构化关系）</h2>
      <p class="hint">输入单个 ASIN 查看该商品的独立分析数据，不影响上方市场视图；也可点击场景详情里的 By ASIN 直达。</p>
      <div class="control">
        <input v-model="asinInput" placeholder="单个 ASIN，如 B07SYG6QFJ" maxlength="10" />
        <button :disabled="asinLoading" @click="openAsinDetail()">{{ asinLoading ? '加载中…' : '查看单 ASIN 详情' }}</button>
      </div>

      <template v-if="asinDetail">
        <div class="overview">
          <div><span>ASIN</span><b>{{ asinDetail.asin }}</b></div>
          <div><span>分析状态</span><b>{{ asinDetail.job.status }}</b></div>
          <div><span>评论总数</span><b>{{ asinDetail.overview?.total_reviews }}</b></div>
          <div><span>有效评论</span><b>{{ asinDetail.overview?.valid_reviews }}</b></div>
          <div><span>模型</span><b>{{ asinDetail.job.model_id }}</b></div>
          <div><span>型号分布</span><b>{{ variantText(asinDetail.overview?.variant_distribution) }}</b></div>
        </div>

        <template v-if="asinDetail.synthesis">
        <h3>全量归纳洞察（证据支持，LLM 通读全部评论）</h3>
        <div class="synth">
          <div v-for="([key, label]) in [['audiences','人群受众'],['pain_points','主要痛点'],['selling_points','主要卖点'],['unmet_needs','未满足需求']]" :key="key">
            <b>{{ label }}：</b>
            <span v-if="(asinDetail.synthesis[key] || []).length">
              <span v-for="a in asinDetail.synthesis[key]" :key="a.label" class="synth-chip" :title="(a.evidence_quotes || []).join(' | ')">
                {{ a.label }}（{{ a.review_count }}条）
              </span>
            </span>
            <span v-else class="muted">（暂无证据支持）</span>
          </div>
        </div>
      </template>
      <h3>VOC 集合</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>类型</th><th>标签</th><th>出现次数</th><th>评论数</th><th>占比</th><th>型号分布</th></tr></thead>
            <tbody>
              <tr v-for="(s, i) in asinDetail.label_stats || []" :key="i">
                <td>{{ typeText(s.type) }}</td><td>{{ s.label }}</td>
                <td>{{ s.mention_count }}</td><td>{{ s.review_count }}</td>
                <td>{{ ((s.review_share || 0) * 100).toFixed(1) }}%</td><td class="muted">{{ variantFromList(s.by_variant) }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <h3>组合洞察</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>类型 A</th><th>标签 A</th><th>类型 B</th><th>标签 B</th><th>评论数</th><th>组合数</th></tr></thead>
            <tbody>
              <tr v-for="(c, i) in asinDetail.cross_stats || []" :key="i">
                <td>{{ typeText(c.type_a) }}</td><td>{{ c.label_a }}</td>
                <td>{{ typeText(c.type_b) }}</td><td>{{ c.label_b }}</td>
                <td>{{ c.review_count }}</td><td>{{ c.pair_count }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <h3>结构化关系（Triple）</h3>
        <div v-if="(asinDetail.relations || []).length" class="relations">
          <div v-for="(rel, i) in asinDetail.relations" :key="i" class="rel-item">
            <span>{{ rel.subject?.resolved_label }}</span>
            <span class="pred">--{{ predicateText(rel.predicate) }}--&gt;</span>
            <span>{{ rel.object?.resolved_label }}</span>
            <div class="muted">证据: {{ rel.evidence_quote }}</div>
          </div>
        </div>
        <p v-else>（无）</p>

        <h3>场景洞察</h3>
        <div v-if="(asinDetail.use_case_clusters || []).length" class="cluster-list">
          <div v-for="(cl, i) in asinDetail.use_case_clusters" :key="i" class="ev-item">
            <strong>{{ cl.scenario?.label }}</strong>
            <span class="muted">（{{ cl.scenario?.review_count }} 条评论）</span>
            <div class="muted">人群: {{ topList(cl.personas, 2) }} · 痛点: {{ topList(cl.pain_points, 2) }} · 卖点: {{ topList(cl.selling_points, 2) }} · 型号: {{ variantFromList(cl.scenario?.by_variant) }}</div>
          </div>
        </div>
        <p v-else>（无）</p>
      </template>
    </section>
  </main>
</template>

<style scoped>
.page-shell { min-height: calc(100vh - 84px); padding: 40px 24px; background: linear-gradient(180deg, #070b18, #0f172a 58%, #08111f); color: #f8fafc; }
.page-card { width: min(1240px, 100%); margin-inline: auto; padding: 2rem; border: 1px solid rgba(148,163,184,.18); border-radius: 28px; background: rgba(15,23,42,.72); }
.topline { display: flex; justify-content: space-between; align-items: center; margin-bottom: 1rem; }
.back-link { color: #93c5fd; text-decoration: none; font-size: .9rem; }
.module-tag { color: #7dd3fc; font-size: .75rem; letter-spacing: .12em; text-transform: uppercase; }
.eyebrow { color: #93c5fd; letter-spacing: .14em; text-transform: uppercase; font-size: .78rem; font-weight: 900; }
h1 { margin: .4rem 0 .6rem; font-size: clamp(1.8rem, 4vw, 3rem); }
h2 { margin: 1.6rem 0 .4rem; font-size: 1.15rem; }
h3 { margin: 1.1rem 0 .3rem; font-size: .98rem; color: #e2e8f0; }
.description { color: #cbd5e1; line-height: 1.7; max-width: 880px; }
.prep { border: 1px solid rgba(148,163,184,.16); border-radius: 16px; padding: 14px 16px; background: rgba(2,6,23,.35); margin: 12px 0; }
.control { display: flex; gap: 10px; margin: .8rem 0; flex-wrap: wrap; }
.control input, .file-row input { flex: 1 1 220px; padding: 10px 12px; border-radius: 10px; border: 1px solid rgba(148,163,184,.35); background: rgba(15,23,42,.9); color: #f8fafc; font-size: 14px; }
.control select { padding: 10px 12px; border-radius: 10px; border: 1px solid rgba(148,163,184,.35); background: rgba(15,23,42,.9); color: #f8fafc; font-size: 14px; }
button { padding: 10px 20px; border: 0; border-radius: 10px; background: #2563eb; color: #fff; font-size: 14px; cursor: pointer; }
button:disabled { opacity: .6; cursor: not-allowed; }
.upload-row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.skill-panel { border: 1px solid rgba(52,211,153,.28); border-radius: 14px; padding: 14px; background: rgba(6,78,59,.12); display: grid; gap: 12px; }
.skill-panel select { margin-left: 8px; }
.skill-param-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; align-items: end; }
.skill-param-grid label { display: grid; gap: 6px; color: #cbd5e1; font-size: 13px; }
.skill-param-grid input, .skill-param-grid select { width: 100%; box-sizing: border-box; margin: 0; padding: 9px 10px; border-radius: 9px; border: 1px solid rgba(148,163,184,.35); background: rgba(15,23,42,.9); color: #f8fafc; }
.skill-param-grid .check-label { display: flex; flex-direction: row; align-items: center; gap: 8px; min-height: 38px; }
.skill-param-grid .check-label input, .output-checks input { width: auto; }
.advanced-toggle { justify-self: start; background: rgba(30,64,175,.55); }
.advanced-params { display: grid; gap: 12px; }
.advanced-params fieldset { border: 1px solid rgba(148,163,184,.22); border-radius: 12px; padding: 12px; }
.advanced-params legend { padding: 0 8px; color: #7dd3fc; font-weight: 600; }
.output-checks { display: flex; flex-wrap: wrap; gap: 10px 18px; color: #cbd5e1; font-size: 13px; }
.output-checks label { display: flex; align-items: center; gap: 6px; }
.readonly-param { align-self: center; color: #94a3b8; font-size: 12px; }
.result-import { display: inline-flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.skill-result { display: grid; gap: 10px; }
.skill-summary { display: flex; gap: 16px; flex-wrap: wrap; color: #a7f3d0; font-size: 13px; }
.upload-row input[type="file"] { color: #cbd5e1; }
.hint { color: #94a3b8; font-size: .82rem; margin: .2rem 0 .8rem; }
.file-list { margin-top: .6rem; }
.file-row { display: flex; gap: 10px; align-items: center; margin: 4px 0; }
.file-row .muted { flex: 1 1 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.prep-results { margin-top: .8rem; }
.prep-item { font-size: 13px; padding: 4px 0; color: #cbd5e1; }
.prep-item.ok span:first-child { color: #4ade80; }
.prep-item.error { color: #f87171; }
.err { color: #f87171; }
.msg { min-height: 20px; font-size: 13px; margin: 4px 0 12px; }
.msg.ok { color: #4ade80; } .msg.err { color: #f87171; }
.progress-panel { border: 1px solid rgba(96,165,250,.28); border-radius: 12px; padding: 10px 14px; background: rgba(37,99,235,.08); margin: 8px 0; }
.progress-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 13px; }
.progress-stage { color: #e2e8f0; font-weight: 600; }
.progress-count { color: #7dd3fc; }
.progress-wait { color: #94a3b8; }
.progress-bar { height: 6px; border-radius: 999px; background: rgba(148,163,184,.2); margin-top: 8px; overflow: hidden; }
.progress-fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, #2563eb, #7dd3fc); transition: width .5s ease; }
.overview { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; background: rgba(2,6,23,.5); border: 1px solid rgba(148,163,184,.16); border-radius: 16px; padding: 14px 16px; margin: 12px 0; }
.overview div { font-size: 12px; color: #94a3b8; }
.overview b { display: block; margin-top: 2px; font-size: 14px; color: #f8fafc; }
.overview .wide { grid-column: 1 / -1; }
.table-wrap { overflow-x: auto; border: 1px solid rgba(148,163,184,.16); border-radius: 14px; margin-bottom: .6rem; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid rgba(148,163,184,.14); color: #cbd5e1; vertical-align: top; }
th { background: rgba(30,41,59,.8); color: #94a3b8; font-weight: 700; }
tr.clickable { cursor: pointer; }
tr.clickable:hover { background: rgba(37,99,235,.14); }
.clickable-col { cursor: pointer; }
.clickable-col:hover { background: rgba(37,99,235,.3); }
.target-col { color: #7dd3fc; }
.kw { color: #94a3b8; font-size: 12px; line-height: 1.5; }
.profile-cell { color: #fcd34d; font-size: 12px; }
.profile-row { margin: 2px 0; line-height: 1.45; }
.profile-name { color: #fcd34d; font-weight: 600; }
.profile-demo { display: block; color: #94a3b8; }
.demo-box { margin-top: 6px; padding: 6px 8px; border: 1px dashed rgba(251, 191, 36, .35); border-radius: 8px; background: rgba(251, 191, 36, .06); font-size: 12px; color: #e2e8f0; }
.demo-tag { display: inline-block; margin-right: 6px; padding: 1px 6px; border-radius: 999px; background: rgba(251, 191, 36, .18); border: 1px solid rgba(251, 191, 36, .4); color: #fcd34d; font-size: 11px; }
.bucket-panel { border: 1px solid rgba(148,163,184,.16); border-radius: 14px; padding: 12px 14px; background: rgba(2,6,23,.35); margin: 10px 0; }
.bucket-panel h3 { margin: 0 0 4px; font-size: .95rem; color: #e2e8f0; }
.bucket-list { display: flex; flex-direction: column; gap: 6px; margin: 8px 0; }
.bucket-option { display: flex; align-items: center; gap: 8px; padding: 6px 8px; border: 1px solid rgba(148,163,184,.14); border-radius: 10px; background: rgba(15,23,42,.5); cursor: pointer; }
.bucket-option:hover { background: rgba(37,99,235,.12); }
.bucket-option input { flex: 0 0 auto; }
.bucket-name { color: #e2e8f0; font-weight: 600; white-space: nowrap; }
.bucket-fine { flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.compare { margin-top: .4rem; }
.detail-sec { margin: 14px 0; }
.detail-sec h3 { margin: 0 0 6px; font-size: .95rem; color: #e2e8f0; }
.detail-sec p { color: #cbd5e1; margin: 0; }
.asin-chip { display: inline-block; margin: 2px 8px 2px 0; padding: 3px 10px; border-radius: 999px; background: rgba(37,99,235,.18); border: 1px solid rgba(96,165,250,.35); font-size: 12px; }
.clickable-chip { cursor: pointer; }
.clickable-chip:hover { background: rgba(37,99,235,.35); }
.relations { display: flex; flex-direction: column; gap: 8px; margin-bottom: .6rem; }
.rel-item { border: 1px solid rgba(148,163,184,.16); border-radius: 10px; padding: 8px 10px; background: rgba(2,6,23,.35); font-size: 13px; color: #e2e8f0; }
.rel-item .pred { color: #7dd3fc; font-weight: 600; margin: 0 4px; }
.cluster-list { display: flex; flex-direction: column; gap: 8px; }
.ev-list { display: flex; flex-direction: column; gap: 8px; }
.ev-item { border: 1px solid rgba(148,163,184,.16); border-radius: 10px; padding: 8px 10px; background: rgba(2,6,23,.35); }
.ev-quote { color: #e2e8f0; font-size: 13px; line-height: 1.6; }
.muted { color: #94a3b8; font-size: 12px; margin-top: 4px; }
.synth { display: flex; flex-direction: column; gap: 6px; }
.synth-chip { display: inline-block; margin: 2px 6px 2px 0; padding: 3px 10px; border-radius: 999px; background: rgba(37,99,235,.14); border: 1px solid rgba(96,165,250,.28); font-size: 12px; }
.asin-syn-card { border: 1px solid rgba(148,163,184,.16); border-radius: 14px; padding: 12px 14px; background: rgba(2,6,23,.35); margin: 10px 0; }
</style>







