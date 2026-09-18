<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { bindEmail, fetchMe, requestBindEmailCode, type CurrentUser } from '../api/auth'

const user = ref<CurrentUser | null>(null)
const email = ref('')
const code = ref('')
const sendingCode = ref(false)
const saving = ref(false)
const message = ref('')
const error = ref('')

async function load() {
  try {
    user.value = await fetchMe()
    email.value = user.value.email || ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : '账号信息加载失败'
  }
}

async function sendCode() {
  sendingCode.value = true
  message.value = ''
  error.value = ''
  try {
    message.value = await requestBindEmailCode(email.value.trim())
  } catch (e) {
    error.value = e instanceof Error ? e.message : '验证码发送失败'
  } finally {
    sendingCode.value = false
  }
}

async function save() {
  saving.value = true
  message.value = ''
  error.value = ''
  try {
    user.value = await bindEmail(email.value.trim(), code.value.trim())
    code.value = ''
    message.value = '邮箱绑定成功，现在可以使用邮箱验证码登录和修改密码。'
    window.dispatchEvent(new Event('auth-changed'))
  } catch (e) {
    error.value = e instanceof Error ? e.message : '邮箱绑定失败'
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <main class="account-shell">
    <section class="account-card">
      <RouterLink to="/workspace" class="back-link">← 返回工作台</RouterLink>
      <p class="eyebrow">Account Security</p>
      <h1>账号与邮箱</h1>
      <p class="intro">绑定或更换邮箱需要验证新邮箱。绑定后可通过邮箱验证码登录，也可以用邮箱验证码修改密码。</p>

      <div class="identity" v-if="user">
        <span>当前账号</span><strong>{{ user.username }}</strong>
        <span>当前邮箱</span><strong>{{ user.email || '尚未绑定' }}</strong>
      </div>

      <label>
        <span>新邮箱</span>
        <input v-model="email" type="email" autocomplete="email" placeholder="name@example.com" />
      </label>
      <label>
        <span>验证码</span>
        <div class="code-row">
          <input v-model="code" type="text" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="6 位验证码" />
          <button type="button" class="ghost-btn" :disabled="sendingCode || !email.trim()" @click="sendCode">{{ sendingCode ? '发送中…' : '发送验证码' }}</button>
        </div>
      </label>

      <p v-if="message" class="message success">{{ message }}</p>
      <p v-if="error" class="message failure">{{ error }}</p>
      <button type="button" class="primary-btn" :disabled="saving || !email.trim() || code.length !== 6" @click="save">{{ saving ? '保存中…' : '验证并绑定邮箱' }}</button>
    </section>
  </main>
</template>

<style scoped>
.account-shell{min-height:calc(100vh - 84px);padding:36px 18px 64px;color:#f8fafc;background:radial-gradient(circle at 15% 0,rgba(96,165,250,.18),transparent 30%),#070b18}.account-card{width:min(680px,100%);box-sizing:border-box;margin:auto;border:1px solid rgba(148,163,184,.18);border-radius:28px;padding:28px;background:rgba(15,23,42,.88);box-shadow:0 24px 80px rgba(0,0,0,.3)}.back-link{color:#93c5fd;text-decoration:none}.eyebrow{margin:28px 0 8px;color:#93c5fd;font-size:12px;font-weight:900;letter-spacing:.14em;text-transform:uppercase}h1{margin:0 0 12px;font-size:clamp(32px,6vw,52px)}.intro{color:#94a3b8;line-height:1.75}.identity{display:grid;grid-template-columns:auto 1fr;gap:9px 16px;margin:22px 0;border:1px solid rgba(148,163,184,.14);border-radius:18px;padding:16px;background:rgba(2,6,23,.36)}.identity span{color:#94a3b8}.identity strong{word-break:break-all}label{display:grid;gap:8px;margin-top:16px;color:#cbd5e1;font-weight:800}input{box-sizing:border-box;width:100%;min-height:48px;border:1px solid rgba(148,163,184,.22);border-radius:14px;padding:0 14px;color:#fff;background:rgba(2,6,23,.5);font:inherit}.code-row{display:grid;grid-template-columns:1fr auto;gap:10px}.ghost-btn,.primary-btn{min-height:46px;border:1px solid rgba(148,163,184,.24);border-radius:14px;padding:0 18px;color:#fff;background:rgba(30,41,59,.84);font:inherit;font-weight:800;cursor:pointer}.primary-btn{width:100%;margin-top:18px;border:0;background:linear-gradient(135deg,#3b82f6,#8b5cf6)}button:disabled{opacity:.55;cursor:not-allowed}.message{border-radius:14px;padding:12px 14px}.success{color:#a7f3d0;background:rgba(6,78,59,.26)}.failure{color:#fecaca;background:rgba(127,29,29,.26)}@media(max-width:600px){.account-card{padding:20px}.code-row{grid-template-columns:1fr}}
</style>
