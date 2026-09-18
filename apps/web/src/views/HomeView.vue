<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchMe, getToken, type CurrentUser } from '../api/auth'

const user = ref<CurrentUser | null>(null)
const error = ref('')
const loading = ref(false)

async function load() {
  if (!getToken()) {
    user.value = null
    return
  }
  loading.value = true
  error.value = ''
  try {
    user.value = await fetchMe()
  } catch (e) {
    user.value = null
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <main class="home-shell">
    <section class="hero-section">
      <div class="hero-copy">
        <p class="eyebrow">Enterprise AI Control Tower</p>
        <h1>乐萍电商</h1>
        <p class="hero-copy-text">
          这是乐萍电商的企业级 AI 首页。你可以从这里进入工作台、乐萍智能体、内容生成和分析模块，更专注地管理业务。
        </p>
        <div class="hero-actions">
          <router-link v-if="user" class="primary-btn" to="/workspace">进入智能工作台</router-link>
          <router-link v-else class="primary-btn" to="/login">登录后开始体验</router-link>
        </div>
        <div class="session-line">
          <span v-if="loading">正在同步会话状态…</span>
          <span v-else-if="user">{{ user.username }}，欢迎回来。你的工作区已准备就绪。</span>
          <span v-else>未登录时可浏览页面，登录后可进入工作台。</span>
        </div>
        <p v-if="error" class="err">{{ error }}</p>
      </div>

    </section>

  </main>
</template>

<style scoped>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&family=Noto+Sans+SC:wght@400;500;700;800;900&display=swap');

.home-shell {
  --bg: #070b18;
  --surface: rgba(15, 23, 42, 0.78);
  --surface-alt: rgba(30, 41, 59, 0.72);
  --surface-hover: rgba(37, 99, 235, 0.14);
  --border: rgba(148, 163, 184, 0.18);
  --border-hover: rgba(96, 165, 250, 0.55);
  --text: #f8fafc;
  --text-secondary: #cbd5e1;
  --text-tertiary: #94a3b8;
  --accent: #60a5fa;
  --accent-hover: #93c5fd;
  --accent-2: #a78bfa;
  --success: #34d399;
  --error: #f87171;
  --bg-rgb: 7, 11, 24;
  --accent-rgb: 96, 165, 250;
  position: relative;
  min-height: calc(100vh - 84px);
  padding: 0 24px 64px;
  color: var(--text);
  background:
    radial-gradient(circle at 8% 0%, rgba(96, 165, 250, 0.24), transparent 28%),
    radial-gradient(circle at 92% 8%, rgba(167, 139, 250, 0.22), transparent 30%),
    linear-gradient(180deg, #070b18 0%, #0f172a 54%, #08111f 100%);
  font-family: 'Noto Sans SC', Inter, system-ui, sans-serif;
  letter-spacing: 0.02em;
  overflow: hidden;
}

.home-shell::before {
  position: absolute;
  inset: 0;
  pointer-events: none;
  content: '';
  background-image:
    linear-gradient(rgba(148, 163, 184, 0.05) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.05) 1px, transparent 1px);
  background-size: 44px 44px;
  mask-image: linear-gradient(to bottom, black, transparent 82%);
}

.hero-section,
.live-strip,
.section-block,
.workflow {
  position: relative;
  z-index: 1;
  width: min(1180px, 100%);
  margin-inline: auto;
}

.hero-section {
  display: grid;
  min-height: 560px;
  grid-template-columns: minmax(0, 1fr);
  gap: 24px;
  align-items: center;
  padding: 56px 0 24px;
}

.eyebrow {
  margin: 0 0 0.75rem;
  color: var(--accent-hover);
  font-family: Inter, 'Noto Sans SC', sans-serif;
  font-size: 0.78rem;
  font-weight: 900;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

h1,
h2,
h3,
p {
  margin-top: 0;
}

h1 {
  max-width: 880px;
  margin-bottom: 1.25rem;
  font-size: clamp(3rem, 6.9vw, 6.6rem);
  line-height: 0.98;
  letter-spacing: -0.07em;
}

h2 {
  font-size: clamp(2rem, 3.6vw, 3.65rem);
  line-height: 1.08;
  letter-spacing: -0.05em;
}

.hero-copy {
  max-width: 760px;
}

.hero-copy-text {
  color: var(--text-secondary);
  font-size: clamp(1rem, 1.4vw, 1.18rem);
  line-height: 1.9;
}

.hero-actions,
.workflow-steps {
  display: flex;
  align-items: center;
}

.hero-actions {
  flex-wrap: wrap;
  gap: 0.8rem;
  margin-top: 1.75rem;
}

.primary-btn,
.secondary-btn {
  display: inline-flex;
  min-height: 44px;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.78rem 1.1rem;
  color: var(--text);
  background: var(--surface);
  font: inherit;
  text-decoration: none;
  cursor: pointer;
  transition: transform 0.22s ease, border-color 0.22s ease, background 0.22s ease, box-shadow 0.22s ease;
}

.secondary-btn:hover {
  transform: translateY(-2px);
  border-color: var(--border-hover);
  background: var(--surface-hover);
}

.primary-btn {
  border-color: transparent;
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  box-shadow: 0 18px 45px rgba(var(--accent-rgb), 0.25);
  font-weight: 900;
}

.primary-btn:hover {
  transform: translateY(-2px) scale(1.01);
  box-shadow: 0 24px 70px rgba(var(--accent-rgb), 0.32);
}

.session-line,
.err {
  margin-top: 1rem;
}

.session-line {
  color: var(--text-tertiary);
  font-size: 0.94rem;
}

.err {
  color: var(--error);
}

.bento-card,
.workflow {
  border: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.88), rgba(15, 23, 42, 0.62));
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.28);
}

