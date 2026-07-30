<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  createImageFolder,
  deleteImageFolder,
  deleteImageJob,
  downloadUrl,
  listImageFolders,
  listImageJobs,
  moveImageJob,
  updateImageFolder,
  type ImageFolder,
  type ImageJob,
} from '../api/imageWorkspace'
import { listMyImageHistory, type ImageHistoryItem } from '../api/imageHistory'

const folders = ref<ImageFolder[]>([])
const jobs = ref<ImageJob[]>([])
const legacyHistory = ref<ImageHistoryItem[]>([])
const selectedFolderId = ref<number | null>(null)
const galleryPage = ref(1)
const galleryPageSize = 9
const galleryLoading = ref(false)
const error = ref('')
const folderName = ref('')
const editingFolderId = ref<number | null>(null)
const editingFolderName = ref('')
const selectedJob = ref<ImageJob | null>(null)
const selectedLegacy = ref<ImageHistoryItem | null>(null)
const detailOpen = ref(false)
const lightboxUrl = ref('')

const filteredJobs = computed(() => {
  if (!selectedFolderId.value) return jobs.value
  return jobs.value.filter((job) => job.folder_id === selectedFolderId.value)
})
const galleryTotalPages = computed(() => Math.max(1, Math.ceil(filteredJobs.value.length / galleryPageSize)))
const pagedJobs = computed(() => {
  const start = (galleryPage.value - 1) * galleryPageSize
  return filteredJobs.value.slice(start, start + galleryPageSize)
})
const legacyTotalPages = computed(() => Math.max(1, Math.ceil(legacyHistory.value.length / galleryPageSize)))
const pagedLegacy = computed(() => {
  const start = (galleryPage.value - 1) * galleryPageSize
  return legacyHistory.value.slice(start, start + galleryPageSize)
})
const showingWorkspaceJobs = computed(() => filteredJobs.value.length > 0)

async function loadGallery() {
  galleryLoading.value = true
  error.value = ''
  try {
    const [folderItems, jobItems, imageHistoryItems] = await Promise.all([listImageFolders(), listImageJobs(), listMyImageHistory()])
    folders.value = folderItems
    jobs.value = jobItems
    legacyHistory.value = imageHistoryItems
    galleryPage.value = 1
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载图库失败'
  } finally {
    galleryLoading.value = false
  }
}

function changePage(delta: number) {
  const total = showingWorkspaceJobs.value ? galleryTotalPages.value : legacyTotalPages.value
  const next = Math.min(total, Math.max(1, galleryPage.value + delta))
  if (next !== galleryPage.value) galleryPage.value = next
}

async function onCreateFolder() {
  if (!folderName.value.trim()) return
  try {
    const folder = await createImageFolder(folderName.value.trim())
    folders.value.unshift(folder)
    folderName.value = ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : '创建文件夹失败'
  }
}

function startRenameFolder(folder: ImageFolder) {
  editingFolderId.value = folder.id
  editingFolderName.value = folder.name
}

async function submitRenameFolder() {
  if (!editingFolderId.value || !editingFolderName.value.trim()) return
  try {
    const updated = await updateImageFolder(editingFolderId.value, editingFolderName.value.trim())
    folders.value = folders.value.map((item) => (item.id === updated.id ? updated : item))
    jobs.value = jobs.value.map((job) => (job.folder_id === updated.id ? { ...job, folder_name: updated.name } : job))
    if (selectedJob.value?.folder_id === updated.id) selectedJob.value = { ...selectedJob.value, folder_name: updated.name }
    editingFolderId.value = null
    editingFolderName.value = ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : '重命名文件夹失败'
  }
}

async function onDeleteFolder(folder: ImageFolder) {
  try {
    await deleteImageFolder(folder.id)
    folders.value = folders.value.filter((item) => item.id !== folder.id)
    if (selectedFolderId.value === folder.id) selectedFolderId.value = null
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除文件夹失败'
  }
}

