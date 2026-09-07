import { getToken, notifyAuthExpired } from './auth'

export interface SkillDependencyItem {
  name: string
  kind: string
  role: string
}

export interface SkillSummaryItem {
  name: string
  display_name: string
  module_key: string
  description: string
  operating_principle: string
  workflow_steps: string[]
  responsibilities: string[]
  dependencies: SkillDependencyItem[]
  version: string
  sha256: string
  file_count: number
  source_label: string
  runtime_status: string
}

export interface SkillFileItem {
  path: string
  category: string
  size_bytes: number
  sha256: string
  viewable: boolean
}

export interface SkillDetail extends SkillSummaryItem {
  files: SkillFileItem[]
}

export interface SkillFileContent {
  skill_name: string
  path: string
  category: string
  language: string
  size_bytes: number
  sha256: string
  content: string
}

async function requestJson<T>(url: string): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (response.status === 401) notifyAuthExpired()
  if (!response.ok) {
    const payload = await response.json().catch(() => ({})) as { detail?: string }
    if (response.status === 403) throw new Error('仅管理员可以查看 Skill 内容')
    throw new Error(payload.detail || `请求失败（HTTP ${response.status}）`)
  }
  return response.json() as Promise<T>
}

export function fetchAdminSkills(): Promise<SkillSummaryItem[]> {
  return requestJson('/api/v1/admin/skills')
}

export function fetchAdminSkill(name: string): Promise<SkillDetail> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}`)
}

export function fetchAdminSkillFile(name: string, path: string): Promise<SkillFileContent> {
  const encodedPath = path.split('/').map(encodeURIComponent).join('/')
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/files/${encodedPath}`)
}
