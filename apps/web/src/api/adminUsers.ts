import { getToken } from './auth'

export interface AdminUserItem {
  id: number
  username: string
  email: string | null
  is_active: boolean
  is_superuser: boolean
  module_permissions: Record<string, boolean>
  gpt_image_2_monthly_limit: number | null
  report_person_name: string | null
  wecom_user_id: string | null
  created_at: string
}

export interface AdminUserPayload {
  username: string
  password?: string
  email?: string | null
  is_active: boolean
  is_superuser: boolean
  module_permissions: Record<string, boolean>
  gpt_image_2_monthly_limit: number | null
  report_person_name?: string | null
  wecom_user_id?: string | null
}

export interface WecomSyncResult {
  member_count: number
  matched: number
  updated: number
  ambiguous: number
  unmatched: number
  skipped_existing: number
  ambiguous_users: Array<{ username: string; report_person_name: string | null; candidates: string[] }>
  unmatched_users: Array<{ username: string; report_person_name: string | null }>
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

export async function fetchAdminUsers(): Promise<AdminUserItem[]> {
  return requestJson<AdminUserItem[]>('/api/v1/admin/users')
}

export async function createAdminUser(payload: AdminUserPayload & { password: string }): Promise<AdminUserItem> {
  return requestJson<AdminUserItem>('/api/v1/admin/users', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function updateAdminUser(userId: number, payload: AdminUserPayload): Promise<AdminUserItem> {
  return requestJson<AdminUserItem>(`/api/v1/admin/users/${userId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function deleteAdminUser(userId: number): Promise<{ ok: true }> {
  return requestJson<{ ok: true }>(`/api/v1/admin/users/${userId}`, {
    method: 'DELETE',
  })
}

export async function syncAdminUserWecomIds(): Promise<WecomSyncResult> {
  return requestJson<WecomSyncResult>('/api/v1/admin/users/sync-wecom', {
    method: 'POST',
  })
}
