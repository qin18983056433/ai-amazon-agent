<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import MarketResearchJobPanel from '../components/MarketResearchJobPanel.vue'
import MarketResearchUploadField from '../components/MarketResearchUploadField.vue'
import { useResilientPolling } from '../composables/useResilientPolling'
import {
  createOperationsResearch,
  continueOperationsResearch,
  getMarketResearchJob,
  listMarketResearchJobs,
  type MarketResearchJob,
  type UploadedResearchFile,
} from '../api/marketResearch'

type ChatRole = 'assistant' | 'user'
interface ChatMessage { id: string; role: ChatRole; text: string; files?: string[]; notice?: string }

const GREETING = '你好，我是乐萍市场分析智能体。请直接告诉我需要调研的产品，也可以上传卖家精灵原始商品数据文件。我会先清洗并等待审核；数据汇总如仍有待复核项，会再次请你修改确认，之后才生成市场分析报告 😊'
const SITE_NOTICE = '⚠ 开始任务前请先确认下方“目标站点”。如需同时调研多个站点，请在消息中明确写出全部站点。'
const messages = ref<ChatMessage[]>([{ id: 'greeting', role: 'assistant', text: GREETING, notice: SITE_NOTICE }])
const messageInput = ref('')
const marketplace = ref('US')
const cleaningKeywords = ref('')
const composerFiles = ref<UploadedResearchFile[]>([])
const currentJob = ref<MarketResearchJob | null>(null)
const history = ref<MarketResearchJob[]>([])
const sending = ref(false)
const error = ref('')
const lastAnnounced = ref('')

const finalStatuses = new Set(['awaiting_review', 'completed', 'partial', 'needs_input', 'failed'])
const awaitingReview = computed(() => currentJob.value?.status === 'awaiting_review')
const awaitingDataReview = computed(() => awaitingReview.value && currentJob.value?.stage === 'data_review')
const canSend = computed(() => !!messageInput.value.trim() && !sending.value)
const detectedMarkets = computed(() => inferMarketplaces(messageInput.value).length ? inferMarketplaces(messageInput.value) : [marketplace.value])
const detectedProduct = computed(() => inferProductName(messageInput.value, composerFiles.value))

