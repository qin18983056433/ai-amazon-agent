import { getToken } from './auth'

export type WorkflowType = 'text_to_video' | 'image_to_video' | 'start_end_frame_video' | 'image_audio_video'

export interface VideoGenerationRequest {
  workflow_type: WorkflowType
  prompt: string
  negative_prompt?: string | null
  duration?: number
  frame_rate?: number
  width?: number | null
  height?: number | null
  seed?: number | null
  style_template_id?: number | null
  reference_image_url?: string | null
  start_frame_url?: string | null
  end_frame_url?: string | null
  audio_url?: string | null
}

export interface VideoGenerationResponse {
  workflow_type: WorkflowType
  prompt_id?: number | null
  job_id: string
  status: string
  output_path?: string | null
  result_url?: string | null
  download_url?: string | null
  raw_response?: Record<string, unknown> | null
}

export interface PromptTemplate {
  id: number
  name: string
  workflow_type: WorkflowType
  template_type: 'image' | 'video'
  content: string
  description?: string | null
  tags?: string[] | null
  created_at: string
  updated_at: string
}

export interface VideoHistoryItem {
  id: number
  workflow_type: WorkflowType
  prompt: string
  status: string
  input_params: Record<string, unknown>
  raw_response?: Record<string, unknown> | null
  output_path?: string | null
  result_url?: string | null
  created_at: string
  finished_at?: string | null
}

export interface VideoHistoryDeleteResponse {
  success: boolean
  id: number
}

export interface TemplateDeleteResponse extends PromptTemplate {
  // deleted template snapshot returned by backend
}

export interface UploadImageResponse {
  url: string
  name?: string | null
}

export interface UploadImageBatchResponse {
  items?: UploadImageResponse[]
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
    if (res.status === 401) {
      localStorage.removeItem('amazon_agent_token')
      throw new Error('会话已失效，请重新登录')
    }
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '请求失败')
  }

  return res.json()
}

export function generateVideo(payload: VideoGenerationRequest): Promise<VideoGenerationResponse> {
  return requestJson('/api/v1/video/generate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function listVideoTemplates(): Promise<PromptTemplate[]> {
  return requestJson('/api/v1/video/templates', { method: 'GET' })
}

export function createVideoTemplate(payload: Omit<PromptTemplate, 'id' | 'created_at' | 'updated_at'>): Promise<PromptTemplate> {
  return requestJson('/api/v1/video/templates', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function deleteVideoTemplate(templateId: number): Promise<TemplateDeleteResponse> {
  return requestJson(`/api/v1/video/templates/${templateId}`, { method: 'DELETE' })
}

export function listVideoHistory(): Promise<VideoHistoryItem[]> {
  return requestJson('/api/v1/video/history', { method: 'GET' })
}

export function deleteVideoHistory(historyId: number): Promise<VideoHistoryDeleteResponse> {
  return requestJson(`/api/v1/video/history/${historyId}`, { method: 'DELETE' })
}

export async function getVideoFileBlob(historyId: number): Promise<Blob> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const res = await fetch(`/api/v1/video/download/${historyId}`, {
    method: 'GET',
    headers: {
      Authorization: `Bearer ${token}`,
    },
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '获取视频失败')
  }

  return res.blob()
}

export async function uploadImageToCos(file: File): Promise<UploadImageResponse> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const formData = new FormData()
  formData.append('file', file)

  const res = await fetch('/api/v1/image/upload', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
    },
    body: formData,
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '图片上传失败')
  }

  const data = (await res.json()) as UploadImageResponse | UploadImageBatchResponse
  if ('items' in data && Array.isArray(data.items)) {
    return data.items[0] ?? { url: '', name: file.name }
  }
  return data as UploadImageResponse
}
