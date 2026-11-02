import { getToken } from './auth'

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || ''
const ROOT = `${API_BASE.replace(/\/$/, '')}/api/v1/review-intelligence`

export type ReviewSourceMode = 'xlsx' | 'mcp' | 'mixed'
export type ReviewModelChoice = 'local_qwen' | 'deepseek_v4_1_flash' | 'gpt_5_6_sol' | 'gpt_6_1_sol'

export interface ReviewJobOptions {
  source_mode: ReviewSourceMode
  marketplace: string
  product_asin: string
  competitor_asins: string[]
  file_asins: string[]
  market_job_id?: string | null
  market_segment?: string | null
  market_analysis_mode?: 'manual' | 'market' | 'mixed'
  market_top_n?: number
  manual_asins?: string[]
  analysis_mode: 'FULL' | 'FAST'
  model_choice: ReviewModelChoice
  time_window: string
  start_date: string | null
  end_date: string | null
  include_missing_dates: boolean
  max_reviews_per_asin: 50 | 100 | 300 | 500 | 1000
  variant_mode: 'input_asin' | 'separate_children'
  fetch_product_detail: boolean
  auto_competitors: number
  fetch_keyword_overview: boolean
  fetch_keyword_detail: boolean
  competitor_children: boolean
  fetch_sales_trend: boolean
  sales_trend_months: 6 | 12 | 14
  keyword_enrichment_limit: number
  max_batch_tokens: number
  max_reviews_per_batch: number
  concurrency: number
  dynamic_scheduling: boolean
  timeout_seconds: number
  max_attempts: number
  mcp_requests_per_minute: number
  cache_mode: 'prefer' | 'refresh'
  cache_ttl_hours: number
  checkpoint_pages: number
  execution_owner: 'local_skill_worker' | 'hermes'
  hermes_rescue: boolean
}

export interface ChartItem { name: string; count?: number; rate?: number; difference?: number; direction?: string }
export interface ReviewJobStatus {
  job_id: string
  status: string
  stage: string
  progress: number
  processed: number
  total: number
  metrics: Record<string, number | string | boolean>
  executor?: string | null
  execution_id?: string | null
  message: string
  error?: string | null
  summary?: {
    kpis: { raw_reviews: number; effective_reviews: number; core_scenes: number; priority_pains: number }
    top_pains: ChartItem[]
    top_scenes: ChartItem[]
    core_differences: ChartItem[]
    top_selling?: ChartItem[]
    top_unmet?: ChartItem[]
    top_personas?: ChartItem[]
    conclusions: string[]
  } | null
  downloads: Record<string, string>
}

export interface MarketResearchJobSummary {
  job_id: string
  id?: string
  product_name?: string | null
  name?: string | null
  research_type?: string | null
  created_at?: string | null
  stage?: string | null
  marketplace?: string | null
  site?: string | null
}

export interface MarketSegmentAsin {
  asin: string
  role?: string
  attributes?: Record<string, unknown>
}

function readableApiValue(value: unknown): string {
  if (typeof value === 'string') return value
  if (value == null) return ''
  if (Array.isArray(value)) return value.map(readableApiValue).filter(Boolean).join('；')
  if (typeof value === 'object') {
    const item = value as Record<string, unknown>
    const message = readableApiValue(item.msg ?? item.message ?? item.error ?? item.detail)
    const location = Array.isArray(item.loc) ? item.loc.map(String).join('.') : ''
    if (message) return location ? `${location}：${message}` : message
    try { return JSON.stringify(value) } catch { return '服务返回了无法解析的错误信息' }
  }
  return String(value)
}

async function parse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    throw new Error(readableApiValue(body.detail) || `请求失败（${response.status}）`)
  }
  return response.json() as Promise<T>
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = getToken()
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra
}

export async function getCompletedMarketResearchJobs(): Promise<MarketResearchJobSummary[]> {
  const result = await parse<{ jobs?: MarketResearchJobSummary[] }>(await fetch(`${ROOT}/market-research/jobs`, {
    cache: 'no-store', headers: authHeaders(),
  }))
  return Array.isArray(result.jobs) ? result.jobs : []
}

export async function getMarketResearchSegments(jobId: string): Promise<string[]> {
  const result = await parse<{ segments?: string[] }>(await fetch(`${ROOT}/market-research/${encodeURIComponent(jobId)}/segments`, {
    cache: 'no-store', headers: authHeaders(),
  }))
  return Array.isArray(result.segments) ? result.segments : []
}

export async function getMarketSegmentAsins(jobId: string, segment: string): Promise<MarketSegmentAsin[]> {
  const result = await parse<{ asins?: MarketSegmentAsin[] }>(await fetch(
    `${ROOT}/market-research/${encodeURIComponent(jobId)}/segments/${encodeURIComponent(segment)}/asins`,
    { cache: 'no-store', headers: authHeaders() },
  ))
  return Array.isArray(result.asins) ? result.asins : []
}

