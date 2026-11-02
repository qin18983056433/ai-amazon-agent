<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { deleteReviewJob, downloadReviewFile, listReviewJobs, type ReviewJobHistoryItem } from '../api/reviewIntelligenceJobs'

const jobs = ref<ReviewJobHistoryItem[]>([])
const loading = ref(false)
const error = ref('')
const keyword = ref('')
const statusFilter = ref('')
const pendingDelete = ref('')
const page = ref(1)
const pageSize = 20
const previewJob = ref<ReviewJobHistoryItem | null>(null)
const deleting = ref('')

const statusOptions = [
  { value: '', label: '全部状态' },
  { value: 'completed', label: '已完成' },
  { value: 'completed_partial', label: '部分完成' },
  { value: 'failed', label: '失败' },
  { value: 'paused', label: '已暂停' },
  { value: 'abandoned', label: '已放弃' },
  { value: 'cancelled', label: '已取消' },
  { value: 'running', label: '运行中' },
  { value: 'queued', label: '排队中' },
]

const statusText: Record<string, string> = {
  completed: '已完成',
  completed_partial: '部分完成',
  failed: '失败',
  paused: '已暂停',
  abandoned: '已放弃',
  cancelled: '已取消',
  running: '运行中',
  queued: '排队中',
  dispatching_agent: '调度中',
  waiting_codex: '等待接管',
}

const filtered = computed(() => {
  const term = keyword.value.trim().toLowerCase()
  return jobs.value.filter(item => {
    if (statusFilter.value && item.status !== statusFilter.value) return false
    if (!term) return true
    return [item.product_asin, item.job_id, item.message]
      .some(value => String(value || '').toLowerCase().includes(term))
  })
})

const pagedJobs = computed(() => {
  const start = (page.value - 1) * pageSize
  return filtered.value.slice(start, start + pageSize)
})

const totalPages = computed(() => Math.max(1, Math.ceil(filtered.value.length / pageSize)))

const embedUrl = computed(() => {
  if (!previewJob.value) return ''
  const base = `${window.location.origin}/workspace/review-insights/operations`
  return `${base}?job=${encodeURIComponent(previewJob.value.job_id)}&embed=1`
})

watch([keyword, statusFilter], () => { page.value = 1 })
watch(totalPages, value => { if (page.value > value) page.value = value })

async function load() {
  loading.value = true
  error.value = ''
  try {
    jobs.value = await listReviewJobs(200)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '历史记录加载失败'
  } finally {
    loading.value = false
  }
}

function formatTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 16).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function modeText(mode?: string): string {
  return mode === 'market' ? '细分市场' : '人工 ASIN'
}

function openReport(job: ReviewJobHistoryItem) {
  previewJob.value = job
}

function closePreview() {
  previewJob.value = null
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && previewJob.value) closePreview()
}

async function download(job: ReviewJobHistoryItem) {
  const path = job.downloads?.report_xlsx
  if (!path) return
  try {
    await downloadReviewFile(path)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '下载失败'
  }
}

async function confirmDelete(job: ReviewJobHistoryItem) {
  deleting.value = job.job_id
  error.value = ''
  try {
    await deleteReviewJob(job.job_id)
    jobs.value = jobs.value.filter(item => item.job_id !== job.job_id)
    Object.keys(localStorage)
      .filter(key => key.startsWith('review-intelligence:last-job-id:'))
      .forEach(key => { if (localStorage.getItem(key) === job.job_id) localStorage.removeItem(key) })
    pendingDelete.value = ''
  } catch (err) {
    const message = err instanceof Error ? err.message : '删除失败'
    error.value = message
    window.alert(`删除失败：${message}`)
  } finally {
    deleting.value = ''
  }
}

