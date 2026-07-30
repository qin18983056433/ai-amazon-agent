<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchAdminRecordDetail, fetchAdminUserHistory, type AdminHistoryCardDetail, type AdminHistoryCardItem, type AdminUserHistoryBundle } from '../api/imageHistory'

const route = useRoute()
const router = useRouter()
const username = computed(() => String(route.params.username || ''))
const page = ref(1)
const pageSize = 12
const bundle = ref<AdminUserHistoryBundle | null>(null)
const loading = ref(false)
const error = ref('')
const detailOpen = ref(false)
const detailLoading = ref(false)
const detailError = ref('')
const detail = ref<AdminHistoryCardDetail | null>(null)
const lightboxImages = ref<string[]>([])
const lightboxIndex = ref(0)

async function loadItems() {
  loading.value = true
  error.value = ''
  try {
    bundle.value = await fetchAdminUserHistory(username.value, page.value, pageSize)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载历史记录失败'
  } finally {
    loading.value = false
  }
}

async function openDetail(item: AdminHistoryCardItem) {
  detailOpen.value = true
  detailLoading.value = true
  detailError.value = ''
  detail.value = null
  try {
    detail.value = await fetchAdminRecordDetail(item.id)
  } catch (e) {
    detailError.value = e instanceof Error ? e.message : '加载详情失败'
  } finally {
    detailLoading.value = false
  }
}

function closeDetail() {
  detailOpen.value = false
  detail.value = null
  detailError.value = ''
}

function goBack() {
  if (window.history.length > 1) {
    router.back()
    return
  }
  void router.push('/workspace/admin-history')
}

function openLightbox(images: string[], index = 0) {
  if (!images.length) return
  lightboxImages.value = images
  lightboxIndex.value = index
}

function closeLightbox() {
  lightboxImages.value = []
  lightboxIndex.value = 0
}

function showPrev() {
  if (!lightboxImages.value.length) return
  lightboxIndex.value = (lightboxIndex.value - 1 + lightboxImages.value.length) % lightboxImages.value.length
}

function showNext() {
  if (!lightboxImages.value.length) return
  lightboxIndex.value = (lightboxIndex.value + 1) % lightboxImages.value.length
}

const currentLightboxUrl = computed(() => lightboxImages.value[lightboxIndex.value] || '')

function onKeydown(event: KeyboardEvent) {
  if (currentLightboxUrl.value) {
    if (event.key === 'Escape') closeLightbox()
    if (event.key === 'ArrowLeft') showPrev()
    if (event.key === 'ArrowRight') showNext()
  }
  if (detailOpen.value && event.key === 'Escape') {
    closeDetail()
  }
}

watch(username, () => {
  page.value = 1
  void loadItems()
})