export async function createReviewJob(options: ReviewJobOptions, files: File[]): Promise<ReviewJobStatus> {
  const form = new FormData()
  form.append('options_json', JSON.stringify(options))
  files.forEach((file) => form.append('files', file))
  return parse(await fetch(`${ROOT}/jobs`, { method: 'POST', headers: authHeaders(), body: form }))
}

export interface ReviewJobBatch {
  batch_id: string
  jobs: ReviewJobStatus[]
}

export async function createReviewJobs(options: ReviewJobOptions, models: ReviewModelChoice[], files: File[]): Promise<ReviewJobBatch> {
  const form = new FormData()
  form.append('options_json', JSON.stringify(options))
  form.append('models_json', JSON.stringify(models))
  files.forEach((file) => form.append('files', file))
  return parse(await fetch(`${ROOT}/jobs/batch`, { method: 'POST', headers: authHeaders(), body: form }))
}

export async function getReviewJob(jobId: string): Promise<ReviewJobStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}`, { cache: 'no-store', headers: authHeaders() }))
}

export async function cancelReviewJob(jobId: string): Promise<ReviewJobStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST', headers: authHeaders() }))
}

export async function pauseReviewJob(jobId: string): Promise<ReviewJobStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/pause`, { method: 'POST', headers: authHeaders() }))
}

export async function abandonReviewJob(jobId: string): Promise<ReviewJobStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/abandon`, { method: 'POST', headers: authHeaders() }))
}

export async function retryReviewJob(jobId: string, modelChoice?: ReviewJobOptions['model_choice'], executionOwner?: ReviewJobOptions['execution_owner']): Promise<ReviewJobStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/retry-codex`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ model_choice: modelChoice, execution_owner: executionOwner }),
  }))
}

export interface ReviewChatAnswer { answer: string }

function streamValueText(value: unknown): string {
  if (typeof value === 'string') return value
  if (value == null) return ''
  if (Array.isArray(value)) return value.map(streamValueText).join('')
  if (typeof value === 'object') {
    const item = value as Record<string, unknown>
    for (const key of ['text', 'content', 'value', 'output_text']) {
      const text = streamValueText(item[key])
      if (text) return text
    }
    return readableApiValue(value)
  }
  return String(value)
}

export async function chatReviewJob(jobId: string, question: string, reasoning = false): Promise<ReviewChatAnswer> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/chat`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ question, reasoning }),
  }))
}

export async function streamReviewJob(
  jobId: string,
  question: string,
  reasoning: boolean,
  onDelta: (delta: string) => void,
  modelChoice: ReviewModelChoice = 'local_qwen',
): Promise<void> {
  const response = await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/chat/stream`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ question, reasoning, model_choice: modelChoice }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: unknown }
    throw new Error(readableApiValue(body.detail) || `请求失败（${response.status}）`)
  }
  if (!response.body) throw new Error('浏览器不支持流式响应')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  while (true) {
    const { value, done } = await reader.read()
    pending += decoder.decode(value, { stream: !done })
    const lines = pending.split('\n')
    pending = lines.pop() || ''
    for (const line of lines) {
      if (!line.trim()) continue
      const event = JSON.parse(line) as { delta?: unknown; error?: unknown }
      const errorText = streamValueText(event.error)
      if (errorText) throw new Error(errorText)
      const delta = streamValueText(event.delta)
      if (delta) onDelta(delta)
    }
    if (done) break
  }
  if (pending.trim()) {
    const event = JSON.parse(pending) as { delta?: unknown; error?: unknown }
    const errorText = streamValueText(event.error)
    if (errorText) throw new Error(errorText)
    const delta = streamValueText(event.delta)
    if (delta) onDelta(delta)
  }
}

export interface AlexQaSummary {
  total: number
  sources: Record<string, number>
  added: number
  preview: Array<Record<string, string>>
  top_questions: Array<{ question: string, count: number, asins: string[], sample_answer: string }>
  last_updated: string | null
  exports: Array<{ export_id: string, created_at: string, criteria: string[], matched_asins: string[], matched_reviews: number, download: string }>
}

export interface AlexQaAnalysisResult {
  total: number
  classified: number
  insight_count: number
  scope: AlexQaScopePreview
  export_id: string
  downloads: Record<string, string>
}

export interface AlexQaScopePreview {
  filter_query: string
  criteria: string[]
  matched_asins: string[]
  matched_variants: number
  total_variants: number
  excluded_variants: number
  matched_reviews: number
  low_sample_warning: boolean
}

export interface AlexQaAutoStatus {
  status: string
  message: string
  total: number
  completed: number
  failed: number
  pending: number
  current_question: string
  can_resume: boolean
  questions: Array<{ id: string; question: string; status: string; attempts: number; error: string }>
  download: string
}

