<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { checkModelVersions, fetchModelVersions, setModelNoticeAction, type ModelVersionOverview, type ModelVersionNotice } from '../api/modelVersions'
const data = ref<ModelVersionOverview | null>(null)
const loading = ref(false), checking = ref(false), acting = ref(''), error = ref(''), showHidden = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined
let disposed = false
const labels: Record<string, string> = { never:'尚未检查', running:'检查中', completed:'本轮检查完成', partial:'部分来源检查失败', failed:'检查失败', interrupted:'上轮检查中断', unmapped:'实际模型版本待确认', needs_confirmation:'别名版本待确认', no_candidate:'未发现可判定的新版本', candidate_found:'发现官方发布信息' }
const notices = computed(() => data.value?.notices.filter(n => showHidden.value || !['ignored','snoozed'].includes(n.action)) || [])
function time(value: string | null) { return value ? new Date(value).toLocaleString('zh-CN',{hour12:false}) : '未提供' }
async function refresh() {
  if (disposed || loading.value || document.hidden) return
  clearTimeout(timer); loading.value = true; controller = new AbortController()
  const timeout = setTimeout(() => controller?.abort(),15000)
  try { data.value = await fetchModelVersions(controller.signal); error.value = '' }
  catch (reason) { if (!disposed) error.value = reason instanceof Error ? reason.message : '版本信息读取失败' }
  finally { clearTimeout(timeout); loading.value = false; if (!disposed && !document.hidden) timer = setTimeout(refresh,data.value?.running ? 5000 : 60000) }
}
async function check() {
  checking.value = true
  try { await checkModelVersions(); await refresh() }
  catch (reason) { error.value = reason instanceof Error ? reason.message : '检查启动失败' }
  finally { checking.value = false }
}
async function act(notice: ModelVersionNotice, action: ModelVersionNotice['action']) {
  acting.value = notice.id
  try { await setModelNoticeAction(notice.id,action); await refresh(); window.dispatchEvent(new Event('model-version-notices-changed')) }
  catch (reason) { error.value = reason instanceof Error ? reason.message : '提醒操作失败' }
  finally { acting.value = '' }
}
function visibility() { clearTimeout(timer); if (!document.hidden) void refresh() }
onMounted(() => { void refresh(); document.addEventListener('visibilitychange',visibility) })
onUnmounted(() => { disposed = true; clearTimeout(timer); controller?.abort(); document.removeEventListener('visibilitychange',visibility) })
</script>
<template>
  <section class="version-panel" aria-labelledby="model-version-title">
    <div class="version-heading"><div><span class="eyebrow">MODEL RELEASE WATCH</span><h2 id="model-version-title">模型版本提醒 <small v-if="data?.unread_count">{{ data.unread_count }} 条未读</small></h2></div><button :disabled="checking || loading || data?.running" @click="check">{{ checking || data?.running ? '正在检查官方来源…' : '立即检查' }}</button></div>
    <p class="muted">只检查与提醒，不下载模型、不修改配置、不切换版本。升级由管理员人工评估执行。</p>
    <p v-if="error" class="warning" role="alert">{{ error }}{{ data ? ' · 以下保留上次读取结果。' : '' }}</p>
    <p v-if="!data && loading" class="muted">正在读取版本提醒…</p>
    <template v-if="data">
      <div class="schedule"><span>{{ data.enabled ? data.schedule : '自动检查已停用，仍可手动检查' }}</span><span>{{ labels[data.last_status] || data.last_status }}</span></div>
      <p class="muted">最近检查：{{ time(data.last_check_at) }} · 下个常规检查：{{ data.enabled ? time(data.next_check_at) : '已停用' }}</p>
      <p v-if="data.last_error" class="warning">{{ data.last_error }}</p>
      <details class="inventory"><summary>跟踪范围与来源（{{ data.inventory.length }} 项）</summary><div class="table-scroll"><table><thead><tr><th>使用模块 / 当前配置</th><th>本轮状态</th><th>官方来源</th></tr></thead><tbody>
        <tr v-for="model in data.inventory" :key="model.key"><td>{{ model.module }}<code>{{ model.current_model }}</code></td><td>{{ labels[data.results.find(r => r.key === model.key)?.status || 'never'] }}</td><td><a v-for="url in data.results.find(r => r.key === model.key)?.source_urls || []" :key="url" :href="url" target="_blank" rel="noopener noreferrer">查看官方来源 ↗</a><span v-if="model.family === 'unknown'">智能体别名或自定义模型，不能推断其底层版本</span></td></tr>
      </tbody></table></div></details>
      <label class="hidden-toggle"><input v-model="showHidden" type="checkbox">显示已忽略 / 稍后提醒的项目</label>
      <p v-if="!notices.length" class="empty">{{ data.last_status === 'never' ? '首次检查后将在此展示官方发布信息。' : '暂无需要展示的版本提醒。未发现候选或查询失败，不代表当前模型已经是最新。' }}</p>
      <article v-for="notice in notices" :key="notice.id" class="notice" :class="{unread:notice.action === 'unread',retirement:notice.kind === 'retirement'}">
        <div class="notice-head"><strong>{{ notice.kind === 'retirement' ? '弃用 / 下线公告待核对' : notice.kind === 'announcement' ? '官方发布动态 · 当前别名版本未解析' : '发现同系列新版候选' }}</strong><span>{{ ({unread:'未读',read:'已读',ignored:'已忽略',snoozed:'稍后提醒'})[notice.action] }}</span></div>
        <h3>{{ notice.current_model }} <span>→</span> {{ notice.candidate }}</h3>
        <p class="muted">使用模块：{{ data.inventory.find(m => m.key === notice.model_key)?.module }} · 发布时间：{{ time(notice.published_at) }} · 发现时间：{{ time(notice.detected_at) }}</p>
        <p class="assessment">{{ notice.kind === 'announcement' ? '这是相关发布信息，不代表已确认比当前实际运行版本更新。' : '这是待评估信息，不是升级批准。' }}接入渠道可用性、兼容性、显存、费用和许可均需人工确认。向量模型变更还需评估知识库向量重建。</p>
        <details><summary>查看官方证据摘录</summary><pre>{{ notice.evidence }}</pre></details>
        <a :href="notice.source_url" target="_blank" rel="noopener noreferrer">查看官方原文 ↗</a>
        <p v-if="notice.action === 'snoozed'" class="muted">再次提醒：{{ time(notice.snoozed_until) }}</p>
        <div class="actions"><button :disabled="acting === notice.id" @click="act(notice,notice.action === 'unread' ? 'read':'unread')">{{ notice.action === 'unread' ? '标记已读':'恢复未读' }}</button><button :disabled="acting === notice.id" @click="act(notice,'snoozed')">7 天后提醒</button><button :disabled="acting === notice.id" @click="act(notice,'ignored')">忽略此条提醒</button></div>
      </article>
      <p class="muted">只查询公开官方目录与公告，不使用付费模型生成结论。检查不完整时保留历史提醒；相同版本候选不重复新增提醒。已读与忽略状态仅影响当前管理员。</p>
    </template>
  </section>
