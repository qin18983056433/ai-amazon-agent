<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchAdminHistoryGroups, type AdminHistoryGroup } from '../api/imageHistory'

const router = useRouter()
const users = ref<AdminHistoryGroup[]>([])
const loading = ref(false)
const error = ref('')
const keyword = ref('')

async function loadData() {
  loading.value = true
  error.value = ''
  try {
    users.value = await fetchAdminHistoryGroups()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载用户目录失败'
  } finally {
    loading.value = false
  }
}

const filteredUsers = computed(() => {
  const query = keyword.value.trim().toLowerCase()
  if (!query) return users.value
  return users.value.filter(user => user.username.toLowerCase().includes(query))
})

function openUser(username: string) {
  void router.push({ name: 'workspace-admin-history-user', params: { username } })
}

function openUserManagement() {
  void router.push({ name: 'workspace-admin-users' })
}

function goBack() {
  if (window.history.length > 1) {
    router.back()
    return
  }
  void router.push('/workspace')
}

onMounted(loadData)
</script>

<template>
  <main class="admin-shell">
    <section class="hero">
      <div>
        <p class="eyebrow">Admin Center</p>
        <h1>历史记录管理</h1>
        <p>每个用户作为一个文件夹入口，点击后查看该用户的全部历史记录卡片。</p>
      </div>
      <div class="hero-actions">
        <button class="ghost-btn" type="button" @click="openUserManagement">用户管理</button>
        <button class="back-link" type="button" @click="goBack">返回</button>
      </div>
    </section>

    <section class="toolbar">
      <input v-model="keyword" type="text" class="search-input" placeholder="搜索用户名" />
    </section>

    <section v-if="loading" class="state">正在加载用户目录…</section>
    <section v-else-if="error" class="state error">{{ error }}</section>
    <section v-else class="folder-grid">
      <button v-for="user in filteredUsers" :key="user.username" type="button" class="folder-card" @click="openUser(user.username)">
        <div class="folder-icon">📁</div>
        <strong>{{ user.username }}</strong>
        <span>共 {{ user.total_count }} 条记录</span>
        <small>{{ user.flux_count + user.image_count }} 图片 / {{ user.video_count }} 视频</small>
        <small>{{ user.latest_at || '暂无最近时间' }}</small>
      </button>
      <div v-if="!filteredUsers.length" class="empty">未找到匹配用户。</div>
    </section>
  </main>
</template>

<style scoped>
.admin-shell { width:min(1440px, calc(100% - 32px)); margin:0 auto; padding:32px 0 64px; color:#f8fafc; }
.hero { display:flex; align-items:end; justify-content:space-between; gap:1rem; margin-bottom:1rem; }
.hero-actions { display:flex; gap:.75rem; }
.eyebrow { color:#93c5fd; font-size:.78rem; font-weight:900; letter-spacing:.14em; text-transform:uppercase; }
h1 { margin:0 0 .75rem; font-size:clamp(2rem, 4vw, 3.5rem); }
p { color:#cbd5e1; line-height:1.8; }
.back-link, .ghost-btn { border:1px solid rgba(148,163,184,.18); border-radius:999px; padding:.72rem 1rem; background:rgba(15,23,42,.86); color:#fff; font:inherit; cursor:pointer; }
.toolbar { display:flex; gap:.75rem; margin-bottom:1rem; }
.search-input { width:100%; min-height:44px; border:1px solid rgba(148,163,184,.18); border-radius:16px; padding:.75rem .95rem; color:#f8fafc; background:rgba(2,6,23,.4); }
.folder-grid { display:grid; grid-template-columns:repeat(12, minmax(0,1fr)); gap:1rem; }
.folder-card { grid-column:span 4; display:grid; gap:.5rem; justify-items:start; border:1px solid rgba(148,163,184,.18); border-radius:24px; padding:1.1rem; background:rgba(15,23,42,.86); color:#fff; text-align:left; cursor:pointer; }
.folder-icon { font-size:1.5rem; }
.folder-card span, .folder-card small { color:#94a3b8; }
.state { padding:1rem 0; color:#cbd5e1; }
.error { color:#fca5a5; }
.empty { padding:.5rem 0; color:#94a3b8; }
@media (max-width: 960px) { .hero, .toolbar, .hero-actions { flex-direction:column; align-items:stretch; } .folder-card { grid-column:1 / -1; } }
</style>
