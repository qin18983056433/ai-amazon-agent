import { getToken, notifyAuthExpired } from './auth'

export interface RunningModel {
  name: string
  size_bytes: number | null
  vram_bytes: number | null
  context_length: number | null
  expires_at: string | null
  gpu_assignment: null
}
export interface ComputeOverview {
  observed_at: string
  requested_at: string
  hosts: { name: string; online: boolean; models_available: boolean; inventory_available: boolean; models: RunningModel[]; installed_models: string[]; warnings: string[] }[]
  gpu: { available: boolean; host: string | null; observed_at: string | null; warning: string | null;
    deployments_available: boolean; deployments_warning: string | null;
    deployed_models: { id: string; name: string; runtime: string; installed: boolean | null; service_online: boolean | null; loaded: boolean | null; active_model: string | null; vram_bytes: number | null; context_length: number | null; warning: string | null }[];
    gpus: { index: string; name: string; memory_total_mib: number | null; memory_used_mib: number | null; memory_free_mib: number | null; utilization_percent: number | null; temperature_c: number | null }[] }
  queues: { name: string; available: boolean; statuses: Record<string, number>; warning: string | null }[]
  recent_errors: { source: string; job_id: string; time: string | null; message: string }[]
  queue_note: string
  model_note: string
}

export async function fetchComputeOverview(signal?: AbortSignal): Promise<ComputeOverview> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const response = await fetch('/api/v1/admin/compute', { headers: { Authorization: `Bearer ${token}` }, signal, cache: 'no-store' })
  if (response.status === 401) notifyAuthExpired()
  if (!response.ok) throw new Error(response.status === 403 ? '仅管理员可查看模型与算力' : `指标读取失败（${response.status}）`)
  return response.json()
}