</template>
<style scoped>
.version-panel{margin:26px 0;background:#101e30;border:1px solid #31505f;border-radius:16px;padding:22px;min-width:0}.version-heading{display:flex;justify-content:space-between;align-items:center;gap:15px}.eyebrow{font-size:11px;letter-spacing:.15em;color:#76d6cb}h2{margin:8px 0;font-size:21px}h2 small{font-size:12px;color:#f2c17d;margin-left:8px}button{border:1px solid #448a98;background:#214f61;color:#e4fff8;border-radius:8px;padding:9px 13px;cursor:pointer}button:disabled{opacity:.5;cursor:not-allowed}.muted{color:#93a7bf;font-size:13px;line-height:1.8}.warning{color:#f2c17d;font-size:13px}.schedule{display:flex;flex-wrap:wrap;gap:10px;color:#9edccc;font-size:13px}.schedule span{background:#192f40;padding:7px 10px;border-radius:7px}.inventory{margin:18px 0}summary{cursor:pointer;color:#bbd7eb;font-size:13px}.table-scroll{overflow:auto;margin-top:12px}table{width:100%;border-collapse:collapse;font-size:13px;text-align:left}th,td{padding:12px;border-bottom:1px solid #293b50;vertical-align:top;min-width:140px}code{display:block;margin-top:6px;overflow-wrap:anywhere}a{display:block;color:#7edacc;font-size:13px;margin-top:8px;overflow-wrap:anywhere}.hidden-toggle{display:flex;gap:8px;align-items:center;font-size:13px;color:#93a7bf}.empty{padding:18px;border:1px dashed #344c60;border-radius:10px;color:#93a7bf;font-size:13px;line-height:1.8}.notice{border:1px solid #30475b;border-radius:12px;margin-top:14px;padding:18px;background:#0b1727}.notice.unread{border-left:3px solid #6ed6c0}.notice.retirement{border-left-color:#f2aa68}.notice-head{display:flex;gap:14px;justify-content:space-between;font-size:13px;color:#9bdecf}.notice-head span{color:#93a7bf;white-space:nowrap}h3{font-size:17px;line-height:1.6;overflow-wrap:anywhere;margin:12px 0}h3 span{color:#6d94af}.assessment{font-size:13px;line-height:1.8;color:#e2cfa9}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:220px;overflow:auto;font-size:12px;color:#b9cddd;background:#07111d;padding:12px;border-radius:8px}.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:15px}.actions button{font-size:12px;padding:7px 10px}@media(max-width:600px){.version-panel{padding:16px}.version-heading{align-items:flex-start;flex-direction:column}.notice{padding:13px}}
</style>
