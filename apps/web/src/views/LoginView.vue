<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchMe, forgotPassword, login, loginWithEmail, requestEmailCode } from '../api/auth'

const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')
const email = ref('')
const emailCode = ref('')
const mode = ref<'password' | 'email' | 'register'>('password')
const codeSending = ref(false)
const codeMessage = ref('')
const showForgotDialog = ref(false)
const forgotEmail = ref('')
const forgotCode = ref('')
const forgotPasswordValue = ref('')
const forgotShowPassword = ref(false)
const forgotError = ref('')
const forgotMessage = ref('')
const forgotCodeSending = ref(false)
const forgotSubmitting = ref(false)
const error = ref('')
const submitting = ref(false)
const ready = ref(false)

async function onSubmit() {
  error.value = ''
  if (mode.value === 'register') {
    error.value = '注册新账号请联系管理员。'
    return
  }
  submitting.value = true
  try {
    if (mode.value === 'email') {
      await loginWithEmail(email.value.trim(), emailCode.value.trim())
    } else {
      await login(username.value.trim(), password.value)
    }
    await fetchMe().catch(() => null)
    const redirect = typeof route.query.redirect === 'string' && route.query.redirect.startsWith('/') ? route.query.redirect : '/workspace'
    await router.push(redirect)
    window.dispatchEvent(new Event('auth-changed'))
  } catch (e) {
    error.value = e instanceof Error ? e.message : '登录失败'
  } finally {
    submitting.value = false
  }
}

async function sendLoginCode() {
  codeSending.value = true
  error.value = ''
  codeMessage.value = ''
  try {
    codeMessage.value = await requestEmailCode(email.value.trim(), 'login')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '验证码发送失败'
  } finally {
    codeSending.value = false
  }
}

async function sendForgotCode() {
  forgotCodeSending.value = true
  forgotError.value = ''
  forgotMessage.value = ''
  try {
    forgotMessage.value = await requestEmailCode(forgotEmail.value.trim(), 'reset')
  } catch (e) {
    forgotError.value = e instanceof Error ? e.message : '验证码发送失败'
  } finally {
    forgotCodeSending.value = false
  }
}

async function submitForgotPassword() {
  forgotError.value = ''
  forgotSubmitting.value = true
  try {
    await forgotPassword(forgotEmail.value.trim(), forgotCode.value.trim(), forgotPasswordValue.value)
    showForgotDialog.value = false
    forgotEmail.value = ''
    forgotCode.value = ''
    forgotPasswordValue.value = ''
    forgotShowPassword.value = false
    password.value = ''
    mode.value = 'password'
    error.value = '密码已重置，请使用新密码重新登录'
  } catch (e) {
    forgotError.value = e instanceof Error ? e.message : '重置密码失败'
  } finally {
    forgotSubmitting.value = false
  }
}

onMounted(() => {
  requestAnimationFrame(() => {
    ready.value = true
  })
})
</script>

