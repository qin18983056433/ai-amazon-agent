<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { fetchComputeOverview, type ComputeOverview } from '../api/adminCompute'
import ModelVersionPanel from '../components/ModelVersionPanel.vue'

const data = ref<ComputeOverview | null>(null)
const loading = ref(false)
const error = ref('')
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined
let disposed = false
const loaded = computed(() => data.value?.hosts.reduce((total, host) => total + host.models.length, 0) ?? 0)
const completeModels = computed(() => data.value?.hosts.length && data.value.hosts.every(host => host.models_available))
function formatTime(value: string | null) {
  if (!value) return '未提供'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '未提供' : date.toLocaleString('zh-CN', { hour12: false })
}
function gib(value: number | null, divisor = 1024 ** 3) { return value == null ? '未提供' : `${(value / divisor).toFixed(2)} GiB` }
function metric(value: number | null, unit: string) { return value == null ? '未提供' : `${value}${unit}` }
function percent(used: number | null, total: number | null) { return used == null || !total ? undefined : Math.min(100, Math.max(0, used / total * 100)) }
const statusLabels: Record<string, string> = { queued: '排队', pending: '待处理', running: '运行中', processing: '处理中', completed: '已完成', failed: '失败', cancelled: '已取消', cancelling: '取消中', paused: '已暂停', pause_requested: '暂停中' }
async function refresh() {
  if (loading.value || disposed || document.hidden) return
  clearTimeout(timer)
  controller = new AbortController()
  const timeout = setTimeout(() => controller?.abort(), 20000)
  loading.value = true
  try {
    data.value = await fetchComputeOverview(controller.signal)
    error.value = ''
  } catch (reason) {
    if (!disposed) error.value = reason instanceof Error && reason.name !== 'AbortError' ? reason.message : '指标读取超时，请稍后重试'
  } finally {
    clearTimeout(timeout)
    loading.value = false
    if (!disposed && !document.hidden) timer = setTimeout(refresh, 15000)
  }
}
function visibilityChanged() {
  clearTimeout(timer)
  if (!document.hidden) void refresh()
}
onMounted(() => { document.addEventListener('visibilitychange', visibilityChanged); void refresh() })
onUnmounted(() => { disposed = true; clearTimeout(timer); controller?.abort(); document.removeEventListener('visibilitychange', visibilityChanged) })
</script>

