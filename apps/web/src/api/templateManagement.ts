import { getToken } from './auth'

export interface PromptTemplateItem {
  id: number
  workflow_type: string
  template_type: string
  name: string
  content: string
  description?: string | null
  tags?: string[] | null
  created_at: string
  updated_at: string
}

export interface ImageReferenceTemplateItem {
  id: number
  workflow_type: string
  template_type: string
  name: string
  content: string
  description?: string | null
  tags?: string[] | null
  created_at: string
  updated_at: string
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

export function listPromptTemplates(): Promise<PromptTemplateItem[]> {
  return requestJson('/api/v1/template-management/prompt-templates', { method: 'GET' })
}

export function createPromptTemplate(payload: { name: string; content: string; description?: string | null; tags?: string[] | null }): Promise<PromptTemplateItem> {
  return requestJson('/api/v1/template-management/prompt-templates', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function updatePromptTemplate(id: number, payload: { name: string; content: string; description?: string | null; tags?: string[] | null }): Promise<PromptTemplateItem> {
  return requestJson(`/api/v1/template-management/prompt-templates/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function deletePromptTemplate(id: number): Promise<PromptTemplateItem> {
  return requestJson(`/api/v1/template-management/prompt-templates/${id}`, { method: 'DELETE' })
}

export function listImageReferenceTemplates(): Promise<ImageReferenceTemplateItem[]> {
  return requestJson('/api/v1/template-management/image-templates', { method: 'GET' })
}

export function createImageReferenceTemplate(payload: { name: string; content: string; description?: string | null; tags?: string[] | null }): Promise<ImageReferenceTemplateItem> {
  return requestJson('/api/v1/template-management/image-templates', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function updateImageReferenceTemplate(id: number, payload: { name: string; content: string; description?: string | null; tags?: string[] | null }): Promise<ImageReferenceTemplateItem> {
  return requestJson(`/api/v1/template-management/image-templates/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function deleteImageReferenceTemplate(id: number): Promise<ImageReferenceTemplateItem> {
  return requestJson(`/api/v1/template-management/image-templates/${id}`, { method: 'DELETE' })
}
