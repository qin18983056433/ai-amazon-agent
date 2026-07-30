import { getToken } from './auth'

export interface AdminUserItem {
  id: number
  username: string
  is_active: boolean
  is_superuser: boolean
  created_at: string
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

export async function updateAdminUser(userId: number, payload: {
  username: string
  password?: string
  is_active: boolean
  is_superuser: boolean
}): Promise<AdminUserItem> {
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
