<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { moduleForPath, submitFeedback } from '../api/productAnalytics'

const props = defineProps<{ authenticated: boolean }>()
const route = useRoute()
const open = ref(false)
const category = ref('suggestion')
const message = ref('')
const submitting = ref(false)
const error = ref('')
const success = ref('')
const currentModule = computed(() => moduleForPath(route.path))

async function submit() {
  if (!props.authenticated) {
    error.value = '请先登录后提交反馈'
    return
  }
  if (message.value.trim().length < 2) {
    error.value = '请简单描述一下你的问题或建议'
    return
  }
  submitting.value = true
  error.value = ''
  success.value = ''
  try {
    await submitFeedback({
      category: category.value,
      module_key: currentModule.value,
      page_path: route.fullPath,
      message: message.value.trim(),
      user_agent: navigator.userAgent.slice(0, 512),
      viewport: `${window.innerWidth}x${window.innerHeight}`,
    })
    message.value = ''
    success.value = '已收到，谢谢你的反馈。'
  } catch (err) {
    error.value = err instanceof Error ? err.message : '提交失败，请稍后再试'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <button class="feedback-launcher" type="button" aria-label="提交用户反馈" @click="open = true">
    <span>反馈</span><small>吐槽</small>
  </button>
  <Teleport to="body">
    <div v-if="open" class="feedback-backdrop" @click.self="open = false">
      <aside class="feedback-drawer" role="dialog" aria-modal="true" aria-labelledby="feedback-title">
        <div class="feedback-head">
          <div><small>帮助我们改进</small><h2 id="feedback-title">反馈与吐槽</h2></div>
          <button type="button" aria-label="关闭反馈窗口" @click="open = false">×</button>
        </div>
        <p class="feedback-context">系统会自动附带当前页面和设备信息，不需要你重复描述环境。</p>
        <label>
          <span>反馈类型</span>
          <select v-model="category">
            <option value="problem">遇到问题</option>
            <option value="suggestion">改进建议</option>
            <option value="complaint">我要吐槽</option>
            <option value="other">其他</option>
          </select>
        </label>
        <label>
          <span>具体内容</span>
          <textarea v-model="message" rows="7" maxlength="4000" placeholder="哪里不好用？你希望它变成什么样？" />
          <small>{{ message.length }} / 4000</small>
        </label>
        <p v-if="!authenticated" class="feedback-warning">当前未登录，登录后才能提交反馈。</p>
        <p v-if="error" class="feedback-error">{{ error }}</p>
        <p v-if="success" class="feedback-success">{{ success }}</p>
        <button class="feedback-submit" type="button" :disabled="submitting || !authenticated" @click="submit">
          {{ submitting ? '提交中…' : '提交反馈' }}
        </button>
      </aside>
    </div>
  </Teleport>
</template>

<style scoped>
.feedback-launcher { position: fixed; z-index: 80; right: 0; top: 55%; display: grid; gap: 2px; min-width: 48px; padding: 13px 9px; border: 1px solid rgba(147,197,253,.45); border-right: 0; border-radius: 16px 0 0 16px; color: #fff; background: linear-gradient(160deg,#2563eb,#7c3aed); box-shadow: 0 16px 42px rgba(15,23,42,.45); font: inherit; cursor: pointer; }
.feedback-launcher span { font-weight: 900; }
.feedback-launcher small { font-size: 10px; opacity: .8; }
.feedback-backdrop { position: fixed; z-index: 200; inset: 0; display: flex; justify-content: flex-end; background: rgba(2,6,23,.62); backdrop-filter: blur(4px); }
.feedback-drawer { width: min(420px, 100%); height: 100%; overflow: auto; padding: 28px; color: #f8fafc; background: #0f172a; box-shadow: -24px 0 80px rgba(0,0,0,.42); }
.feedback-head { display: flex; justify-content: space-between; gap: 1rem; align-items: start; }
.feedback-head small { color: #93c5fd; font-weight: 800; }
.feedback-head h2 { margin: .25rem 0 0; }
.feedback-head button { width: 38px; height: 38px; border: 1px solid rgba(148,163,184,.24); border-radius: 12px; color: #fff; background: rgba(30,41,59,.8); font-size: 1.5rem; cursor: pointer; }
.feedback-context { color: #cbd5e1; line-height: 1.7; }
label { display: grid; gap: .55rem; margin-top: 1.15rem; color: #e2e8f0; font-weight: 700; }
select, textarea { width: 100%; box-sizing: border-box; border: 1px solid rgba(148,163,184,.26); border-radius: 14px; padding: .85rem; color: #f8fafc; background: rgba(2,6,23,.55); font: inherit; }
textarea { resize: vertical; line-height: 1.6; }
label small { justify-self: end; color: #94a3b8; font-weight: 500; }
.feedback-warning,.feedback-error { color: #fca5a5; }
.feedback-success { color: #86efac; }
.feedback-submit { width: 100%; margin-top: 1rem; border: 0; border-radius: 14px; padding: .9rem 1rem; color: #fff; background: linear-gradient(135deg,#3b82f6,#8b5cf6); font: inherit; font-weight: 900; cursor: pointer; }
.feedback-submit:disabled { opacity: .55; cursor: not-allowed; }
@media (max-width: 720px) { .feedback-launcher { top: auto; right: 14px; bottom: 18px; border-right: 1px solid rgba(147,197,253,.45); border-radius: 999px; min-width: 60px; } .feedback-drawer { height: min(82vh, 680px); margin-top: auto; border-radius: 24px 24px 0 0; } .feedback-backdrop { align-items: flex-end; } }
</style>
