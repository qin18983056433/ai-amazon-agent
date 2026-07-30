import { getToken } from './auth'

export interface ImageHistoryItem {
  id: number
  title: string
  prompt: string
  style_hint?: string | null
  reply: string
  reference_image_url?: string | null
  summary?: string | null
  created_by: number
  created_by_username: string
  created_at: string
}

export interface AdminHistoryGroup {
  username: string
  image_count: number
  flux_count: number
  video_count: number
  total_count: number
  latest_at: string
}

export interface AdminHistoryCardItem {
  id: string
  source_type: 'flux' | 'image' | 'video'
  model: string
  prompt: string
  params: Record<string, unknown>
  preview_images: string[]
  created_by: number
  created_by_username: string
  created_at: string
}

export interface AdminHistoryCardDetail {
  id: string
  source_type: 'flux' | 'image' | 'video'
  model: string
  prompt: string
  params: Record<string, unknown>
  preview_images: string[]
  created_by: number
  created_by_username: string
  created_at: string
  detail_text: string
  raw_data: Record<string, unknown>
}

export interface AdminUserHistoryBundle {
  username: string
  page: number
  page_size: number
  total: number
  total_pages: number
  items: AdminHistoryCardItem[]
}

export interface AdminImageHistoryItem {
  id: number
  title: string
  prompt: string
  style_hint?: string | null
  reply: string
  reference_image_url?: string | null
  summary?: string | null
  created_by: number
  created_by_username: string
  created_at: string
}

export interface AdminVideoHistoryItem {
  id: number
  workflow_type: string
  prompt: string
  status: string
  input_params: Record<string, unknown>
  raw_response?: Record<string, unknown> | null
  output_path?: string | null
  result_url?: string | null
  created_at: string
  finished_at?: string | null
  created_by: number
  created_by_username: string
}

export interface UserHistoryBundle {
  username: string
  image_items: AdminImageHistoryItem[]
  video_items: AdminVideoHistoryItem[]
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const res = await fetch(url, {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(init?.headers || {}),
    },
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '请求失败')
  }

  return res.json()
}

export async function listMyImageHistory(): Promise<ImageHistoryItem[]> {
  return requestJson<ImageHistoryItem[]>('/api/v1/image-history')
}

export async function fetchAdminHistoryGroups(): Promise<AdminHistoryGroup[]> {
  return requestJson<AdminHistoryGroup[]>('/api/v1/history/admin/groups')
}

export async function fetchAdminUserHistory(username: string, page = 1, pageSize = 12): Promise<AdminUserHistoryBundle> {
  return requestJson<AdminUserHistoryBundle>(`/api/v1/history/admin/users/${encodeURIComponent(username)}?page=${page}&page_size=${pageSize}`)
}

export async function fetchAdminRecordDetail(cardId: string): Promise<AdminHistoryCardDetail> {
  return requestJson<AdminHistoryCardDetail>(`/api/v1/history/admin/records/${encodeURIComponent(cardId)}`)
}

export async function fetchUserHistoryBundle(username: string): Promise<UserHistoryBundle> {
  return requestJson<UserHistoryBundle>(`/api/v1/history/admin/users/${encodeURIComponent(username)}/legacy`)
}
