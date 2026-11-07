<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import ModelVersionBadge from './ModelVersionBadge.vue'

const props = defineProps<{ user: { username: string; is_superuser: boolean } | null }>()
const emit = defineEmits<{ logout: [] }>()
const route = useRoute()
const open = ref<'admin' | 'account' | null>(null)
const root = ref<HTMLElement | null>(null)
const adminButton = ref<HTMLButtonElement | null>(null)
const accountButton = ref<HTMLButtonElement | null>(null)
const adminActive = computed(() => route.path.startsWith('/workspace/admin-'))
const workspaceActive = computed(() => route.path.startsWith('/workspace') && !adminActive.value && route.path !== '/workspace/account')
const initial = computed(() => Array.from(props.user?.username.trim() || '?')[0]?.toUpperCase())
const adminLinks = [
  { to: '/workspace/admin-users', title: '用户管理', note: '用户、用户组与功能权限', icon: 'users' },
  { to: '/workspace/admin-compute', title: '模型与算力', note: '模型状态、显卡与任务队列', icon: 'chip' },
  { to: '/workspace/admin-history', title: '历史记录管理', note: '查看与管理工作记录', icon: 'history' },
  { to: '/workspace/admin-analytics', title: '使用与反馈', note: '使用统计与用户反馈', icon: 'chart' },
]
const icons: Record<string, string> = {
  users: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m20 0v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',
  chip: 'M9 3v3m6-3v3m-6 12v3m6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3M7 6h10a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1Zm2 3h6v6H9Z',
  history: 'M3 11a9 9 0 1 1 2.7 7M3 4v7h7m2-4v5l3 2',
  chart: 'M4 3v17h17M8 16v-4m5 4V8m5 8V5',
}
function toggle(menu: 'admin' | 'account') { open.value = open.value === menu ? null : menu }
function closeOutside(event: PointerEvent) { if (event.target instanceof Node && !root.value?.contains(event.target)) open.value = null }
function closeOnFocusLeave(event: FocusEvent) { if (event.relatedTarget instanceof Node && !root.value?.contains(event.relatedTarget)) open.value = null }
function escapeMenu(event: KeyboardEvent) {
  if (event.key !== 'Escape' || !open.value) return
  const button = open.value === 'admin' ? adminButton.value : accountButton.value
  open.value = null
  button?.focus()
}
function logout() { open.value = null; emit('logout') }
watch(() => route.fullPath, () => { open.value = null })
watch(() => props.user, () => { open.value = null })
onMounted(() => { document.addEventListener('pointerdown', closeOutside) })
onUnmounted(() => { document.removeEventListener('pointerdown', closeOutside) })
</script>

<template>
  <header ref="root" class="app-header" @keydown="escapeMenu" @focusout="closeOnFocusLeave">
    <RouterLink class="brand" to="/" aria-label="乐萍电商首页" @click="open = null">
      <span class="brand-mark">LE<span></span></span>
      <span class="brand-copy"><strong>乐萍电商</strong><small>AI WORKSPACE</small></span>
    </RouterLink>
    <nav class="primary-nav" aria-label="主要导航">
      <RouterLink to="/" :class="{ selected: route.path === '/' }" @click="open = null">首页</RouterLink>
      <RouterLink to="/workspace" :class="{ selected: workspaceActive }" @click="open = null">工作台</RouterLink>
      <RouterLink to="/agent" :class="{ selected: route.path === '/agent' }" @click="open = null">乐萍智能体<span class="ai-tag">AI</span></RouterLink>
    </nav>
    <div class="header-tools">
      <div v-if="user?.is_superuser" class="dropdown">
        <button ref="adminButton" class="admin-trigger" :class="{ selected: adminActive || open === 'admin' }" type="button" :aria-expanded="open === 'admin'" aria-controls="header-admin-panel" @click="toggle('admin')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 3 7v5c0 5 9 9 9 9s9-4 9-9V7l-9-4Zm0 5v6m0 3h.01" /></svg>
          管理中心<ModelVersionBadge /><svg class="chevron" :class="{ rotated: open === 'admin' }" viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5" /></svg>
        </button>
        <nav v-if="open === 'admin'" id="header-admin-panel" class="dropdown-panel admin-panel" aria-label="管理功能">
          <div class="panel-label">管理员工作区</div>
          <RouterLink v-for="item in adminLinks" :key="item.to" :to="item.to" class="admin-item" :class="{ current: route.path.startsWith(item.to) }" @click="open = null">
            <span class="item-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons[item.icon]" /></svg></span>
            <span><strong>{{ item.title }}</strong><small>{{ item.note }}</small></span>
          </RouterLink>
        </nav>
      </div>
      <div v-if="user" class="dropdown account-dropdown">
        <button ref="accountButton" type="button" class="account-trigger" :aria-label="`${user.username} 的账号菜单`" :aria-expanded="open === 'account'" aria-controls="header-account-panel" @click="toggle('account')">
          <span class="avatar">{{ initial }}</span><span class="account-copy"><strong :title="user.username">{{ user.username }}</strong><small>{{ user.is_superuser ? '管理员' : '团队成员' }}</small></span>
          <svg class="chevron" :class="{ rotated: open === 'account' }" viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5" /></svg>
        </button>
        <div v-if="open === 'account'" id="header-account-panel" class="dropdown-panel account-panel">
          <div class="account-heading"><strong>{{ user.username }}</strong><small>{{ user.is_superuser ? '管理员账号' : '团队成员账号' }}</small></div>
          <RouterLink to="/workspace/account" @click="open = null"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 21v-2a7 7 0 0 0-14 0v2M17 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z" /></svg>账号设置</RouterLink>
          <button type="button" class="logout" @click="logout"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4H4v16h5m5-12 4 4-4 4M8 12h12" /></svg>退出登录</button>
        </div>
      </div>
      <RouterLink v-else class="login-link" to="/login">登录工作区 <span aria-hidden="true">↗</span></RouterLink>
    </div>
  </header>