<template>
  <main class="login-shell" :class="{ ready }">
    <section class="login-hero">
      <div class="hero-copy reveal-card">
        <p class="eyebrow">Secure AI Workspace</p>
        <h1>欢迎回到你的智能工作区</h1>
        <p>
          登录后继续管理资料、生成草稿、追踪任务状态。所有操作从一个清晰、安全、可扩展的入口开始。
        </p>
        <div class="trust-grid">
          <span>Encrypted Session</span>
          <span>Team Workspace</span>
          <span>AI Assisted Flow</span>
        </div>
      </div>

      <div class="login-card reveal-card">
        <div class="card-glow"></div>
        <div class="panel-header">
          <span></span><span></span><span></span>
          <strong>Account Access</strong>
        </div>

        <div class="form-heading">
          <p class="eyebrow">{{ mode === 'register' ? 'Create account' : 'Sign in' }}</p>
          <h2>{{ mode === 'register' ? '申请新账号' : '登录控制台' }}</h2>
          <p>{{ mode === 'register' ? '公司账号统一由管理员创建并分配权限。' : mode === 'email' ? '使用已绑定邮箱接收验证码登录。' : '请输入用户名和密码进入工作台。' }}</p>
        </div>

        <div class="mode-switch" role="tablist" aria-label="账号操作">
          <button type="button" :class="{ active: mode === 'password' }" @click="mode = 'password'; error = ''">密码登录</button>
          <button type="button" :class="{ active: mode === 'email' }" @click="mode = 'email'; error = ''">邮箱登录</button>
          <button type="button" :class="{ active: mode === 'register' }" @click="mode = 'register'">注册</button>
        </div>

        <form v-if="mode !== 'register'" @submit.prevent="onSubmit">
          <label v-if="mode === 'password'">
            <span>用户名</span>
            <input v-model="username" type="text" autocomplete="username" placeholder="至少 3 个字符" required />
          </label>
          <label v-if="mode === 'password'">
            <span>密码</span>
            <input
              v-model="password"
              type="password"
              autocomplete="current-password"
              placeholder="至少 6 个字符"
              required
            />
          </label>
          <label v-if="mode === 'email'">
            <span>已绑定邮箱</span>
            <input v-model="email" type="email" autocomplete="email" placeholder="name@example.com" required />
          </label>
          <label v-if="mode === 'email'">
            <span>邮箱验证码</span>
            <div class="code-row">
              <input v-model="emailCode" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="6 位验证码" required />
              <button type="button" class="ghost-btn code-btn" :disabled="codeSending || !email.trim()" @click="sendLoginCode">{{ codeSending ? '发送中…' : '发送验证码' }}</button>
            </div>
          </label>
          <p v-if="codeMessage" class="ok-message">{{ codeMessage }}</p>
          <div class="action-row">
            <button type="button" class="link-btn" @click="showForgotDialog = true">忘记密码</button>
          </div>
          <p v-if="error" class="err">{{ error }}</p>
          <button class="submit-btn" type="submit" :disabled="submitting">
            <span>{{ submitting ? '处理中…' : mode === 'email' ? '验证码登录' : '登录并进入' }}</span>
            <i aria-hidden="true">→</i>
          </button>
        </form>

        <div v-else class="registration-disabled">
          <strong>注册新账号请联系管理员。</strong>
          <p>管理员可在“工作台 → 用户管理”中创建账号、绑定邮箱并分配模块权限。</p>
          <button type="button" class="submit-btn" @click="mode = 'password'">返回登录</button>
        </div>

        <div class="sub-note">
          <span></span>
          <p>{{ mode === 'register' ? '已有账号可返回密码登录或邮箱验证码登录。' : '邮箱登录仅适用于已经绑定邮箱的账号。' }}</p>
        </div>
      </div>
    </section>

    <div v-if="showForgotDialog" class="forgot-mask" @click.self="showForgotDialog = false">
      <div class="forgot-dialog reveal-card">
        <div class="forgot-header">
          <h3>重置密码</h3>
          <button type="button" class="close-btn" @click="showForgotDialog = false">✕</button>
        </div>
        <label>
          <span>已绑定邮箱</span>
          <input v-model="forgotEmail" type="email" autocomplete="email" placeholder="请输入已绑定邮箱" />
        </label>
        <label>
          <span>邮箱验证码</span>
          <div class="code-row">
            <input v-model="forgotCode" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="6 位验证码" />
            <button type="button" class="ghost-btn code-btn" :disabled="forgotCodeSending || !forgotEmail.trim()" @click="sendForgotCode">{{ forgotCodeSending ? '发送中…' : '发送验证码' }}</button>
          </div>
        </label>
        <label>
          <span>新密码</span>
          <input v-model="forgotPasswordValue" :type="forgotShowPassword ? 'text' : 'password'" autocomplete="new-password" placeholder="请输入新密码" />
        </label>
        <button type="button" class="link-btn forgot-toggle" @click="forgotShowPassword = !forgotShowPassword">
          {{ forgotShowPassword ? '隐藏密码' : '显示密码' }}
        </button>
        <p v-if="forgotMessage" class="ok-message">{{ forgotMessage }}</p>
        <p v-if="forgotError" class="err">{{ forgotError }}</p>
        <div class="forgot-actions">
          <button type="button" class="ghost-btn" @click="showForgotDialog = false">取消</button>
          <button type="button" class="submit-btn" :disabled="forgotSubmitting" @click="submitForgotPassword">
            <span>{{ forgotSubmitting ? '重置中…' : '确认重置' }}</span>
            <i aria-hidden="true">→</i>
          </button>
        </div>
      </div>
    </div>
  </main>
</template>

<style scoped>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&family=Noto+Sans+SC:wght@400;500;700;800;900&display=swap');

