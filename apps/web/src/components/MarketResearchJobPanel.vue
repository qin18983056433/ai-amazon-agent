<script setup lang="ts">
import { computed, ref } from 'vue'
import { downloadCleanedResearchFile, downloadMarketResearchReport, downloadRawResearchFile, downloadReviewResearchFile, type MarketResearchJob } from '../api/marketResearch'

const props = defineProps<{ job: MarketResearchJob | null }>()

const statusText = computed(() => ({
  queued: '等待执行',
  running: '正在调研',
  awaiting_review: '等待人工审核',
  completed: '调研完成',
  partial: '部分完成',
  needs_input: '需要补充信息',
  failed: '执行失败',
}[props.job?.status || 'queued']))

const result = computed(() => props.job?.result || {})
const markets = computed<any[]>(() => Array.isArray(result.value.marketplaces) ? result.value.marketplaces : [])
const conclusions = computed<any[]>(() => {
  const value = result.value.conclusions || result.value.judgments || result.value.recommendations
  return Array.isArray(value) ? value : []
})
const warnings = computed<any[]>(() => Array.isArray(result.value.warnings) ? result.value.warnings : [])
const needsInput = computed<any[]>(() => Array.isArray(result.value.needs_input) ? result.value.needs_input : [])
const statusAudit = computed<Record<string, any> | null>(() => {
  const value = result.value.status_cell_audit
  return value && typeof value === 'object' && !Array.isArray(value) ? value : null
})
const missingStatusLabels = ['未上架', '数据源无记录', '待人工审核', 'AI图片识别，待复核']
const downloading = ref<'xlsx' | 'md' | 'report_zip' | 'raw_xlsx' | 'cleaned_xlsx' | 'review_xlsx' | ''>('')
const downloadError = ref('')
const canDownload = computed(() => !!props.job && ['completed', 'partial'].includes(props.job.status))
const canDownloadRaw = computed(() => props.job?.status === 'needs_input' && props.job.stage === 'raw_data_ready')
const isCollectionPartial = computed(() => props.job?.status === 'needs_input' && props.job.stage === 'collect_partial')
const awaitingDataReview = computed(() => props.job?.status === 'awaiting_review' && props.job.stage === 'data_review')
const canDownloadCleaned = computed(() => props.job?.status === 'awaiting_review' && !awaitingDataReview.value)
const failureLabels: Record<string, string> = {
  TOOL_APPROVAL_REQUIRED: '后台工具需要人工批准',
  TOOL_COMMAND_BLOCKED: '后台工具命令已被拦截',
  MCP_TOOL_UNAVAILABLE: '数据工具暂不可用',
  MCP_AUTH_FAILED: '数据工具鉴权失败',
  INPUT_FILE_UNAVAILABLE: '输入文件不可用',
  ARTIFACT_UPLOAD_FAILED: '结果文件上传失败',
  HERMES_TIMEOUT: 'Hermes 调用超时',
  HERMES_CONNECTION_FAILED: 'Hermes 连接失败',
  HERMES_STATE_UNKNOWN: '原任务状态待确认',
  HERMES_STILL_RUNNING: 'Hermes 原任务仍在执行',
  HERMES_SUBMIT_REJECTED: 'Hermes 未接收任务',
}
const failureLabel = computed(() => failureLabels[props.job?.error_code || ''] || '任务执行失败')
const uncertainExecution = computed(() => ['HERMES_TIMEOUT', 'HERMES_STATE_UNKNOWN', 'HERMES_STILL_RUNNING'].includes(props.job?.error_code || '') || (props.job?.error_code === 'HERMES_CONNECTION_FAILED' && !props.job.retryable))

async function download(format: 'xlsx' | 'md' | 'report_zip') {
  if (!props.job || downloading.value) return
  downloading.value = format
  downloadError.value = ''
  try {
    await downloadMarketResearchReport(props.job, format)
  } catch (error) {
    downloadError.value = error instanceof Error ? error.message : '报告下载失败'
  } finally {
    downloading.value = ''
  }
}

async function downloadCleaned() {
  if (!props.job || downloading.value) return
  downloading.value = 'cleaned_xlsx'
  downloadError.value = ''
  try { await downloadCleanedResearchFile(props.job) }
  catch (error) { downloadError.value = error instanceof Error ? error.message : '清洗文件下载失败' }
  finally { downloading.value = '' }
}

