<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { fetchMe, getToken, type CurrentUser } from '../api/auth'

interface ReportItem {
  id: number
  report_type: string
  period_start: string
  period_end: string
  title: string
  file_size: number
  marketplaces: string
  created_at: string
}

const API_BASE = import.meta.env.VITE_API_BASE || '/api/v1'

const activeTab = ref<'daily' | 'biweekly'>('daily')
const persons = ref<string[]>([])
const selectedPerson = ref('')
const reports = ref<ReportItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const loading = ref(false)
const previewReport = ref<ReportItem | null>(null)
const previewContent = ref('')
const previewLoading = ref(false)
const error = ref('')
const currentUser = ref<CurrentUser | null>(null)

const tabLabel = computed(() => ({ daily: '日报', biweekly: '半月报' }))
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const showPersonFilter = computed(() => activeTab.value === 'daily' && Boolean(currentUser.value?.is_superuser))
const previewTitle = computed(() => {
  const base = previewReport.value?.title || ''
  if (selectedPerson.value) {
    return `${base} - ${selectedPerson.value}`
  }
  return base
})
const filteredReports = computed(() => {
  if (!selectedPerson.value || !currentUser.value?.is_superuser) return reports.value
  return reports.value.filter((r) => r.title.includes(selectedPerson.value))
})

function authHeaders(): HeadersInit {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  return { Authorization: `Bearer ${token}` }
}

async function fetchPersons() {
  try {
    const res = await fetch(`${API_BASE}/reports/persons`, { headers: authHeaders() })
    if (!res.ok) return
    const data = await res.json()
    persons.value = data.persons || []
    if (!currentUser.value?.is_superuser && persons.value.length === 1) selectedPerson.value = persons.value[0]
  } catch (e) {
    console.error('Failed to fetch persons:', e)
  }
}

async function fetchReports() {
  loading.value = true
  error.value = ''
  try {
    const params = new URLSearchParams({
      report_type: activeTab.value,
      page: String(page.value),
      page_size: String(pageSize),
    })
    const res = await fetch(`${API_BASE}/reports?${params.toString()}`, {
      headers: authHeaders(),
    })
    if (!res.ok) throw new Error('加载报告失败')
    const data = await res.json()
    reports.value = data.items || []
    total.value = data.total || 0
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载报告失败'
    reports.value = []
  } finally {
    loading.value = false
  }
}

async function downloadReport(id: number) {
  let url = `${API_BASE}/reports/${id}/download`
  if (selectedPerson.value) {
    url = `${API_BASE}/reports/${id}/preview?person=${encodeURIComponent(selectedPerson.value)}`
  }
  const res = await fetch(url, { headers: authHeaders() })
  if (!res.ok) return
  const blob = await res.blob()
  const urlObj = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = urlObj
  const disposition = res.headers.get('Content-Disposition') || ''
  const match = disposition.match(/filename="?(.+?)"?$/)
  a.download = match ? match[1] : `report_${id}.md`
  a.click()
  URL.revokeObjectURL(urlObj)
}

async function previewReportContent(id: number) {
  previewLoading.value = true
  previewReport.value = reports.value.find((r) => r.id === id) || null
  try {
    let url = `${API_BASE}/reports/${id}/download`
    if (selectedPerson.value) {
      url = `${API_BASE}/reports/${id}/preview?person=${encodeURIComponent(selectedPerson.value)}`
    }
    const res = await fetch(url, { headers: authHeaders() })
    previewContent.value = await res.text()
  } catch {
    previewContent.value = '加载失败'
  } finally {
    previewLoading.value = false
  }
}

function closePreview() {
  previewReport.value = null
  previewContent.value = ''
}

function switchTab(tab: 'daily' | 'biweekly') {
  activeTab.value = tab
  selectedPerson.value = currentUser.value?.is_superuser ? '' : (currentUser.value?.report_person_name || '')
  page.value = 1
  void fetchReports()
}

onMounted(async () => {
  currentUser.value = await fetchMe().catch(() => null)
  await fetchPersons()
  await fetchReports()
})
</script>

