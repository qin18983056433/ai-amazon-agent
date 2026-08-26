import { getToken } from './auth'

export type MiniMaxH3Mode = 'text_to_video' | 'frame_to_video' | 'multimodal_reference'
export type MiniMaxH3Resolution = '768P' | '2K'
export type MiniMaxH3Ratio = '21:9' | '16:9' | '4:3' | '1:1' | '3:4' | '9:16' | 'adaptive'
export type MiniMaxH3MediaType = 'image' | 'video' | 'audio'

export interface MiniMaxH3TaskRequest {
  mode: MiniMaxH3Mode
  prompt: string
  resolution: MiniMaxH3Resolution
  duration: number
  ratio?: MiniMaxH3Ratio
  aigc_watermark: boolean
  first_frame?: string
  last_frame?: string
  reference_images?: string[]
  reference_videos?: string[]
  reference_audio?: string[]
}

export interface MiniMaxH3TaskSubmitResponse {
  task_id: string
  status: string
}

export interface MiniMaxH3TaskStatusResponse {
  task_id: string
  status: 'processing' | 'completed' | 'failed'
  outputs?: unknown
  result_url?: string | null
  error?: unknown
}

export interface MiniMaxH3UploadResponse {
  url: string
  name: string
  media_type: MiniMaxH3MediaType
}

async function requestJson<T>(url: string, init: RequestInit): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const response = await fetch(url, {
    ...init,
    headers: { Authorization: `Bearer ${token}`, ...(init.headers || {}) },
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string | Array<{ msg?: string }> }
    const detail = Array.isArray(body.detail)
      ? body.detail.map((item) => item.msg).filter(Boolean).join('；')
      : body.detail
    throw new Error(detail || `请求失败（HTTP ${response.status}）`)
  }
  return response.json() as Promise<T>
}

export function submitMiniMaxH3Task(payload: MiniMaxH3TaskRequest): Promise<MiniMaxH3TaskSubmitResponse> {
  return requestJson('/api/v1/video/minimax-h3/tasks', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function getMiniMaxH3Task(taskId: string): Promise<MiniMaxH3TaskStatusResponse> {
  return requestJson(`/api/v1/video/minimax-h3/tasks/${encodeURIComponent(taskId)}`, { method: 'GET' })
}

export function uploadMiniMaxH3Media(file: File, mediaType: MiniMaxH3MediaType): Promise<MiniMaxH3UploadResponse> {
  const body = new FormData()
  body.append('media_type', mediaType)
  body.append('file', file)
  return requestJson('/api/v1/video/minimax-h3/upload', { method: 'POST', body })
}
