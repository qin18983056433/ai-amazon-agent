<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { chatWithLepingAgent, resumeLepingAgent, getAgentActionOptions, type AgentActionOption, type AgentChatTask } from '../api/agent'

interface ChatMessage {
  role: 'user' | 'agent' | 'action'
  content: string
}

const input = ref('')
const loading = ref(false)
const pending = ref(false)
const progress = ref('正在提交任务…')
let controller: AbortController | undefined
let disposed = false
const renderedActions = new Set<string>()
function showTask(task: AgentChatTask) {
  const labels: Record<string,string> = {queued:'任务已登记，正在准备…',preparing:'正在执行已授权的业务动作…',submitting:'正在向 Hermes 提交任务…',running:'Hermes 正在处理，请稍候，无需重复发送。',waiting_for_approval:'Hermes 正在等待审批，请由管理员处理，不要重复发送。'}
  progress.value = task.poll_warning || labels[task.status] || '正在读取结果…'
  if (task.action_result && !renderedActions.has(task.id)) {
    renderedActions.add(task.id)
    messages.value.push({role:'action',content:`白名单动作「${task.action_result.action}」已执行：${task.action_result.detail}`})
  }
}
const error = ref('')
const activeAction = ref<string | null>(null)
const actionPanelOpen = ref(true)
const messages = ref<ChatMessage[]>([
  {
    role: 'agent',
    content: '你好，我是乐萍智能体。你可以把我当作企业级协作中枢：我能帮你总结进展、生成通知、整理待办，也能作为应用管理的交互入口。',
  },
])

const actionOptions: AgentActionOption[] = getAgentActionOptions()

const quickPrompts = [
  '生成今天的工作摘要',
  '整理一段企业微信通知',
  '输出一份待办跟进清单',
  '帮我把当前项目状态总结成三点',
]

async function sendMessage(text = input.value, action?: string | null) {
  const message = text.trim()
  if (!message || loading.value || pending.value) return

  messages.value.push({ role: 'user', content: message })
  input.value = ''
  error.value = ''
  loading.value = true
  controller = new AbortController()

  try {
    const res = await chatWithLepingAgent(message, action ?? activeAction.value ?? undefined, {signal:controller.signal,onTask:showTask,onPending:value=>{pending.value=value}})
    if (disposed) return
    messages.value.push({ role: 'agent', content: res.reply })
    activeAction.value = null
  } catch (e) {
    if (!disposed) error.value = e instanceof Error ? e.message : '乐萍智能体调用失败'
  } finally {
    loading.value = false
  }
}

async function resume() {
  if (loading.value) return
  loading.value = true; error.value = ''; progress.value = '正在检查上次消息状态…'
  controller = new AbortController()
  let restoredMessage = false
  try {
    const res = await resumeLepingAgent({signal:controller.signal,onPending:value=>{pending.value=value},onTask:task=>{
      if (!restoredMessage && !messages.value.some(m=>m.role==='user')) { messages.value.push({role:'user',content:task.message}); restoredMessage=true }
      showTask(task)
    }})
    if (res && !disposed) messages.value.push({role:'agent',content:res.reply})
  } catch (reason) { if (!disposed) error.value = reason instanceof Error ? reason.message : '查询失败，请稍后继续查询' }
  finally { loading.value = false }
}
onMounted(() => { void resume() })
onUnmounted(() => { disposed = true; controller?.abort() })

function selectAction(action: string) {
  activeAction.value = action
}

function clearAction() {
  activeAction.value = null
}
</script>