.bento-card {
  position: relative;
  overflow: hidden;
}

.bento-card::before {
  position: absolute;
  inset: 0;
  pointer-events: none;
  content: '';
  background: radial-gradient(circle at var(--mx, 50%) var(--my, 50%), rgba(96, 165, 250, 0.2), transparent 34%);
  opacity: 0;
  transition: opacity 0.2s ease;
}

.bento-card:hover::before {
  opacity: 1;
}

.bento-card p {
  color: var(--text-secondary);
  line-height: 1.75;
}

.section-block {
  padding: 1rem 0 5rem;
}

.section-heading {
  max-width: 820px;
  margin-bottom: 1.5rem;
}

.bento-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 1rem;
}

.bento-card {
  display: flex;
  min-height: 250px;
  grid-column: span 4;
  flex-direction: column;
  justify-content: space-between;
  padding: 1.45rem;
  border-radius: 26px;
  transition: transform 0.25s ease, border-color 0.25s ease, background 0.25s ease;
}

.bento-card.wide {
  grid-column: span 6;
}

.bento-card:hover {
  transform: translateY(-4px);
  border-color: var(--border-hover);
  background: var(--surface-hover);
}

.metric {
  align-self: flex-end;
  color: rgba(248, 250, 252, 0.12);
  font-size: 3.25rem;
  font-weight: 900;
  line-height: 1;
}

.badge {
  display: inline-flex;
  margin-bottom: 0.8rem;
  padding: 0.35rem 0.65rem;
  border: 1px solid var(--border);
  border-radius: 999px;
  color: var(--accent-hover);
  background: rgba(var(--accent-rgb), 0.1);
  font-size: 0.78rem;
  font-weight: 800;
}

.bento-card h3 {
  margin-bottom: 0.55rem;
  font-size: 1.22rem;
}

.card-link {
  color: var(--accent-hover);
  text-decoration: none;
  font-weight: 900;
}

.live-strip,
.workflow {
  border: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.88), rgba(15, 23, 42, 0.62));
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.28);
}

.live-strip {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(360px, 1fr);
  gap: 1.25rem;
  align-items: center;
  margin-bottom: 1rem;
  padding: 1.4rem 1.6rem;
  border-radius: 30px;
}

.live-strip-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.75rem;
}

.live-strip-grid div {
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 20px;
  background: rgba(2, 6, 23, 0.34);
}

.live-strip-grid span {
  display: block;
  margin-bottom: 0.35rem;
  color: var(--text-tertiary);
  font-size: 0.84rem;
}

.live-strip-grid b {
  font-size: 1.05rem;
}

.workflow {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(360px, 1fr);
  gap: 1.25rem;
  align-items: center;
  padding: 1.6rem;
  border-radius: 30px;
}

.workflow-steps {
  flex-wrap: wrap;
  gap: 0.7rem;
  justify-content: flex-end;
}

.workflow-steps span {
  padding: 0.72rem 0.85rem;
  border: 1px solid var(--border);
  border-radius: 999px;
  color: var(--text-secondary);
  background: rgba(2, 6, 23, 0.3);
}

.workflow-steps i {
  width: 28px;
  height: 1px;
  background: var(--border-hover);
}

.reveal {
  opacity: 0;
  transform: translateY(24px);
  transition: opacity 0.7s cubic-bezier(0.16, 1, 0.3, 1), transform 0.7s cubic-bezier(0.16, 1, 0.3, 1);
}

.reveal.in-view {
  opacity: 1;
  transform: translateY(0);
}

button:focus-visible,
a:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}

@media (max-width: 1020px) {
  .hero-section,
  .workflow {
    grid-template-columns: 1fr;
  }

  .live-strip,
  .workflow {
    grid-template-columns: 1fr;
  }

  .live-strip-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .bento-card,
  .bento-card.wide {
    grid-column: span 6;
  }

  .workflow-steps {
    justify-content: flex-start;
  }
}

@media (max-width: 720px) {
  .home-shell {
    padding: 0 14px 48px;
  }

  .hero-section {
    min-height: auto;
    padding: 42px 0;
  }

  .hero-actions {
    align-items: stretch;
    flex-direction: column;
  }

  .primary-btn,
  .secondary-btn {
    width: 100%;
  }

  .live-strip-grid,
  .bento-grid {
    grid-template-columns: 1fr;
  }

  .bento-card,
  .bento-card.wide {
    grid-column: 1 / -1;
  }

  .workflow-steps i {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    animation-duration: 0.01ms !important;
    transition-duration: 0.01ms !important;
    scroll-behavior: auto !important;
  }

  .reveal {
    opacity: 1;
    transform: none;
  }
}
</style>