.login-shell {
  --bg: #070b18;
  --surface: rgba(15, 23, 42, 0.82);
  --surface-strong: rgba(15, 23, 42, 0.94);
  --border: rgba(148, 163, 184, 0.18);
  --border-hover: rgba(96, 165, 250, 0.55);
  --text: #f8fafc;
  --text-secondary: #cbd5e1;
  --text-tertiary: #94a3b8;
  --accent: #60a5fa;
  --accent-hover: #93c5fd;
  --accent-2: #a78bfa;
  --error: #f87171;
  --accent-rgb: 96, 165, 250;
  position: relative;
  min-height: calc(100vh - 84px);
  padding: 32px 24px 64px;
  color: var(--text);
  background:
    radial-gradient(circle at 12% 12%, rgba(96, 165, 250, 0.22), transparent 30%),
    radial-gradient(circle at 86% 16%, rgba(167, 139, 250, 0.2), transparent 32%),
    linear-gradient(180deg, #070b18 0%, #0f172a 58%, #08111f 100%);
  font-family: 'Noto Sans SC', Inter, system-ui, sans-serif;
  letter-spacing: 0.02em;
  overflow: hidden;
}

.login-shell::before {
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

.login-hero {
  position: relative;
  z-index: 1;
  display: grid;
  width: min(1180px, 100%);
  min-height: 620px;
  grid-template-columns: minmax(0, 1fr) minmax(380px, 440px);
  gap: clamp(28px, 6vw, 86px);
  align-items: center;
  margin-inline: auto;
}

.hero-copy,
.login-card {
  opacity: 0;
  transform: translateY(22px);
  transition: opacity 0.75s cubic-bezier(0.16, 1, 0.3, 1), transform 0.75s cubic-bezier(0.16, 1, 0.3, 1);
}

.login-shell.ready .hero-copy,
.login-shell.ready .login-card {
  opacity: 1;
  transform: translateY(0);
}

.login-shell.ready .login-card {
  transition-delay: 0.12s;
}

.reveal-card {
  border: 1px solid var(--border);
  border-radius: 30px;
  background: var(--surface);
  box-shadow: 0 24px 90px rgba(0, 0, 0, 0.34);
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
p {
  margin-top: 0;
}

h1 {
  max-width: 780px;
  margin-bottom: 1.2rem;
  font-size: clamp(3rem, 6.8vw, 6.25rem);
  line-height: 0.98;
  letter-spacing: -0.07em;
}

.hero-copy > p:not(.eyebrow) {
  max-width: 680px;
  color: var(--text-secondary);
  font-size: clamp(1rem, 1.35vw, 1.16rem);
  line-height: 1.9;
}

.trust-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem;
  margin-top: 1.7rem;
}

.trust-grid span {
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.58rem 0.78rem;
  color: var(--text-secondary);
  background: rgba(2, 6, 23, 0.32);
  font-family: Inter, 'Noto Sans SC', sans-serif;
  font-size: 0.82rem;
  font-weight: 700;
}

.login-card {
  position: relative;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 30px;
  padding: 1.1rem;
  background: linear-gradient(180deg, rgba(15, 23, 42, 0.92), rgba(15, 23, 42, 0.68));
  box-shadow: 0 24px 90px rgba(0, 0, 0, 0.34);
}

.card-glow {
  position: absolute;
  top: -120px;
  right: -110px;
  width: 260px;
  height: 260px;
  border-radius: 999px;
  background: rgba(var(--accent-rgb), 0.25);
  filter: blur(80px);
}

.panel-header,
.form-heading,
form,
.sub-note {
  position: relative;
  z-index: 1;
}

.panel-header {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin-bottom: 1rem;
  color: var(--text-tertiary);
}

.panel-header span {
  width: 10px;
  height: 10px;
  border-radius: 99px;
  background: var(--border-hover);
}

.panel-header strong {
  margin-left: auto;
  color: var(--text-secondary);
  font-family: Inter, monospace;
  font-size: 0.82rem;
}

.form-heading {
  padding: 1rem 0.2rem 1.15rem;
}

.form-heading h2 {
  margin-bottom: 0.45rem;
  font-size: 2rem;
  line-height: 1.1;
  letter-spacing: -0.04em;
}

.form-heading p:not(.eyebrow) {
  color: var(--text-tertiary);
  line-height: 1.7;
}

form {
  display: grid;
  gap: 1rem;
}

.code-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.65rem;
}

.code-btn {
  min-width: 118px;
}

.ok-message {
  margin: 0;
  border: 1px solid rgba(52, 211, 153, 0.28);
  border-radius: 14px;
  padding: 0.75rem 0.85rem;
  color: #a7f3d0;
  background: rgba(6, 78, 59, 0.22);
  font-size: 0.9rem;
}

.registration-disabled {
  position: relative;
  z-index: 1;
  display: grid;
  gap: 0.85rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 18px;
  padding: 1rem;
  background: rgba(2, 6, 23, 0.34);
}

.registration-disabled p {
  margin: 0;
  color: var(--text-tertiary);
}

.mode-switch {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.35rem;
  margin-bottom: 1rem;
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.28rem;
  background: rgba(2, 6, 23, 0.36);
}

.mode-switch button {
  min-height: 40px;
  border: 0;
  border-radius: 999px;
  color: var(--text-tertiary);
  background: transparent;
  box-shadow: none;
  font: inherit;
  font-weight: 900;
  cursor: pointer;
}

.mode-switch button.active {
  color: var(--text);
  background: linear-gradient(135deg, rgba(96, 165, 250, 0.9), rgba(167, 139, 250, 0.86));
}

.mode-switch button:hover {
  color: var(--text);
}

label {
  display: grid;
  gap: 0.45rem;
  color: var(--text-secondary);
  font-size: 0.9rem;
  font-weight: 800;
}

input {
  min-height: 48px;
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 0 0.95rem;
  color: var(--text);
  background: rgba(2, 6, 23, 0.42);
  font: inherit;
  outline: none;
  transition: border-color 0.22s ease, background 0.22s ease, box-shadow 0.22s ease;
}

input::placeholder {
  color: rgba(148, 163, 184, 0.74);
}

input:hover {
  border-color: rgba(148, 163, 184, 0.35);
}

input:focus {
  border-color: var(--border-hover);
  background: rgba(2, 6, 23, 0.62);
  box-shadow: 0 0 0 4px rgba(var(--accent-rgb), 0.12);
}

.action-row {
  display: flex;
  justify-content: flex-end;
}

.link-btn {
  padding: 0;
  border: 0;
  background: none;
  color: var(--accent-hover);
  font: inherit;
  font-size: 0.86rem;
  font-weight: 800;
  cursor: pointer;
}

.submit-btn {
  display: inline-flex;
  min-height: 50px;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  border: 0;
  border-radius: 999px;
  padding: 0 1rem 0 1.25rem;
  color: var(--text);
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  box-shadow: 0 18px 45px rgba(var(--accent-rgb), 0.25);
  font: inherit;
  font-weight: 900;
  cursor: pointer;
  transition: transform 0.22s ease, box-shadow 0.22s ease, opacity 0.22s ease;
}

.submit-btn i {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.18);
  font-style: normal;
}