<template>
  <main class="agent-shell">
    <section class="agent-hero">
      <section class="chat-card reveal-card">
        <div class="panel-header">
          <span></span><span></span><span></span>
          <strong>Agent Chat</strong>
        </div>

        <div class="messages">
          <article v-for="(item, index) in messages" :key="index" class="message" :class="item.role">
            <small>{{ item.role === 'user' ? '你' : item.role === 'action' ? '动作面板' : '乐萍智能体' }}</small>
            <p>{{ item.content }}</p>
          </article>
          <article v-if="loading" class="message agent loading">
            <small>乐萍智能体</small>
            <p>{{ progress }}</p>
          </article>
        </div>

        <div class="quick-grid">
          <button v-for="item in quickPrompts" :key="item" type="button" :disabled="loading || pending" @click="sendMessage(item)">
            {{ item }}
          </button>
        </div>

        <p v-if="error" class="err">{{ error }}</p>
        <button v-if="pending && !loading" type="button" class="secondary-btn" @click="resume">继续查询上次消息（不会重新发送）</button>

        <form class="composer" @submit.prevent="sendMessage()">
          <textarea v-model="input" rows="3" placeholder="输入你想让乐萍智能体处理的内容…" />
          <button type="submit" :disabled="loading || pending || !input.trim()">
            {{ loading ? '发送中…' : '发送' }}
          </button>
        </form>
      </section>
    </section>

    <section class="actions-board reveal-card">
      <div class="board-header">
        <div>
          <p class="eyebrow">Application Actions</p>
          <h2>应用动作面板</h2>
          <p>选择一个白名单动作，乐萍智能体将直接跳转到对应业务页，或调用对应能力并返回结果。</p>
        </div>
        <button type="button" class="ghost-btn" @click="actionPanelOpen = !actionPanelOpen">
          {{ actionPanelOpen ? '收起面板' : '展开面板' }}
        </button>
      </div>

      <div v-if="actionPanelOpen" class="action-grid">
        <article
          v-for="item in actionOptions"
          :key="item.action"
          class="action-card"
          :class="{ active: activeAction === item.action }"
        >
          <div>
            <span class="action-tag">{{ item.action }}</span>
            <h3>{{ item.label }}</h3>
            <p>{{ item.description }}</p>
          </div>
          <div class="action-card-buttons">
            <button type="button" class="secondary-btn" @click="selectAction(item.action)">设为默认</button>
            <RouterLink
              class="secondary-btn"
              :to="
                item.action === 'create_listing_draft'
                  ? '/listing'
                  : item.action === 'generate_daily_report'
                    ? '/workspace/daily-report'
                    : item.action === 'summarize_reviews'
                      ? '/workspace/review-insights'
                      : item.action === 'generate_image_prompt'
                        ? {
                            path: '/workspace/text-to-image',
                            query: {
                              prompt: '请生成一张企业级电商首页 Hero 背景图',
                              style: '深色科技风、蓝紫渐变、企业级、适合首页展示',
                            },
                          }
                        : '/workspace/ad-optimizer'
              "
            >
              打开页面
            </RouterLink>
            <RouterLink
              v-if="item.action === 'generate_image_prompt'"
              class="primary-btn"
              :to="{
                path: '/workspace/text-to-image',
                query: {
                  prompt: '深色科技感的电商运营控制台，蓝紫霓虹，适合首页 Hero 背景',
                  style: '企业级、克制、未来感、蓝紫渐变',
                },
              }"
            >
              打开页面
            </RouterLink>
            <button v-else type="button" class="primary-btn" :disabled="loading || pending" @click="sendMessage(`请执行 ${item.label}`, item.action)">
              直接执行
            </button>
          </div>
        </article>
      </div>

      <div class="selected-bar" v-if="activeAction">
        <span>当前默认动作：{{ activeAction }}</span>
        <button type="button" class="clear-btn" @click="clearAction">清除</button>
      </div>
    </section>
  </main>
</template>

