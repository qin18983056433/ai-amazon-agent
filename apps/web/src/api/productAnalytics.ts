import { getToken } from './auth'

export type ModuleKey =
  | 'home'
  | 'workspace'
  | 'daily_report'
  | 'listing'
  | 'review_insights'
  | 'text_to_image'
  | 'video_generation'
  | 'ad_optimizer'
  | 'market_research'
  | 'financial_analysis'
  | 'agent'
  | 'admin'
  | 'other'

export interface FeedbackItem {
  id: number
  username: string
  category: string
  module_key: string
  page_path: string
  message: string
  user_agent: string | null
  viewport: string | null
  status: string
  created_at: string
  updated_at: string
}

export interface UsageItem {
  user_id: number
  username: string
  module_key: string
  page_view_count: number
  api_request_count: number
  api_success_count: number
  api_failure_count: number
  last_used_at: string
}

export interface UsageSummary {
  days: number
  total_page_views: number
  total_api_requests: number
  active_users: number
  items: UsageItem[]
}

export function moduleForPath(path: string): ModuleKey {
  if (path === '/') return 'home'
  if (path === '/workspace') return 'workspace'
  if (path.startsWith('/workspace/daily-report')) return 'daily_report'
  if (path.startsWith('/listing')) return 'listing'
  if (path.startsWith('/workspace/review-insights')) return 'review_insights'
  if (path.startsWith('/workspace/text-to-image')) return 'text_to_image'
  if (path.startsWith('/workspace/video-generation')) return 'video_generation'
  if (path.startsWith('/workspace/ad-optimizer')) return 'ad_optimizer'
  if (path.startsWith('/workspace/market-research')) return 'market_research'
  if (path.startsWith('/workspace/financial-analysis')) return 'financial_analysis'
  if (path.startsWith('/workspace/admin-') || path.startsWith('/workspace/admin/')) return 'admin'
  if (path.startsWith('/agent')) return 'agent'
  return 'other'
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const response = await fetch(url, {
    ...init,
    headers: { Authorization: `Bearer ${token}`, ...(init?.headers || {}) },
  })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    const detail = (payload as { detail?: string }).detail || response.statusText
    throw new Error(detail)
  }
  if (response.status === 204) return undefined as T
  return response.json()
}

export async function recordPageView(moduleKey: ModuleKey, pagePath: string): Promise<void> {
  return requestJson('/api/v1/analytics/usage/page-view', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ module_key: moduleKey, page_path: pagePath }),
  })
}

export async function submitFeedback(payload: {
  category: string
  module_key: ModuleKey
  page_path: string
  message: string
  user_agent: string
  viewport: string
}): Promise<FeedbackItem> {
  return requestJson('/api/v1/analytics/feedback', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function fetchAdminUsage(days: number): Promise<UsageSummary> {
  return requestJson(`/api/v1/analytics/admin/usage?days=${days}`)
}

export async function fetchAdminFeedback(status = ''): Promise<FeedbackItem[]> {
  const query = status ? `?status=${encodeURIComponent(status)}` : ''
  return requestJson(`/api/v1/analytics/admin/feedback${query}`)
}

export async function updateFeedbackStatus(id: number, status: string): Promise<FeedbackItem> {
  return requestJson(`/api/v1/analytics/admin/feedback/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  })
}