async function downloadReview() {
  if (!props.job || downloading.value) return
  downloading.value = 'review_xlsx'
  downloadError.value = ''
  try { await downloadReviewResearchFile(props.job) }
  catch (error) { downloadError.value = error instanceof Error ? error.message : '待审核数据汇总下载失败' }
  finally { downloading.value = '' }
}

async function downloadRaw() {
  if (!props.job || downloading.value) return
  downloading.value = 'raw_xlsx'
  downloadError.value = ''
  try { await downloadRawResearchFile(props.job) }
  catch (error) { downloadError.value = error instanceof Error ? error.message : '原始市场数据下载失败' }
  finally { downloading.value = '' }
}

function numberValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  return Number.isFinite(number) ? number.toLocaleString('zh-CN', { maximumFractionDigits: 2 }) : String(value)
}

function percentValue(value: unknown): string {
  const number = Number(value)
  return Number.isFinite(number) ? `${(number * 100).toFixed(1)}%` : '—'
}

function summaryText(): string {
  const summary = result.value.summary
  if (typeof summary === 'string') return summary
  if (summary && typeof summary === 'object') {
    return String(summary.executive_summary || summary.overview || summary.conclusion || '')
  }
  return ''
}
</script>

<template>
  <section v-if="job" class="result-panel">
    <header class="result-head">
      <div>
        <span class="status-pill" :class="job.status">{{ statusText }}</span>
        <h2>{{ job.product_name }}</h2>
        <p>任务 {{ job.id }}</p>
      </div>
      <strong>{{ job.progress_percent }}%</strong>
    </header>

    <div class="progress-track"><span :style="{ width: `${job.progress_percent}%` }"></span></div>
    <div v-if="canDownload" class="report-downloads">
      <button type="button" :disabled="!!downloading" @click="download('xlsx')">{{ downloading === 'xlsx' ? '正在生成…' : '下载 Excel 报告' }}</button>
      <button v-if="job.research_type === 'product_selection'" type="button" :disabled="!!downloading" @click="download('report_zip')">{{ downloading === 'report_zip' ? '正在生成…' : '下载 Markdown 报告包' }}</button>
      <button v-else type="button" :disabled="!!downloading" @click="download('md')">{{ downloading === 'md' ? '正在生成…' : '下载 Markdown 报告' }}</button>
    </div>
    <div v-if="canDownloadRaw" class="message attention-message review-download">
      <strong>原始产品市场数据文件已生成</strong>
      <p>{{ result.assistant_message || '请在右侧下载。数据清洗请输入需要清洗的关键词。' }}</p>
      <button type="button" :disabled="!!downloading" @click="downloadRaw">{{ downloading === 'raw_xlsx' ? '正在下载…' : '下载原始市场 Excel' }}</button>
    </div>
    <div v-if="isCollectionPartial" class="message warning-message">
      <strong>本次未生成原始市场数据文件</strong>
      <p>{{ result.assistant_message || '采集结果不完整，已在原始数据阶段停止。请重试采集，不要继续清洗。' }}</p>
    </div>
    <div v-if="canDownloadCleaned" class="message attention-message review-download">
      <strong>清洗已完成，请先人工审核图片列</strong>
      <p>{{ result.assistant_message || '根据图片列判断是否为同类产品；相同类保留，不相关删除。' }}</p>
      <button type="button" :disabled="!!downloading" @click="downloadCleaned">{{ downloading ? '正在下载…' : '下载清洗后的 Excel' }}</button>
    </div>
    <div v-if="awaitingDataReview" class="message attention-message review-download">
      <strong>数据汇总仍有待复核内容，分析报告尚未生成</strong>
      <p>{{ result.assistant_message || '请下载数据汇总表。可以修改待复核内容，也可以删除不相关商品整行；最终保留的商品不能含“待人工审核”或“AI图片识别，待复核”，报告将只分析保留的 ASIN。' }}</p>
      <button type="button" :disabled="!!downloading" @click="downloadReview">{{ downloading ? '正在下载…' : '下载待审核数据汇总' }}</button>
    </div>
    <p v-if="downloadError" class="form-error">{{ downloadError }}</p>
    <p v-if="job.status === 'running' || job.status === 'queued'" class="running-note">
      当前阶段：{{ job.stage }}。{{ job.execution?.note || '市场调研可能耗时较长，可离开页面后从历史任务继续查看。' }}
    </p>
    <div v-if="job.status === 'failed'" class="message error-message">
      <strong>{{ failureLabel }}</strong>
      <p>{{ job.error_message || '请检查输入和服务状态。' }}</p>
      <p v-if="uncertainExecution">接口超时或断线不代表 Hermes 已停止。审核文件和已有缓存保留；请管理员核对并接回原任务结果，不要重复提交。</p>
      <p v-else-if="job.retryable">原任务的阶段、审核文件和已有缓存会保留；修正失败原因后可重试当前阶段。</p>
      <p v-else>该错误未标记为可重试，请先检查错误原因。</p>
    </div>

    <template v-if="job.result">
      <p v-if="summaryText()" class="executive-summary">{{ summaryText() }}</p>

      <section v-if="statusAudit" class="status-audit-section">
        <div class="status-audit-head">
          <div><span>数据完整性审计</span><strong>{{ numberValue(statusAudit.expected_cells) }} 个预期单元格</strong></div>
          <b :class="{ clean: Number(statusAudit.blank_cells) === 0 }">未解释空白 {{ numberValue(statusAudit.blank_cells) }}</b>
        </div>
        <div class="status-audit-grid">
          <div><small>真实数据</small><strong>{{ numberValue(statusAudit.real_value_cells) }}</strong></div>
          <div v-for="label in missingStatusLabels" :key="label"><small>{{ label }}</small><strong>{{ numberValue(statusAudit.status_counts?.[label]) }}</strong></div>
        </div>
      </section>

      <div v-if="needsInput.length" class="message attention-message">
        <strong>需要补充信息</strong>
        <p v-for="(item, index) in needsInput" :key="index">
          {{ item.reason || item.message || JSON.stringify(item) }}
        </p>
      </div>

      <div v-if="markets.length" class="market-result-grid">
        <article v-for="market in markets" :key="market.code" class="market-result-card">
          <div class="market-result-title">
            <strong>{{ market.label || market.code }}</strong>
            <span>{{ market.sample_scope || '数据范围待确认' }}</span>
          </div>
          <div class="market-metrics">
            <div><small>月销量</small><b>{{ numberValue(market.market_size?.unit_sales) }}</b></div>
            <div><small>销售额</small><b>{{ market.currency }} {{ numberValue(market.market_size?.revenue) }}</b></div>
            <div><small>活跃 ASIN</small><b>{{ numberValue(market.market_size?.active_asins ?? market.sample_count) }}</b></div>
            <div><small>同比</small><b>{{ percentValue(market.market_size?.yoy) }}</b></div>
          </div>
          <p v-if="market.limitations?.length" class="limitation">{{ market.limitations.join('；') }}</p>
        </article>
      </div>

      <section v-if="conclusions.length" class="conclusion-section">
        <h3>调研结论</h3>
        <article v-for="(item, index) in conclusions" :key="item.id || index" class="conclusion-card">
          <span>{{ item.dimension || item.type || `结论 ${index + 1}` }}</span>
          <strong>{{ item.operational_meaning || item.conclusion || item.evidence }}</strong>
          <p v-if="item.evidence && item.operational_meaning">依据：{{ item.evidence }}</p>
          <p v-if="item.risk_or_opportunity">风险 / 机会：{{ item.risk_or_opportunity }}</p>
          <p v-if="item.next_verification">下一步复核：{{ item.next_verification }}</p>
        </article>
      </section>

      <div v-if="warnings.length" class="message warning-message">
        <strong>数据限制</strong>
        <p v-for="(warning, index) in warnings" :key="index">{{ typeof warning === 'string' ? warning : JSON.stringify(warning) }}</p>
      </div>

      <details class="raw-result">
        <summary>查看完整结构化结果</summary>
        <pre>{{ JSON.stringify(job.result, null, 2) }}</pre>
      </details>
    </template>
  </section>
</template>
