<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { analyzeAlexQa, clearAlexQa, getAlexQa, getAlexAuto, importAlexQaText, previewAlexQaScope, resumeAlexAuto, streamReviewJob, uploadAlexQaFile, startAlexAuto, previewVariantOverride, saveVariantOverride, type AlexQaAutoStatus, type AlexQaScopeMode, type AlexQaScopePreview, type AlexQaSummary, type ReviewModelChoice } from '../api/reviewIntelligenceJobs'

const props = defineProps<{ jobId: string }>()
const emit = defineEmits<{ reportRefreshed: [] }>()

interface Msg {
  role: 'user' | 'assistant'
  content: string
  time?: string
  loading?: boolean
  error?: boolean
  system?: boolean
  sysText?: string
}

const STORAGE_KEY = 'review-ai-orb-pos'
const SUGGESTIONS = [
  '这个产品最大的痛点是什么？给出数据',
  '哪些卖点最受欢迎？',
  '哪个 15 维维度的问题最突出？',
  '子ASIN变体补充',
  '生成最终 Rufus 问答文件',
]

const open = ref(false)
const input = ref('')
const sending = ref(false)
const reasoning = ref(false)
const modelChoice = ref<ReviewModelChoice>('local_qwen')
const inputMode = ref<'chat' | 'material'>('chat')
const alexScope = ref<'current' | 'custom'>('current')
const pendingAlexScope = ref<AlexQaScopePreview | null>(null)
const pendingAlexFilter = ref('')
const customVariantFilter = ref('')
const variantOverrideMode = ref(false)
const pendingVariantOverride = ref<Array<{ asin: string; fields: Array<Record<string, string>>; raw_input: string }> | null>(null)
const alex = ref<AlexQaSummary | null>(null)
const importing = ref(false)
const analyzingAlex = ref(false)
const startingAlexAuto = ref(false)
const alexAutoState = ref<AlexQaAutoStatus | null>(null)
const dragOver = ref(false)
const hintVisible = ref(false)
let hintTimer: number | undefined

let alexAutoTimer: number | undefined
let alexAutoCompleted = -1

const alexAutoProgressText = computed(() => {
  const state = alexAutoState.value
  if (!state?.status || state.status === 'idle') return ''
  const completed = state.completed || 0
  const total = state.total || 0
  const prefix = ['queued', 'running'].includes(state.status) ? '自动采集中' : state.status === 'completed' ? '自动采集完成' : '自动采集已停止'
  return `${prefix} ${completed}/${total} 题${state.message ? ` · ${state.message}` : ''}`
})

async function refreshAlexAuto() {
  if (!props.jobId) { alexAutoState.value = null; return }
  try {
    const state = await getAlexAuto(props.jobId)
    alexAutoState.value = state
    alexAutoCompleted = state.completed || 0
    if (['queued', 'running'].includes(state.status || '')) pollAlexAuto()
  } catch {
    alexAutoState.value = null
  }
}

async function startAlexAutoCollect() {
  if (!props.jobId || startingAlexAuto.value) return
  startingAlexAuto.value = true
  const loadingMsg: Msg = {
    role: 'assistant',
    content: '正在启动 Rufus/Alex 自动问答采集...',
    loading: true,
  }
  messages.value.push(loadingMsg)
  try {
    const state = await startAlexAuto(props.jobId, modelChoice.value)
    alexAutoState.value = state
    const total = state.total || 0
    const completed = state.completed || 0
    alexAutoCompleted = completed
    await refreshAlex()
    loadingMsg.content = `已启动，正在采集 ${completed}/${total}...`
    loadingMsg.loading = false
    pollAlexAuto(loadingMsg)
  } catch (e: any) {
    const detail = String(e?.message || e || '')
    if (detail.includes('正在运行')) {
      await refreshAlexAuto()
      loadingMsg.content = alexAutoProgressText.value || '已接回正在运行的 Rufus/Alex 自动采集任务。'
      loadingMsg.loading = false
    } else {
      loadingMsg.content = `启动失败：${detail}`
      loadingMsg.error = true
      loadingMsg.loading = false
    }
  } finally {
    startingAlexAuto.value = false
  }
}

async function resumeAlexAutoCollect() {
  if (!props.jobId || startingAlexAuto.value) return
  startingAlexAuto.value = true
  try {
    const state = await resumeAlexAuto(props.jobId)
    alexAutoState.value = state
    alexAutoCompleted = state.completed || 0
    pushSystem(`已从 ${state.completed || 0}/${state.total || 0} 题的检查点继续，只处理未完成问题。`)
    pollAlexAuto()
  } catch (e) {
    pushSystem(`续跑失败：${e instanceof Error ? e.message : '未知错误'}`)
  } finally {
    startingAlexAuto.value = false
  }
}

async function pollAlexAuto(msg?: Msg) {
  if (alexAutoTimer) clearInterval(alexAutoTimer)
  alexAutoTimer = window.setInterval(async () => {
    try {
      const state = await getAlexAuto(props.jobId)
      alexAutoState.value = state
      const total = state.total || 0
      const completed = state.completed || 0
      const status = state.status || ''
      if (completed !== alexAutoCompleted) {
        alexAutoCompleted = completed
        await refreshAlex()
      }
      if (status === 'completed') {
        if (msg) msg.content = `✅ 自动采集完成！共采集 ${total} 条问答`
        if (alexAutoTimer) {
          clearInterval(alexAutoTimer)
          alexAutoTimer = undefined
        }
        await refreshAlex()
        emit('reportRefreshed')
      } else if (status === 'failed' || status === 'paused' || status === 'blocked') {
        if (msg) {
          msg.content = `⚠️ 采集暂停/失败：${state.message || status}`
          msg.error = true
        }
        if (alexAutoTimer) {
          clearInterval(alexAutoTimer)
          alexAutoTimer = undefined
        }
      } else {
        if (msg) msg.content = `正在自动采集... ${completed}/${total} 题（${state.message || 'running'}）`
      }
    } catch {
      // 忽略轮询错误
    }
  }, 3000)
}

onBeforeUnmount(() => {
  if (alexAutoTimer) clearInterval(alexAutoTimer)
  if (messagePersistTimer) window.clearTimeout(messagePersistTimer)
})

// 任务级持久化；不再读取所有账号共用的历史聊天键。
const messageStorageKey = () => `review-orb-messages:job:${props.jobId}`
const messages = ref<Msg[]>([])
// 初始化时读取历史记录
try {
  const saved = props.jobId ? localStorage.getItem(messageStorageKey()) : null
  if (saved) {
    const parsed = JSON.parse(saved)
    if (Array.isArray(parsed)) {
      // 过滤掉 loading 状态的消息
      messages.value = parsed.filter((m: Msg) => !m.loading)
    }
  }
} catch { /* ignore */ }
// 流式回答每个 token 都会修改消息；防抖后再写 localStorage，避免同步存储阻塞界面。
let messagePersistTimer: number | undefined
watch(messages, (newMsgs) => {
  if (messagePersistTimer) window.clearTimeout(messagePersistTimer)
  messagePersistTimer = window.setTimeout(() => {
    try {
      const toSave = newMsgs.filter((m: Msg) => !m.loading && m.content)
      if (props.jobId) localStorage.setItem(messageStorageKey(), JSON.stringify(toSave.slice(-50)))
    } catch { /* ignore */ }
  }, 250)
}, { deep: true })
const listEl = ref<HTMLElement | null>(null)
const inputEl = ref<HTMLTextAreaElement | null>(null)
const orbEl = ref<HTMLElement | null>(null)