<template>
  <section class="compute-shell">
    <header class="page-head">
      <div><span class="eyebrow">ADMIN · READ ONLY</span><h1>模型与算力</h1><p>只读观察模型机与应用任务，不执行模型加载、卸载或服务重启。</p></div>
      <button :disabled="loading" @click="refresh">{{ loading ? '正在采集…' : '刷新指标' }}</button>
    </header>
    <p class="muted">每 15 秒刷新，离开页面或切到后台后暂停。最近采集：{{ formatTime(data?.observed_at ?? null) }}</p>
    <ModelVersionPanel />
    <p v-if="error" class="warning" role="alert">{{ error }}{{ data ? ' · 以下保留上次成功快照，并非当前实时状态。' : '' }}</p>
    <div v-if="!data && loading" class="panel">正在读取模型服务与任务状态…</div>
    <template v-if="data">
      <div class="summary-grid">
        <article class="panel"><span>主机服务可达</span><strong>{{ data.hosts.filter(h => h.online).length }} / {{ data.hosts.length }}</strong><small>依据模型接口探测，非主机电源状态</small></article>
        <article class="panel"><span>Ollama 加载模型</span><strong>{{ completeModels ? loaded : '未完整获取' }}</strong><small>独立部署的模型见下方专属区域</small></article>
        <article class="panel"><span>GPU 设备</span><strong>{{ data.gpu.available ? data.gpu.gpus.length : '未获取' }}</strong><small>来自独立只读采集器</small></article>
      </div>
      <h2>模型机与加载模型（Ollama）</h2>
      <article v-for="host in data.hosts" :key="host.name" class="panel host">
        <h3><span class="dot" :class="{ online: host.online }"></span>{{ host.name }} <small>{{ host.online ? '接口在线' : '接口不可达 / 状态未知' }}</small></h3>
        <p v-for="warning in host.warnings" :key="warning" class="warning">{{ warning }}</p>
        <div v-if="host.models_available" class="table-scroll"><table><thead><tr><th>加载模型</th><th>模型大小</th><th>模型运行显存（总计）</th><th>上下文</th><th>单卡分配</th></tr></thead>
          <tbody><tr v-for="model in host.models" :key="model.name"><td>{{ model.name }}</td><td>{{ gib(model.size_bytes) }}</td><td>{{ gib(model.vram_bytes) }}</td><td>{{ model.context_length?.toLocaleString() ?? '未提供' }}</td><td>运行时未提供</td></tr><tr v-if="!host.models.length"><td colspan="5">当前没有加载模型</td></tr></tbody></table></div>
        <p class="muted">已安装模型：{{ host.inventory_available ? host.installed_models.join('、') || '无' : '未获取' }}</p>
      </article>
      <p v-if="!data.hosts.length" class="panel">未配置模型服务地址</p>
      <p class="muted">{{ data.model_note }}</p>
      <h2>独立部署模型 <small>非 Ollama · {{ data.gpu.host || '模型机' }}</small></h2>
      <p v-if="data.gpu.deployments_warning" class="warning">{{ data.gpu.deployments_warning }}</p>
      <div v-if="data.gpu.deployments_available" class="panel table-scroll">
        <table><thead><tr><th>模型 / 运行方式</th><th>登记文件</th><th>服务状态</th><th>加载状态</th><th>模型显存</th><th>说明</th></tr></thead>
          <tbody><tr v-for="model in data.gpu.deployed_models" :key="model.id">
            <td>{{ model.name }}<small class="job-id">{{ model.runtime }}</small></td>
            <td>{{ model.installed === true ? '已检测' : model.installed === false ? '文件缺失' : '未知 / 无法读取' }}</td>
            <td>{{ model.service_online === true ? '在线' : model.service_online === false ? '接口不可达或无效' : '未配置检测' }}</td>
            <td>{{ model.loaded === true ? '已加载' : model.loaded === false ? '未加载' : '未知' }}<small v-if="model.active_model" class="job-id">{{ model.active_model }}</small></td>
            <td>{{ model.vram_bytes == null ? '运行时未提供' : gib(model.vram_bytes) }}</td>
            <td class="error-detail">{{ model.warning || '依据只读健康接口确认；未触发生成' }}</td>
          </tr><tr v-if="!data.gpu.deployed_models.length"><td colspan="6">未登记独立部署模型</td></tr></tbody>
        </table>
      </div>
      <p class="muted">登记文件存在不代表已加载；服务不可达不代表模型未安装。独立服务未提供的模型显存、单卡分配和上下文不作推算。</p>
      <h2>每卡 GPU 指标 <small v-if="data.gpu.host">{{ data.gpu.host }}</small></h2>
      <p v-if="data.gpu.available" class="muted">采集器取样时间：{{ formatTime(data.gpu.observed_at) }}</p>
      <p v-if="data.gpu.warning" class="warning">{{ data.gpu.warning }}</p>
      <div class="gpu-grid">
        <article v-for="gpu in data.gpu.gpus" :key="gpu.index" class="panel">
          <span>GPU {{ gpu.index }}</span><h3>{{ gpu.name }}</h3>
          <p>已用 {{ gib(gpu.memory_used_mib, 1024) }} / 总计 {{ gib(gpu.memory_total_mib, 1024) }}</p>
          <progress v-if="percent(gpu.memory_used_mib, gpu.memory_total_mib) !== undefined" :value="percent(gpu.memory_used_mib, gpu.memory_total_mib)" max="100" aria-label="显存使用率"></progress>
          <p class="muted">空闲 {{ gib(gpu.memory_free_mib, 1024) }} · 利用率 {{ metric(gpu.utilization_percent, '%') }} · 温度 {{ metric(gpu.temperature_c, ' °C') }}</p>
        </article>
      </div>
      <h2>任务队列</h2><p class="muted">{{ data.queue_note }}</p>
      <div class="queue-grid"><article v-for="queue in data.queues" :key="queue.name" class="panel"><h3>{{ queue.name }}</h3>
        <p v-if="queue.warning" class="warning">{{ queue.warning }}</p>
        <div class="statuses"><span v-for="(count, status) in queue.statuses" :key="status">{{ statusLabels[status] || status }} <b>{{ count }}</b></span></div>
        <p v-if="queue.available && !Object.keys(queue.statuses).length" class="muted">暂无任务</p>
      </article></div>
      <h2>最近错误 <small>任务错误摘要 · 已脱敏</small></h2>
      <div class="panel table-scroll"><table><thead><tr><th>时间</th><th>来源 / 任务</th><th>错误摘要</th></tr></thead><tbody>
        <tr v-for="item in data.recent_errors" :key="`${item.source}-${item.job_id}`"><td>{{ formatTime(item.time) }}</td><td>{{ item.source }}<small class="job-id">{{ item.job_id }}</small></td><td class="error-detail">{{ item.message }}</td></tr>
        <tr v-if="!data.recent_errors.length"><td colspan="3">当前可读取记录中暂无失败任务（不代表主机日志没有错误）</td></tr>
      </tbody></table></div>
    </template>
  </section>
