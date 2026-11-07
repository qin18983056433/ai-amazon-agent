import { getToken, notifyAuthExpired } from './auth'
export interface ModelVersionItem { key: string; current_model: string; module: string; family: string; runtime: string }
export interface ModelVersionResult extends ModelVersionItem { status: string; note: string; source_urls: string[]; failed_sources: string[] }
export interface ModelVersionNotice {
  id: string; model_key: string; current_model: string; candidate: string; kind: string;
  source_url: string; evidence: string; published_at: string | null; detected_at: string;
  action: 'unread' | 'read' | 'ignored' | 'snoozed'; snoozed_until: string | null;
}
export interface ModelVersionOverview {
  enabled: boolean; running: boolean; schedule: string; next_check_at: string; last_check_at: string | null;
  last_status: string; last_error: string | null; inventory: ModelVersionItem[]; results: ModelVersionResult[];
  notices: ModelVersionNotice[]; unread_count: number; automatic_upgrade: false;
}
async function request<T>(path = '', body?: object, signal?: AbortSignal): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const response = await fetch(`/api/v1/admin/model-versions${path}`, {
    method: body ? 'POST' : 'GET', headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined, signal, cache: 'no-store',
  })
  if (response.status === 401) notifyAuthExpired()
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw new Error(response.status === 403 ? '仅管理员可查看模型版本提醒' : typeof data?.detail === 'string' ? data.detail : `版本检查请求失败（${response.status}）`)
  }
  return response.json()
}
export const fetchModelVersions = (signal?: AbortSignal) => request<ModelVersionOverview>('', undefined, signal)
export const checkModelVersions = () => request<{run_id: string}>('/check', {})
export const setModelNoticeAction = (id: string, action: ModelVersionNotice['action']) => request(`/notices/${encodeURIComponent(id)}/action`, {action})