// —— 拖拽定位 ——
const pos = ref({ x: 0, y: 0 })
const initialized = ref(false)
let dragging = false
let moved = false
let dragId = 0
let startPX = 0
let startPY = 0
let startX = 0
let startY = 0

function clampPos(p: { x: number; y: number }) {
  const orb = orbEl.value
  const w = orb?.offsetWidth ?? 56
  const h = orb?.offsetHeight ?? 56
  const pad = 12
  return {
    x: Math.max(pad, Math.min(window.innerWidth - w - pad, p.x)),
    y: Math.max(pad, Math.min(window.innerHeight - h - pad, p.y)),
  }
}

function defaultPos() {
  return clampPos({ x: window.innerWidth - 64 - 20, y: window.innerHeight - 64 - 20 })
}

function loadPos() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const p = JSON.parse(raw) as { x: number; y: number }
      pos.value = clampPos(p)
      return
    }
  } catch { /* ignore */ }
  pos.value = defaultPos()
}

function persistPos() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(pos.value))
  } catch { /* ignore */ }
}

function onOrbPointerDown(e: PointerEvent) {
  dragging = true
  moved = false
  dragId = e.pointerId
  startPX = e.clientX
  startPY = e.clientY
  startX = pos.value.x
  startY = pos.value.y
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
}

function onOrbPointerMove(e: PointerEvent) {
  if (!dragging || e.pointerId !== dragId) return
  const dx = e.clientX - startPX
  const dy = e.clientY - startPY
  if (Math.abs(dx) > 4 || Math.abs(dy) > 4) moved = true
  pos.value = clampPos({ x: startX + dx, y: startY + dy })
}

function onOrbPointerUp(e: PointerEvent) {
  if (!dragging || e.pointerId !== dragId) return
  dragging = false
  ;(e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId)
  // 贴边吸附：靠左/靠右自动收边，但与视口边缘保留 14px 间距，不完全贴死
  const orb = orbEl.value
  const w = orb?.offsetWidth ?? 64
  const edgeGap = 14
  const snapLeft = pos.value.x < window.innerWidth / 2
  pos.value = clampPos({ x: snapLeft ? edgeGap : window.innerWidth - w - edgeGap, y: pos.value.y })
  persistPos()
  if (!moved) open.value = true
}

function resetPos() {
  pos.value = defaultPos()
  persistPos()
}

// —— 对话 ——
const hasJob = computed(() => !!props.jobId)
const busy = computed(() => sending.value || importing.value || analyzingAlex.value)
const canSend = computed(() => hasJob.value && !busy.value && input.value.trim().length > 0)