<style scoped>
.agent-shell {
  --surface: rgba(15, 23, 42, 0.86);
  --border: rgba(148, 163, 184, 0.18);
  --border-hover: rgba(96, 165, 250, 0.55);
  --text: #f8fafc;
  --text-secondary: #cbd5e1;
  --text-tertiary: #94a3b8;
  --accent: #60a5fa;
  --accent-hover: #93c5fd;
  --accent-2: #a78bfa;
  --error: #f87171;
  --accent-rgb: 96, 165, 250;
  min-height: calc(100vh - 84px);
  padding: 32px 24px 64px;
  color: var(--text);
  background:
    radial-gradient(circle at 12% 10%, rgba(96, 165, 250, 0.23), transparent 30%),
    radial-gradient(circle at 88% 12%, rgba(167, 139, 250, 0.22), transparent 32%),
    linear-gradient(180deg, #070b18 0%, #0f172a 56%, #08111f 100%);
  font-family: 'Noto Sans SC', Inter, system-ui, sans-serif;
  letter-spacing: 0.02em;
  overflow: hidden;
}
.agent-shell::before {
  position: absolute;
  inset: 0;
  pointer-events: none;
  content: '';
  background-image:
    linear-gradient(rgba(148, 163, 184, 0.05) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.05) 1px, transparent 1px);
  background-size: 44px 44px;
  mask-image: linear-gradient(to bottom, black, transparent 82%);
}
.agent-hero,
.actions-board {
  position: relative;
  z-index: 1;
  width: min(1180px, 100%);
  margin-inline: auto;
}
.agent-hero {
  display: block;
  width: min(1380px, 100%);
}
.actions-board {
  margin-top: 1.25rem;
  padding: 1.2rem;
}
.reveal-card {
  border: 1px solid var(--border);
  border-radius: 30px;
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.92), rgba(15, 23, 42, 0.68));
  box-shadow: 0 24px 90px rgba(0, 0, 0, 0.34);
}
.hero-copy {
  padding: 2rem;
}
.eyebrow {
  margin: 0 0 0.75rem;
  color: var(--accent-hover);
  font-family: Inter, 'Noto Sans SC', sans-serif;
  font-size: 0.78rem;
  font-weight: 900;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
h1,
h2,
p {
  margin-top: 0;
}
h1 {
  max-width: 720px;
  margin-bottom: 1.2rem;
  font-size: clamp(3rem, 7vw, 6.3rem);
  line-height: 0.98;
  letter-spacing: -0.07em;
}
h2 {
  margin-bottom: 0.5rem;
  font-size: clamp(1.8rem, 3vw, 2.6rem);
}
.hero-copy > p:not(.eyebrow),
.board-header p,
.action-card p {
  max-width: 680px;
  color: var(--text-secondary);
  font-size: 1.08rem;
  line-height: 1.9;
}
.status-row,
.agent-metrics,
.quick-grid,
.composer,
.action-card-buttons,
.selected-bar,
.board-header {
  display: flex;
}
.status-row {
  flex-wrap: wrap;
  gap: 0.75rem;
  margin-top: 1.7rem;
}
.status-row span {
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.58rem 0.78rem;
  color: var(--text-secondary);
  background: rgba(2, 6, 23, 0.34);
  font-size: 0.82rem;
  font-weight: 800;
}
.agent-metrics {
  gap: 0.75rem;
  margin-top: 1rem;
}
.agent-metrics div {
  flex: 1;
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 20px;
  background: rgba(2, 6, 23, 0.34);
}
.agent-metrics b {
  display: block;
  margin-bottom: 0.25rem;
  font-size: 1.45rem;
}
.agent-metrics span {
  color: var(--text-tertiary);
  font-size: 0.86rem;
}
.chat-card {
  position: relative;
  overflow: hidden;
  width: 100%;
  box-sizing: border-box;
  padding: 1.25rem;
}
.chat-card::before {
  position: absolute;
  top: -120px;
  right: -90px;
  width: 260px;
  height: 260px;
  border-radius: 999px;
  background: rgba(var(--accent-rgb), 0.24);
  filter: blur(82px);
  content: '';
}
.panel-header,
.messages,
.quick-grid,
.composer,
.err {
  position: relative;
  z-index: 1;
}
.panel-header {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin-bottom: 1rem;
  color: var(--text-tertiary);
}
.panel-header span {
  width: 10px;
  height: 10px;
  border-radius: 99px;
  background: var(--border-hover);
}
.panel-header strong {
  margin-left: auto;
  color: var(--text-secondary);
  font-family: Inter, monospace;
  font-size: 0.82rem;
}
.messages {
  display: grid;
  min-height: 440px;
  max-height: min(58vh, 620px);
  gap: 0.9rem;
  overflow: auto;
  padding-right: 0.35rem;
}
.message {
  max-width: 86%;
  border: 1px solid var(--border);
  border-radius: 20px;
  padding: 0.85rem 0.95rem;
  background: rgba(2, 6, 23, 0.42);
}
.message.user {
  justify-self: end;
  border-color: rgba(96, 165, 250, 0.35);
  background: linear-gradient(135deg, rgba(96, 165, 250, 0.18), rgba(167, 139, 250, 0.14));
}
.message.action {
  justify-self: center;
  max-width: 92%;
  border-color: rgba(251, 191, 36, 0.3);
  background: linear-gradient(135deg, rgba(251, 191, 36, 0.14), rgba(96, 165, 250, 0.08));
}
.message.action small {
  color: #fbbf24;
}
.message small {
  display: block;
  margin-bottom: 0.35rem;
  color: var(--accent-hover);
  font-weight: 900;
}
.message p {
  margin-bottom: 0;
  color: var(--text-secondary);
  line-height: 1.75;
  white-space: pre-wrap;
}
.loading p {
  color: var(--text-tertiary);
}
.quick-grid {
  flex-wrap: wrap;
  gap: 0.55rem;
  margin: 1rem 0;
}
.quick-grid button {
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.55rem 0.72rem;
  color: var(--text-secondary);
  background: rgba(2, 6, 23, 0.34);
  font: inherit;
  font-size: 0.86rem;
  cursor: pointer;
}
.quick-grid button:hover {
  border-color: var(--border-hover);
  color: var(--text);
}
.err {
  border: 1px solid rgba(248, 113, 113, 0.28);
  border-radius: 14px;
  padding: 0.75rem 0.85rem;
  color: #fecaca;
  background: rgba(127, 29, 29, 0.22);
}
.composer {
  gap: 0.75rem;
  align-items: stretch;
}
textarea {
  min-height: 72px;
  flex: 1;
  resize: vertical;
  border: 1px solid var(--border);
  border-radius: 18px;
  padding: 0.85rem 0.95rem;
  color: var(--text);
  background: rgba(2, 6, 23, 0.45);
  font: inherit;
  line-height: 1.65;
  outline: none;
}
textarea:focus {
  border-color: var(--border-hover);
  box-shadow: 0 0 0 4px rgba(var(--accent-rgb), 0.12);
}
.composer button,
.primary-btn,
.secondary-btn,
.ghost-btn,
.clear-btn {
  min-height: 44px;
  border: 0;
  border-radius: 18px;
  color: var(--text);
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  font: inherit;
  font-weight: 900;
  cursor: pointer;
}
.secondary-btn,
.ghost-btn,
.clear-btn {
  border: 1px solid var(--border);
  background: rgba(2, 6, 23, 0.34);
}
.action-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 1rem;
}
.action-card {
  grid-column: span 6;
  display: grid;
  gap: 1rem;
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 22px;
  background: rgba(2, 6, 23, 0.34);
}
.action-card.active {
  border-color: rgba(96, 165, 250, 0.5);
  box-shadow: 0 0 0 1px rgba(96, 165, 250, 0.18) inset;
}
.action-tag {
  display: inline-flex;
  margin-bottom: 0.45rem;
  padding: 0.36rem 0.64rem;
  border-radius: 999px;
  color: var(--accent-hover);
  background: rgba(var(--accent-rgb), 0.1);
  font-size: 0.78rem;
  font-weight: 800;
}
.action-card-buttons,
.selected-bar,
.board-header {
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}
.selected-bar {
  margin-top: 1rem;
  padding: 0.85rem 1rem;
  border: 1px solid var(--border);
  border-radius: 18px;
  background: rgba(2, 6, 23, 0.34);
}
button:focus-visible,
textarea:focus-visible,
a:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}
@media (max-width: 960px) {
  .action-card {
    grid-column: 1 / -1;
  }
}
@media (max-width: 640px) {
  .agent-shell {
    padding: 24px 14px 48px;
  }
  .composer,
  .agent-metrics,
  .board-header,
  .action-card-buttons,
  .selected-bar {
    flex-direction: column;
    align-items: stretch;
  }
  .message {
    max-width: 100%;
  }
  .action-grid {
    grid-template-columns: 1fr;
  }
}
</style>
