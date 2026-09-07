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

interface ImageDirectUploadTicket {
  upload_url: string
  upload_token: string
  headers: Record<string, string>
  expires_at: string
}

export interface ImageUploadProgress {
  completed: number
  total: number
  percent: number
  fileName: string
  stage: 'preparing' | 'uploading' | 'verifying' | 'fallback' | 'completed'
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

async function legacyUploadOne(file: File): Promise<ImageUploadResponse> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const formData = new FormData()
  formData.append('file', file)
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

  const payload = await res.json() as ImageBatchUploadResponse
  if (!payload.items[0]) throw new Error('图片上传成功但未返回地址')
  return payload.items[0]
}

async function createUploadTicket(file: File): Promise<ImageDirectUploadTicket> {
  return requestJson('/api/v1/image/uploads/presign', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename: file.name, content_type: file.type || 'image/png', size_bytes: file.size }),
  })
}

function putFileToCos(ticket: ImageDirectUploadTicket, file: File, onProgress: (loaded: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', ticket.upload_url, true)
    xhr.timeout = 5 * 60 * 1000
    for (const [key, value] of Object.entries(ticket.headers || {})) xhr.setRequestHeader(key, value)
    xhr.upload.onprogress = (event) => onProgress(event.lengthComputable ? event.loaded : 0)
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve()
      else reject(new Error(`COS 直传失败（HTTP ${xhr.status}）`))
    }
    xhr.onerror = () => reject(new Error('COS 直传连接失败'))
    xhr.ontimeout = () => reject(new Error('COS 直传超时'))
    xhr.onabort = () => reject(new Error('COS 直传已取消'))
    xhr.send(file)
  })
}

async function completeUpload(ticket: ImageDirectUploadTicket): Promise<ImageUploadResponse> {
  return requestJson('/api/v1/image/uploads/complete', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ upload_token: ticket.upload_token }),
  })
}

export async function uploadReferenceImages(
  files: File[],
  onProgress?: (progress: ImageUploadProgress) => void,
): Promise<ImageBatchUploadResponse> {
  if (!files.length) throw new Error('请选择图片')
  if (files.length > 5) throw new Error('最多只能上传 5 张图片')

  const loaded = files.map(() => 0)
  const results = new Array<ImageUploadResponse>(files.length)
  let completed = 0
  const report = (index: number, stage: ImageUploadProgress['stage']) => {
    const totalBytes = files.reduce((sum, file) => sum + file.size, 0)
    const loadedBytes = loaded.reduce((sum, value) => sum + value, 0)
    const percent = totalBytes ? Math.min(100, Math.round((loadedBytes / totalBytes) * 100)) : 0
    onProgress?.({ completed, total: files.length, percent, fileName: files[index].name, stage })
  }

  let cursor = 0
  async function worker() {
    while (cursor < files.length) {
      const index = cursor++
      const file = files[index]
      report(index, 'preparing')
      let ticket: ImageDirectUploadTicket
      try {
        ticket = await createUploadTicket(file)
      } catch (directError) {
        report(index, 'fallback')
        try {
          results[index] = await legacyUploadOne(file)
          loaded[index] = file.size
        } catch (legacyError) {
          const directMessage = directError instanceof Error ? directError.message : '未知错误'
          const legacyMessage = legacyError instanceof Error ? legacyError.message : '未知错误'
          throw new Error(`图片 ${file.name} 上传失败；直传凭证：${directMessage}；兼容上传：${legacyMessage}`)
        }
        completed += 1
        report(index, 'completed')
        continue
      }
      try {
        await putFileToCos(ticket, file, (bytes) => {
          loaded[index] = bytes
          report(index, 'uploading')
        })
      } catch (directError) {
        // Compatibility path for a deployment whose COS CORS rule has not yet
        // been enabled. Each file is sent separately so a slow upload cannot hold
        // the rest of the selection in one large request.
        report(index, 'fallback')
        try {
          results[index] = await legacyUploadOne(file)
          loaded[index] = file.size
        } catch (legacyError) {
          const directMessage = directError instanceof Error ? directError.message : '未知错误'
          const legacyMessage = legacyError instanceof Error ? legacyError.message : '未知错误'
          throw new Error(`图片 ${file.name} 上传失败；直传：${directMessage}；兼容上传：${legacyMessage}`)
        }
        completed += 1
        report(index, 'completed')
        continue
      }
      // Once COS has accepted the PUT, do not create a second object as a
      // fallback. A verification failure is surfaced for a safe retry.
      loaded[index] = file.size
      report(index, 'verifying')
      results[index] = await completeUpload(ticket)
      completed += 1
      report(index, 'completed')
    }
  }

  await Promise.all(Array.from({ length: Math.min(2, files.length) }, () => worker()))
  return { items: results }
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
