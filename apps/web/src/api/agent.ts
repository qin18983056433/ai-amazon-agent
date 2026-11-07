import { getToken, notifyAuthExpired } from './auth'

export interface AgentActionResult {
  action: string
  status: string
  detail: string
  data: Record<string, unknown>
}

export interface AgentChatResponse {
  reply: string
  action_result?: AgentActionResult | null
}

export interface AgentActionOption {
  action: string
  label: string
  description: string
}

const ACTIONS: AgentActionOption[] = [
  {
    action: 'create_listing_draft',
    label: 'Listing 生成',
    description: '调用现有 Listing 生成能力，快速输出草稿。',
  },
  {
    action: 'generate_daily_report',
    label: '日报中心',
    description: '跳转到日报中心查看状态、预览与补发。',
  },
  {
    action: 'summarize_reviews',
    label: '评论分析建议',
    description: '输出评论拆解和改进建议。',
  },
  {
    action: 'generate_image_prompt',
    label: '文生图',
    description: '生成适合视觉团队的提示词。',
  },
  {
    action: 'optimize_ads',
    label: '广告优化',
    description: '输出可执行的投放优化建议。',
  },
]

export function getAgentActionOptions(): AgentActionOption[] {
  return ACTIONS
}

export interface AgentChatTask extends Omit<AgentChatResponse, 'reply'> {
  reply: string | null
  id: string
  client_request_id: string
  message: string
  status: string
  error: string | null
  poll_warning: string | null
}
export interface AgentChatOptions {
  signal?: AbortSignal
  onTask?: (task: AgentChatTask) => void
  onPending?: (pending: boolean) => void
}
class AgentHttpError extends Error {
  constructor(public status: number, message: string) { super(message) }
}
async function request<T>(path: string, options: AgentChatOptions, body?: object): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const controller = new AbortController()
  const cancel = () => controller.abort()
  if (options.signal?.aborted) controller.abort()
  options.signal?.addEventListener('abort', cancel, {once:true})
  const timeout = setTimeout(cancel, 25000)
  try {
    const res = await fetch(`/api/v1${path}`, {method:body ? 'POST':'GET',
      headers:{Authorization:`Bearer ${token}`, ...(body ? {'Content-Type':'application/json'}:{})},
      body:body ? JSON.stringify(body):undefined, signal:controller.signal, cache:'no-store'})
    if (res.status === 401) notifyAuthExpired()
    if (!res.ok) {
      const err = await res.json().catch(() => ({}))
      throw new AgentHttpError(res.status, typeof err.detail === 'string' ? err.detail : `聊天请求失败（${res.status}），请刷新页面后重试查询`)
    }
    return await res.json()
  } catch (reason) {
    if (controller.signal.aborted && !options.signal?.aborted) throw new Error('连接超时，结果未确认，请继续查询，不要重复发送。')
    throw reason
  } finally { clearTimeout(timeout); options.signal?.removeEventListener('abort',cancel) }
}
async function storageKey(options: AgentChatOptions) {
  const me = await request<{id:number}>('/auth/me',options)
  return `leping-agent-pending:${me.id}`
}
function wait(signal?: AbortSignal) {
  return new Promise<void>((resolve,reject) => {
    const cancel = () => { clearTimeout(timer); signal?.removeEventListener('abort',cancel); reject(new DOMException('Aborted','AbortError')) }
    const timer = setTimeout(() => { signal?.removeEventListener('abort',cancel); resolve() },2000)
    if (signal?.aborted) cancel()
    else signal?.addEventListener('abort',cancel,{once:true})
  })
}
async function poll(key: string, nonce: string, options: AgentChatOptions, initial?: AgentChatTask): Promise<AgentChatResponse> {
  options.onPending?.(true)
  const started = Date.now()
  let task = initial
  while (Date.now()-started < 30*60*1000) {
    if (!task) {
      try { task = await request<AgentChatTask>(`/agent/chat/requests/${nonce}`,options) }
      catch (reason) {
        if (reason instanceof AgentHttpError && reason.status === 404) {
          sessionStorage.removeItem(key); options.onPending?.(false)
          throw new Error('未找到已登记的消息，可以重新发送。')
        }
        throw reason
      }
    }
    options.onTask?.(task)
    if (['completed','failed','unknown','cancelled'].includes(task.status)) {
      sessionStorage.removeItem(key); options.onPending?.(false)
      if (task.status === 'completed' && task.reply) return {reply:task.reply,action_result:task.action_result}
      throw new Error(task.error || 'Hermes 未返回有效结果，请联系管理员核查，勿直接重复原操作。')
    }
    await wait(options.signal)
    task = undefined
  }
  throw new Error('任务仍在处理中，已保留查询编号。请稍后继续查询，不要重复发送。')
}
export async function resumeLepingAgent(options: AgentChatOptions = {}): Promise<AgentChatResponse | null> {
  const key = await storageKey(options)
  const nonce = sessionStorage.getItem(key)
  return nonce && /^[a-f0-9]{32}$/.test(nonce) ? poll(key,nonce,options) : null
}
export async function chatWithLepingAgent(message: string, action?: string, options: AgentChatOptions = {}): Promise<AgentChatResponse> {
  const key = await storageKey(options)
  if (sessionStorage.getItem(key)) { options.onPending?.(true); throw new Error('上条消息结果尚未确认，请先继续查询，不要重复发送。') }
  const nonce = Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')
  // Persist only the request ID, never the message, action payload or login token.
  sessionStorage.setItem(key,nonce)
  options.onPending?.(true)
  let task: AgentChatTask
  try { task = await request<AgentChatTask>('/agent/chat',options,{message,action:action ?? null,client_request_id:nonce}) }
  catch (reason) {
    if (reason instanceof AgentHttpError && [400,401,403,404,422,429].includes(reason.status)) {
      sessionStorage.removeItem(key); options.onPending?.(false)
    }
    throw reason
  }
  return poll(key,nonce,options,task)
}
