import { getToken } from './auth'

export interface ImageTaskBatchItemPayload {
  prompt: string
  images: string[]
  quality: string
  size: string
  model: string
  n: number
  flux_job_id?: string
}

export interface ImageTaskBatchPayload {
  name: string
  model: string
  default_quality: string
  default_size: string
  items: ImageTaskBatchItemPayload[]
}

export interface ImageTaskBatchItem {
  id: number
  sort_order: number
  prompt: string
  images: string[]
  quality: string
  size: string
  model: string
  n: number
  status: string
  error_message?: string | null
  result_job_id?: number | null
  result_preview_images: string[]
  gallery_url?: string | null
  flux_job_id?: string | null
  started_at?: string | null
  finished_at?: string | null
  created_at: string
  updated_at: string
}

export interface ImageTaskBatch {
  id: number
  name: string
  status: string
  model: string
  default_quality: string
  default_size: string
  total_count: number
  success_count: number
  failed_count: number
  running_count: number
  created_at: string
  updated_at: string
  started_at?: string | null
  finished_at?: string | null
  items: ImageTaskBatchItem[]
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

export async function fetchImageTaskBatches(): Promise<ImageTaskBatch[]> {
  return requestJson<ImageTaskBatch[]>('/api/v1/image-queue/batches')
}

export async function fetchImageTaskBatch(batchId: number): Promise<ImageTaskBatch> {
  return requestJson<ImageTaskBatch>(`/api/v1/image-queue/batches/${batchId}`)
}

export async function createImageTaskBatch(payload: ImageTaskBatchPayload): Promise<ImageTaskBatch> {
  return requestJson<ImageTaskBatch>('/api/v1/image-queue/batches', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function updateImageTaskBatch(batchId: number, payload: ImageTaskBatchPayload): Promise<ImageTaskBatch> {
  return requestJson<ImageTaskBatch>(`/api/v1/image-queue/batches/${batchId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function controlImageTaskBatch(batchId: number, action: 'start' | 'pause' | 'resume' | 'cancel' | 'retry_failed'): Promise<ImageTaskBatch> {
  return requestJson<ImageTaskBatch>(`/api/v1/image-queue/batches/${batchId}/control`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action }),
  })
}

export async function deleteImageTaskBatch(batchId: number): Promise<{ ok: true }> {
  return requestJson<{ ok: true }>(`/api/v1/image-queue/batches/${batchId}`, {
    method: 'DELETE',
  })
}
