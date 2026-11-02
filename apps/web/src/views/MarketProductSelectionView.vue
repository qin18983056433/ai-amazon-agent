<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import MarketResearchJobPanel from '../components/MarketResearchJobPanel.vue'
import MarketResearchUploadField from '../components/MarketResearchUploadField.vue'
import { useResilientPolling } from '../composables/useResilientPolling'
import {
  continueProductSelectionResearch,
  createProductSelectionResearch,
  getMarketResearchJob,
  listMarketResearchJobs,
  type MarketResearchJob,
  type ResearchFileRole,
  type UploadedResearchFile,
} from '../api/marketResearch'

type ChatRole = 'assistant' | 'user'
interface ChatMessage { id: string; role: ChatRole; text: string; files?: string[]; notice?: string }

const GREETING = '你好，我是乐萍市场分析智能体。请先选择精准词或泛词，再输入产品原始市场关键词，例如 rebar stakes。精准词采集后保留全部商品、嵌入图片，直接交由人工清洗审核；泛词先按清洗关键词自动清洗再嵌图。之后均需两次人工审核，再生成细分市场报告。'
const SITE_NOTICE = '⚠ 开始任务前请先确认下方“目标站点”，原始市场数据与后续分析都会严格使用该站点。'
const messages = ref<ChatMessage[]>([{ id: 'greeting', role: 'assistant', text: GREETING, notice: SITE_NOTICE }])
const messageInput = ref('')
const marketplace = ref('US')
const keywordType = ref<'exact' | 'broad'>('broad')
const cleaningKeywords = ref('')
const composerFiles = ref<UploadedResearchFile[]>([])
const segmentationMode = ref<'built_in' | 'custom'>('built_in')
const segmentationRuleTitle = ref('钢筋钉细分规则')
const customSegmentationRules = ref('')
const currentJob = ref<MarketResearchJob | null>(null)
const history = ref<MarketResearchJob[]>([])
const sending = ref(false)
const error = ref('')
const lastAnnounced = ref('')

const finalStatuses = new Set(['awaiting_review', 'completed', 'partial', 'needs_input', 'failed'])
const stage = computed(() => currentJob.value?.stage || '')
const waitingForAction = computed(() => currentJob.value?.status === 'awaiting_review' || currentJob.value?.status === 'needs_input' || currentJob.value?.status === 'failed')
const uploadRole = computed<ResearchFileRole | undefined>(() => {
  if (currentJob.value?.status === 'awaiting_review' && stage.value === 'clean_review') return 'reviewed_cleaned'
  if (['awaiting_review', 'needs_input'].includes(currentJob.value?.status || '') && stage.value === 'data_review') return 'reviewed_data_summary'
  return undefined
})
const showUpload = computed(() => !!uploadRole.value)
const canSend = computed(() => {
  if (sending.value || currentJob.value?.status === 'running' || currentJob.value?.status === 'queued') return false
  // A failed job keeps its real workflow stage for diagnostics and safe retry.
  // Evaluate retryability before stage-specific input requirements; otherwise a
  // failed data_review job would require a new file while its upload field is hidden.
  if (currentJob.value?.status === 'failed') return currentJob.value.retryable === true
  if (stage.value === 'raw_data_ready') return !!cleaningKeywords.value.trim()
  if (stage.value === 'clean_review' || stage.value === 'data_review') return composerFiles.value.length === 1
  if (stage.value === 'segmentation_rule_selection') {
    return segmentationMode.value === 'built_in' ? !!segmentationRuleTitle.value.trim() : !!customSegmentationRules.value.trim()
  }
  if (stage.value === 'outlier_review') return true
  if (stage.value === 'collect_partial') return true
  return !!messageInput.value.trim()
})

