<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { clearToken, fetchMe, hasToken, type CurrentUser } from './api/auth'
import FeedbackWidget from './components/FeedbackWidget.vue'
import { moduleForPath, recordPageView } from './api/productAnalytics'

const router = useRouter()
const route = useRoute()
const user = ref<CurrentUser | null>(null)
const authBanner = ref('')
const isEmbed = computed(() => String(route.query.embed || '') === '1')
let lastTrackedPage = ''

function trackCurrentPage() {
  if (!user.value) return
  const key = `${user.value.id}:${route.fullPath}`
  if (key === lastTrackedPage) return
  lastTrackedPage = key
  void recordPageView(moduleForPath(route.path), route.fullPath).catch(() => undefined)
}

async function loadUser() {
  if (!hasToken()) {
    user.value = null
    authBanner.value = ''
    return
  }
  try {
    user.value = await fetchMe()
    authBanner.value = ''
    trackCurrentPage()
  } catch (err) {
    user.value = null
    authBanner.value = err instanceof Error ? err.message : '会话已失效，请重新登录'
    await router.push('/login')
  }
}

async function logout() {
  clearToken()
  user.value = null
  authBanner.value = ''
  await router.push('/login')
  window.dispatchEvent(new Event('auth-changed'))
}

function handleAuthChanged() {
  lastTrackedPage = ''
  void loadUser()
}

function handleAuthRestored() {
  authBanner.value = ''
}

function handleAuthExpired(event: Event) {
  const detail = (event as CustomEvent<{ message?: string }>).detail
  authBanner.value = detail?.message ?? '会话已失效，请重新登录'
  clearToken()
  user.value = null
  void router.push('/login')
}

onMounted(() => {
  void loadUser()
  window.addEventListener('auth-changed', handleAuthChanged)
  window.addEventListener('auth-restored', handleAuthRestored)
  window.addEventListener('auth-expired', handleAuthExpired as EventListener)
})

watch(() => route.fullPath, () => trackCurrentPage())

onUnmounted(() => {
  window.removeEventListener('auth-changed', handleAuthChanged)
  window.removeEventListener('auth-restored', handleAuthRestored)
  window.removeEventListener('auth-expired', handleAuthExpired as EventListener)
})
</script>

<template>
  <div class="layout" :class="{ 'embed-layout': isEmbed }">
    <header v-if="!isEmbed" class="header">
      <RouterLink class="brand" to="/">
        <span class="brand-mark">LE</span>
        <span class="brand-copy">
          <strong>乐萍电商</strong>
          <small>AI Workspace</small>
        </span>
      </RouterLink>
      <div class="header-actions">
        <div v-if="user" class="user-pill" :class="{ admin: user.is_superuser }" :title="user.is_superuser ? '当前账号为管理员' : '当前账号为普通用户'">
          <span class="role-dot"></span>
          <span class="user-name">{{ user.username }}</span>
          <strong>{{ user.is_superuser ? '管理员' : '普通用户' }}</strong>
          <span v-if="user.is_superuser" class="admin-badge">ADMIN</span>
        </div>
        <nav class="nav">
          <RouterLink to="/">首页</RouterLink>
          <RouterLink to="/workspace">工作台</RouterLink>
          <RouterLink to="/agent">乐萍智能体</RouterLink>
          <RouterLink v-if="user" to="/workspace/account">账号设置</RouterLink>
          <RouterLink v-if="user?.is_superuser" to="/workspace/admin-users" class="admin-link">用户管理</RouterLink>
          <RouterLink v-if="user?.is_superuser" to="/workspace/admin-history" class="admin-link">历史记录管理</RouterLink>
          <RouterLink v-if="user?.is_superuser" to="/workspace/admin-analytics" class="admin-link">使用与反馈</RouterLink>
          <button v-if="user" type="button" class="nav-button" @click="logout">退出</button>
          <RouterLink v-else to="/login">登录</RouterLink>
        </nav>
      </div>
    </header>
    <main class="main">
      <div v-if="authBanner && !isEmbed" class="auth-banner">{{ authBanner }}</div>
      <RouterView />
    </main>
    <FeedbackWidget v-if="!isEmbed" :authenticated="Boolean(user)" />
  </div>
</template>