onMounted(() => {
  void loadItems()
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <main class="detail-shell">
    <section class="hero">
      <div>
        <p class="eyebrow">Admin Center</p>
        <h1>{{ username }} 的历史记录</h1>
        <p>以卡片形式展示模型、提示词、参数和预览图。点击卡片查看完整详情。</p>
      </div>
      <button class="back-link" type="button" @click="goBack">返回用户文件夹</button>
    </section>

    <section v-if="loading" class="state">正在加载…</section>
    <section v-else-if="error" class="state error">{{ error }}</section>
    <template v-else-if="bundle">
      <section class="pager-bar" v-if="bundle.total > 0">
        <span>共 {{ bundle.total }} 条记录</span>
        <div class="pager">
          <button type="button" :disabled="page <= 1" @click="page--; loadItems()">上一页</button>
          <span>{{ bundle.page }} / {{ bundle.total_pages }}</span>
          <button type="button" :disabled="page >= bundle.total_pages" @click="page++; loadItems()">下一页</button>
        </div>
      </section>

      <section class="card-grid">
        <button v-for="item in bundle.items" :key="item.id" type="button" class="history-card" @click="openDetail(item)">
          <div class="card-top">
            <span class="model-chip">{{ item.model }}</span>
            <span class="type-chip">{{ item.source_type === 'video' ? '视频' : '图片' }}</span>
            <span>{{ item.created_at }}</span>
          </div>
          <h3>{{ item.prompt }}</h3>
          <div class="params-block">
            <span v-for="(value, key) in item.params" :key="key" class="param-chip">{{ key }}: {{ value ?? '-' }}</span>
          </div>
          <div v-if="item.preview_images.length" class="preview-grid">
            <img v-for="url in item.preview_images.slice(0, 4)" :key="url" :src="url" alt="预览图" />
          </div>
          <div v-else class="empty-inline">暂无预览图</div>
        </button>
      </section>
      <div v-if="!bundle.items.length" class="empty">该用户暂无历史记录。</div>
    </template>

    <teleport to="body">
      <div v-if="detailOpen" class="detail-mask" @click.self="closeDetail">
        <div class="detail-panel">
          <div class="detail-head">
            <div>
              <p class="eyebrow">Record Detail</p>
              <h2>{{ detail?.model || '加载中…' }}</h2>
            </div>
            <button type="button" class="back-link" @click="closeDetail">关闭</button>
          </div>
          <div v-if="detailLoading" class="state">正在加载详情…</div>
          <div v-else-if="detailError" class="state error">{{ detailError }}</div>
          <template v-else-if="detail">
            <p class="detail-meta">{{ detail.created_at }} · {{ detail.created_by_username }}</p>
            <h3>提示词</h3>
            <pre>{{ detail.prompt }}</pre>
            <h3>参数</h3>
            <pre>{{ JSON.stringify(detail.params, null, 2) }}</pre>
            <h3>预览图</h3>
            <div v-if="detail.preview_images.length" class="detail-preview-grid">
              <button v-for="(url, index) in detail.preview_images" :key="url" type="button" class="preview-button" @click="openLightbox(detail.preview_images, index)">
                <img :src="url" alt="预览图" />
              </button>
            </div>
            <div v-else class="empty-inline">暂无预览图</div>
            <h3>详情</h3>
            <pre>{{ detail.detail_text }}</pre>
            <h3>原始数据</h3>
            <pre>{{ JSON.stringify(detail.raw_data, null, 2) }}</pre>
          </template>
        </div>
      </div>

      <div v-if="currentLightboxUrl" class="lightbox-mask" @click.self="closeLightbox">
        <button class="lightbox-close" type="button" @click="closeLightbox">关闭</button>
        <button v-if="lightboxImages.length > 1" class="lightbox-nav left" type="button" @click.stop="showPrev">←</button>
        <img class="lightbox-image" :src="currentLightboxUrl" alt="大图预览" />
        <button v-if="lightboxImages.length > 1" class="lightbox-nav right" type="button" @click.stop="showNext">→</button>
      </div>
    </teleport>
  </main>
</template>

<style scoped>
.detail-shell { width:min(1440px, calc(100% - 32px)); margin:0 auto; padding:32px 0 64px; color:#f8fafc; }
.hero { display:flex; align-items:end; justify-content:space-between; gap:1rem; margin-bottom:1rem; }
.eyebrow { color:#93c5fd; font-size:.78rem; font-weight:900; letter-spacing:.14em; text-transform:uppercase; }
h1 { margin:0 0 .75rem; font-size:clamp(2rem, 4vw, 3.5rem); }
p { color:#cbd5e1; line-height:1.8; }
.back-link { color:#fff; padding:.8rem 1rem; border:1px solid rgba(148,163,184,.18); border-radius:999px; background: rgba(15,23,42,.86); cursor:pointer; }
.pager-bar { display:flex; align-items:center; justify-content:space-between; gap:1rem; margin-bottom:1rem; }
.pager { display:flex; align-items:center; gap:.5rem; }
.pager button { border:1px solid rgba(148,163,184,.18); border-radius:999px; padding:.45rem .8rem; background: rgba(15,23,42,.86); color:#fff; cursor:pointer; }
.pager button:disabled { opacity:.45; cursor:not-allowed; }
.card-grid { display:grid; grid-template-columns:repeat(12, minmax(0,1fr)); gap:1rem; }
.history-card { grid-column:span 4; display:grid; gap:.8rem; padding:1rem; border:1px solid rgba(148,163,184,.18); border-radius:24px; background: rgba(15,23,42,.86); color:#fff; text-align:left; cursor:pointer; }
.card-top { display:flex; justify-content:space-between; gap:.75rem; color:#94a3b8; font-size:.84rem; }
.model-chip { display:inline-flex; align-items:center; padding:.24rem .55rem; border:1px solid rgba(148,163,184,.16); border-radius:999px; color:#f8fafc; }
.type-chip { display:inline-flex; align-items:center; padding:.24rem .55rem; border:1px solid rgba(96,165,250,.2); border-radius:999px; color:#93c5fd; }
.history-card h3 { margin:0; font-size:1rem; line-height:1.6; }
.params-block { display:flex; flex-wrap:wrap; gap:.45rem; }
.param-chip { display:inline-flex; align-items:center; padding:.28rem .6rem; border-radius:999px; background:rgba(2,6,23,.36); color:#cbd5e1; font-size:.84rem; }
.preview-grid, .detail-preview-grid { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:.65rem; }
.preview-grid img, .detail-preview-grid img { width:100%; aspect-ratio:1/1; object-fit:cover; border-radius:16px; border:1px solid rgba(148,163,184,.14); }
.preview-button { border:0; padding:0; background:transparent; cursor:pointer; }
.state { padding:1rem 0; color:#cbd5e1; }
.error { color:#fca5a5; }
.empty, .empty-inline { padding:.5rem 0; color:#94a3b8; }
.detail-mask, .lightbox-mask { position:fixed; inset:0; z-index:90; display:grid; place-items:center; background:rgba(2,6,23,.92); }
.detail-panel { width:min(960px, calc(100% - 32px)); max-height:88vh; overflow:auto; border:1px solid rgba(148,163,184,.18); border-radius:24px; padding:1.25rem; background:rgba(15,23,42,.98); color:#f8fafc; }
.detail-head { display:flex; align-items:start; justify-content:space-between; gap:1rem; margin-bottom:1rem; }
.detail-head .eyebrow { color:#93c5fd; }
.detail-panel h2, .detail-panel h3 { margin:0 0 .75rem; color:#f8fafc; }
.detail-panel p, .detail-panel span, .detail-panel div { color:inherit; }
.detail-meta { margin-bottom:1rem; color:#cbd5e1; }
pre { white-space:pre-wrap; word-break:break-word; font-family:inherit; color:#e2e8f0; background:rgba(2,6,23,.38); border:1px solid rgba(148,163,184,.14); border-radius:16px; padding:.9rem 1rem; }
.lightbox-image { max-width:min(92vw, 1400px); max-height:88vh; border-radius:20px; object-fit:contain; }
.lightbox-close, .lightbox-nav { position:fixed; border:1px solid rgba(148,163,184,.18); border-radius:999px; background:rgba(15,23,42,.9); color:#fff; cursor:pointer; }
.lightbox-close { top:24px; right:24px; padding:.8rem 1rem; }
.lightbox-nav { top:50%; transform:translateY(-50%); width:48px; height:48px; }
.lightbox-nav.left { left:24px; }
.lightbox-nav.right { right:24px; }
@media (max-width: 1080px) { .history-card { grid-column:span 6; } }
@media (max-width: 720px) { .hero, .pager-bar, .detail-head { flex-direction:column; align-items:start; } .history-card { grid-column:1 / -1; } .preview-grid, .detail-preview-grid { grid-template-columns:1fr; } }
</style>