function id(prefix: string) { return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}` }
function splitValues(value: string): string[] {
  return value.split(/[\n,，;；]+/).map((item) => item.trim()).filter(Boolean)
}

function inferMarketplaces(text: string): string[] {
  const rules: Array<[string, RegExp]> = [
    ['US', /美国站|美国市场|\bUS\b/i], ['JP', /日本站|日本市场|\bJP\b/i],
    ['UK', /英国站|欧洲站|英国市场|\bUK\b/i], ['DE', /德国站|德国市场|\bDE\b/i],
    ['FR', /法国站|法国市场|\bFR\b/i], ['IT', /意大利站|\bIT\b/i],
    ['ES', /西班牙站|\bES\b/i], ['CA', /加拿大站|\bCA\b/i],
  ]
  const found = rules.filter(([, pattern]) => pattern.test(text)).map(([code]) => code)
  return found
}

function inferProductName(text: string, files: UploadedResearchFile[]): string {
  const normalized = text.trim().replace(/[“”"']/g, '')
  const explicit = normalized.match(/(?:分析|调研|研究|清洗)(?:一下|一份|这个|这些)?\s*([A-Za-z0-9\u4e00-\u9fff()（）_-]{1,40}?)(?=美国站|日本站|英国站|欧洲站|德国站|法国站|意大利站|西班牙站|加拿大站|\bUS\b|\bJP\b|\bUK\b|\bDE\b|\bFR\b|\bIT\b|\bES\b|\bCA\b|[，,。；;\n]|$)/i)
  if (explicit?.[1]) return explicit[1]
  if (files.length) {
    const stem = files[0].original_name.replace(/\.(xlsx|csv)$/i, '').replace(/^Search\([^)]*\)-?/i, '').trim()
    if (stem) return stem.slice(0, 80)
  }
  const cleaned = normalized
    .replace(/请|帮我|麻烦|进行|做一份|市场调研|市场分析|运营调研|分析一下|调研一下|分析|调研|研究|清洗/g, '')
    .replace(/美国站|日本站|英国站|欧洲站|德国站|法国站|意大利站|西班牙站|加拿大站|\b(?:US|JP|UK|DE|FR|IT|ES|CA)\b/gi, '')
    .replace(/[，,。；;：:\n]/g, ' ').trim()
  return cleaned.slice(0, 80) || '市场调研任务'
}

function assistantMessage(job: MarketResearchJob): string {
  const result = job.result || {}
  if (job.status === 'awaiting_review' && job.stage === 'data_review') return String(result.assistant_message || '数据汇总仍有待复核内容，暂不生成分析报告。请下载并修改数据汇总，完成后重新上传并回复“已修改，继续生成报告”。')
  if (job.status === 'awaiting_review') return String(result.assistant_message || '清洗已完成。请下载清洗后的表格，根据图片列审核；确认无误后回复“继续执行”，有修改则上传修改后的文件并回复“已修改，继续执行”。')
  if (job.status === 'completed') return '市场调研已完成，Excel 数据汇总和 Markdown 分析报告已生成，请在右侧结果区下载。'
  if (job.status === 'partial') return '调研已部分完成，现有真实数据和未解决项已写入报告，请在右侧下载并查看数据限制。'
  if (job.status === 'needs_input') return String(result.assistant_message || '继续执行前还需要补充信息，请查看右侧提示后直接回复。')
  if (job.status === 'failed') return `任务执行失败：${job.error_message || '请检查输入后重试。'}`
  if (job.status === 'running') return `正在执行：${job.stage || '市场调研'}，可以离开页面，任务会在后台继续。`
  return '任务已进入队列，正在等待执行。'
}

function append(role: ChatRole, text: string, files?: string[]) {
  messages.value.push({ id: id(role), role, text, files })
}
function announce(job: MarketResearchJob, force = false) {
  const marker = `${job.id}:${job.status}:${job.stage}`
  if (!force && marker === lastAnnounced.value) return
  lastAnnounced.value = marker
  append('assistant', assistantMessage(job))
}
async function refreshJob(): Promise<boolean> {
  if (!currentJob.value) return false
  const previousMarker = `${currentJob.value.status}:${currentJob.value.stage}`
  currentJob.value = await getMarketResearchJob(currentJob.value.id)
  const nextMarker = `${currentJob.value.status}:${currentJob.value.stage}`
  if (nextMarker !== previousMarker || finalStatuses.has(currentJob.value.status)) announce(currentJob.value)
  if (finalStatuses.has(currentJob.value.status)) {
    await loadHistory()
    return false
  }
  return true
}
const {
  connectionMessage,
  isReconnecting,
  lastError: pollingError,
  retryNow: retryPollingNow,
  start: startPolling,
  stop: stopPolling,
} = useResilientPolling(refreshJob)

async function send() {
  const text = messageInput.value.trim()
  if (!text || sending.value) return
  if (!awaitingReview.value && composerFiles.value.length && !splitValues(cleaningKeywords.value).length) {
    error.value = '上传原始文件时，请填写数据清洗关键词'
    return
  }
  if (awaitingDataReview.value && composerFiles.value.length !== 1) {
    error.value = '请上传一份人工修改完成的数据汇总.xlsx 后再继续生成报告'
    return
  }
  if (awaitingDataReview.value && Number(composerFiles.value[0]?.inspection?.pending_review_cells) > 0) {
    const file = composerFiles.value[0]
    const locations = file.inspection.pending_review_locations?.slice(0, 10).join('、')
    error.value = `数据汇总仍有 ${file.inspection.pending_review_cells} 个待复核单元格${locations ? `（如 ${locations}）` : ''}，请修改并保存后重新上传`
    return
  }
  sending.value = true
  error.value = ''
  const files = [...composerFiles.value]
  const wasAwaitingDataReview = awaitingDataReview.value
  append('user', text, files.map((item) => item.original_name))
  try {
    if (awaitingReview.value && currentJob.value) {
      currentJob.value = await continueOperationsResearch(currentJob.value.id, {
        message: text,
        input_files: files.map(({ file_id, role }) => ({ file_id, role })),
      })
      append('assistant', wasAwaitingDataReview
        ? '已收到人工审核后的数据汇总，正在严格依据该表生成最终分析报告。'
        : files.length ? '已收到修改后的清洗文件，正在基于人工审核结果获取真实市场数据。' : '清洗审核已确认，正在继续获取真实市场数据并生成数据汇总。')
    } else {
      const inferredMarketplaces = inferMarketplaces(text)
      const marketplaces = inferredMarketplaces.length ? inferredMarketplaces : [marketplace.value]
      const productName = inferProductName(text, files)
      currentJob.value = await createOperationsResearch({
        product_name: productName,
        marketplaces,
        period_end: 'latest',
        keywords: {},
        category_ids: {},
        competitor_asins: {},
        attribute_dimensions: ['颜色', '形状', '尺寸（ft）', '直径', '数量（pcs）'],
        exclusion_rules: [],
        max_asins_per_market: 300,
        trend_months: 24,
        input_mode: files.length ? 'hybrid' : 'mcp_only',
        input_files: files.map(({ file_id, role }) => ({ file_id, role })),
        cleaning_keywords: splitValues(cleaningKeywords.value),
        user_message: text,
      })
      append('assistant', files.length ? '文件已接收，正在清洗并保留原表B列图片。清洗完成后我会暂停，等待你人工审核。' : `已识别产品“${productName}”，站点 ${marketplaces.join('、')}，正在开始运营市场调研。`)
    }
    messageInput.value = ''
    cleaningKeywords.value = ''
    composerFiles.value = []
    lastAnnounced.value = ''
    startPolling()
    await loadHistory()
  } catch (err) {
    const detail = err instanceof Error ? err.message : '消息发送失败'
    error.value = detail
    append('assistant', detail)
  } finally { sending.value = false }
}

function onComposerKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void send() }
}
async function loadHistory() {
  try { history.value = await listMarketResearchJobs('operations') } catch { /* 未登录时主界面仍可展示 */ }
}
function openHistory(job: MarketResearchJob) {
  stopPolling()
  currentJob.value = job
  const request = job.request || {}
  const priorMessage = typeof request.user_message === 'string' ? request.user_message : `查看 ${job.product_name} 的调研任务`
  messages.value = [{ id: 'greeting', role: 'assistant', text: GREETING, notice: SITE_NOTICE }, { id: id('user'), role: 'user', text: priorMessage }, { id: id('assistant'), role: 'assistant', text: assistantMessage(job) }]
  lastAnnounced.value = `${job.id}:${job.status}:${job.stage}`
  if (!finalStatuses.has(job.status)) startPolling()
}

onMounted(() => void loadHistory())
onUnmounted(stopPolling)
</script>

<template>
  <main class="research-workspace chat-research-workspace">
    <div class="research-container chat-research-container">
      <div class="research-topline">
        <RouterLink class="research-back" to="/workspace/market-research">← 市场调研</RouterLink>
        <span class="research-badge">运营市场调研</span>
      </div>

      <div class="chat-research-layout">
        <section class="agent-chat-shell">
          <header class="agent-chat-header">
            <div class="agent-avatar">乐</div>
            <div><h1>乐萍市场分析智能体</h1><p>上传文件或直接描述产品和站点</p></div>
            <span class="agent-online" :class="{ disconnected: isReconnecting }">{{ isReconnecting ? '● 连接中断' : '● 在线' }}</span>
          </header>

          <div class="agent-message-list">
            <article v-for="item in messages" :key="item.id" class="agent-message" :class="item.role">
              <div v-if="item.role === 'assistant'" class="message-avatar">乐</div>
              <div class="message-content">
                <p>{{ item.text }}</p>
                <p v-if="item.notice" class="message-site-notice">{{ item.notice }}</p>
                <div v-if="item.files?.length" class="message-files"><span v-for="file in item.files" :key="file">📎 {{ file }}</span></div>
              </div>
            </article>
          </div>

          <div class="agent-composer">
            <div v-if="isReconnecting" class="poll-connection-warning" role="status">
              <div><strong>服务连接已中断</strong><span>{{ connectionMessage }}</span><small>{{ pollingError }}</small></div>
              <button type="button" @click="retryPollingNow">立即重连</button>
            </div>
            <div v-if="!awaitingReview" class="cleaning-keyword-line marketplace-selector">
              <label for="operations-marketplace">目标站点</label>
              <select id="operations-marketplace" v-model="marketplace">
                <option v-for="code in ['US','JP','UK','DE','FR','IT','ES','CA']" :key="code" :value="code">{{ code }}</option>
              </select>
            </div>
            <div v-if="composerFiles.length && !awaitingReview" class="cleaning-keyword-line">
              <label for="cleaning-keywords">数据清洗关键词</label>
              <input id="cleaning-keywords" v-model="cleaningKeywords" placeholder="必填，例如：stakes；多个词用逗号分隔" />
            </div>
            <textarea
              v-model="messageInput"
              :placeholder="awaitingDataReview ? '请先上传修改完成的数据汇总.xlsx，再输入：已修改，继续生成报告' : awaitingReview ? '审核无修改请输入：继续执行；有修改请添加文件后输入：已修改，继续执行' : '例如：请分析钢筋钉美国站和英国站，或上传卖家精灵原始文件…'"
              rows="3"
              @keydown="onComposerKeydown"
            ></textarea>
            <div class="composer-footer">
              <MarketResearchUploadField v-model="composerFiles" research-type="operations" compact :upload-role="awaitingDataReview ? 'reviewed_data_summary' : undefined" />
              <div class="composer-context">
                <span v-if="messageInput.trim() && !awaitingReview">识别：{{ detectedProduct }} · {{ detectedMarkets.join(' / ') }}</span>
                <span v-else>{{ awaitingDataReview ? '等待上传人工修改后的数据汇总' : awaitingReview ? '正在等待清洗结果审核确认' : 'Enter 发送，Shift + Enter 换行' }}</span>
              </div>
              <button class="composer-send" type="button" :disabled="!canSend" @click="send">{{ sending ? '发送中' : '发送 ↑' }}</button>
            </div>
            <p v-if="error" class="form-error composer-error">{{ error }}</p>
          </div>
        </section>

        <aside class="research-output-column">
          <div class="output-column-heading"><div><span>RESULTS</span><h2>结果输出</h2></div><p>清洗文件、数据汇总与报告会显示在这里</p></div>
          <MarketResearchJobPanel :job="currentJob" />
          <RouterLink
            v-if="currentJob?.status === 'completed'"
            class="review-handoff-button"
            :to="{ path: '/workspace/review-insights/operations', query: { market_job_id: currentJob.id } }"
          >
            使用本次市场调研进行评论分析 →
          </RouterLink>
          <div v-if="!currentJob" class="empty-result-state"><div>↗</div><strong>还没有任务结果</strong><p>在左侧发送消息或上传文件开始调研。</p></div>
          <details class="compact-history">
            <summary>最近任务（{{ history.length }}）</summary>
            <button v-for="job in history" :key="job.id" type="button" @click="openHistory(job)"><strong>{{ job.product_name }}</strong><span>{{ job.status }} · {{ new Date(job.created_at).toLocaleString('zh-CN') }}</span></button>
            <p v-if="!history.length">暂无历史任务</p>
          </details>
        </aside>
      </div>
    </div>
  </main>
</template>

<style>
@import '../styles/market-research.css';
.review-handoff-button{display:block;margin-top:14px;padding:11px 14px;border:1px solid rgba(96,165,250,.45);border-radius:10px;color:#bfdbfe;background:rgba(37,99,235,.16);text-decoration:none;font-weight:600;text-align:center;}
.review-handoff-button:hover{background:rgba(37,99,235,.28);}
</style>