<style scoped>
.layout {
  min-height: 100vh;
  color: #f8fafc;
  background: #070b18;
  font-family: 'Noto Sans SC', Inter, system-ui, sans-serif;
}
.header {
  box-sizing: border-box;
  position: sticky;
  top: 0;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  width: min(1180px, calc(100% - 32px));
  min-height: 72px;
  margin: 12px auto 0;
  padding: 0.72rem 0.85rem 0.72rem 1rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 22px;
  background:
    linear-gradient(135deg, rgba(15, 23, 42, 0.88), rgba(15, 23, 42, 0.58)),
    radial-gradient(circle at 18% 0%, rgba(96, 165, 250, 0.18), transparent 34%);
  box-shadow: 0 18px 55px rgba(0, 0, 0, 0.26);
  backdrop-filter: blur(14px);
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 0.72rem;
  min-width: 0;
  color: inherit;
  text-decoration: none;
}
.brand-mark {
  display: grid;
  width: 42px;
  height: 42px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(96, 165, 250, 0.55);
  border-radius: 15px;
  background: linear-gradient(135deg, rgba(96, 165, 250, 0.28), rgba(167, 139, 250, 0.22));
  box-shadow: 0 0 34px rgba(96, 165, 250, 0.2);
  color: #eff6ff;
  font-weight: 900;
}
.brand-copy {
  display: grid;
  gap: 0.12rem;
}
.brand-copy strong {
  line-height: 1;
  font-size: 0.98rem;
  letter-spacing: -0.02em;
}
.brand-copy small {
  color: #94a3b8;
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}
.header-actions {
  display: inline-flex;
  align-items: center;
  gap: 0.65rem;
}
.user-pill {
  display: inline-flex;
  min-height: 42px;
  align-items: center;
  gap: 0.5rem;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 999px;
  padding: 0.35rem 0.72rem;
  color: #cbd5e1;
  background: rgba(2, 6, 23, 0.36);
  font-size: 0.86rem;
}
.user-pill.admin {
  border-color: rgba(251, 191, 36, 0.38);
  background: linear-gradient(135deg, rgba(251, 191, 36, 0.14), rgba(96, 165, 250, 0.1));
}
.role-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #34d399;
  box-shadow: 0 0 18px rgba(52, 211, 153, 0.5);
}
.user-pill.admin .role-dot {
  background: #fbbf24;
  box-shadow: 0 0 18px rgba(251, 191, 36, 0.55);
}
.user-name {
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.user-pill strong {
  color: #f8fafc;
  font-size: 0.78rem;
}
.admin-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 22px;
  margin-left: 0.15rem;
  border-radius: 999px;
  padding: 0.12rem 0.45rem;
  color: #111827;
  background: linear-gradient(135deg, #fbbf24, #fde68a);
  font-size: 0.68rem;
  font-weight: 900;
  letter-spacing: 0.08em;
}
.nav {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.28rem;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 999px;
  background: rgba(2, 6, 23, 0.36);
}
.nav a,
.nav-button,
.admin-link {
  min-height: 38px;
  border: 0;
  border-radius: 999px;
  padding: 0.52rem 0.82rem;
  color: #cbd5e1;
  background: transparent;
  text-decoration: none;
  font: inherit;
  font-size: 0.9rem;
  cursor: pointer;
  transition: color 0.2s ease, background 0.2s ease, transform 0.2s ease;
}
.nav a:hover,
.nav-button:hover,
.admin-link:hover {
  color: #f8fafc;
  background: rgba(96, 165, 250, 0.12);
  transform: translateY(-1px);
}
.nav a.router-link-active {
  color: #f8fafc;
  background: linear-gradient(135deg, rgba(96, 165, 250, 0.36), rgba(167, 139, 250, 0.26));
  box-shadow: inset 0 0 0 1px rgba(147, 197, 253, 0.18);
}
.main {
  width: 100%;
}
.auth-banner {
  width: min(1180px, calc(100% - 32px));
  margin: 14px auto 0;
  border: 1px solid rgba(251, 191, 36, 0.32);
  border-radius: 16px;
  padding: 0.85rem 1rem;
  background: linear-gradient(135deg, rgba(251, 191, 36, 0.16), rgba(96, 165, 250, 0.12));
  color: #fde68a;
  font-size: 0.92rem;
  font-weight: 700;
}
@media (max-width: 720px) {
  .header {
    width: min(100% - 20px, 1180px);
    align-items: stretch;
    flex-direction: column;
    border-radius: 18px;
  }
  .header-actions {
    display: grid;
    width: 100%;
    gap: 0.65rem;
  }
  .user-pill {
    justify-content: center;
  }
  .nav {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(74px, 1fr));
    width: 100%;
  }
  .nav a,
  .nav-button {
    text-align: center;
  }
}
</style>
