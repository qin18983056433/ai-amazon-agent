<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { clearToken, fetchMe, hasToken, type CurrentUser } from './api/auth'
import FeedbackWidget from './components/FeedbackWidget.vue'
import AppHeader from './components/AppHeader.vue'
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
    <AppHeader v-if="!isEmbed" :user="user" @logout="logout" />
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
</style>