function id(prefix: string) { return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}` }
function splitValues(value: string): string[] {
  return value.split(/[\n,，;；]+/).map((item) => item.trim()).filter(Boolean)
}
function append(role: ChatRole, text: string, files?: string[]) {
  messages.value.push({ id: id(role), role, text, files })
}
function assistantMessage(job: MarketResearchJob): string {
  const result = job.result || {}
  if (job.status === 'needs_input' && job.stage === 'raw_data_ready') return String(result.assistant_message || '原始产品市场数据文件已生成，请在右侧下载。请输入数据清洗关键词后继续。')
  if (job.status === 'needs_input' && job.stage === 'collect_partial') return String(result.assistant_message || '原始数据采集未完整，本次没有生成残缺文件。点击发送即可按原任务断点重试。')
  if (job.status === 'awaiting_review' && job.stage === 'clean_review') return String(result.assistant_message || (job.request.keyword_type === 'exact' ? '全部商品已保留并嵌入图片。请下载审核表，人工查看图片、删除不相关商品后，上传审核后的表格。' : '自动清洗和图片嵌入已完成。请在右侧下载清洗表，人工审核图片后上传修改完成的表格。'))
  if (job.status === 'awaiting_review' && job.stage === 'data_review') return String(result.assistant_message || '数据汇总表已生成。请人工核对：可以修改待复核内容，也可以删除不相关商品整行；系统将以“数据汇总”中最终保留的 ASIN 作为报告范围。')
  if (job.status === 'needs_input' && job.stage === 'data_review') return String(result.assistant_message || '上传的数据汇总未通过权威文件校验，请根据提示重新上传本任务对应的审核表。')
  if (job.status === 'needs_input' && job.stage === 'segmentation_rule_selection') return String(result.assistant_message || '数据汇总审核已通过。请选择钢筋钉细分规则，或输入自定义细分市场规则。')
  if (job.status === 'needs_input' && job.stage === 'outlier_review') return String(result.assistant_message || '检测到尚未完成证据核验的离群指标，已停止生成最终结论。点击发送可按原任务重新核验。')
  if (job.status === 'completed') return '选品市场调研已完成，最终数据工作簿和 Markdown 细分报告包已生成，请在右侧下载。'
  if (job.status === 'partial') return '选品调研已部分完成，请在右侧查看真实数据、报告和数据限制。'
  if (job.status === 'failed') return `任务执行失败：${job.error_message || '请检查输入后重试。'}`
  if (job.status === 'running') return `正在执行：${job.stage || '市场调研'}。任务会在后台继续，可以离开当前页面。`
  return '任务已进入队列，正在等待执行。'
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
  if (previousMarker !== nextMarker || finalStatuses.has(currentJob.value.status)) announce(currentJob.value)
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
  if (!canSend.value) return
  const text = messageInput.value.trim()
  const files = [...composerFiles.value]
  sending.value = true
  error.value = ''
  append('user', text || actionLabel(), files.map((item) => item.original_name))
  try {
    if (currentJob.value && waitingForAction.value) {
      if (currentJob.value.status === 'failed') {
        currentJob.value = await continueProductSelectionResearch(currentJob.value.id, { message: text || '重试当前阶段' })
        append('assistant', '正在复用原任务、原审核文件和 Hermes 缓存重试失败阶段。')
      } else if (stage.value === 'collect_partial') {
        currentJob.value = await continueProductSelectionResearch(currentJob.value.id, { message: text || '重试原始市场数据采集' })
        append('assistant', '正在按原任务断点续传，仅补拉未成功的分页。')
      } else if (stage.value === 'raw_data_ready') {
        const keywords = splitValues(cleaningKeywords.value)
        if (!keywords.length) throw new Error('请输入至少一个数据清洗关键词')
        currentJob.value = await continueProductSelectionResearch(currentJob.value.id, {
          message: text || `按关键词清洗：${keywords.join('、')}`,
          cleaning_keywords: keywords,
        })
        append('assistant', '已收到清洗关键词。正在自动清洗，仅为保留商品下载并嵌入图片。')
      } else if (stage.value === 'clean_review') {
        if (files.length !== 1 || files[0].role !== 'reviewed_cleaned') throw new Error('请上传一份人工审核后的清洗表')
        currentJob.value = await continueProductSelectionResearch(currentJob.value.id, {
          message: text || '已修改，继续执行',
          input_files: files.map(({ file_id, role }) => ({ file_id, role })),
        })
        append('assistant', '已收到人工审核后的清洗表，正在生成待审核数据汇总。')
      } else if (stage.value === 'data_review') {
        if (files.length !== 1 || files[0].role !== 'reviewed_data_summary') throw new Error('请上传一份人工审核后的数据汇总表')
        const pending = Number(files[0].inspection?.pending_review_cells || 0)
        if (pending > 0) throw new Error(`数据汇总仍有 ${pending} 个待复核单元格，请修改并保存后重新上传`)
        currentJob.value = await continueProductSelectionResearch(currentJob.value.id, {
          message: text || '已修改，继续执行',
          input_files: files.map(({ file_id, role }) => ({ file_id, role })),
        })
        append('assistant', '数据汇总已通过前置校验，正在确认细分市场规则选择。')
      } else if (stage.value === 'segmentation_rule_selection') {
        const title = segmentationMode.value === 'built_in' ? segmentationRuleTitle.value.trim() : ''
        const custom = segmentationMode.value === 'custom' ? customSegmentationRules.value.trim() : ''
        currentJob.value = await continueProductSelectionResearch(currentJob.value.id, {
          message: text || title || '使用自定义细分市场规则',
          segmentation_rule_title: title || undefined,
          custom_segmentation_rules: custom || undefined,
        })
        append('assistant', '已收到细分市场规则，正在严格依据人工审核后的数据汇总生成最终报告。')
      } else if (stage.value === 'outlier_review') {
        currentJob.value = await continueProductSelectionResearch(currentJob.value.id, {
          message: text || '重新验证离群指标',
        })
        append('assistant', '正在重新核验离群同比、低基数、缺失数据和来源冲突；未取得足够证据时不会生成最终结论。')
      } else {
        throw new Error('当前任务阶段不支持继续操作')
      }
    } else {
      const keyword = text
      if (!keyword) throw new Error('请输入产品原始市场关键词')
      currentJob.value = await createProductSelectionResearch({
        product_name: keyword,
        keyword_type: keywordType.value,
        marketplace: marketplace.value,
        keyword,
        competitor_asins: [],
        new_product_days: 365,
        input_mode: 'mcp_only',
        input_files: [],
        user_message: text,
      })
      append('assistant', `已收到${keywordType.value === 'exact' ? '精准词' : '泛词'}“${keyword}”，正在获取 ${marketplace.value} 站全部商品分页。${keywordType.value === 'exact' ? '采集完成后保留全部商品并嵌入图片，直接进入人工清洗审核。' : '原始表生成后，请提供清洗关键词，执行自动清洗并嵌图后进入人工审核。'}`)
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

function actionLabel(): string {
  if (currentJob.value?.status === 'failed') return '重试当前阶段'
  if (stage.value === 'collect_partial') return '重试采集未完成分页'
  if (stage.value === 'raw_data_ready') return '确认清洗关键词并开始清洗'
  if (stage.value === 'clean_review') return '上传审核后的清洗表并继续'
  if (stage.value === 'data_review') return '上传审核后的数据汇总并继续'
  if (stage.value === 'segmentation_rule_selection') return '确认细分市场规则并生成报告'
  if (stage.value === 'outlier_review') return '重新验证离群指标'
  return '发送'
}
function placeholder(): string {
  if (currentJob.value?.status === 'failed') return currentJob.value.retryable === false
    ? '当前错误未标记为可重试，请先检查右侧错误信息'
    : '可补充说明，或直接点击发送重试当前阶段'
  if (stage.value === 'collect_partial') return '可补充说明，或直接点击发送断点重试'
  if (stage.value === 'raw_data_ready') return '可补充清洗要求；数据清洗关键词请填写在上方'
  if (stage.value === 'clean_review') return '请上传修改后的清洗表，可输入：已修改，继续执行'
  if (stage.value === 'data_review') return '请上传审核后的数据汇总表；可删除不相关商品整行，但保留商品不能含待复核状态'
  if (stage.value === 'segmentation_rule_selection') return '可补充报告侧重点'
  if (stage.value === 'outlier_review') return '可补充指定数据源或核验说明，或直接点击发送重新核验'
  return '请输入产品原始市场关键词，例如：rebar stakes'
}
function onComposerKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void send() }
}
async function loadHistory() {
  try { history.value = await listMarketResearchJobs('product_selection') } catch { /* 未登录时主界面仍可展示 */ }
}
function openHistory(job: MarketResearchJob) {
  stopPolling()
  currentJob.value = job
  const prior = typeof job.request?.user_message === 'string' ? job.request.user_message : job.product_name
  messages.value = [{ id: 'greeting', role: 'assistant', text: GREETING, notice: SITE_NOTICE }, { id: id('user'), role: 'user', text: prior }, { id: id('assistant'), role: 'assistant', text: assistantMessage(job) }]
  lastAnnounced.value = `${job.id}:${job.status}:${job.stage}`
  composerFiles.value = []
  if (!finalStatuses.has(job.status)) startPolling()
}

onMounted(() => void loadHistory())
onUnmounted(stopPolling)
</script>

<template>
  <main class="research-workspace chat-research-workspace selection-workspace">
    <div class="research-container chat-research-container">
      <div class="research-topline">
        <RouterLink class="research-back" to="/workspace/market-research">← 市场调研</RouterLink>
        <span class="research-badge">选品市场调研</span>
      </div>

      <div class="chat-research-layout">
        <section class="agent-chat-shell">
          <header class="agent-chat-header">
            <div class="agent-avatar">乐</div>
            <div><h1>乐萍市场分析智能体</h1><p>输入关键词，按五阶段流程完成选品调研</p></div>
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
            <div v-if="!waitingForAction || currentJob?.status === 'completed' || currentJob?.status === 'failed'" class="cleaning-keyword-line selection-option-line marketplace-selector">
              <label for="selection-keyword-type">关键词类型</label>
              <select id="selection-keyword-type" v-model="keywordType" :disabled="sending || currentJob?.status === 'running' || currentJob?.status === 'queued'">
                <option value="exact">精准词（嵌图后直接人工审核）</option>
                <option value="broad">泛词（自动清洗后人工审核）</option>
              </select>
              <label for="selection-marketplace">目标站点</label>
              <select id="selection-marketplace" v-model="marketplace">
                <option v-for="code in ['US','JP','UK','DE','FR','IT','ES','CA']" :key="code" :value="code">{{ code }}</option>
              </select>
            </div>
            <div v-if="stage === 'raw_data_ready'" class="cleaning-keyword-line">
              <label for="selection-cleaning-keywords">数据清洗关键词</label>
              <input id="selection-cleaning-keywords" v-model="cleaningKeywords" placeholder="必填，例如：stakes；多个词用逗号分隔" />
            </div>
            <div v-if="stage === 'segmentation_rule_selection'" class="cleaning-keyword-line selection-rule-line">
              <select v-model="segmentationMode">
                <option value="built_in">使用现有规则</option>
                <option value="custom">输入自定义规则</option>
              </select>
              <select v-if="segmentationMode === 'built_in'" v-model="segmentationRuleTitle">
                <option value="钢筋钉细分规则">钢筋钉细分规则</option>
              </select>
              <input v-else v-model="customSegmentationRules" placeholder="规则名称、划分维度、细分区间、未匹配项处理方式" />
            </div>
            <textarea v-model="messageInput" :placeholder="placeholder()" rows="3" @keydown="onComposerKeydown"></textarea>
            <div class="composer-footer">
              <MarketResearchUploadField v-if="showUpload" v-model="composerFiles" research-type="product_selection" compact :upload-role="uploadRole" />
              <div class="composer-context">
                <span v-if="stage === 'clean_review'">等待上传人工审核后的清洗表</span>
                <span v-else-if="stage === 'data_review'">可修改待复核内容或删除不相关商品整行</span>
                <span v-else-if="stage === 'raw_data_ready'">填写清洗关键词后继续</span>
                <span v-else-if="stage === 'segmentation_rule_selection'">选择现有规则或输入自定义规则</span>
                <span v-else-if="stage === 'outlier_review'">等待离群指标取得可审计证据</span>
                <span v-else-if="currentJob?.status === 'failed' && currentJob.retryable">将复用原任务文件与缓存，只重试当前阶段</span>
                <span v-else>Enter 发送，Shift + Enter 换行</span>
              </div>
              <button class="composer-send" type="button" :disabled="!canSend" @click="send">{{ sending ? '发送中' : `${actionLabel()} ↑` }}</button>
            </div>
            <p v-if="error" class="form-error composer-error">{{ error }}</p>
          </div>
        </section>

        <aside class="research-output-column">
          <div class="output-column-heading"><div><span>RESULTS</span><h2>结果输出</h2></div><p>原始数据、清洗表、数据汇总与报告会显示在这里</p></div>
          <MarketResearchJobPanel :job="currentJob" />
          <div v-if="!currentJob" class="empty-result-state"><div>↗</div><strong>还没有任务结果</strong><p>在左侧输入产品关键词开始选品调研。</p></div>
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
.selection-workspace { --accent: #22d3ee; --accent-rgb: 34,211,238; }
.selection-option-line select, .selection-rule-line select {
  min-width: 130px; border: 0; outline: 0; color: #fff7ed; background: transparent; font: inherit;
}
.selection-option-line select option, .selection-rule-line select option {
  color: #0f172a; background: #ffffff;
}
.selection-rule-line { grid-template-columns: minmax(130px,.45fr) minmax(0,1fr); }
.selection-rule-line input { min-width: 0; border: 0; outline: 0; color: #fff7ed; background: transparent; font: inherit; }
@media (max-width: 640px) { .selection-rule-line { grid-template-columns: 1fr; } }
</style>