<template>
  <main class="report-shell">
    <section class="hero reveal-card">
      <div>
        <p class="eyebrow">Report Center</p>
        <h1>报告中心</h1>
        <p>查看和下载日报与半月报。日报每日生成，半月报按月 1 日和 16 日生成。</p>
        <p v-if="!currentUser?.is_superuser && selectedPerson" class="scope-note">当前账号仅可查看「{{ selectedPerson }}」对应的报告内容。</p>
      </div>
      <div class="hero-stats">
        <div><b>日报</b><span>每日营业数据</span></div>
        <div><b>半月报</b><span>1 日 / 16 日生成</span></div>
        <div>
          <b>{{ selectedPerson ? filteredReports.length : total }}</b>
          <span>{{ selectedPerson ? '匹配 ' + filteredReports.length + ' 份' : '共 ' + total + ' 份报告' }}</span>
        </div>
      </div>
    </section>

    <section class="tab-bar">
      <button
        v-for="tab in ['daily', 'biweekly']"
        :key="tab"
        :class="['tab-btn', { active: activeTab === tab }]"
        @click="switchTab(tab as 'daily' | 'biweekly')"
      >
        {{ tabLabel[tab as keyof typeof tabLabel] }}
      </button>
    </section>

    <section v-if="showPersonFilter" class="filter-bar">
      <select v-model="selectedPerson" @change="selectedPerson ? void 0 : fetchReports()">
        <option value="">全部负责人（显示所有报告）</option>
        <option v-for="p in persons" :key="p" :value="p">{{ p }}</option>
      </select>
      <span v-if="selectedPerson" class="filter-hint">🔍 预览/下载将按「{{ selectedPerson }}」过滤</span>
    </section>

    <section class="report-list reveal-card">
      <div v-if="loading" class="loading">正在加载报告…</div>
      <div v-else-if="error" class="empty error">{{ error }}</div>
      <div v-else-if="!reports.length" class="empty">暂无报告记录</div>
      <article v-for="report in filteredReports" :key="report.id" class="report-item">
        <div class="report-info">
          <span class="report-type-badge" :class="report.report_type">{{ tabLabel[report.report_type as keyof typeof tabLabel] }}</span>
          <h3>{{ report.title }}</h3>
          <p class="report-meta">{{ report.period_start }} ~ {{ report.period_end }} · {{ report.marketplaces || '全站点' }} · {{ (report.file_size / 1024).toFixed(1) }} KB</p>
        </div>
        <div class="report-actions">
          <button class="ghost-btn" @click="previewReportContent(report.id)">预览</button>
          <button class="primary-btn" @click="downloadReport(report.id)">下载</button>
        </div>
      </article>
    </section>

    <section v-if="totalPages > 1" class="pagination">
      <button :disabled="page <= 1" @click="page--; void fetchReports()">上一页</button>
      <span>第 {{ page }} / {{ totalPages }} 页</span>
      <button :disabled="page >= totalPages" @click="page++; void fetchReports()">下一页</button>
    </section>

    <div v-if="previewReport" class="modal-overlay" @click.self="closePreview">
      <div class="modal-content">
        <div class="modal-header">
          <h2>{{ previewTitle }}</h2>
          <button class="close-btn" @click="closePreview">✕</button>
        </div>
        <div class="modal-body">
          <pre v-if="!previewLoading" class="report-content">{{ previewContent }}</pre>
          <div v-else class="loading">加载中…</div>
        </div>
        <div class="modal-footer">
          <button class="primary-btn" @click="downloadReport(previewReport.id)">下载 .md 文件</button>
        </div>
      </div>
    </div>
  </main>
</template>