</template>

<style scoped>
.app-header { box-sizing: border-box; position: sticky; top: 12px; z-index: 50; display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 24px; width: min(1440px, calc(100% - 48px)); min-height: 80px; margin: 16px auto 0; padding: 14px 22px; color: #e5edf8; border: 1px solid #263348; border-radius: 18px; background: rgba(13, 22, 38, .96); box-shadow: 0 12px 36px #0003; backdrop-filter: blur(18px); }
.brand { display: flex; gap: 12px; align-items: center; width: fit-content; color: inherit; text-decoration: none; white-space: nowrap; }
.brand-mark { position: relative; display: grid; place-items: center; flex: 0 0 42px; width: 42px; height: 42px; border-radius: 12px; border: 1px solid #517dba; background: linear-gradient(140deg, #2b5181, #22334e); color: #e7f3ff; font-size: 16px; font-weight: 800; letter-spacing: -.05em; }.brand-mark span { position: absolute; right: -3px; bottom: -3px; width: 8px; height: 8px; border: 3px solid #101b2d; border-radius: 50%; background: #80d6c4; }
.brand-copy { display: grid; gap: 6px; }.brand-copy strong { font-size: 17px; line-height: 1.1; letter-spacing: .08em; }.brand-copy small { font-size: 9px; letter-spacing: .2em; color: #7f96b3; }
.primary-nav { display: flex; align-items: center; gap: 6px; padding: 4px; border-radius: 12px; background: #081221; border: 1px solid #1c2c41; }
.primary-nav a { display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 38px; padding: 0 17px; border-radius: 8px; color: #91a6bf; text-decoration: none; font-size: 14px; white-space: nowrap; transition: background .15s, color .15s; }.primary-nav a:hover { background: #14243a; color: #eef6ff; }.primary-nav a.selected { background: #21364f; color: #f0f7ff; box-shadow: inset 0 0 0 1px #37516c; }.ai-tag { font-size: 9px; color: #84c2e8; padding: 2px 4px; border: 1px solid #35516c; border-radius: 4px; }
.header-tools { display: flex; align-items: center; justify-content: flex-end; gap: 16px; min-width: 0; }.dropdown { position: relative; }.app-header button { font-family: inherit; cursor: pointer; }.app-header svg { flex-shrink: 0; width: 18px; height: 18px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.admin-trigger { display: flex; align-items: center; gap: 8px; min-height: 40px; padding: 0 10px; border: 1px solid transparent; border-radius: 9px; background: transparent; color: #9eafc6; font-size: 13px; white-space: nowrap; }.admin-trigger:hover, .admin-trigger.selected { color: #bcd5f5; background: #192c44; border-color: #304660; }.app-header .chevron { width: 14px; height: 14px; color: #748aa5; transition: transform .15s; }.chevron.rotated { transform: rotate(180deg); }
.account-dropdown { padding-left: 16px; border-left: 1px solid #29374b; }.account-trigger { display: flex; align-items: center; gap: 10px; padding: 3px; border: 1px solid transparent; border-radius: 10px; color: inherit; background: transparent; text-align: left; }.account-trigger:hover, .account-trigger[aria-expanded=true] { background: #1a2b41; }.avatar { display: grid; place-items: center; width: 36px; height: 36px; flex-shrink: 0; border-radius: 11px; border: 1px solid #436a70; color: #c2eee5; background: #24434b; font-size: 15px; font-weight: 600; }.account-copy { display: grid; gap: 4px; min-width: 0; }.account-copy strong { max-width: 100px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; font-weight: 500; }.account-copy small { color: #8094ae; font-size: 11px; }
.dropdown-panel { position: absolute; top: calc(100% + 15px); right: 0; box-sizing: border-box; padding: 8px; border-radius: 14px; border: 1px solid #314159; background: #111e30; box-shadow: 0 18px 50px #0007; }.admin-panel { width: 280px; }.panel-label { padding: 9px 12px 11px; color: #7b92af; font-size: 11px; letter-spacing: .1em; }.admin-item { display: flex; gap: 12px; align-items: center; padding: 11px 10px; border-radius: 9px; color: #d5e1f1; text-decoration: none; }.admin-item:hover, .admin-item.current { background: #21364f; }.item-icon { display: grid; place-items: center; width: 34px; height: 34px; flex-shrink: 0; border-radius: 9px; background: #263f5a; color: #9cbde8; }.admin-item strong { display: block; font-size: 13px; font-weight: 500; }.admin-item small { display: block; margin-top: 5px; color: #89a0bb; font-size: 11px; }
.account-panel { width: 220px; }.account-heading { display: grid; gap: 5px; padding: 10px 12px 14px; margin-bottom: 6px; border-bottom: 1px solid #2a3b51; overflow-wrap: anywhere; }.account-heading strong { font-size: 13px; }.account-heading small { font-size: 11px; color: #8fa4bc; }.account-panel a, .account-panel button { display: flex; align-items: center; gap: 12px; box-sizing: border-box; width: 100%; padding: 12px; color: #c8d9ed; text-decoration: none; border: 0; border-radius: 8px; background: transparent; font-size: 13px; text-align: left; }.account-panel a:hover { background: #21364f; }.account-panel .logout { color: #df9da8; }.logout:hover { background: #442b3b; }
.login-link { display: flex; align-items: center; gap: 15px; padding: 11px 16px; border: 1px solid #416388; border-radius: 9px; color: #d3e8ff; text-decoration: none; font-size: 13px; white-space: nowrap; background: #1d3552; }
.app-header :is(a, button):focus-visible { outline: 2px solid #84bfff; outline-offset: 3px; }
@media (max-width: 1120px) { .app-header { gap: 14px; padding-inline: 16px; }.primary-nav a { padding-inline: 12px; }.header-tools { gap: 10px; }.account-copy { display: none; }.account-dropdown { padding-left: 10px; } }
@media (max-width: 760px) { .app-header { grid-template-columns: minmax(0, 1fr) auto; gap: 14px 10px; width: calc(100% - 24px); margin-top: 12px; padding: 14px; border-radius: 16px; top: 8px; }.primary-nav { grid-column: 1 / -1; grid-row: 2; justify-content: center; }.primary-nav a { flex: 1; padding-inline: 8px; }.header-tools { grid-column: 2; grid-row: 1; gap: 8px; }.brand-copy strong { font-size: 15px; }.brand-copy small { font-size: 8px; letter-spacing: .12em; }.brand-mark { flex-basis: 36px; width: 36px; height: 36px; }.brand { gap: 9px; }.admin-trigger { padding-inline: 7px; font-size: 12px; gap: 5px; }.admin-trigger > svg:first-child { display: none; }.account-dropdown { padding-left: 8px; }.account-trigger { gap: 3px; }.admin-panel { position: fixed; top: 76px; left: 24px; right: 24px; width: auto; }.account-panel { right: -1px; } }
@media (max-width: 360px) { .brand-copy small { display: none; }.brand-copy strong { font-size: 13px; }.brand { gap: 6px; }.header-tools { gap: 3px; }.account-dropdown { padding-left: 5px; }.account-trigger .chevron { display: none; } }
@media (prefers-reduced-motion: reduce) { .app-header * { transition: none !important; } }
</style>