</template>

<style scoped>
.compute-shell { max-width: 1280px; margin: 0 auto; padding: 28px 20px 60px; color: #dce6f5; }
.page-head { display: flex; justify-content: space-between; align-items: center; gap: 20px; }
.eyebrow { color: #76d6cb; letter-spacing: .12em; font-size: 12px; }
h1 { font-size: 30px; margin: 8px 0; } h2 { margin: 30px 0 14px; font-size: 20px; } h3 { margin: 4px 0 14px; font-size: 17px; }
small, .muted { color: #93a7bf; font-size: 13px; line-height: 1.7; } h2 small, h3 small { margin-left: 10px; font-weight: normal; }
.summary-grid, .gpu-grid, .queue-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }
.panel { background: #101e30; border: 1px solid #293b50; border-radius: 14px; padding: 20px; min-width: 0; }
.summary-grid strong { display: block; font-size: 30px; margin: 12px 0; color: #83e7d2; } .summary-grid small { display: block; }
.host { margin-bottom: 14px; }.warning { color: #f2c17d; font-size: 13px; line-height: 1.7; overflow-wrap: anywhere; }
button { background: #214f61; color: #e4fff8; border: 1px solid #448a98; border-radius: 9px; padding: 10px 20px; cursor: pointer; flex-shrink: 0; } button:disabled { opacity: .6; cursor: wait; }
.dot { display: inline-block; width: 9px; height: 9px; background: #b1a184; border-radius: 50%; margin-right: 9px; }.dot.online { background: #65dfad; }
table { border-collapse: collapse; width: 100%; text-align: left; font-size: 13px; } th, td { padding: 12px; border-bottom: 1px solid #293b50; vertical-align: top; } th { color: #93a7bf; font-weight: 500; white-space: nowrap; }
.table-scroll { overflow-x: auto; } progress { width: 100%; height: 10px; accent-color: #63d6c2; }.statuses { display: flex; flex-wrap: wrap; gap: 10px; }.statuses span { background: #1c3046; padding: 7px 12px; border-radius: 6px; }.statuses b { margin-left: 5px; color: #84dbc9; }.job-id { display: block; overflow-wrap: anywhere; }.error-detail { min-width: 200px; overflow-wrap: anywhere; }
@media (max-width: 600px) { .page-head { align-items: flex-start; flex-direction: column; } .compute-shell { padding: 20px 12px; } }
</style>
