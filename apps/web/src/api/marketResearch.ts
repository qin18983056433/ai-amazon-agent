import { getToken, notifyAuthExpired } from './auth'

export type ResearchType = 'operations' | 'product_selection'
export type ResearchStatus = 'queued' | 'running' | 'awaiting_review' | 'completed' | 'partial' | 'needs_input' | 'failed'
export type ResearchFileRole = 'market_dataset' | 'keyword_dataset' | 'competitor_dataset' | 'product_definition' | 'reviewed_cleaned' | 'reviewed_data_summary'

export interface UploadedResearchFile {
  file_id: string
  original_name: string
  content_type: string
  size_bytes: number
  sha256: string
  role: ResearchFileRole
  inspection: { sheet_names?: string[]; columns?: string[]; encoding?: string; data_rows?: number; pending_review_cells?: number; pending_review_locations?: string[] }
}

export interface ResearchInputFileRef {
  file_id: string
  role: ResearchFileRole
}

export interface MarketResearchJob {
  id: string
  research_type: ResearchType
  product_name: string
  status: ResearchStatus
  stage: string
  progress_percent: number
  request: Record<string, unknown>
  result: Record<string, any> | null
  error_message: string | null
  error_code?: string | null
  retryable?: boolean | null
  execution?: { state?: string; note?: string; last_checked_at?: string }
  started_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
  downloads: { xlsx?: string; md?: string; report_zip?: string; raw_xlsx?: string; cleaned_xlsx?: string; review_xlsx?: string }
}

export interface OperationsResearchPayload {
  product_name: string
  marketplaces: string[]
  period_end: string
  keywords: Record<string, string[]>
  category_ids: Record<string, string>
  competitor_asins: Record<string, string[]>
  attribute_dimensions: string[]
  exclusion_rules: string[]
  max_asins_per_market: number
  trend_months: number
  input_mode?: 'mcp_only' | 'upload_only' | 'hybrid'
  input_files?: ResearchInputFileRef[]
  cleaning_keywords: string[]
  user_message?: string
}

export interface OperationsResearchContinuePayload {
  message: string
  input_files?: ResearchInputFileRef[]
  user_message?: string
}

export interface ProductSelectionContinuePayload {
  message?: string
  cleaning_keywords?: string[]
  input_files?: ResearchInputFileRef[]
  segmentation_rule_title?: string
  custom_segmentation_rules?: string
}

export interface ProductSelectionPayload {
  product_name: string
  keyword_type: 'exact' | 'broad'
  marketplace: string
  asin?: string
  category?: string
  keyword?: string
  competitor_asins: string[]
  new_product_days: number
  input_mode?: 'mcp_only' | 'upload_only' | 'hybrid'
  input_files?: ResearchInputFileRef[]
  user_message?: string
}

async function requestJson<T>(url: string, init: RequestInit = {}): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const response = await fetch(url, {
    ...init,
    headers: { Authorization: `Bearer ${token}`, ...(init.headers || {}) },
  })
  if (response.status === 401) notifyAuthExpired()
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string | Array<{ msg?: string }> }
    const detail = Array.isArray(body.detail)
      ? body.detail.map((item) => item.msg).filter(Boolean).join('；')
      : body.detail
    throw new Error(detail || `请求失败（HTTP ${response.status}）`)
  }
  return response.json() as Promise<T>
}

