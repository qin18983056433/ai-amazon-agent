import { getToken } from './auth'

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

export async function chatWithLepingAgent(message: string, action?: string): Promise<AgentChatResponse> {
  const token = getToken()
  if (!token) throw new Error('请先登录')

  const res = await fetch('/api/v1/agent/chat', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ message, action: action ?? null }),
  })

  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '乐萍智能体调用失败')
  }

  return res.json()
}
