import { getToken } from './auth'

export interface ListingKeywordPreview {
  keywords: string[]
  total_rows: number
  unique_count: number
}

export interface ListingGeneratePayload {
  product_name: string
  asin?: string | null
  market: string
  brand?: string | null
  category?: string | null
  material?: string | null
  dimensions?: string | null
  features?: string[]
  scenes?: string[]
  keywords: string[]
  selling_points: string[]
  tone: string
  review_analysis?: Record<string, unknown> | null
  rufus_analysis?: Record<string, unknown> | null
  keyword_analysis?: Record<string, unknown> | null
  market_analysis?: Record<string, unknown> | null
}

export interface EvidenceBackedItem {
  id?: string
  title?: string
  claim?: string
  customer_benefit?: string
  proof?: string
  evidence_refs?: string[]
  confidence?: string
  caveat?: string | null
}

export interface ListingImagePrompt {
  id?: string
  type?: string
  goal?: string
  prompt?: string
  negative_prompt?: string
  overlay_text?: string
  evidence_refs?: string[]
}

export interface ListingVideoScene {
  scene_no?: number
  time_range?: string
  visual?: string
  camera?: string
  action?: string
  voiceover?: string
  onscreen_text?: string
  video_prompt?: string
  evidence_refs?: string[]
}

export interface ListingResult {
  schema_version?: string | null
  title: string
  bullet_points: string[]
  description: string
  search_terms: string
  used_keywords: string[]
  aplus_content?: Record<string, unknown> | null
  product_selling_points?: EvidenceBackedItem[]
  image_prompts?: {
    main_image?: ListingImagePrompt
    secondary_images?: ListingImagePrompt[]
  } | null
  aplus_video?: {
    duration_seconds?: number
    aspect_ratio?: string
    concept?: string
    scenes?: ListingVideoScene[]
    generation_prompt?: string
    negative_prompt?: string
  } | null
  decision_rationale?: Array<{
    id?: string
    output_targets?: string[]
    argument?: string
    evidence_refs?: string[]
    confidence?: string
    caveat?: string | null
  }>
  evidence_index?: Array<{
    id?: string
    source_type?: string
    source_path?: string
    observation?: string
    scope?: string
  }>
}

export interface ListingGenerateResponse {
  task_id: string
  status: string
  result: ListingResult
}

export interface ListingWorkflowCreatePayload {
  product_name?: string | null
  asin?: string | null
  market?: string
  brand?: string | null
  category?: string | null
  material?: string | null
  dimensions?: string | null
  features_text?: string | null
  scenes_text?: string | null
  competitor_asins?: string[]
  active_panel?: string | null
}

export interface ListingWorkflowSchema {
  id: number
  user_id: number
  status: string
  current_step: string
  product_name?: string | null
  asin?: string | null
  market: string
  brand?: string | null
  category?: string | null
  material?: string | null
  dimensions?: string | null
  features_text?: string | null
  scenes_text?: string | null
  competitor_asins?: string[] | null
  review_file_meta?: Record<string, unknown> | null
  keyword_file_meta?: Record<string, unknown> | null
  active_panel?: string | null
}

export interface ListingWorkflowStepSchema {
  step_name: string
  status: string
  input_json?: Record<string, unknown> | null
  output_json?: Record<string, unknown> | null
  error_message?: string | null
  started_at?: string | null
  finished_at?: string | null
}

export interface ListingWorkflowDetailResponse extends ListingWorkflowSchema {
  steps: ListingWorkflowStepSchema[]
}

export interface RegenerateResponse {
  new_workflow_id: number
}

export interface WorkflowHistoryItem {
  id: number
  product_name?: string | null
  asin?: string | null
  market: string
  brand?: string | null
  category?: string | null
  status: string
  current_step: string
  steps_completed: number
  steps_total: number
  created_at: string
  updated_at: string
}

export interface WorkflowHistoryResponse {
  total: number
  page: number
  page_size: number
  items: WorkflowHistoryItem[]
}

export interface ReviewAnalysisResult {
  summary: Record<string, unknown>
  positive_top5: Array<{
    rank?: number
    point?: string
    point_en?: string
    keywords?: string[]
    mention_count?: number
    representative_quote?: string
    word?: string
    count?: number
    category?: string
  }>
  negative_top5: Array<{
    rank?: number
    point?: string
    point_en?: string
    keywords?: string[]
    mention_count?: number
    representative_quote?: string
    word?: string
    count?: number
    category?: string
  }>
  user_personas: Array<Record<string, unknown>>
  usage_scenes: Array<Record<string, unknown>>
  scene_image_suggestions: Array<Record<string, unknown>>
  battle_card: Record<string, unknown>
}