export function createOperationsResearch(payload: OperationsResearchPayload): Promise<MarketResearchJob> {
  return requestJson('/api/v1/market-research/operations/jobs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function continueOperationsResearch(jobId: string, payload: OperationsResearchContinuePayload): Promise<MarketResearchJob> {
  return requestJson(`/api/v1/market-research/operations/jobs/${encodeURIComponent(jobId)}/continue`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function uploadMarketResearchFile(file: File, role: ResearchFileRole): Promise<UploadedResearchFile> {
  const form = new FormData()
  form.append('file', file)
  form.append('role', role)
  return requestJson('/api/v1/market-research/uploads', { method: 'POST', body: form })
}

export function createProductSelectionResearch(payload: ProductSelectionPayload): Promise<MarketResearchJob> {
  return requestJson('/api/v1/market-research/product-selection/jobs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function continueProductSelectionResearch(jobId: string, payload: ProductSelectionContinuePayload): Promise<MarketResearchJob> {
  return requestJson(`/api/v1/market-research/product-selection/jobs/${encodeURIComponent(jobId)}/continue`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function getMarketResearchJob(jobId: string): Promise<MarketResearchJob> {
  return requestJson(`/api/v1/market-research/jobs/${encodeURIComponent(jobId)}`)
}

export async function listMarketResearchJobs(type: ResearchType): Promise<MarketResearchJob[]> {
  const result = await requestJson<{ items: MarketResearchJob[] }>(
    `/api/v1/market-research/jobs?research_type=${encodeURIComponent(type)}&limit=20`,
  )
  return result.items
}

export async function downloadMarketResearchReport(job: MarketResearchJob, format: 'xlsx' | 'md' | 'report_zip'): Promise<void> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const manifest = (job.result?.artifacts || job.result?.artifact_manifest) as Array<Record<string, unknown>> | undefined
  const cosArtifact = manifest?.find((item) => {
    const type = String(item.type || '').toLowerCase()
    return String(item.storage || '').toLowerCase() === 'cos'
      && (format === 'xlsx' ? type === 'xlsx' : format === 'report_zip' ? type === 'report_zip' : type === 'md' || type === 'markdown')
  })
  if (cosArtifact) {
    const link = await requestJson<{ url: string; filename: string }>(
      `/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download-link/${format}`,
    )
    const anchor = document.createElement('a')
    anchor.href = link.url
    anchor.download = link.filename
    anchor.rel = 'noreferrer'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    return
  }
  const url = job.downloads?.[format] || `/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download/${format}`
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (response.status === 401) notifyAuthExpired()
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(body.detail || `报告下载失败（HTTP ${response.status}）`)
  }
  const disposition = response.headers.get('Content-Disposition') || ''
  const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  const plainName = disposition.match(/filename="?([^";]+)"?/i)?.[1]
  const suffix = format === 'report_zip' ? 'zip' : format
  const filename = encodedName ? decodeURIComponent(encodedName) : plainName || `${job.product_name}-${job.research_type}.${suffix}`
  const blobUrl = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = blobUrl
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(blobUrl)
}

export async function downloadCleanedResearchFile(job: MarketResearchJob): Promise<void> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const manifest = (job.result?.artifacts || job.result?.artifact_manifest) as Array<Record<string, unknown>> | undefined
  const cosArtifact = manifest?.find((item) => String(item.type || '').toLowerCase() === 'cleaned_xlsx' && String(item.storage || '').toLowerCase() === 'cos')
  if (cosArtifact) {
    const link = await requestJson<{ url: string; filename: string }>(`/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download-link/cleaned_xlsx`)
    const anchor = document.createElement('a')
    anchor.href = link.url
    anchor.download = link.filename
    anchor.rel = 'noreferrer'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    return
  }
  const url = job.downloads.cleaned_xlsx || `/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download/cleaned_xlsx`
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!response.ok) throw new Error('清洗文件下载失败')
  const blobUrl = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = blobUrl
  anchor.download = `${job.product_name}_清洗后数据.xlsx`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(blobUrl)
}

export async function downloadRawResearchFile(job: MarketResearchJob): Promise<void> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const manifest = (job.result?.artifacts || job.result?.artifact_manifest) as Array<Record<string, unknown>> | undefined
  const cosArtifact = manifest?.find((item) => String(item.type || '').toLowerCase() === 'raw_xlsx' && String(item.storage || '').toLowerCase() === 'cos')
  if (cosArtifact) {
    const link = await requestJson<{ url: string; filename: string }>(`/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download-link/raw_xlsx`)
    const anchor = document.createElement('a')
    anchor.href = link.url
    anchor.download = link.filename
    anchor.rel = 'noreferrer'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    return
  }
  const url = job.downloads.raw_xlsx || `/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download/raw_xlsx`
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!response.ok) throw new Error('原始市场数据文件下载失败')
  const blobUrl = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = blobUrl
  anchor.download = `${job.product_name}_原始市场数据.xlsx`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(blobUrl)
}

export async function downloadReviewResearchFile(job: MarketResearchJob): Promise<void> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const manifest = (job.result?.artifacts || job.result?.artifact_manifest) as Array<Record<string, unknown>> | undefined
  const cosArtifact = manifest?.find((item) => String(item.type || '').toLowerCase() === 'review_xlsx' && String(item.storage || '').toLowerCase() === 'cos')
  if (cosArtifact) {
    const link = await requestJson<{ url: string; filename: string }>(`/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download-link/review_xlsx`)
    const anchor = document.createElement('a')
    anchor.href = link.url
    anchor.download = link.filename
    anchor.rel = 'noreferrer'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    return
  }
  const url = job.downloads.review_xlsx || `/api/v1/market-research/jobs/${encodeURIComponent(job.id)}/download/review_xlsx`
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!response.ok) throw new Error('待审核数据汇总下载失败')
  const blobUrl = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = blobUrl
  anchor.download = `${job.product_name}_待人工审核数据汇总.xlsx`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(blobUrl)
}
