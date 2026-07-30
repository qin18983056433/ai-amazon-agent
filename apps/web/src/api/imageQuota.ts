import { getToken } from './auth'

export interface ImageQuotaResponse {
  model: string
  monthly_limit: number | null
  used_count: number
  remaining_count: number | null
  unlimited: boolean
}

export async function fetchImageQuota(): Promise<ImageQuotaResponse> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const res = await fetch('/api/v1/image-workspace/quota', {
    headers: { Authorization: `Bearer ${token}` },
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '获取额度失败')
  }

  return res.json()
}