<style scoped>
.report-shell {
  --bg: #070b18;
  --surface: rgba(15, 23, 42, 0.86);
  --border: rgba(148, 163, 184, 0.18);
  --text: #f8fafc;
  --text-secondary: #cbd5e1;
  --text-tertiary: #94a3b8;
  --accent: #60a5fa;
  --accent-2: #a78bfa;
  min-height: calc(100vh - 84px);
  padding: 32px 24px 64px;
  color: var(--text);
  background: linear-gradient(180deg, #070b18 0%, #0f172a 58%, #08111f 100%);
}
.hero,
.tab-bar,
.report-list,
.pagination,
.filter-bar {
  width: min(1180px, 100%);
  margin-inline: auto;
}
.reveal-card {
  border: 1px solid var(--border);
  border-radius: 28px;
  background: var(--surface);
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.28);
}
.hero {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(320px, 420px);
  gap: 1rem;
  padding: 2rem;
}
.eyebrow {
  margin: 0 0 0.75rem;
  color: #93c5fd;
  font-size: 0.78rem;
  font-weight: 900;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
h1 {
  margin: 0 0 0.75rem;
  font-size: clamp(2.6rem, 5vw, 4.8rem);
  line-height: 1;
}
p {
  color: var(--text-secondary);
  line-height: 1.8;
}
.hero-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.75rem;
}
.hero-stats div,
.report-item {
  border: 1px solid var(--border);
  border-radius: 18px;
}
.hero-stats div {
  padding: 1rem;
  background: rgba(2, 6, 23, 0.34);
}
.hero-stats b {
  display: block;
  margin-bottom: 0.25rem;
  font-size: 1.15rem;
}
.tab-bar {
  display: flex;
  gap: 0.75rem;
  margin-top: 1rem;
}
.tab-btn {
  padding: 0.7rem 1.4rem;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: rgba(2, 6, 23, 0.34);
  color: var(--text-secondary);
  font-weight: 800;
  cursor: pointer;
}
.tab-btn.active {
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  color: #fff;
  border-color: transparent;
}
.filter-bar {
  display: flex;
  gap: 0.5rem;
  align-items: center;
  margin-top: 1rem;
}
.filter-bar select {
  padding: 0.6rem 1.5rem;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: rgba(2, 6, 23, 0.34);
  color: var(--text);
  font: inherit;
  font-weight: 600;
  cursor: pointer;
  min-width: 160px;
}
.filter-hint {
  color: var(--accent);
  font-size: 0.83rem;
  font-weight: 500;
}
.report-list {
  margin-top: 1rem;
  padding: 1.2rem;
}
.loading,
.empty {
  padding: 2rem;
  text-align: center;
  color: var(--text-secondary);
}
.error {
  color: #fca5a5;
}
.report-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  padding: 1rem;
  margin-bottom: 0.8rem;
  background: rgba(2, 6, 23, 0.34);
}
.report-info h3 {
  margin: 0.35rem 0;
}
.report-meta {
  margin: 0;
  color: var(--text-tertiary);
}
.report-type-badge {
  display: inline-flex;
  padding: 0.2rem 0.55rem;
  border-radius: 999px;
  font-size: 0.8rem;
  font-weight: 800;
}
.report-type-badge.daily {
  background: rgba(96, 165, 250, 0.16);
  color: #bfdbfe;
}
.report-type-badge.biweekly {
  background: rgba(167, 139, 250, 0.16);
  color: #e9d5ff;
}
.report-actions,
.modal-footer,
.pagination {
  display: flex;
  gap: 0.75rem;
  align-items: center;
  justify-content: flex-end;
}
.primary-btn,
.ghost-btn,
.pagination button,
.close-btn {
  border: 0;
  border-radius: 12px;
  padding: 0.7rem 1rem;
  cursor: pointer;
  font: inherit;
}
.primary-btn {
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  color: #fff;
}
.ghost-btn,
.pagination button,
.close-btn {
  background: rgba(15, 23, 42, 0.78);
  color: #e2e8f0;
  border: 1px solid var(--border);
}
.pagination {
  justify-content: center;
  margin-top: 1rem;
}
.pagination button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(2, 6, 23, 0.72);
  display: grid;
  place-items: center;
  z-index: 50;
  padding: 1rem;
}
.modal-content {
  width: min(980px, 100%);
  max-height: 90vh;
  overflow: hidden;
  border-radius: 24px;
  background: rgba(15, 23, 42, 0.98);
  border: 1px solid var(--border);
  display: grid;
  grid-template-rows: auto 1fr auto;
}
.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 1rem 1.25rem;
  border-bottom: 1px solid var(--border);
}
.modal-body {
  overflow: auto;
  padding: 1.25rem;
}
.report-content {
  white-space: pre-wrap;
  color: #e2e8f0;
  line-height: 1.8;
}
@media (max-width: 960px) {
  .hero {
    grid-template-columns: 1fr;
  }
  .hero-stats {
    grid-template-columns: 1fr;
  }
  .report-item {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
