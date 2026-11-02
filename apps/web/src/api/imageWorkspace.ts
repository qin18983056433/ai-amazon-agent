import { getToken } from './auth'

export interface ImageFolder {
  id: number
  name: string
  created_at: string
  updated_at: string
}

export interface ImageJob {
  id: number
  prompt: string
  quality: string
  size: string
  n: number
  input_images: string[]
  operation: 'generate' | 'outpaint' | 'inpaint'
  mask?: string | null
  output_images: string[]
  model_requested: string
  model_used: string
  fallback_used: boolean
  storage_persisted: boolean
  storage_retry_count: number
  storage_error_message?: string | null
  status: string
  error_message?: string | null
  folder_id?: number | null
  folder_name?: string | null
  created_at: string
  updated_at: string
}

function authHeaders(extra?: HeadersInit): HeadersInit {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  return {
    Authorization: `Bearer ${token}`,
    ...(extra || {}),
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: authHeaders(init?.headers),
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '请求失败')
  }

  if (res.status === 204) return undefined as T
  return res.json()
}

export function downloadUrl(url: string, filename = 'image.png') {
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.target = '_blank'
  a.rel = 'noreferrer'
  document.body.appendChild(a)
  a.click()
  a.remove()
}

export async function listImageFolders(): Promise<ImageFolder[]> {
  return requestJson<ImageFolder[]>('/api/v1/image-workspace/folders')
}

export async function createImageFolder(name: string): Promise<ImageFolder> {
  return requestJson<ImageFolder>('/api/v1/image-workspace/folders', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
}

export async function updateImageFolder(id: number, name: string): Promise<ImageFolder> {
  return requestJson<ImageFolder>(`/api/v1/image-workspace/folders/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
}

export async function deleteImageFolder(id: number): Promise<void> {
  await requestJson(`/api/v1/image-workspace/folders/${id}`, { method: 'DELETE' })
}

export async function listImageJobs(folderId?: number | null): Promise<ImageJob[]> {
  const suffix = folderId ? `?folder_id=${folderId}` : ''
  return requestJson<ImageJob[]>(`/api/v1/image-workspace/jobs${suffix}`)
}

export async function getImageJob(id: number, signal?: AbortSignal): Promise<ImageJob> {
  return requestJson<ImageJob>(`/api/v1/image-workspace/jobs/${id}`, { signal })
}

export async function createImageJob(payload: {
  prompt: string
  images: string[]
  operation?: 'generate' | 'outpaint' | 'inpaint'
  mask?: string | null
  quality: string
  size: string
  model?: string
  flux_job_id?: string
  n: number
  folder_id: number | null
}, signal?: AbortSignal): Promise<ImageJob> {
  return requestJson<ImageJob>('/api/v1/image-workspace/jobs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  })
}

export async function cancelFluxJob(job_id: string): Promise<{ status: string }> {
  return requestJson<{ status: string }>('/api/v1/image-workspace/flux/cancel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id }),
  })
}

export async function moveImageJob(id: number, folderId: number | null): Promise<ImageJob> {
  return requestJson<ImageJob>(`/api/v1/image-workspace/jobs/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ folder_id: folderId }),
  })
}

export async function deleteImageJob(id: number): Promise<void> {
  await requestJson(`/api/v1/image-workspace/jobs/${id}`, { method: 'DELETE' })
}