.submit-btn:hover:not(:disabled) {
  transform: translateY(-2px);
  box-shadow: 0 24px 70px rgba(var(--accent-rgb), 0.32);
}

.submit-btn:disabled {
  opacity: 0.62;
  cursor: not-allowed;
}

button:focus-visible,
input:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}

.err {
  margin: 0;
  border: 1px solid rgba(248, 113, 113, 0.28);
  border-radius: 14px;
  padding: 0.75rem 0.85rem;
  color: #fecaca;
  background: rgba(127, 29, 29, 0.22);
  font-size: 0.9rem;
}

.sub-note {
  display: flex;
  gap: 0.7rem;
  margin-top: 1.1rem;
  color: var(--text-tertiary);
  font-size: 0.86rem;
  line-height: 1.7;
}

.sub-note span {
  width: 8px;
  height: 8px;
  flex: 0 0 auto;
  margin-top: 0.46rem;
  border-radius: 999px;
  background: var(--accent-hover);
  box-shadow: 0 0 22px rgba(var(--accent-rgb), 0.45);
}

.sub-note p {
  margin-bottom: 0;
}

.forgot-mask {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(2, 6, 23, 0.72);
  backdrop-filter: blur(10px);
}

.forgot-dialog {
  width: min(520px, 100%);
  padding: 1.2rem;
  background: rgba(15, 23, 42, 0.98);
}

.forgot-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  margin-bottom: 1rem;
}

.forgot-header h3 {
  margin: 0;
  font-size: 1.35rem;
}

.close-btn,
.ghost-btn {
  border: 1px solid var(--border);
  border-radius: 12px;
  background: rgba(15, 23, 42, 0.78);
  color: #e2e8f0;
  cursor: pointer;
}

.close-btn {
  width: 40px;
  height: 40px;
}

.ghost-btn {
  padding: 0.7rem 1rem;
}

.forgot-actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.75rem;
  margin-top: 1rem;
}

@media (max-width: 900px) {
  .login-hero {
    grid-template-columns: 1fr;
    min-height: auto;
    padding: 42px 0;
  }

  .login-card {
    max-width: 520px;
    width: 100%;
  }
}

@media (max-width: 640px) {
  .login-shell {
    padding: 24px 14px 48px;
  }

  h1 {
    font-size: clamp(2.55rem, 17vw, 4.4rem);
  }

  .trust-grid {
    display: grid;
  }

  .mode-switch,
  .code-row {
    grid-template-columns: 1fr;
  }
}

@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    animation-duration: 0.01ms !important;
    transition-duration: 0.01ms !important;
  }

  .hero-copy,
  .login-card {
    opacity: 1;
    transform: none;
  }
}
</style>