function escHtml(s: string) {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function inline(s: string) {
  return s
    .replace(/\[([^\]]+)\]\(((?:https?:\/\/|\/)[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
}

function renderMarkdown(text: string): string {
  const lines = escHtml(text).split('\n')
  const out: string[] = []
  let table: string[] = []
  const flushTable = () => {
    if (table.length) {
      out.push('<div class="tbl">' + table.join('') + '</div>')
      table = []
    }
  }
  for (const raw of lines) {
    const line = raw.trimEnd()
    if (line.startsWith('|') && line.endsWith('|')) {
      const cells = line.split('|').slice(1, -1).map((c) => c.trim())
      const isSep = cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c))
      if (isSep) continue
      const tag = table.length === 0 ? 'th' : 'td'
      table.push('<tr>' + cells.map((c) => `<${tag}>${inline(c)}</${tag}>`).join('') + '</tr>')
      continue
    }
    flushTable()
    if (line.startsWith('### ')) out.push(`<div class="h3">${inline(line.slice(4))}</div>`)
    else if (line.startsWith('## ')) out.push(`<div class="h2">${inline(line.slice(3))}</div>`)
    else if (line.startsWith('# ')) out.push(`<div class="h1">${inline(line.slice(2))}</div>`)
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`)
    else out.push('<br/>')
  }
  flushTable()
  return out.join('')
}

function pushSystem(text: string) {
  messages.value.push({ role: 'assistant', content: '', system: true, sysText: text })
  scrollBottom()
}

function sourceText(s: AlexQaSummary): string {
  const entries = Object.entries(s.sources || {})
  return entries.length ? entries.map(([k, v]) => `${k} ${v} 条`).join('、') : '无'
}

/** 判断粘贴文本是否为 Rufus/Alex 问答（聊天记录 Q:/A:、Customer question 块、表格文本） */
function looksLikeAlexTable(text: string): boolean {
  const lines = text.split('\n').filter((l) => l.trim())
  if (lines.length < 2) return false
  const qRe = /^\s*(?:q|问|问题)\s*[:：]/i
  const aRe = /^\s*(?:a|答|回答)\s*[:：]/i
  if (qRe.test(lines[0]) && (aRe.test(lines[1]) || lines.slice(1).some((l) => aRe.test(l)))) return true
  if (lines.some((l) => /^\s*(?:customer\s*question|question|买家问题|买家提问|消费者问题)\s*:?\s*$/i.test(l))) return true
  const markdownHeadings = lines.filter((l) => /^\s*#{1,6}\s+/.test(l)).length
  const hasMarkdownTable = lines.some((l) => /^\s*\|?(?:\s*:?-{2,}:?\s*\|){2,}/.test(l))
  if (markdownHeadings >= 1 && (hasMarkdownTable || markdownHeadings >= 2)) return true
  const first = lines[0].toLowerCase()
  if (!/[\t,，;；|]/.test(first)) return false
  const keys = ['问题', '提问', 'question', '回答', 'answer', 'asin', '来源', 'source', '编号', '型号', 'model', '时间', 'date']
  return keys.filter((k) => first.includes(k)).length >= 2
}

function asksForQaReport(text: string): boolean {
  const mentionsQa = /rufus|alex|问答/i.test(text)
  const mentionsArtifact = /文件|报告|表格|结果|导出|下载|生成|产出|整理|制作/i.test(text)
  return mentionsQa && mentionsArtifact
}

function qaReportFilter(text: string): string {
  const stripped = text
    .replace(/(?:请|帮我|开始|立即|现在|重新)*/g, '')
    .replace(/(?:生成|产出|制作|导出|下载)/g, '')
    .replace(/(?:最终)?\s*(?:rufus|alex)?\s*(?:问答)?\s*(?:文件|报告|表格|结果)/gi, '')
    .replace(/[，。,.!！?？\s]/g, '')
  return stripped ? text : ''
}

async function importQa(q: string) {
  importing.value = true
  try {
    const s = await importAlexQaText(props.jobId, q)
    alex.value = s
    if (s.added > 0) {
      pushSystem(`✅ 已导入 Rufus/Alex 问答 ${s.added} 条（当前共 ${s.total} 条）。现在可以生成交叉验证报告，或输入型号做自定义筛选。`)
    } else if (s.total > 0) {
      pushSystem(`⚠️ 本次解析出的内容与已有问答重复（当前共 ${s.total} 条），未新增。`)
    } else {
      pushSystem(`❌ 未识别到有效问答内容。请粘贴完整的问答文本，需要包含「问题」和「回答/结论」两部分，支持聊天记录、表格、Markdown格式。`)
    }
  } catch (e) {
    pushSystem(`❌ 导入失败：${e instanceof Error ? e.message : '未知错误'}。请粘贴完整的问答内容后重试。`)
  } finally {
    importing.value = false
  }
}

async function refreshAlex() {
  if (!props.jobId) { alex.value = null; return }
  try { alex.value = await getAlexQa(props.jobId) } catch { alex.value = null }
}

async function doUpload(file: File) {
  if (!props.jobId || importing.value) return
  importing.value = true
  try {
    const s = await uploadAlexQaFile(props.jobId, file)
    alex.value = s
    if (s.added > 0) pushSystem(`已从 ${file.name} 导入 Rufus/Alex 问答 ${s.added} 条（当前共 ${s.total} 条，来源：${sourceText(s)}）。现在可以生成交叉验证报告。`)
    else pushSystem(`文件已解析但全部与已有问答重复（当前共 ${s.total} 条），未新增。`)
  } catch (e) {
    pushSystem(`导入失败：${e instanceof Error ? e.message : '未知错误'}`)
  } finally {
    importing.value = false
  }
}

function onDrop(e: DragEvent) {
  dragOver.value = false
  const f = e.dataTransfer?.files?.[0]
  if (f) doUpload(f)
}

async function clearAlexData() {
  if (!props.jobId) return
  if (['queued', 'running'].includes(alexAutoState.value?.status || '')) {
    pushSystem('自动采集仍在运行，不能清空问答。请先暂停或等待采集结束。')
    return
  }
  if (!window.confirm(`确认清空当前任务已保存的 ${alex.value?.total || 0} 条 Rufus/Alex 问答吗？此操作不可撤销。`)) return
  try {
    await clearAlexQa(props.jobId)
    alex.value = null
    pendingAlexScope.value = null
    pendingAlexFilter.value = ''
    pushSystem('已清空 Rufus/Alex 问答数据。')
  } catch (e) {
    pushSystem(`清空失败：${e instanceof Error ? e.message : '未知错误'}`)
  }
}

async function analyzeAlexData(filterQuery = pendingAlexFilter.value) {
  if (!props.jobId || !alex.value?.total || analyzingAlex.value) return
  analyzingAlex.value = true
    pushSystem(filterQuery
      ? `正在按已确认条件“${pendingAlexScope.value?.criteria.join(' + ') || filterQuery}”生成 Rufus/Alex 文件。只使用匹配子ASIN的评论证据。`
      : `正在全量分析 ${alex.value.total} 条 Rufus/Alex 问答，并分别与好评、差评证据交叉验证。处理中不会只截取 TOP 问题。`)
  try {
    const backendScope = alexScope.value === 'custom' ? 'product' : 'product_and_competitors'
    const finalFilter = alexScope.value === 'custom' ? customVariantFilter.value : filterQuery
    const result = await analyzeAlexQa(props.jobId, backendScope, finalFilter, modelChoice.value)
    const links = [
      result.downloads.qa_xlsx ? `[下载最终 Rufus/Alex 问答文件（含交叉验证/总结/场景画像/证据索引）](${result.downloads.qa_xlsx})` : '',
    ].filter(Boolean).join('　')
    messages.value.push({
      role: 'assistant',
      content: `Rufus/Alex 分析完成：处理 ${result.classified}/${result.total} 条，形成 ${result.insight_count} 个痛点/爽点/痒点需求母项。${result.scope?.criteria?.length ? `\n\n筛选条件：${result.scope.criteria.join(' + ')}；匹配 ${result.scope.matched_variants}/${result.scope.total_variants} 个子体，排除 ${result.scope.excluded_variants} 个。` : ''}\n\n${links || '报告已刷新，请在任务下载区获取文件。'}`,
    })
    scrollBottom()
    emit('reportRefreshed')
    pendingAlexScope.value = null
    pendingAlexFilter.value = ''
  } catch (e) {
    pushSystem(`Alex 分析失败：${e instanceof Error ? e.message : '未知错误'}。原始问答仍完整保留，可稍后重试。`)
  } finally {
    analyzingAlex.value = false
  }
}

async function send(text?: string) {
  const q = (text ?? input.value).trim()
  if (!q || !props.jobId || busy.value) return
  input.value = ''
  if (q === '子ASIN变体补充') {
    messages.value.push({ role: 'user', content: q })
    messages.value.push({
      role: 'assistant',
      content: '请输入需要补充的子 ASIN 和真实变体信息。我会先识别为结构化字段并让你确认，不会直接覆盖 MCP 原始数据。\n\n示例：\nB0XXXXXXXX：容量 750ml，材质不锈钢，颜色黑色，包装数量2件\n\n也可以一次输入多个 ASIN，每行一个。',
    })
    inputMode.value = 'chat'
    variantOverrideMode.value = true
    pendingVariantOverride.value = null
    scrollBottom()
    return
  }
  if (variantOverrideMode.value) {
    messages.value.push({ role: 'user', content: q })
    if (pendingVariantOverride.value && /^(开始分析|确认|保存)$/i.test(q.replace(/\s+/g, ''))) {
      try {
        const total = pendingVariantOverride.value.length
        pushSystem(`正在复用缓存刷新评论分析报告（共 ${total} 个 ASIN），请稍候；本次不会生成或更新 Rufus/Alex 文件。`)
        for (const [index, entry] of pendingVariantOverride.value.entries()) {
          pushSystem(`正在处理第 ${index + 1}/${total} 个 ASIN：${entry.asin}…`)
          // 解析器允许无法可靠命名的动态字段进入“未命名属性”；不能因为字段名为空
          // 就把整条确认结果变成空字典（后端会以 422 拒绝保存）。确认层给它一个
          // 稳定的临时键，后端仍会保留原始值，运营可在后续报表中继续修正名称。
          const attributes = Object.fromEntries(
            (entry.fields || [])
              .filter(field => field && field.值)
              .map((field, index) => [String(field.字段 || field.field || `未命名属性${index + 1}`), String(field.值)]),
          )
          if (!Object.keys(attributes).length) {
            pushSystem(`ASIN ${entry.asin} 没有识别到有效变体值，请补充“属性：值”后再确认。`)
            continue
          }
          const saved = await saveVariantOverride(props.jobId, entry.asin, attributes, entry.raw_input)
          if (saved.report_stale || !saved.downloads?.report_xlsx) {
            pushSystem(`ASIN ${entry.asin} 的变体已保存，但报告刷新失败：${saved.message || '请查看任务状态'}。旧文件暂不可作为最终结果。`)
            return
          }
        }
        emit('reportRefreshed')
        pushSystem('人工变体已保存，并已复用缓存刷新评论分析报告。请在任务结果区下载新版“评论分析业务报告”；Rufus/Alex 文件不会因本次补充而更新。原 MCP 字段未被覆盖。')
        pendingVariantOverride.value = null
        variantOverrideMode.value = false
      } catch (e) { pushSystem(`保存人工变体失败：${e instanceof Error ? e.message : '未知错误'}`) }
      return
    }
    try {
      const preview = await previewVariantOverride(props.jobId, q, modelChoice.value)
      pendingVariantOverride.value = preview.entries
      pushSystem(`${preview.message}\n\n${preview.entries.map(entry => `${entry.asin}：${entry.fields.map(field => `${field.字段 || '待命名属性'}=${field.值}`).join('；')}`).join('\n')}\n\n请回复“开始分析”确认保存。`)
    } catch (e) { pushSystem(`变体解析失败：${e instanceof Error ? e.message : '未知错误'}`) }
    return
  }
  // 自定义筛选模式下，用户发的内容自动识别为变体筛选条件，优先级最高，不会走正常聊天
  if (alexScope.value === 'custom' && q) {
    messages.value.push({ role: 'user', content: q })
    scrollBottom()
    customVariantFilter.value = q
    if (!alex.value?.total) {
      pushSystem('❌ 尚未导入问答数据。请先点击「导入问答」按钮，粘贴完整的Rufus/Alex问答内容后，再输入型号做自定义筛选。')
      return
    }
    try {
      const preview = await previewAlexQaScope(props.jobId, 'product', q)
      pendingAlexScope.value = preview
      pendingAlexFilter.value = q
      pushSystem(`✅ 已自动识别筛选条件：${preview.criteria.join(' + ')}。匹配 ${preview.matched_variants}/${preview.total_variants} 个子体，匹配评论 ${preview.matched_reviews} 条。请点击上方「生成最终问答」按钮生成。`)
    } catch (e) {
      pushSystem(`未识别到匹配的变体：${e instanceof Error ? e.message : '未知错误'}，请重新描述型号。`)
    }
    return
  }
  // 输入模式由用户明确选择；内容识别只作辅助，避免普通聊天被误导入。
  if (inputMode.value === 'material') {
    await importQa(q)
    return
  }
  if (asksForQaReport(q)) {
    messages.value.push({ role: 'user', content: q })
    scrollBottom()
    if (!alex.value?.total) {
      pushSystem('当前任务尚未导入 Rufus/Alex 问答。请先拖入或粘贴真实问答文件；系统不会根据评论自行编造问答。')
      return
    }
    const filterQuery = qaReportFilter(q)
    if (filterQuery) {
      try {
        const preview = await previewAlexQaScope(props.jobId, 'product_and_competitors', filterQuery)
        pendingAlexScope.value = preview
        pendingAlexFilter.value = filterQuery
        pushSystem(`已识别筛选条件：${preview.criteria.join(' + ')}。匹配 ${preview.matched_variants}/${preview.total_variants} 个子体，排除 ${preview.excluded_variants} 个；匹配子ASIN：${preview.matched_asins.join('、')}；匹配评论 ${preview.matched_reviews} 条。${preview.low_sample_warning ? '风险提示：样本少于30条，结论仅供参考。' : ''}请回复“确认生成”或点击“确认并生成”。`)
      } catch (e) {
        pushSystem(`无法确认筛选范围：${e instanceof Error ? e.message : '未知错误'}。为避免误用全量数据，本次未生成文件。`)
      }
      return
    }
    await analyzeAlexData('')
    return
  }
  if (pendingAlexScope.value && /^(?:确认|确认生成|开始生成|按这个生成|生成)$/i.test(q.replace(/\s+/g, ''))) {
    messages.value.push({ role: 'user', content: q })
    await analyzeAlexData(pendingAlexFilter.value)
    return
  }
  messages.value.push({ role: 'user', content: q })
  const idx = messages.value.push({ role: 'assistant', content: '', loading: true }) - 1
  sending.value = true
  scrollBottom()
  try {
    let received = false
    await streamReviewJob(props.jobId, q, reasoning.value, (delta) => {
      if (!received) {
        received = true
        messages.value[idx].loading = false
      }
      messages.value[idx].content += delta
      scrollBottom()
    }, modelChoice.value)
    if (!received || !messages.value[idx].content.trim()) throw new Error('模型未返回有效内容，请稍后重试')
  } catch (e) {
    const errorText = e instanceof Error ? e.message : '问答失败，请稍后重试'
    if (messages.value[idx].content.trim()) {
      messages.value[idx].content += `\n\n> 回答传输中断：${errorText}`
      messages.value[idx].loading = false
      messages.value[idx].error = true
    } else {
      messages.value[idx] = { role: 'assistant', content: errorText, loading: false, error: true }
    }
  } finally {
    sending.value = false
    scrollBottom()
  }
}

function scrollBottom() {
  nextTick(() => {
    if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight
  })
}

function clearChat() {
  messages.value = []
}

function resizeInput() {
  nextTick(() => {
    const element = inputEl.value
    if (!element) return
    const minimum = 44
    const maximum = 132
    element.style.height = `${minimum}px`
    const desired = Math.max(minimum, Math.min(element.scrollHeight, maximum))
    element.style.height = `${desired}px`
    element.style.overflowY = element.scrollHeight > maximum ? 'auto' : 'hidden'
  })
}

watch(input, resizeInput)

watch(() => props.jobId, () => {
  messages.value = []
  pendingAlexScope.value = null
  pendingAlexFilter.value = ''
  if (!props.jobId) open.value = false
  refreshAlex()
  refreshAlexAuto()
})

watch(alexScope, () => {
  pendingAlexScope.value = null
  pendingAlexFilter.value = ''
  if (alexScope.value === 'custom') {
    messages.value.push({
      role: 'assistant',
      content: '请说明你要筛选的变体型号信息，例如：12英寸J型黑色16件装，我会自动识别匹配ASIN。',
      time: new Date().toLocaleTimeString()
    })
  }
})

onMounted(() => {
  initialized.value = true
  loadPos()
  refreshAlex()
  refreshAlexAuto()
  // 首次出现提示气泡
  try {
    if (!localStorage.getItem('review-ai-orb-hint')) {
      hintVisible.value = true
      hintTimer = window.setTimeout(() => { hintVisible.value = false }, 6000)
      localStorage.setItem('review-ai-orb-hint', '1')
    }
  } catch { /* ignore */ }
  window.addEventListener('resize', () => {
    if (!dragging) pos.value = clampPos(pos.value)
  })
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', () => {})
  if (hintTimer) window.clearTimeout(hintTimer)
})
</script>

<template>
  <Teleport to="body">
    <!-- 悬浮球：仅在面板关闭时显示 -->
    <button
      v-if="!open"
      ref="orbEl"
      class="ai-orb"
      :style="{ left: `${pos.x}px`, top: `${pos.y}px` }"
      aria-label="打开评论洞察助手"
      title="评论洞察助手（双击复位位置）"
      @pointerdown="onOrbPointerDown"
      @pointermove="onOrbPointerMove"
      @pointerup="onOrbPointerUp"
      @dblclick="resetPos"
    >
      <span class="orb-halo"></span>
      <span class="orb-core">
        <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 3l1.9 4.8L18.7 9.7l-4.8 1.9L12 16.4l-1.9-4.8L5.3 9.7l4.8-1.9z" />
          <path d="M18.5 14.5l.9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9z" />
        </svg>
      </span>
      <span class="orb-ring"></span>
      <span class="orb-pulse"></span>
      <span class="orb-dot"></span>
      <transition name="hint-fade">
        <span v-if="hintVisible" class="orb-hint">问我任何关于报告的问题</span>
      </transition>
    </button>

    <!-- 对话面板 -->
    <section
      v-if="open"
      class="ai-panel"
      :class="{ 'drag-over': dragOver }"
      @dragover.prevent="dragOver = true"
      @dragleave="dragOver = false"
      @drop.prevent="onDrop"
    >
      <header class="panel-head">
        <div class="head-avatar">
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 3l1.9 4.8L18.7 9.7l-4.8 1.9L12 16.4l-1.9-4.8L5.3 9.7l4.8-1.9z" />
          </svg>
        </div>
        <div class="head-title">
          <b>评论洞察助手</b>
          <small>{{ hasJob ? 'Connect · 当前任务' : '等待任务' }}</small>
        </div>
        <div class="head-actions">
          <div class="reason-toggle" title="推理模式">
            <span :class="{ active: !reasoning }">快速</span>
            <button class="switch" :class="{ on: reasoning }" type="button" @click="reasoning = !reasoning"><i></i></button>
            <span :class="{ active: reasoning }">推理</span>
          </div>
          <button class="icon-btn" title="自动问答采集（运行期间禁用）" @click="startAlexAutoCollect" :disabled="startingAlexAuto || ['queued', 'running'].includes(alexAutoState?.status || '')">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
          </button>
          <button class="icon-btn" title="清空对话" @click="clearChat">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 7h16M9 7V5h6v2m-8 0l1 13h8l1-13" /></svg>
          </button>
          <button class="icon-btn" title="收起" @click="open = false">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M5 12h14" /></svg>
          </button>
        </div>
      </header>

      <!-- Alex 问答状态条 -->
      <div v-if="alex && alex.total > 0" class="alex-bar">
        <span>Rufus/Alex 问答 {{ alex.total }} 条</span>
        <select v-model="alexScope" class="scope-select">
          <option value="current">当前市场（全量）</option>
          <option value="custom">自定义筛选</option>
        </select>
        <button type="button" class="alex-analyze" :disabled="analyzingAlex" @click="analyzeAlexData()">{{ analyzingAlex ? '生成中' : '生成最终问答' }}</button>
        <button type="button" class="alex-clear" :disabled="['queued', 'running'].includes(alexAutoState?.status || '')" @click="clearAlexData">清空</button>
      </div>
      <div v-if="alexAutoProgressText" class="alex-auto-progress" :class="`is-${alexAutoState?.status || 'idle'}`">
        <span class="alex-auto-dot"></span>
        <span>{{ alexAutoProgressText }}</span>
        <button v-if="alexAutoState?.can_resume" type="button" class="alex-auto-resume" :disabled="startingAlexAuto" @click="resumeAlexAutoCollect">
          从 {{ alexAutoState.completed || 0 }}/{{ alexAutoState.total || 0 }} 继续
        </button>
      </div>
      <div v-if="alex?.exports?.length" class="alex-exports">
        <span>筛选报告历史</span>
        <a v-for="item in alex.exports" :key="item.export_id" :href="item.download" target="_blank" rel="noopener noreferrer">
          {{ item.criteria.join(' + ') }}（{{ item.matched_reviews }}条）
        </a>
      </div>

      <div ref="listEl" class="msg-list">
        <template v-if="!messages.length">
          <div class="welcome">
            <div class="welcome-orb">
              <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M12 3l1.9 4.8L18.7 9.7l-4.8 1.9L12 16.4l-1.9-4.8L5.3 9.7l4.8-1.9z" />
                <path d="M18.5 14.5l.9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9z" />
              </svg>
            </div>
            <p v-if="hasJob">我是评论洞察助手，已读取本次任务的完整分析结果。<br/>可以直接问我报告里的任何问题。</p>
            <p v-else>先运行一次评论分析，完成后我就能基于报告回答你关于痛点、卖点、竞品差异和 15 维维度的问题。</p>
          </div>
          <div v-if="hasJob" class="suggest">
            <button v-for="s in SUGGESTIONS" :key="s" type="button" :disabled="sending" @click="send(s)">{{ s }}</button>
          </div>
        </template>

        <div v-for="(m, i) in messages" :key="i" :class="['msg', m.role]">
          <div v-if="m.system" class="bubble system">{{ m.sysText }}</div>
          <template v-else>
            <div v-if="m.role === 'assistant'" class="msg-avatar">
              <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 4.8L18.7 9.7l-4.8 1.9L12 16.4l-1.9-4.8L5.3 9.7l4.8-1.9z" /></svg>
            </div>
            <div v-if="m.loading" class="bubble thinking">
              <i></i><i></i><i></i><span>正在分析报告…</span>
            </div>
            <div v-else :class="['bubble', { error: m.error }]" v-html="renderMarkdown(m.content)"></div>
          </template>
        </div>
      </div>

      <footer class="panel-foot">
        <div class="input-mode" role="group" aria-label="输入类型">
          <button type="button" :class="{ active: inputMode === 'chat' }" @click="inputMode = 'chat'; variantOverrideMode = false; pendingVariantOverride = null">正常聊天</button>
          <button type="button" :class="{ active: inputMode === 'material' }" @click="inputMode = 'material'; variantOverrideMode = false; pendingVariantOverride = null">导入问答</button>
          <button type="button" class="model-switch" @click="modelChoice = modelChoice === 'local_qwen' ? 'deepseek_v4_1_flash' : 'local_qwen'">{{ modelChoice === 'local_qwen' ? 'Qwen' : '4.1 Flash' }}</button>
          <span>{{ inputMode === 'chat' ? '基于当前任务数据回答' : '保存为待验证材料' }}</span>
        </div>
        <div class="foot-input-row">
          <textarea
            ref="inputEl"
            v-model="input"
            rows="1"
            :disabled="!hasJob || busy"
            :placeholder="!hasJob ? '完成分析后即可使用助手' : inputMode === 'chat' ? '询问当前任务的评论、型号、痛点或竞品数据' : '粘贴 Rufus/Alex 问答、聊天记录、Markdown 表格或调研材料'"
            @keydown.enter.exact.prevent="send()"
          ></textarea>
          <button class="send-btn" :disabled="!canSend" aria-label="发送" @click="send()">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2L11 13M22 2l-7 20-4-9-9-4z" /></svg>
          </button>
        </div>
      </footer>
    </section>
  </Teleport>
</template>

<style scoped>
.ai-orb {
  position: fixed;
  z-index: 2147483000;
  width: 64px;
  height: 64px;
  border-radius: 50%;
  border: 0;
  padding: 0;
  cursor: grab;
  background: transparent;
  touch-action: none;
  -webkit-user-select: none;
  user-select: none;
}
.ai-orb:active { cursor: grabbing; }
.orb-halo {
  position: absolute;
  inset: -7px;
  border-radius: 50%;
  background: conic-gradient(from 0deg, rgba(99, 102, 241, 0), rgba(99, 102, 241, 0.75), rgba(236, 72, 153, 0.75), rgba(99, 102, 241, 0));
  -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 3px), #000 calc(100% - 2px));
  mask: radial-gradient(farthest-side, transparent calc(100% - 3px), #000 calc(100% - 2px));
  animation: orb-spin 5s linear infinite;
  pointer-events: none;
}
.orb-core {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: #fff;
  border-radius: 50%;
  background:
    radial-gradient(circle at 30% 22%, rgba(219, 234, 254, 0.95), transparent 36%),
    radial-gradient(circle at 70% 78%, rgba(192, 132, 252, 0.55), transparent 42%),
    linear-gradient(135deg, #60a5fa 0%, #4f46e5 46%, #a855f7 100%);
  box-shadow:
    0 10px 30px rgba(79, 70, 229, 0.55),
    0 0 42px rgba(124, 58, 237, 0.38),
    0 2px 6px rgba(0, 0, 0, 0.4),
    inset 0 1.5px 0 rgba(255, 255, 255, 0.45),
    inset 0 -4px 10px rgba(30, 27, 75, 0.35);
  transition: transform 0.2s ease, box-shadow 0.2s ease;
}
.ai-orb:hover .orb-core {
  transform: scale(1.08);
  box-shadow:
    0 12px 38px rgba(79, 70, 229, 0.7),
    0 0 56px rgba(168, 85, 247, 0.5),
    0 2px 8px rgba(0, 0, 0, 0.45),
    inset 0 1.5px 0 rgba(255, 255, 255, 0.5),
    inset 0 -4px 10px rgba(30, 27, 75, 0.35);
}
.orb-ring {
  position: absolute;
  inset: -5px;
  border-radius: 50%;
  border: 1px solid rgba(165, 180, 252, 0.6);
  animation: orb-breathe 2.4s ease-in-out infinite;
  pointer-events: none;
}
.orb-pulse {
  position: absolute;
  inset: 0;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(129, 140, 248, 0.4), transparent 70%);
  animation: orb-pulse 2.8s ease-out infinite;
  pointer-events: none;
}
.orb-dot {
  position: absolute;
  right: 2px;
  top: 2px;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: #34d399;
  border: 2px solid #0f172a;
  box-shadow: 0 0 10px rgba(52, 211, 153, 0.9);
}
.orb-hint {
  position: absolute;
  right: calc(100% + 14px);
  top: 50%;
  transform: translateY(-50%);
  white-space: nowrap;
  background: rgba(15, 23, 42, 0.95);
  border: 1px solid rgba(129, 140, 248, 0.45);
  color: #e0e7ff;
  font-size: 12px;
  line-height: 1;
  padding: 9px 13px;
  border-radius: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  pointer-events: none;
}
.orb-hint::after {
  content: '';
  position: absolute;
  right: -5px;
  top: 50%;
  transform: translateY(-50%) rotate(45deg);
  width: 9px;
  height: 9px;
  background: rgba(15, 23, 42, 0.95);
  border-right: 1px solid rgba(129, 140, 248, 0.45);
  border-top: 1px solid rgba(129, 140, 248, 0.45);
}
.hint-fade-enter-active, .hint-fade-leave-active { transition: opacity 0.45s ease, transform 0.45s ease; }
.hint-fade-enter-from, .hint-fade-leave-to { opacity: 0; transform: translateY(-50%) translateX(8px); }
@keyframes orb-spin { to { transform: rotate(360deg); } }
@keyframes orb-pulse {
  0% { transform: scale(0.92); opacity: 0.65; }
  70% { transform: scale(1.7); opacity: 0; }
  100% { opacity: 0; }
}
@keyframes orb-breathe {
  0%, 100% { opacity: 0.45; transform: scale(0.98); }
  50% { opacity: 1; transform: scale(1.02); }
}

.ai-panel {
  position: fixed;
  right: 20px;
  bottom: 88px;
  z-index: 2147483000;
  width: min(400px, calc(100vw - 32px));
  max-height: min(72vh, 600px);
  display: flex;
  flex-direction: column;
  border-radius: 20px;
  background: rgba(13, 20, 36, 0.94);
  border: 1px solid rgba(148, 163, 184, 0.24);
  box-shadow: 0 28px 80px rgba(0, 0, 0, 0.5), 0 0 0 1px rgba(99, 102, 241, 0.08);
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  overflow: hidden;
  color: #e2e8f0;
  font-size: 13.5px;
  line-height: 1.65;
}
.panel-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 13px 15px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.16);
  background: linear-gradient(180deg, rgba(30, 41, 59, 0.55), rgba(15, 23, 42, 0.35));
}
.head-avatar {
  width: 30px;
  height: 30px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(135deg, #3b82f6, #7c3aed);
  box-shadow: 0 3px 10px rgba(99, 102, 241, 0.4);
}
.head-title { flex: 1; min-width: 0; }
.head-title b { display: block; font-size: 14px; color: #f8fafc; }
.head-title small { display: block; font-size: 10px; color: #7dd3fc; margin-top: 1px; }
.head-actions { display: flex; align-items: center; gap: 6px; }
.reason-toggle {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-right: 6px;
  padding: 3px 7px;
  border-radius: 99px;
  background: rgba(2, 6, 23, 0.4);
  border: 1px solid rgba(148, 163, 184, 0.16);
}
.reason-toggle span { font-size: 10.5px; color: #64748b; line-height: 1; }
.reason-toggle span.active { color: #93c5fd; font-weight: 700; }
.model-toggle { display: flex; align-items: center; gap: 4px; background: rgba(30,41,59,0.6); border-radius: 99px; padding: 2px 4px; }
.model-toggle span { font-size: 10.5px; color: #64748b; line-height: 1; cursor: pointer; padding: 2px 6px; border-radius: 99px; transition: all 0.15s; }
.model-toggle span.active { color: #fff; background: linear-gradient(135deg,#06b6d4,#0891b2); font-weight: 700; }
.switch {
  width: 30px;
  height: 17px;
  border-radius: 99px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  background: rgba(30, 41, 59, 0.8);
  position: relative;
  cursor: pointer;
  padding: 0;
  transition: background 0.2s ease, border-color 0.2s ease;
}
.switch i {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 11px;
  height: 11px;
  border-radius: 50%;
  background: #94a3b8;
  transition: left 0.2s ease, background 0.2s ease;
}
.switch.on {
  background: linear-gradient(135deg, #3b82f6, #7c3aed);
  border-color: transparent;
}
.switch.on i {
  left: 15px;
  background: #fff;
  box-shadow: 0 0 6px rgba(255, 255, 255, 0.6);
}
.icon-btn {
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: rgba(148, 163, 184, 0.12);
  color: #94a3b8;
  cursor: pointer;
}
.icon-btn:hover { background: rgba(148, 163, 184, 0.22); color: #e2e8f0; }

.msg-list {
  flex: 1;
  min-height: 180px;
  overflow-y: auto;
  padding: 15px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  scrollbar-width: thin;
  scrollbar-color: rgba(139, 92, 246, 0.45) transparent;
}
.msg-list::-webkit-scrollbar { width: 6px; }
.msg-list::-webkit-scrollbar-track { background: transparent; }
.msg-list::-webkit-scrollbar-thumb {
  background: linear-gradient(180deg, rgba(96, 165, 250, 0.55), rgba(139, 92, 246, 0.55));
  border-radius: 3px;
}
.msg-list::-webkit-scrollbar-thumb:hover { background: linear-gradient(180deg, rgba(96, 165, 250, 0.75), rgba(139, 92, 246, 0.75)); }

.welcome { text-align: center; padding: 18px 6px 4px; }
.welcome-orb {
  width: 46px;
  height: 46px;
  margin: 0 auto 12px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #fff;
  background: radial-gradient(circle at 30% 24%, rgba(147, 197, 253, 0.85), transparent 40%), linear-gradient(135deg, #3b82f6, #7c3aed);
  box-shadow: 0 8px 22px rgba(99, 102, 241, 0.45);
}
.welcome p { margin: 0; color: #94a3b8; font-size: 12.5px; line-height: 1.7; }
.suggest { display: flex; flex-wrap: wrap; gap: 8px; padding: 4px 2px; }
.suggest button {
  border: 1px solid rgba(96, 165, 250, 0.35);
  background: rgba(30, 58, 138, 0.25);
  color: #bfdbfe;
  border-radius: 99px;
  padding: 7px 12px;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}
.suggest button:hover { background: rgba(37, 99, 235, 0.35); color: #dbeafe; }
.suggest button:disabled { opacity: 0.5; cursor: not-allowed; }

.msg { display: flex; gap: 8px; align-items: flex-start; }
.msg.user { justify-content: flex-end; }
.msg-avatar {
  flex: 0 0 auto;
  width: 24px;
  height: 24px;
  margin-top: 2px;
  border-radius: 6px;
  display: grid;
  place-items: center;
  color: #c7d2fe;
  background: linear-gradient(135deg, rgba(59, 130, 246, 0.4), rgba(124, 58, 237, 0.4));
}
.bubble {
  max-width: 86%;
  border-radius: 14px;
  padding: 10px 13px;
  background: rgba(30, 41, 59, 0.85);
  border: 1px solid rgba(148, 163, 184, 0.14);
  color: #e2e8f0;
  overflow-wrap: break-word;
}
.msg.user .bubble {
  background: linear-gradient(135deg, rgba(37, 99, 235, 0.85), rgba(124, 58, 237, 0.85));
  border-color: transparent;
  color: #fff;
  border-bottom-right-radius: 4px;
}
.msg:not(.user) .bubble { border-bottom-left-radius: 4px; }
.bubble.error { border-color: rgba(248, 113, 113, 0.5); color: #fecaca; }

.bubble :deep(p) { margin: 0 0 8px; }
.bubble :deep(p:last-child) { margin-bottom: 0; }
.bubble :deep(b) { color: #93c5fd; font-weight: 700; }
.bubble :deep(a) { color: #93c5fd; font-weight: 700; text-decoration: underline; text-underline-offset: 3px; }
.bubble :deep(a:hover) { color: #dbeafe; }
.msg.user .bubble :deep(b) { color: #fff; }
.bubble :deep(code) {
  background: rgba(2, 6, 23, 0.55);
  border-radius: 5px;
  padding: 1px 5px;
  font-size: 12px;
  font-family: Consolas, Monaco, monospace;
  color: #a5b4fc;
}
.bubble :deep(.h1), .bubble :deep(.h2) {
  font-size: 14.5px;
  font-weight: 700;
  color: #f8fafc;
  margin: 8px 0 6px;
}
.bubble :deep(.h3) { font-size: 13.5px; font-weight: 700; color: #f1f5f9; margin: 6px 0 4px; }
.bubble :deep(.tbl) {
  overflow-x: auto;
  margin: 8px 0;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 9px;
}
.bubble :deep(table) { border-collapse: collapse; width: 100%; font-size: 12px; }
.bubble :deep(th) {
  background: rgba(37, 99, 235, 0.22);
  color: #bfdbfe;
  text-align: left;
  padding: 6px 9px;
  font-weight: 700;
}
.bubble :deep(td) {
  padding: 6px 9px;
  border-top: 1px solid rgba(148, 163, 184, 0.14);
  color: #cbd5e1;
}

.thinking {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #94a3b8;
}
.thinking i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #93c5fd;
  animation: think-bounce 1.2s infinite ease-in-out;
}
.thinking i:nth-child(2) { animation-delay: 0.15s; }
.thinking i:nth-child(3) { animation-delay: 0.3s; }
.thinking span { font-size: 12px; margin-left: 4px; }
@keyframes think-bounce {
  0%, 60%, 100% { transform: translateY(0); opacity: 0.5; }
  30% { transform: translateY(-4px); opacity: 1; }
}

.ai-panel.drag-over { border-color: rgba(96, 165, 250, 0.85); box-shadow: 0 28px 80px rgba(0, 0, 0, 0.5), 0 0 0 2px rgba(96, 165, 250, 0.45); }
.alex-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 15px;
  background: rgba(15, 23, 42, 0.55);
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
  color: #a5b4fc;
  font-size: 11.5px;
  flex-wrap: wrap;
}
.alex-bar svg { flex: 0 0 auto; }
.alex-bar > span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.scope-select {
  padding: 3px 8px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.8);
  color: #cbd5e1;
  font-size: 11px;
  cursor: pointer;
}
.custom-hint {
  font-size: 10.5px;
  color: #93c5fd;
  flex: 0 0 auto;
}
.alex-analyze {
  padding: 3px 10px;
  border: none;
  border-radius: 6px;
  background: rgba(96, 165, 250, 0.85);
  color: #fff;
  font-size: 11px;
  cursor: pointer;
}
.alex-analyze:disabled { opacity: 0.5; cursor: not-allowed; }
.alex-clear {
  padding: 3px 10px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 6px;
  background: transparent;
  color: #94a3b8;
  font-size: 11px;
  cursor: pointer;
}
.alex-clear:disabled { opacity: 0.4; cursor: not-allowed; }
.alex-exports {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 15px 7px;
  overflow-x: scroll;
  overflow-y: hidden;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(15, 23, 42, 0.38);
  font-size: 10.5px;
}
.alex-exports::-webkit-scrollbar { height: 4px; }
.alex-exports::-webkit-scrollbar-track { background: rgba(59,130,246,0.15); }
.alex-exports::-webkit-scrollbar-thumb { background: #3b82f6; border-radius: 2px; }
.alex-exports span { color: #94a3b8; white-space: nowrap; }
.alex-exports a { color: #93c5fd; white-space: nowrap; text-decoration: none; }
.alex-exports a:hover { color: #dbeafe; text-decoration: underline; }
.alex-exports::-webkit-scrollbar {
  height: 4px;
}
.alex-exports::-webkit-scrollbar-track {
  background: rgba(59, 130, 246, 0.1);
  border-radius: 2px;
}
.alex-exports::-webkit-scrollbar-thumb {
  background: #3b82f6;
  border-radius: 2px;
}
.custom-filter-input {
  max-width: 180px;
  border: 1px solid rgba(129,140,248,0.35);
  border-radius: 6px;
  background: #111a31;
  color: #dbeafe;
  padding: 3px 5px;
  font-size: 10px;
}
.scope-select {
  max-width: 120px;
  border: 1px solid rgba(129, 140, 248, 0.35);
  border-radius: 6px;
  background: #111a31;
  color: #dbeafe;
  padding: 3px 5px;
  font-size: 10px;
}
.alex-clear {
  flex: 0 0 auto;
  border: 0;
  background: rgba(248, 113, 113, 0.16);
  color: #fca5a5;
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 10px;
  cursor: pointer;
}
.alex-analyze {
  border: 1px solid rgba(96, 165, 250, 0.45); border-radius: 6px; padding: 3px 8px;
  background: rgba(37, 99, 235, 0.22); color: #bfdbfe; cursor: pointer; white-space: nowrap;
}
.alex-analyze:disabled { opacity: .55; cursor: wait; }
.alex-clear:hover { background: rgba(248, 113, 113, 0.3); }
.alex-clear:disabled { opacity: .45; cursor: not-allowed; }
.alex-auto-progress {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border-bottom: 1px solid rgba(96, 165, 250, .16);
  background: rgba(30, 64, 175, .12);
  color: #bfdbfe;
  font-size: 10px;
  line-height: 1.45;
}

.alex-auto-dot {
  width: 7px;
  height: 7px;
  flex: 0 0 7px;
  border-radius: 50%;
  background: #60a5fa;
  box-shadow: 0 0 0 4px rgba(96, 165, 250, .12);
}
.alex-auto-progress.is-running .alex-auto-dot,
.alex-auto-progress.is-queued .alex-auto-dot { animation: alex-auto-pulse 1.4s ease-in-out infinite; }
.alex-auto-progress.is-completed { color: #a7f3d0; background: rgba(5, 150, 105, .1); }
.alex-auto-progress.is-completed .alex-auto-dot { background: #34d399; box-shadow: 0 0 0 4px rgba(52, 211, 153, .12); }
.alex-auto-progress.is-failed,
.alex-auto-progress.is-blocked,
.alex-auto-progress.is-paused { color: #fecaca; background: rgba(185, 28, 28, .1); }
.alex-auto-progress.is-failed .alex-auto-dot,
.alex-auto-progress.is-blocked .alex-auto-dot,
.alex-auto-progress.is-paused .alex-auto-dot { background: #f87171; box-shadow: 0 0 0 4px rgba(248, 113, 113, .12); }
.alex-auto-resume {
  margin-left: auto;
  border: 1px solid rgba(96, 165, 250, .4);
  border-radius: 6px;
  padding: 3px 8px;
  background: rgba(37, 99, 235, .2);
  color: #dbeafe;
  cursor: pointer;
  white-space: nowrap;
}
.alex-auto-resume:disabled { opacity: .5; cursor: wait; }
@keyframes alex-auto-pulse { 50% { opacity: .35; transform: scale(.8); } }
.bubble.system {
  margin: 0 auto;
  max-width: 94%;
  text-align: center;
  background: rgba(30, 58, 138, 0.28);
  border: 1px solid rgba(96, 165, 250, 0.3);
  color: #93c5fd;
  font-size: 12px;
  padding: 8px 12px;
  border-radius: 10px;
  border-bottom-left-radius: 10px;
}
.panel-foot {
  border-top: 1px solid rgba(148, 163, 184, 0.16);
  background: rgba(2, 6, 23, 0.35);
}
.input-mode {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 10px 13px 3px;
  flex-wrap: wrap;
}
.divider { width: 1px; height: 16px; background: rgba(148,163,184,.25); margin: 0 4px; }
.model-switch { border: 1px solid rgba(100,116,139,.42); border-radius: 999px; background: rgba(15,23,42,.72); color: #93c5fd; padding: 5px 10px; font-size: 10px; cursor: pointer; font-weight: 600; }
.input-mode button {
  border: 1px solid rgba(100, 116, 139, 0.42);
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.72);
  color: #94a3b8;
  padding: 5px 10px;
  font-size: 10px;
  cursor: pointer;
}
.input-mode button:hover { color: #cbd5e1; border-color: rgba(129, 140, 248, 0.55); }
.input-mode button.active {
  color: #fff;
  border-color: #818cf8;
  background: linear-gradient(135deg, rgba(59, 130, 246, 0.38), rgba(124, 58, 237, 0.42));
  box-shadow: 0 0 0 1px rgba(129, 140, 248, 0.08), 0 4px 12px rgba(30, 64, 175, 0.18);
}
.input-mode span {
  min-width: 0;
  color: #64748b;
  font-size: 10px;
  text-align: right;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.foot-input-row {
  display: flex;
  gap: 8px;
  align-items: flex-end;
  padding: 7px 13px 12px;
}
.panel-foot textarea {
  flex: 1;
  min-width: 0;
  border: 1px solid rgba(148, 163, 184, 0.28);
  box-sizing: border-box;
  height: 44px;
  border-radius: 14px;
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.82), rgba(2, 6, 23, 0.74));
  color: #f8fafc;
  padding: 10px 13px;
  font-size: 13px;
  outline: none;
  transition: border-color 0.15s, box-shadow 0.15s, background 0.15s;
  resize: none;
  min-height: 44px;
  max-height: 132px;
  overflow-y: hidden;
  line-height: 19px;
  font-family: inherit;
}
.panel-foot textarea:focus {
  border-color: rgba(129, 140, 248, 0.72);
  background: rgba(2, 6, 23, 0.9);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.12);
}
.panel-foot textarea { scrollbar-width: thin; scrollbar-color: rgba(129, 140, 248, 0.7) transparent; }
.panel-foot textarea::-webkit-scrollbar { width: 6px; }
.panel-foot textarea::-webkit-scrollbar-track { background: transparent; margin: 8px 0; }
.panel-foot textarea::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: linear-gradient(180deg, rgba(96, 165, 250, 0.78), rgba(139, 92, 246, 0.78));
}
.panel-foot textarea::-webkit-scrollbar-thumb:hover { background: #818cf8; }
.panel-foot textarea::placeholder { color: #64748b; }
.panel-foot textarea:disabled { opacity: 0.55; }
.send-btn {
  flex: 0 0 auto;
  width: 40px;
  height: 40px;
  border: 0;
  border-radius: 12px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(135deg, #3b82f6, #7c3aed);
  box-shadow: 0 4px 14px rgba(99, 102, 241, 0.4);
  cursor: pointer;
  transition: transform 0.12s;
}
.send-btn:hover:not(:disabled) { transform: translateY(-1px); }
.send-btn:disabled { opacity: 0.4; cursor: not-allowed; box-shadow: none; }

@media (max-width: 480px) {
  .ai-panel {
    right: 12px;
    bottom: 76px;
    width: calc(100vw - 24px);
    max-height: min(76vh, 600px);
  }
}
</style>