onMounted(() => {
  load()
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <main class="research-workspace review-workspace">
    <div class="research-container">
      <div class="research-topline">
        <RouterLink class="research-back" to="/workspace/review-insights">← 返回评论分析</RouterLink>
        <span class="research-badge">History</span>
      </div>

      <section class="research-hero hub-hero history-hero">
        <div>
          <p class="eyebrow">Analysis Archive</p>
          <h1>历史分析记录</h1>
          <p>这里保存所有评论分析任务，可以随时打开过往报告、下载报表，或删除不再需要的记录。</p>
        </div>
        <button class="ghost-btn" :disabled="loading" @click="load">{{ loading ? '刷新中…' : '刷新列表' }}</button>
      </section>

      <section class="history-panel">
        <div class="history-toolbar">
          <input v-model="keyword" class="search-input" type="search" placeholder="搜索 ASIN / 任务编号 / 状态说明" />
          <select v-model="statusFilter" class="status-select">
            <option v-for="item in statusOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
          <span class="history-count">共 {{ filtered.length }} 条</span>
        </div>

        <p v-if="error" class="history-error">{{ error }}</p>

        <div v-if="loading && !jobs.length" class="history-empty">
          <strong>正在加载…</strong>
          <p>请稍候。</p>
        </div>

        <div v-else-if="!filtered.length" class="history-empty">
          <strong>暂无记录</strong>
          <p>完成一次评论分析后，结果会自动出现在这里。</p>
        </div>

        <div v-else class="history-table-wrap">
          <table class="history-table">
            <thead>
              <tr>
                <th>时间</th>
                <th>用户</th>
                <th>产品 ASIN</th>
                <th>模式</th>
                <th>状态</th>
                <th>评论数</th>
                <th class="actions-col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="job in pagedJobs" :key="job.job_id">
                <td class="time-cell">
                  <div>{{ formatTime(job.updated_at || job.created_at) }}</div>
                  <small>{{ job.job_id.slice(0, 8) }}</small>
                </td>
                <td>{{ job.owner_name || '-' }}</td>
                <td><span class="asin-pill">{{ job.product_asin || '—' }}</span></td>
                <td>{{ modeText(job.market_analysis_mode) }}</td>
                <td><span class="status-chip" :class="job.status">{{ statusText[job.status] || job.status || '—' }}</span></td>
                <td>{{ job.review_count || 0 }}</td>
                <td class="actions">
                  <button class="link-btn" @click="openReport(job)">查看</button>
                  <button v-if="job.downloads?.report_xlsx" class="link-btn" @click="download(job)">下载</button>
                  <template v-if="pendingDelete === job.job_id">
                    <button class="link-btn danger" :disabled="deleting === job.job_id" @click="confirmDelete(job)">
                      {{ deleting === job.job_id ? '删除中…' : '确认删除' }}
                    </button>
                    <button class="link-btn" @click="pendingDelete = ''">取消</button>
                  </template>
                  <button
                    v-else
                    class="link-btn danger"
                    :disabled="!job.can_delete"
                    :title="job.can_delete ? '删除这条历史记录' : '任务运行中，请先取消或放弃'"
                    @click="pendingDelete = job.job_id"
                  >删除</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="totalPages > 1" class="history-pager">
          <button class="pager-btn" :disabled="page <= 1" @click="page -= 1">上一页</button>
          <span>第 {{ page }} / {{ totalPages }} 页 · 每页 {{ pageSize }} 条</span>
          <button class="pager-btn" :disabled="page >= totalPages" @click="page += 1">下一页</button>
        </div>
      </section>
    </div>

    <Teleport to="body">
      <div v-if="previewJob" class="preview-mask" @click.self="closePreview">
        <div class="preview-dialog" role="dialog" aria-modal="true">
          <div class="preview-head">
            <div>
              <strong>{{ previewJob.product_asin || '评论分析' }}</strong>
              <small>{{ formatTime(previewJob.updated_at || previewJob.created_at) }} · {{ previewJob.job_id.slice(0, 8) }}</small>
              <p class="preview-hint">可直接在弹窗内生成问答集、运行 Rufus/Alex 自动问答并下载报告。</p>
            </div>
            <div class="preview-actions">
              <button class="preview-close" aria-label="关闭" @click="closePreview">×</button>
            </div>
          </div>
          <iframe class="preview-frame" :src="embedUrl" title="评论分析结果" />
        </div>
      </div>
    </Teleport>
  </main>
</template>

<style scoped>
@import '../styles/market-research.css';
.review-workspace { --page-accent: #10b981; --page-accent-rgb: 16,185,129; }
.history-hero { min-height: 210px; align-items: center; }
.ghost-btn { align-self: flex-start; border: 1px solid rgba(148,163,184,.28); border-radius: 999px; padding: 10px 16px; color: #e2e8f0; background: rgba(15,23,42,.6); font-weight: 700; cursor: pointer; }
.ghost-btn:disabled { opacity: .55; cursor: default; }
.history-panel { margin-top: 18px; border: 1px solid rgba(148,163,184,.16); border-radius: 22px; padding: 20px; background: rgba(2,6,23,.42); }
.history-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.search-input, .status-select { border: 1px solid rgba(148,163,184,.22); border-radius: 12px; padding: 10px 12px; color: #e2e8f0; background: rgba(15,23,42,.72); outline: none; }
.search-input { flex: 1 1 260px; }
.status-select { flex: 0 0 150px; }
.history-count { margin-left: auto; color: #94a3b8; font-size: 12px; }
.history-error { margin: 14px 0 0; color: #fca5a5; }
.history-empty { padding: 48px 12px; text-align: center; color: #94a3b8; }
.history-empty strong { display: block; margin-bottom: 6px; color: #e2e8f0; font-size: 16px; }
.history-table-wrap { margin-top: 16px; overflow-x: auto; }
.history-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.history-table th { padding: 10px 12px; color: #94a3b8; font-weight: 700; text-align: left; white-space: nowrap; border-bottom: 1px solid rgba(148,163,184,.18); }
.history-table td { padding: 12px; color: #e2e8f0; border-bottom: 1px solid rgba(148,163,184,.1); vertical-align: middle; }
.history-table tr:hover td { background: rgba(148,163,184,.05); }
.time-cell small { color: #64748b; }
.asin-pill { border-radius: 999px; padding: 4px 9px; color: #a5f3fc; background: rgba(8,145,178,.14); font-size: 12px; }
.status-chip { border-radius: 999px; padding: 4px 9px; font-size: 12px; background: rgba(148,163,184,.16); color: #e2e8f0; }
.status-chip.completed { background: rgba(16,185,129,.16); color: #6ee7b7; }
.status-chip.completed_partial { background: rgba(234,179,8,.16); color: #fde68a; }
.status-chip.failed, .status-chip.abandoned { background: rgba(239,68,68,.16); color: #fca5a5; }
.status-chip.running, .status-chip.queued, .status-chip.dispatching_agent, .status-chip.waiting_codex { background: rgba(59,130,246,.16); color: #93c5fd; }
.status-chip.paused { background: rgba(249,115,22,.16); color: #fdba74; }
.actions-col { width: 220px; }
.actions { display: flex; flex-wrap: wrap; gap: 10px; }
.link-btn { border: 0; padding: 0; color: #67e8f9; background: none; font: inherit; font-weight: 700; cursor: pointer; }
.link-btn.danger { color: #fca5a5; }
.link-btn:disabled { color: #64748b; cursor: not-allowed; }
.history-pager { display: flex; align-items: center; justify-content: flex-end; gap: 12px; margin-top: 16px; color: #94a3b8; font-size: 12px; }
.pager-btn { border: 1px solid rgba(148,163,184,.24); border-radius: 10px; padding: 7px 12px; color: #e2e8f0; background: rgba(15,23,42,.7); font: inherit; cursor: pointer; }
.pager-btn:disabled { opacity: .45; cursor: not-allowed; }
.preview-mask { position: fixed; inset: 0; z-index: 80; display: grid; place-items: center; padding: 24px; background: rgba(2,6,23,.78); backdrop-filter: blur(4px); }
.preview-dialog { display: flex; width: min(1280px, 96vw); height: min(880px, 92vh); flex-direction: column; overflow: hidden; border: 1px solid rgba(148,163,184,.22); border-radius: 18px; background: #020617; box-shadow: 0 30px 80px rgba(0,0,0,.55); }
.preview-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 14px 18px; border-bottom: 1px solid rgba(148,163,184,.16); }
.preview-head strong { display: block; color: #e2e8f0; }
.preview-head small { color: #94a3b8; }
.preview-actions { display: flex; align-items: center; gap: 14px; }
.preview-hint { margin: 6px 0 0; color: #64748b; font-size: 12px; }
.preview-close { border: 0; color: #cbd5e1; background: none; font-size: 26px; line-height: 1; cursor: pointer; }
.preview-frame { flex: 1; width: 100%; border: 0; background: #020617; }
@media (max-width: 760px) { .preview-mask { padding: 0; } .preview-dialog { width: 100vw; height: 100vh; border-radius: 0; } }
@media (max-width: 760px) {
  .history-panel { padding: 14px; }
  .history-table th:nth-child(3), .history-table td:nth-child(3) { display: none; }
}
</style>