export interface KeywordFilterResult {
  summary: { total: number; kept: number; removed: number }
  removed: Array<{ keyword: string; reason: string }>
  core_keywords: Array<{ keyword: string; aba_rank?: number }>
  classification: {
    traffic: Array<{ keyword: string; aba_rank?: number }>
    attribute_material: Array<{ keyword: string }>
    attribute_size: Array<{ keyword: string }>
    attribute_scene: Array<{ keyword: string }>
    attribute_audience: Array<{ keyword: string }>
    attribute_function: Array<{ keyword: string }>
    unsure: Array<{ keyword: string }>
  }
  placement_strategy: {
    title_front: string[]
    bullet_top2: string[]
    bullet_mid_bottom: string[]
    description: string[]
    search_terms: string[]
    qa: string[]
  }
}

export interface RufusAnalysisResult {
  rufus_qa_simulation: Array<Record<string, unknown>>
  feature_ranking: Array<Record<string, unknown>>
  consumer_questions: Array<Record<string, unknown>>
  overlooked_scenes: Array<Record<string, unknown>>
  sentiment_summary: Record<string, unknown>
  competitive_advantage_1: Record<string, unknown>
  competitive_advantage_2: Record<string, unknown>
}

function authHeaders(): HeadersInit {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  return { Authorization: `Bearer ${token}` }
}

async function requestJson<T>(url: string, init: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      ...authHeaders(),
      ...(init.headers || {}),
    },
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '请求失败')
  }
  return res.json() as Promise<T>
}

export async function previewKeywords(file: File): Promise<ListingKeywordPreview> {
  const form = new FormData()
  form.append('file', file)
  return requestJson('/api/v1/listing/keywords/preview', { method: 'POST', body: form })
}

export async function createListingWorkflow(payload: ListingWorkflowCreatePayload): Promise<ListingWorkflowSchema> {
  return requestJson('/api/v1/listing/workflows', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function getListingWorkflow(workflowId: number): Promise<ListingWorkflowDetailResponse> {
  return requestJson(`/api/v1/listing/workflows/${workflowId}`, { method: 'GET' })
}

export async function deleteListingWorkflow(workflowId: number): Promise<{ ok: boolean }> {
  return requestJson(`/api/v1/listing/workflows/${workflowId}`, { method: 'DELETE' })
}

export async function listWorkflowHistory(page = 1, pageSize = 20): Promise<WorkflowHistoryResponse> {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  return requestJson(`/api/v1/listing/workflows?${params.toString()}`, { method: 'GET' })
}

export async function regenerateWorkflow(workflowId: number): Promise<RegenerateResponse> {
  return requestJson(`/api/v1/listing/workflows/${workflowId}/regenerate`, { method: 'POST' })
}

export async function updateListingWorkflowStep(
  workflowId: number,
  stepName: string,
  payload: { status?: string; input_json?: Record<string, unknown> | null; output_json?: Record<string, unknown> | null; error_message?: string | null },
): Promise<ListingWorkflowStepSchema> {
  return requestJson(`/api/v1/listing/workflows/${workflowId}/steps/${stepName}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function generateListing(payload: ListingGeneratePayload): Promise<ListingGenerateResponse> {
  return requestJson('/api/v1/listing/generate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function analyzeReviews(payload: { asin: string; competitor_asins?: string[]; reviews?: Array<Record<string, unknown>> | null }): Promise<ReviewAnalysisResult> {
  return requestJson('/api/v1/listing/review/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function analyzeReviewFile(form: FormData): Promise<ReviewAnalysisResult> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const res = await fetch('/api/v1/listing/review/analyze-file', {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: form,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '请求失败')
  }
  return res.json() as Promise<ReviewAnalysisResult>
}

export async function analyzeRufus(payload: {
  product_info: Record<string, unknown>
  review_analysis?: Record<string, unknown> | null
  manual_rufus_questions?: string[]
}): Promise<RufusAnalysisResult> {
  return requestJson('/api/v1/listing/rufus/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function analyzeKeywords(payload: Record<string, unknown>): Promise<KeywordFilterResult> {
  return requestJson('/api/v1/listing/keywords', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function analyzeKeywordFile(
  form: FormData,
  context?: {
    product_name?: string
    brand?: string
    category?: string
    material?: string
    dimensions?: string
    features?: string[]
    scenes?: string[]
  },
): Promise<KeywordFilterResult> {
  if (context) {
    if (context.product_name) form.append('product_name', context.product_name)
    if (context.brand) form.append('brand', context.brand)
    if (context.category) form.append('category', context.category)
    if (context.material) form.append('material', context.material)
    if (context.dimensions) form.append('dimensions', context.dimensions)
    if (context.features?.length) form.append('features', context.features.join(','))
    if (context.scenes?.length) form.append('scenes', context.scenes.join(','))
  }
  return requestJson('/api/v1/listing/keywords/analyze-file', {
    method: 'POST',
    body: form,
  })
}
