<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import {
  deleteListingWorkflow,
  getListingWorkflow,
  listWorkflowHistory,
  regenerateWorkflow,
  type WorkflowHistoryItem,
} from '../api/listing'

const workflowHistory = ref<WorkflowHistoryItem[]>([])
const historyPage = ref(1)
const historyPageSize = ref(10)
const historyTotal = ref(0)
const historySearch = ref('')
const historySortDesc = ref(true)
const historyLoading = ref(false)
const openingId = ref<number | null>(null)
const workingId = ref<number | null>(null)
const error = ref('')

const historyTotalPages = computed(() => Math.max(1, Math.ceil(historyTotal.value / historyPageSize.value)))
const filteredWorkflowHistory = computed(() => {
  const query = historySearch.value.trim().toLowerCase()
  const items = query
    ? workflowHistory.value.filter((item) =>
        [item.product_name, item.asin].some((v) => String(v ?? '').toLowerCase().includes(query)),
      )
    : workflowHistory.value
  return [...items].sort((a, b) => {
    const at = new Date(a.updated_at || a.created_at).getTime()
    const bt = new Date(b.updated_at || b.created_at).getTime()
    return historySortDesc.value ? bt - at : at - bt
  })
})

function fmtDate(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

function isCurrentWorkflow(item: WorkflowHistoryItem) {
  return openingId.value === item.id
}

function toggleHistorySort() {
  historySortDesc.value = !historySortDesc.value
}

async function loadWorkflowHistory() {
  historyLoading.value = true
  error.value = ''
  try {
    const res = await listWorkflowHistory(historyPage.value, historyPageSize.value)
    workflowHistory.value = res.items
    historyTotal.value = res.total
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载历史记录失败'
  } finally {
    historyLoading.value = false
  }
}

async function openHistoryWorkflow(id: number) {
  openingId.value = id
  try {
    const detail = await getListingWorkflow(id)
    if (typeof window !== 'undefined') {
      window.localStorage.setItem('listing_workflow_id_v1', String(id))
      window.localStorage.setItem('listing_workbench_draft_v1', JSON.stringify({
        asin: detail.asin ?? '',
        productName: detail.product_name ?? '',
        market: detail.market ?? 'US',
        brand: detail.brand ?? '',
        category: detail.category ?? '',
        material: detail.material ?? '',
        dimensions: detail.dimensions ?? '',
        featuresText: detail.features_text ?? '',
        scenesText: detail.scenes_text ?? '',
        competitorAsins: (detail.competitor_asins ?? []).join(','),
      }))
    }
    await window.location.assign('/listing')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '打开历史记录失败'
  } finally {
    openingId.value = null
  }
}

async function doRegenerateWorkflow(id: number) {
  workingId.value = id
  error.value = ''
  try {
    const res = await regenerateWorkflow(id)
    await loadWorkflowHistory()
    await openHistoryWorkflow(res.new_workflow_id)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '重新生成失败'
  } finally {
    workingId.value = null
  }
}

async function deleteHistoryWorkflow(id: number) {
  if (!confirm('确认删除该 workflow 记录吗？')) return
  workingId.value = id
  error.value = ''
  try {
    await deleteListingWorkflow(id)
    if (workflowHistory.value.length === 1 && historyPage.value > 1) {
      historyPage.value -= 1
    }
    await loadWorkflowHistory()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除失败'
  } finally {
    workingId.value = null
  }
}

function goHistoryPage(delta: number) {
  const next = Math.min(historyTotalPages.value, Math.max(1, historyPage.value + delta))
  if (next === historyPage.value) return
  historyPage.value = next
  loadWorkflowHistory()
}

onMounted(() => {
  loadWorkflowHistory()
})
</script>

<template>
  <section class="page history-page">
    <div class="hero history-hero">
      <div>
        <p class="eyebrow">Listing History</p>
        <h1>历史记录管理</h1>
        <p>查看、搜索、删除、重新生成你的 Listing workflow，并快速打开历史记录进行查看。</p>
      </div>
      <div class="hero-actions">
        <RouterLink to="/listing" class="secondary small link-btn">返回 Listing</RouterLink>
        <button type="button" class="primary small" @click="loadWorkflowHistory">刷新历史</button>
      </div>
    </div>

    <div class="history-toolbar card">
      <input v-model="historySearch" class="history-search" placeholder="搜索 ASIN / 产品名" />
      <button type="button" class="secondary" @click="toggleHistorySort">
        {{ historySortDesc ? '更新时间：新 → 旧' : '更新时间：旧 → 新' }}
      </button>
      <div class="history-pagination compact">
        <button type="button" class="secondary small" :disabled="historyPage <= 1" @click="goHistoryPage(-1)">上一页</button>
        <span class="muted">第 {{ historyPage }} / {{ historyTotalPages }} 页</span>
        <button type="button" class="secondary small" :disabled="historyPage >= historyTotalPages" @click="goHistoryPage(1)">下一页</button>
      </div>
    </div>

    <p v-if="error" class="err">{{ error }}</p>

    <div class="history-grid" v-if="filteredWorkflowHistory.length">
      <article
        v-for="item in filteredWorkflowHistory"
        :key="item.id"
        class="history-card"
        :class="{ current: isCurrentWorkflow(item) }"
      >
        <div class="history-card-top">
          <div>
            <h3>{{ item.product_name || '未命名产品' }}</h3>
            <p class="muted small-text">ASIN：{{ item.asin || '—' }} · {{ item.market }} · {{ item.brand || '—' }}</p>
          </div>
          <span class="badge">{{ item.status }}</span>
        </div>
        <p class="muted small-text">类目：{{ item.category || '—' }}</p>
        <p class="muted small-text">步骤：{{ item.steps_completed }}/{{ item.steps_total }} · 更新时间：{{ fmtDate(item.updated_at) }}</p>
        <div class="history-actions-inline">
          <button type="button" class="secondary small" :disabled="workingId === item.id || openingId === item.id" @click="openHistoryWorkflow(item.id)">
            {{ openingId === item.id ? '打开中…' : '打开' }}
          </button>
          <button type="button" class="secondary small" :disabled="workingId === item.id" @click="doRegenerateWorkflow(item.id)">
            {{ workingId === item.id ? '处理中…' : '重新生成' }}
          </button>
          <button type="button" class="danger small" :disabled="workingId === item.id" @click="deleteHistoryWorkflow(item.id)">删除</button>
        </div>
      </article>
    </div>

    <div v-else class="empty-state">
      <h2>暂无历史记录</h2>
      <p>先去 Listing 页面创建一个 workflow，再回到这里查看。</p>
    </div>
  </section>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  color: #f8fafc;
}
.hero {
  display: flex;
  justify-content: space-between;
  gap: 1rem;
  padding: 1.5rem;
  border-radius: 1.4rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: linear-gradient(135deg, rgba(15, 23, 42, 0.92), rgba(15, 23, 42, 0.72));
}
.hero-actions,
.history-toolbar,
.history-actions-inline {
  display: flex;
  gap: 0.75rem;
  flex-wrap: wrap;
}
.card,
.history-card,
.empty-state {
  padding: 1rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 1rem;
  background: rgba(15, 23, 42, 0.84);
}
.history-toolbar {
  align-items: center;
  justify-content: space-between;
}
.history-search {
  min-width: 260px;
  flex: 1;
  padding: 0.7rem 0.8rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 0.8rem;
  color: #f8fafc;
  background: rgba(2, 6, 23, 0.46);
}
.history-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.9rem;
}
.history-card.current {
  outline: 2px solid rgba(96, 165, 250, 0.6);
  box-shadow: 0 0 0 1px rgba(96, 165, 250, 0.24) inset;
}
.history-card-top {
  display: flex;
  justify-content: space-between;
  gap: 0.8rem;
  align-items: start;
}
.badge {
  padding: 0.25rem 0.5rem;
  border-radius: 999px;
  background: rgba(96, 165, 250, 0.16);
  color: #bfdbfe;
  font-size: 0.8rem;
}
.muted {
  color: #94a3b8;
}
.small-text {
  font-size: 0.88rem;
}
.history-pagination.compact {
  margin-left: auto;
}
.err {
  color: #fda4af;
}
.secondary,
.primary,
.danger {
  padding: 0.65rem 0.9rem;
  border: 0;
  border-radius: 0.85rem;
  cursor: pointer;
}
.secondary {
  background: rgba(15, 23, 42, 0.78);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.18);
}
.primary {
  color: #fff;
  background: linear-gradient(135deg, #60a5fa, #a78bfa);
}
.danger {
  color: #fff;
  background: rgba(127, 29, 29, 0.85);
}
.link-btn {
  text-decoration: none;
  display: inline-flex;
  align-items: center;
}
@media (max-width: 900px) {
  .history-grid {
    grid-template-columns: 1fr;
  }
  .hero,
  .history-toolbar {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>