export async function uploadAlexQaFile(jobId: string, file: File): Promise<AlexQaSummary> {
  const form = new FormData()
  form.append('file', file)
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/file`, {
    method: 'POST', headers: authHeaders(), body: form,
  }))
}

export async function importAlexQaText(jobId: string, text: string, source = '人工粘贴'): Promise<AlexQaSummary> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/text`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ text, source }),
  }))
}

export async function getAlexQa(jobId: string): Promise<AlexQaSummary> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa`, {
    method: 'GET', headers: authHeaders(),
  }))
}

export type AlexQaScopeMode = 'product' | 'product_and_competitors'

export async function previewAlexQaScope(jobId: string, scopeMode: AlexQaScopeMode, filterQuery: string): Promise<AlexQaScopePreview> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/scope-preview`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ scope_mode: scopeMode, filter_query: filterQuery }),
  }))
}

export async function analyzeAlexQa(jobId: string, scopeMode: AlexQaScopeMode = 'product', filterQuery = '', modelChoice: ReviewModelChoice = 'local_qwen'): Promise<AlexQaAnalysisResult> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/analyze`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ scope_mode: scopeMode, filter_query: filterQuery, model_choice: modelChoice }),
  }))
}

export async function clearAlexQa(jobId: string): Promise<AlexQaSummary> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa`, {
    method: 'DELETE', headers: authHeaders(),
  }))
}

export async function startAlexAuto(jobId: string, modelChoice: ReviewModelChoice = 'local_qwen'): Promise<AlexQaAutoStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/auto`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ scope_mode: 'product', filter_query: '', confirmed: true, model_choice: modelChoice }),
  }))
}

export async function getAlexAuto(jobId: string): Promise<AlexQaAutoStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/auto`, {
    headers: authHeaders(),
  }))
}

export async function resumeAlexAuto(jobId: string): Promise<AlexQaAutoStatus> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/auto/resume`, {
    method: 'POST', headers: authHeaders(),
  }))
}

export interface AlexQuestionItem {
  序号: number
  问题: string
  类型: string
  主题: string
  来源: string
}

export interface AlexQuestionSet {
  total: number
  items: AlexQuestionItem[]
  quota?: Record<string, unknown>
}

export async function getAlexQuestions(jobId: string): Promise<AlexQuestionSet> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/questions`, {
    method: 'GET', headers: authHeaders(),
  }))
}

export async function generateAlexQuestions(jobId: string): Promise<AlexQuestionSet> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/alex-qa/questions`, {
    method: 'POST', headers: authHeaders(),
  }))
}

export async function downloadReviewFile(path: string): Promise<void> {
  const rawUrl = path.startsWith('http') ? path : `${API_BASE.replace(/\/$/, '')}${path}`
  const url = `${rawUrl}${rawUrl.includes('?') ? '&' : '?'}_download=${Date.now()}`
  const response = await fetch(url, { headers: authHeaders() })
  if (!response.ok) throw new Error(`下载失败（${response.status}）`)
  const blob = await response.blob()
  const disposition = response.headers.get('content-disposition') || ''
  const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  const filename = encodedName ? decodeURIComponent(encodedName) : '评论分析结果'
  const objectUrl = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = objectUrl
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(objectUrl)
}

export async function saveVariantOverride(jobId: string, asin: string, attributes: Record<string, string>, sourceText = ''): Promise<{ job_id: string; asin: string; attributes: Record<string, string>; source: string; cache_file: string; report_stale?: boolean; downloads?: Record<string, string>; message?: string }> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/variant-overrides`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ asin, attributes, source_text: sourceText }),
  }))
}

export async function previewVariantOverride(jobId: string, text: string, modelChoice = 'local_qwen'): Promise<{ entries: Array<{ asin: string; fields: Array<Record<string, string>>; raw_input: string }>; requires_confirmation: boolean; message: string }> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}/variant-overrides/preview`, {
    method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ text, model_choice: modelChoice }),
  }))
}

export interface ReviewJobHistoryItem {
  job_id: string
  status: string
  stage: string
  progress: number
  message: string
  created_at?: string | null
  updated_at?: string | null
  product_asin?: string
  source_mode?: string
  market_analysis_mode?: string
  total_asin_count?: number
  review_count?: number
  effective_reviews?: number
  model_choice?: string
  downloads?: Record<string, string>
  batch_id?: string
  owner_name?: string
  owner_id?: number | null
  can_delete?: boolean
}

export async function listReviewJobs(limit = 100, mine = false): Promise<ReviewJobHistoryItem[]> {
  const result = await parse<{ jobs?: ReviewJobHistoryItem[] }>(
    await fetch(`${ROOT}/jobs?limit=${encodeURIComponent(String(limit))}${mine ? '&mine=true' : ''}`, { cache: 'no-store', headers: authHeaders() }),
  )
  return result.jobs || []
}

export async function deleteReviewJob(jobId: string): Promise<{ job_id: string; deleted: boolean }> {
  return parse(await fetch(`${ROOT}/jobs/${encodeURIComponent(jobId)}`, {
    method: 'DELETE', headers: authHeaders(),
  }))
}