async function onMoveJob(job: ImageJob, folderId: number | null) {
  try {
    const updated = await moveImageJob(job.id, folderId)
    jobs.value = jobs.value.map((item) => (item.id === job.id ? updated : item))
    if (selectedJob.value?.id === job.id) selectedJob.value = updated
  } catch (e) {
    error.value = e instanceof Error ? e.message : '移动记录失败'
  }
}

async function onDeleteJob(job: ImageJob) {
  try {
    await deleteImageJob(job.id)
    jobs.value = jobs.value.filter((item) => item.id !== job.id)
    if (selectedJob.value?.id === job.id) {
      selectedJob.value = null
      detailOpen.value = false
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除记录失败'
  }
}

function openWorkspaceDetail(job: ImageJob) {
  selectedJob.value = job
  selectedLegacy.value = null
  detailOpen.value = true
}

function openLegacyDetail(item: ImageHistoryItem) {
  selectedLegacy.value = item
  selectedJob.value = null
  detailOpen.value = true
}

function openLightbox(url: string) {
  lightboxUrl.value = url
}

function downloadAllWorkspaceImages() {
  if (!selectedJob.value) return
  selectedJob.value.output_images.forEach((url, index) => {
    downloadUrl(url, `image-${selectedJob.value?.id || 'history'}-${index + 1}.png`)
  })
}

onMounted(loadGallery)
</script>

<template>
  <main class="gallery-shell">
    <section class="hero">
      <div class="hero-copy">
        <p class="eyebrow">Personal Gallery</p>
        <h1>个人图库</h1>
        <p>默认展示全部生图记录预览。你可以通过分页浏览，并在右侧完成文件夹管理。</p>
      </div>
      <RouterLink class="back-btn redesigned-back-btn" to="/workspace/text-to-image">
        <span class="back-btn-icon">←</span>
        <span class="back-btn-text">
          <strong>返回生图工作区</strong>
          <small>继续创建与管理图片</small>
        </span>
      </RouterLink>
    </section>

    <section class="gallery-layout">
      <div class="gallery-panel">
        <div class="panel-head gallery-head">
          <div>
            <h2>全部预览</h2>
          </div>
          <div class="folder-filter">
            <button type="button" class="chip" :class="{ active: selectedFolderId === null }" @click="selectedFolderId = null">全部</button>
            <button v-for="folder in folders" :key="folder.id" type="button" class="chip" :class="{ active: selectedFolderId === folder.id }" @click="selectedFolderId = folder.id">{{ folder.name }}</button>
          </div>
        </div>

        <div v-if="galleryLoading" class="empty">正在加载图库…</div>
        <div v-else-if="error" class="empty error">{{ error }}</div>

        <template v-else-if="showingWorkspaceJobs">
          <div class="grid">
            <article v-for="job in pagedJobs" :key="job.id" class="card">
              <button type="button" class="card-main" @click="openWorkspaceDetail(job)">
                <img v-if="job.output_images[0]" :src="job.output_images[0]" alt="生成预览" />
                <div>
                  <h3>{{ job.prompt }}</h3>
                  <p>{{ job.folder_name || '未分类' }} · {{ job.created_at }}</p>
                  <div class="card-meta-row">
                    <span class="badge">{{ job.model_used }}</span>
                    <span v-if="!job.storage_persisted" class="storage-warning-chip">临时地址</span>
                  </div>
                </div>
              </button>
              <div class="card-actions">
                <select :value="job.folder_id ?? ''" @change="onMoveJob(job, ($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null)">
                  <option value="">未分类</option>
                  <option v-for="folder in folders" :key="folder.id" :value="folder.id">{{ folder.name }}</option>
                </select>
                <button type="button" class="danger-link" @click="onDeleteJob(job)">删除</button>
              </div>
            </article>
          </div>
          <div v-if="filteredJobs.length > galleryPageSize" class="pager">
            <button type="button" class="pager-btn" :disabled="galleryPage <= 1" @click="changePage(-1)">上一页</button>
            <span>第 {{ galleryPage }} / {{ galleryTotalPages }} 页</span>
            <button type="button" class="pager-btn" :disabled="galleryPage >= galleryTotalPages" @click="changePage(1)">下一页</button>
          </div>
        </template>

        <template v-else-if="legacyHistory.length">
          <div class="grid">
            <article v-for="item in pagedLegacy" :key="item.id" class="card legacy">
              <button type="button" class="card-main" @click="openLegacyDetail(item)">
                <div class="legacy-cover">历史记录</div>
                <div>
                  <h3>{{ item.title }}</h3>
                  <p>{{ item.created_at }}</p>
                  <span class="badge muted">image_history</span>
                </div>
              </button>
            </article>
          </div>
          <div v-if="legacyHistory.length > galleryPageSize" class="pager">
            <button type="button" class="pager-btn" :disabled="galleryPage <= 1" @click="changePage(-1)">上一页</button>
            <span>第 {{ galleryPage }} / {{ legacyTotalPages }} 页</span>
            <button type="button" class="pager-btn" :disabled="galleryPage >= legacyTotalPages" @click="changePage(1)">下一页</button>
          </div>
        </template>

        <div v-else class="empty">暂无生图记录。</div>
      </div>

      <aside class="folder-panel">
        <div class="panel-head">
          <div>
            <h2>文件管理</h2>
            <p>新建、重命名、删除文件夹，整理你的生图记录。</p>
          </div>
        </div>
        <div class="folder-create">
          <input v-model="folderName" type="text" placeholder="新建文件夹名称" />
          <button type="button" class="primary-btn" @click="onCreateFolder">创建</button>
        </div>
        <div class="folder-list">
          <div v-for="folder in folders" :key="folder.id" class="folder-row">
            <template v-if="editingFolderId === folder.id">
              <input v-model="editingFolderName" type="text" />
              <div class="row-actions">
                <button type="button" class="primary-btn small" @click="submitRenameFolder">保存</button>
                <button type="button" class="danger-link" @click="editingFolderId = null">取消</button>
              </div>
            </template>
            <template v-else>
              <strong>{{ folder.name }}</strong>
              <div class="row-actions">
                <button type="button" class="ghost-btn" @click="startRenameFolder(folder)">重命名</button>
                <button type="button" class="danger-link" @click="onDeleteFolder(folder)">删除</button>
              </div>
            </template>
          </div>
        </div>
      </aside>
    </section>

    <teleport to="body">
      <div v-if="detailOpen && selectedJob" class="overlay" @click.self="detailOpen = false">
        <div class="detail-panel">
          <div class="detail-head">
            <div>
              <p class="eyebrow">Workspace Record</p>
              <h3>{{ selectedJob.prompt }}</h3>
            </div>
            <div class="row-actions">
              <button type="button" class="ghost-btn" @click="downloadAllWorkspaceImages">下载全部</button>
              <button type="button" class="ghost-btn" @click="detailOpen = false">关闭</button>
            </div>
          </div>
          <div class="meta-row">
            <span>文件夹：{{ selectedJob.folder_name || '未分类' }}</span>
            <span>模型：{{ selectedJob.model_used }}</span>
            <span>参数：{{ selectedJob.quality }} / {{ selectedJob.size }} / {{ selectedJob.n }}</span>
          </div>
          <p v-if="!selectedJob.storage_persisted" class="storage-warning-text">
            当前图片未完成 COS 持久化，现展示的是原始临时地址，后续可能失效。已自动重试 {{ selectedJob.storage_retry_count }} 次。
            <span v-if="selectedJob.storage_error_message">原因：{{ selectedJob.storage_error_message }}</span>
          </p>
          <div class="detail-grid">
            <button v-for="(url, index) in selectedJob.output_images" :key="url" type="button" class="image-btn" @click="openLightbox(url)">
              <img :src="url" alt="生成结果" />
              <span class="download-chip" @click.stop="downloadUrl(url, `image-${selectedJob.id}-${index + 1}.png`)">下载</span>
            </button>
          </div>
        </div>
      </div>

      <div v-else-if="detailOpen && selectedLegacy" class="overlay" @click.self="detailOpen = false">
        <div class="detail-panel legacy-detail">
          <div class="detail-head">
            <div>
              <p class="eyebrow">Legacy Record</p>
              <h3>{{ selectedLegacy.title }}</h3>
            </div>
            <button type="button" class="ghost-btn" @click="detailOpen = false">关闭</button>
          </div>
          <p class="legacy-text">{{ selectedLegacy.summary || selectedLegacy.prompt }}</p>
          <pre>{{ selectedLegacy.reply }}</pre>
        </div>
      </div>

      <div v-else-if="lightboxUrl" class="overlay" @click.self="lightboxUrl = ''">
        <div class="lightbox-panel">
          <button type="button" class="ghost-btn" @click="lightboxUrl = ''">关闭</button>
          <img :src="lightboxUrl" alt="预览大图" />
        </div>
      </div>
    </teleport>
  </main>
</template>

<style scoped>
.gallery-shell { min-height: calc(100vh - 84px); padding: 32px 24px 64px; color: #f8fafc; background: linear-gradient(180deg, #070b18 0%, #0f172a 58%, #08111f 100%); }
.hero, .gallery-layout { width: min(1320px, 100%); margin: 0 auto; }
.hero { display: flex; justify-content: space-between; gap: 1rem; align-items: stretch; margin-bottom: 1rem; }
.hero-copy { min-width: 0; }
.eyebrow { color: #93c5fd; font-size: .78rem; font-weight: 900; letter-spacing: .14em; text-transform: uppercase; }
h1 { margin: 0 0 .75rem; font-size: clamp(2.3rem, 5vw, 4.2rem); }
p { color: #cbd5e1; line-height: 1.8; }
.back-btn, .primary-btn, .ghost-btn, .pager-btn, .chip, .danger-link, .image-btn { border: 0; font: inherit; cursor: pointer; }
.back-btn, .ghost-btn, .pager-btn, .chip { border-radius: 999px; padding: .72rem 1rem; border: 1px solid rgba(148,163,184,.18); background: rgba(15,23,42,.86); color: #e2e8f0; text-decoration: none; }
.redesigned-back-btn { display: flex; align-items: center; gap: .85rem; align-self: flex-start; min-width: 250px; max-width: 320px; padding: .95rem 1.1rem; border-radius: 22px; background: linear-gradient(135deg, rgba(30,41,59,.96), rgba(15,23,42,.96)); box-shadow: 0 12px 32px rgba(0,0,0,.24); }
.back-btn-icon { display: inline-grid; place-items: center; width: 42px; height: 42px; border-radius: 14px; background: rgba(96,165,250,.16); color: #dbeafe; font-size: 1.2rem; font-weight: 800; flex-shrink: 0; }
.back-btn-text { display: grid; gap: .1rem; min-width: 0; }
.back-btn-text strong { color: #f8fafc; font-size: .98rem; line-height: 1.3; }
.back-btn-text small { color: #94a3b8; font-size: .82rem; line-height: 1.35; }
.chip { min-height: 42px; }
.primary-btn { border-radius: 999px; padding: .78rem 1.1rem; background: linear-gradient(135deg, #60a5fa, #a78bfa); color: #fff; font-weight: 800; }
.primary-btn.small { padding: .58rem .9rem; }
.danger-link { background: transparent; color: #fca5a5; }
.gallery-layout { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 1rem; }
.gallery-panel, .folder-panel { border: 1px solid rgba(148,163,184,.18); border-radius: 28px; background: rgba(15,23,42,.86); padding: 1.2rem; box-shadow: 0 24px 80px rgba(0,0,0,.28); }
.panel-head { display: flex; justify-content: space-between; gap: 1rem; align-items: end; margin-bottom: 1rem; }
.gallery-head { align-items: start; flex-direction: column; }
.folder-filter, .pager, .row-actions { display: flex; gap: .6rem; align-items: center; flex-wrap: wrap; }
.folder-filter { width: 100%; }
.chip.active { background: rgba(96,165,250,.18); color: #dbeafe; }
.grid { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); gap: 1rem; }
.card { grid-column: span 4; display: grid; gap: .75rem; padding: .9rem; border: 1px solid rgba(148,163,184,.16); border-radius: 22px; background: rgba(2,6,23,.28); }
.card-main { display: grid; gap: .75rem; background: transparent; border: 0; padding: 0; color: inherit; text-align: left; }
.card-main img, .image-btn img { width: 100%; aspect-ratio: 1 / 1; object-fit: cover; border-radius: 18px; }
.card h3 { margin: 0 0 .35rem; font-size: 1rem; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.card p { margin: 0 0 .45rem; color: #94a3b8; }
.badge { display: inline-flex; align-items: center; padding: .22rem .55rem; border-radius: 999px; background: rgba(96,165,250,.16); color: #dbeafe; font-size: .78rem; font-weight: 700; }
.badge.muted { background: rgba(148,163,184,.14); color: #cbd5e1; }
.card-meta-row { display: flex; gap: .45rem; align-items: center; flex-wrap: wrap; }
.storage-warning-chip { display: inline-flex; align-items: center; padding: .22rem .55rem; border-radius: 999px; background: rgba(248,113,113,.14); color: #fecaca; font-size: .78rem; font-weight: 700; }
.storage-warning-text { margin: 0; color: #fecaca; line-height: 1.6; }
.legacy-cover { display: grid; place-items: center; min-height: 180px; border-radius: 18px; background: linear-gradient(135deg, rgba(96,165,250,.18), rgba(167,139,250,.18)); color: #dbeafe; font-weight: 800; }
.card-actions, .folder-create { display: flex; gap: .75rem; align-items: center; justify-content: space-between; }
input, select { width: 100%; min-height: 44px; border: 1px solid rgba(148,163,184,.18); border-radius: 16px; padding: .75rem .95rem; color: #f8fafc; background: rgba(2,6,23,.4); font: inherit; }
.folder-list { display: grid; gap: .75rem; margin-top: 1rem; }
.folder-row { display: grid; gap: .5rem; padding: .85rem; border: 1px solid rgba(148,163,184,.16); border-radius: 18px; background: rgba(2,6,23,.28); }
.empty { padding: 1rem 0; color: #94a3b8; }
.error { color: #fca5a5; }
.overlay { position: fixed; inset: 0; z-index: 50; display: grid; place-items: center; padding: 1rem; background: rgba(2,6,23,.74); }
.detail-panel { max-height: calc(100vh - 32px); overflow-y: auto; }
.detail-head { display: flex; justify-content: space-between; gap: 1rem; align-items: start; }
.detail-head h3 { margin: .3rem 0 0; color: #f8fafc; }
.meta-row { display: flex; gap: .75rem; flex-wrap: wrap; color: #cbd5e1; }
.detail-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .75rem; }
.image-btn { position: relative; padding: 0; background: transparent; }
.download-chip { position: absolute; right: .6rem; bottom: .6rem; padding: .35rem .55rem; border-radius: 999px; background: rgba(15,23,42,.82); color: #fff; font-size: .78rem; }
.legacy-detail pre { white-space: pre-wrap; color: #cbd5e1; }
.lightbox-panel img { width: 100%; max-height: 85vh; object-fit: contain; border-radius: 20px; }
@media (max-width: 1080px) { .gallery-layout { grid-template-columns: 1fr; } }
@media (max-width: 960px) { .grid { grid-template-columns: 1fr 1fr; } .card { grid-column: auto; } }
@media (max-width: 640px) { .gallery-shell { padding: 24px 14px 48px; } .hero, .detail-head { flex-direction: column; } .redesigned-back-btn { width: 100%; max-width: none; } .grid, .detail-grid { grid-template-columns: 1fr; } }
</style>
