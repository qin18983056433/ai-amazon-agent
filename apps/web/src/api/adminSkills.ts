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
  editable: boolean
}

export interface SkillDetail extends SkillSummaryItem {
  files: SkillFileItem[]
}

export interface SkillFileContent {
  translation?: {
    locale: 'zh-CN'
    status: 'available' | 'stale' | 'unavailable'
    source_sha256: string
    content: string | null
  } | null
  skill_name: string
  path: string
  category: string
  language: string
  size_bytes: number
  sha256: string
  content: string
  editable: boolean
}

export interface SkillValidationIssue {
  severity: 'error' | 'warning'
  code: string
  message: string
  file_path?: string | null
}

export interface SkillValidationResult {
  valid: boolean
  checks: string[]
  issues: SkillValidationIssue[]
  validated_at: string
}

export interface SkillVersionItem {
  version_id: string
  kind: 'baseline' | 'draft'
  status: 'archived' | 'draft'
  skill_name: string
  file_path?: string | null
  created_at: string
  created_by: string
  change_note: string
  base_version: string
  base_sha256: string
  content_sha256?: string | null
  validation?: SkillValidationResult | null
}

export interface SkillDraft extends SkillVersionItem {
  content: string
}

export interface SkillDiff {
  version_id: string
  skill_name: string
  file_path: string
  base_sha256: string
  content_sha256: string
  unified_diff: string
}

export interface SkillRuntimeStatus {
  available: boolean
  skill_name: string
  version_id?: string | null
  sha256?: string | null
  reload_status?: string | null
  health_status?: string | null
  publish_operation_id?: string | null
  detail?: string | null
}

export interface SkillReleaseItem {
  id: string
  skill_name: string
  action: 'publish' | 'rollback'
  source_version_id?: string | null
  target_version_id?: string | null
  status: string
  created_by: string
  change_note: string
  from_sha256?: string | null
  to_sha256?: string | null
  manager_release_id?: string | null
  git_status: string
  error_message?: string | null
  result?: Record<string, unknown> | null
  created_at: string
  finished_at?: string | null
}

export interface SkillManagerVersionItem {
  version_id: string
  skill_name: string
  sha256: string
  created_at: string
  created_by: string
  change_note: string
  active: boolean
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const response = await fetch(url, {
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
      Authorization: `Bearer ${token}`,
    },
  })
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

export function fetchSkillVersions(name: string): Promise<SkillVersionItem[]> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/versions`)
}

export function saveSkillDraft(
  name: string,
  payload: { file_path: string; content: string; base_sha256: string; change_note: string },
): Promise<SkillDraft> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/drafts`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchSkillDraft(name: string, versionId: string): Promise<SkillDraft> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/drafts/${encodeURIComponent(versionId)}`)
}

export function fetchSkillDraftDiff(name: string, versionId: string): Promise<SkillDiff> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/drafts/${encodeURIComponent(versionId)}/diff`)
}

export function validateSkillDraft(name: string, versionId: string): Promise<SkillValidationResult> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/drafts/${encodeURIComponent(versionId)}/validate`, {
    method: 'POST',
  })
}

export function fetchSkillRuntime(name: string): Promise<SkillRuntimeStatus> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/runtime`)
}

export function fetchSkillReleases(name: string): Promise<SkillReleaseItem[]> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/releases`)
}

export function fetchSkillRuntimeVersions(name: string): Promise<SkillManagerVersionItem[]> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/runtime-versions`)
}

export function publishSkillDraft(name: string, versionId: string): Promise<SkillReleaseItem> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/publish`, {
    method: 'POST',
    body: JSON.stringify({ version_id: versionId }),
  })
}

export function rollbackSkill(name: string, targetVersionId: string, changeNote: string): Promise<SkillReleaseItem> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/rollback`, {
    method: 'POST',
    body: JSON.stringify({ target_version_id: targetVersionId, change_note: changeNote }),
  })
}

export function syncSkillReleaseGit(name: string, releaseId: string): Promise<SkillReleaseItem> {
  return requestJson(`/api/v1/admin/skills/${encodeURIComponent(name)}/releases/${encodeURIComponent(releaseId)}/sync-git`, {
    method: 'POST',
  })
}
