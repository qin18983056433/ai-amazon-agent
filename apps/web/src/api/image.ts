import { getToken } from './auth'
import type { PromptTemplate } from './video'

export interface ImageGenerateResponse {
  prompt: string
  reply: string
  reference_image_url?: string | null
  provider: string
}

export interface ImageUploadResponse {
  url: string
  name?: string | null
}

export interface ImageBatchUploadResponse {
  items: ImageUploadResponse[]
}

export interface ImageTemplateInput {
  name: string
  template_type?: 'image' | 'video'
  content: string
  description?: string | null
  tags?: string[] | null
  workflow_type?: string
}

async function requestJson<T>(url: string, init: RequestInit): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const res = await fetch(url, {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(init.headers || {}),
    },
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '请求失败')
  }

  return res.json()
}

export async function generateImagePrompt(params: {
  prompt: string
  styleHint?: string
  file?: File | null
}): Promise<ImageGenerateResponse> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const formData = new FormData()
  formData.append('prompt', params.prompt)
  if (params.styleHint) formData.append('style_hint', params.styleHint)
  if (params.file) formData.append('file', params.file)

  const res = await fetch('/api/v1/image/generate', {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: formData,
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '文生图调用失败')
  }

  return res.json()
}

export async function uploadReferenceImages(files: File[]): Promise<ImageBatchUploadResponse> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const formData = new FormData()
  files.forEach((file) => formData.append('files', file))

  const res = await fetch('/api/v1/image/upload', {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: formData,
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '图片上传失败')
  }

  return res.json() as Promise<ImageBatchUploadResponse>
}

export async function listReferenceTemplates(): Promise<PromptTemplate[]> {
  return requestJson('/api/v1/image/templates', { method: 'GET' })
}

export async function createReferenceTemplate(payload: ImageTemplateInput): Promise<PromptTemplate> {
  return requestJson('/api/v1/image/templates', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}
