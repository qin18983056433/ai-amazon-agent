<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import {
  getMiniMaxH3Task,
  submitMiniMaxH3Task,
  uploadMiniMaxH3Media,
  type MiniMaxH3MediaType,
  type MiniMaxH3Mode,
  type MiniMaxH3Ratio,
  type MiniMaxH3Resolution,
  type MiniMaxH3TaskRequest,
} from '../api/minimaxH3'

interface MediaItem { url: string; name: string; duration?: number }

const MODES: Array<{ value: MiniMaxH3Mode; label: string; description: string }> = [
  { value: 'text_to_video', label: '文生视频', description: '使用提示词和指定比例生成视频' },
  { value: 'frame_to_video', label: '首尾帧生视频', description: '以首帧为基础，可选尾帧控制结束画面' },
  { value: 'multimodal_reference', label: '多模态参考', description: '组合图片、视频和音频参考生成' },
]
const RATIOS: MiniMaxH3Ratio[] = ['21:9', '16:9', '4:3', '1:1', '3:4', '9:16']
const MEDIA_LIMITS = {
  image: { count: 9, size: 30 * 1024 * 1024, extensions: ['jpg', 'jpeg', 'png', 'webp', 'heic', 'heif'] },
  video: { count: 3, size: 50 * 1024 * 1024, extensions: ['mp4', 'mov'] },
  audio: { count: 3, size: 15 * 1024 * 1024, extensions: ['wav', 'mp3'] },
}
const POLL_INTERVAL_MS = 10_000
const POLL_TIMEOUT_MS = 20 * 60 * 1000
const MAX_CONSECUTIVE_POLL_ERRORS = 12

const mode = ref<MiniMaxH3Mode>('text_to_video')
const prompt = ref('')
const resolution = ref<MiniMaxH3Resolution>('2K')
const duration = ref(5)
const ratio = ref<MiniMaxH3Ratio>('16:9')
const watermark = ref(false)
const firstFrame = ref('')
const lastFrame = ref('')
const firstFrameName = ref('')
const lastFrameName = ref('')
const references = ref<Record<MiniMaxH3MediaType, MediaItem[]>>({ image: [], video: [], audio: [] })
const manualUrls = ref<Record<MiniMaxH3MediaType, string>>({ image: '', video: '', audio: '' })
const uploading = ref<Record<MiniMaxH3MediaType | 'first' | 'last', boolean>>({ image: false, video: false, audio: false, first: false, last: false })
const submitting = ref(false)
const polling = ref(false)
const taskId = ref('')
const taskStatus = ref('')
const resultUrl = ref('')
const rawOutputs = ref<unknown>(null)
const error = ref('')
let pollingGeneration = 0

const activeMode = computed(() => MODES.find((item) => item.value === mode.value) ?? MODES[0])
const isBusy = computed(() => submitting.value || polling.value || Object.values(uploading.value).some(Boolean))
const totalDuration = (type: 'video' | 'audio') => references.value[type].reduce((sum, item) => sum + (item.duration || 0), 0)
const prettyOutputs = computed(() => rawOutputs.value == null ? '' : JSON.stringify(rawOutputs.value, null, 2))

function isHttpUrl(value: string): boolean {
  try { const url = new URL(value); return url.protocol === 'http:' || url.protocol === 'https:' } catch { return false }
}

function extension(file: File): string { return file.name.split('.').pop()?.toLowerCase() || '' }

function inspectImage(file: File): Promise<void> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const image = new Image()
    image.onload = () => {
      URL.revokeObjectURL(url)
      const ratioValue = image.naturalWidth / image.naturalHeight
      if (image.naturalWidth < 256 || image.naturalHeight < 256 || image.naturalWidth > 5760 || image.naturalHeight > 5760) {
        reject(new Error(`${file.name} 的边长必须在 256–5760px 之间`)); return
      }
      if (ratioValue < 0.4 || ratioValue > 2.5) { reject(new Error(`${file.name} 的宽高比必须在 0.4–2.5 之间`)); return }
      resolve()
    }
    image.onerror = () => { URL.revokeObjectURL(url); reject(new Error(`无法读取图片 ${file.name}`)) }
    image.src = url
  })
}

function inspectDuration(file: File, mediaType: 'video' | 'audio'): Promise<number> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const element = document.createElement(mediaType)
    element.preload = 'metadata'
    element.onloadedmetadata = () => {
      const seconds = element.duration
      URL.revokeObjectURL(url)
      if (!Number.isFinite(seconds) || seconds < 2 || seconds > 15) {
        reject(new Error(`${file.name} 的时长必须在 2–15 秒之间`)); return
      }
      resolve(seconds)
    }
    element.onerror = () => { URL.revokeObjectURL(url); reject(new Error(`无法读取媒体文件 ${file.name}`)) }
    element.src = url
  })
}

async function validateFile(file: File, mediaType: MiniMaxH3MediaType): Promise<number | undefined> {
  const rules = MEDIA_LIMITS[mediaType]
  if (!rules.extensions.includes(extension(file))) throw new Error(`${file.name} 格式不支持`)
  if (file.size > rules.size) throw new Error(`${file.name} 超过大小限制`)
  if (mediaType === 'image') { await inspectImage(file); return undefined }
  return inspectDuration(file, mediaType)
}

async function onFrameUpload(event: Event, target: 'first' | 'last') {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  uploading.value[target] = true
  error.value = ''
  try {
    await validateFile(file, 'image')
    const response = await uploadMiniMaxH3Media(file, 'image')
    if (target === 'first') { firstFrame.value = response.url; firstFrameName.value = response.name }
    else { lastFrame.value = response.url; lastFrameName.value = response.name }
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '图片上传失败'
  } finally {
    uploading.value[target] = false
    input.value = ''
  }
}

async function onReferenceUpload(event: Event, mediaType: MiniMaxH3MediaType) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (!files.length) return
  const rules = MEDIA_LIMITS[mediaType]
  if (references.value[mediaType].length + files.length > rules.count) {
    error.value = `${mediaType === 'image' ? '图片' : mediaType === 'video' ? '视频' : '音频'}最多 ${rules.count} 个`
    input.value = ''; return
  }
  uploading.value[mediaType] = true
  error.value = ''
  try {
    for (const file of files) {
      const mediaDuration = await validateFile(file, mediaType)
      if (mediaType !== 'image' && totalDuration(mediaType) + (mediaDuration || 0) > 15) {
        throw new Error(`${mediaType === 'video' ? '视频' : '音频'}参考总时长不能超过 15 秒`)
      }
      const response = await uploadMiniMaxH3Media(file, mediaType)
      references.value[mediaType].push({ url: response.url, name: response.name, duration: mediaDuration })
    }
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '素材上传失败'
  } finally {
    uploading.value[mediaType] = false
    input.value = ''
  }
}

function addManualUrl(mediaType: MiniMaxH3MediaType) {
  const url = manualUrls.value[mediaType].trim()
  if (!isHttpUrl(url)) { error.value = '请输入有效的 HTTP 或 HTTPS 素材地址'; return }
  if (references.value[mediaType].length >= MEDIA_LIMITS[mediaType].count) { error.value = '素材数量已达到上限'; return }
  if (references.value[mediaType].some((item) => item.url === url)) { error.value = '该素材地址已添加'; return }
  references.value[mediaType].push({ url, name: '手工 URL' })
  manualUrls.value[mediaType] = ''
  error.value = ''
}

function removeReference(mediaType: MiniMaxH3MediaType, index: number) { references.value[mediaType].splice(index, 1) }

function validateForm(): string | null {
  if (!prompt.value.trim()) return '请输入提示词'
  if (prompt.value.trim().length > 7000) return '提示词不能超过 7000 个字符'
  if (!Number.isInteger(duration.value) || duration.value < 4 || duration.value > 15) return '生成时长必须是 4–15 秒的整数'
  if (mode.value === 'frame_to_video' && !isHttpUrl(firstFrame.value)) return '请上传首帧或填写有效的首帧 URL'
  if (mode.value === 'frame_to_video' && lastFrame.value && !isHttpUrl(lastFrame.value)) return '尾帧 URL 格式不正确'
  if (mode.value === 'multimodal_reference') {
    if (!references.value.image.length && !references.value.video.length) return '多模态模式至少需要一张图片或一个视频，音频不能作为唯一参考'
    if (totalDuration('video') > 15) return '参考视频总时长不能超过 15 秒'
    if (totalDuration('audio') > 15) return '参考音频总时长不能超过 15 秒'
  }
  return null
}

function buildPayload(): MiniMaxH3TaskRequest {
  const base: MiniMaxH3TaskRequest = {
    mode: mode.value, prompt: prompt.value.trim(), resolution: resolution.value,
    duration: duration.value, aigc_watermark: watermark.value,
  }
  if (mode.value === 'text_to_video') base.ratio = ratio.value === 'adaptive' ? '16:9' : ratio.value
  if (mode.value === 'frame_to_video') {
    base.first_frame = firstFrame.value.trim()
    if (lastFrame.value.trim()) base.last_frame = lastFrame.value.trim()
  }
  if (mode.value === 'multimodal_reference') {
    base.ratio = ratio.value
    if (references.value.image.length) base.reference_images = references.value.image.map((item) => item.url)
    if (references.value.video.length) base.reference_videos = references.value.video.map((item) => item.url)
    if (references.value.audio.length) base.reference_audio = references.value.audio.map((item) => item.url)
  }
  return base
}

async function pollTask(id: string, generation: number) {
  polling.value = true
  let transientErrors = 0
  const startedAt = Date.now()
  while (generation === pollingGeneration) {
    if (Date.now() - startedAt >= POLL_TIMEOUT_MS) {
      error.value = '任务等待已超过 20 分钟。任务可能仍在上游处理中，请保留任务 ID 后稍后重试。'
      taskStatus.value = '等待超时'
      break
    }
    await new Promise((resolve) => window.setTimeout(resolve, POLL_INTERVAL_MS))
    if (generation !== pollingGeneration) break
    try {
      const response = await getMiniMaxH3Task(id)
      transientErrors = 0
      taskStatus.value = response.status
      rawOutputs.value = response.outputs ?? null
      if (response.status === 'completed') {
        resultUrl.value = response.result_url || ''
        if (!resultUrl.value) error.value = '任务已完成，但上游响应中没有可播放的视频地址'
        break
      }
      if (response.status === 'failed') {
        error.value = typeof response.error === 'string' ? response.error : JSON.stringify(response.error || '上游任务失败')
        break
      }
    } catch (reason) {
      transientErrors += 1
      if (transientErrors >= MAX_CONSECUTIVE_POLL_ERRORS) {
        error.value = reason instanceof Error ? reason.message : '任务状态查询持续失败'
        taskStatus.value = '状态查询中断'
        break
      }
      taskStatus.value = `状态查询暂时失败，视频仍可能在生成，稍后继续查询（${transientErrors}/${MAX_CONSECUTIVE_POLL_ERRORS}）`
    }
  }
  if (generation === pollingGeneration) polling.value = false
}

async function submit() {
  const validationError = validateForm()
  if (validationError) { error.value = validationError; return }
  pollingGeneration += 1
  const generation = pollingGeneration
  submitting.value = true
  error.value = ''
  taskId.value = ''
  taskStatus.value = '正在提交'
  resultUrl.value = ''
  rawOutputs.value = null
  try {
    const response = await submitMiniMaxH3Task(buildPayload())
    taskId.value = response.task_id
    taskStatus.value = response.status
    submitting.value = false
    await pollTask(response.task_id, generation)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '任务提交失败'
    taskStatus.value = '提交失败'
  } finally {
    submitting.value = false
  }
}

function selectMode(nextMode: MiniMaxH3Mode) {
  if (polling.value && !window.confirm('切换模式会停止当前页面轮询，确定继续吗？')) return
  pollingGeneration += 1
  polling.value = false
  mode.value = nextMode
  ratio.value = nextMode === 'multimodal_reference' ? 'adaptive' : '16:9'
  taskId.value = ''; taskStatus.value = ''; resultUrl.value = ''; rawOutputs.value = null; error.value = ''
}

onBeforeUnmount(() => { pollingGeneration += 1 })
</script>

<template>
  <main class="h3-shell">
    <section class="hero">
      <div><p class="eyebrow">Video Generation Studio</p><h1>MiniMax-H3 视频生成</h1><p>支持文生视频、首尾帧和多模态参考。任务结果只保留在当前页面。</p></div>
      <div class="hero-badge"><span>当前模型</span><strong>MiniMax-H3</strong></div>
    </section>

    <section class="model-switch">
      <RouterLink class="model-card" to="/workspace/video-generation"><span>现有模型</span><strong>ComfyUI 工作流</strong></RouterLink>
      <button class="model-card active" type="button"><span>当前模型</span><strong>MiniMax-H3</strong></button>
    </section>

    <section class="mode-grid">
      <button v-for="item in MODES" :key="item.value" class="mode-card" :class="{ active: mode === item.value }" type="button" @click="selectMode(item.value)">
        <strong>{{ item.label }}</strong><span>{{ item.description }}</span>
      </button>
    </section>

    <section class="workspace-grid">
      <form class="panel" @submit.prevent="submit">
        <div class="panel-head"><div><h2>{{ activeMode.label }}</h2><p>{{ activeMode.description }}</p></div><span class="counter">{{ prompt.length }}/7000</span></div>
        <label class="field"><span>提示词</span><textarea v-model="prompt" rows="7" maxlength="7000" placeholder="描述主体、动作、镜头运动、场景和风格" /></label>

        <div class="parameter-grid">
          <label class="field"><span>分辨率</span><select v-model="resolution"><option value="2K">2K</option><option value="768P">768P</option></select></label>
          <label class="field"><span>时长（秒）</span><input v-model.number="duration" type="number" min="4" max="15" step="1" /></label>
          <label v-if="mode !== 'frame_to_video'" class="field"><span>画面比例</span><select v-model="ratio"><option v-if="mode === 'multimodal_reference'" value="adaptive">自适应</option><option v-for="item in RATIOS" :key="item" :value="item">{{ item }}</option></select></label>
          <label class="check-field"><input v-model="watermark" type="checkbox" /><span>添加 AIGC 水印</span></label>
        </div>

        <div v-if="mode === 'frame_to_video'" class="reference-section">
          <div class="frame-grid">
            <label class="field"><span>首帧 URL（必填）</span><input v-model="firstFrame" type="url" placeholder="https://..." /><small v-if="firstFrameName">已上传：{{ firstFrameName }}</small><input type="file" accept=".jpg,.jpeg,.png,.webp,.heic,.heif" :disabled="uploading.first" @change="onFrameUpload($event, 'first')" /></label>
            <label class="field"><span>尾帧 URL（可选）</span><input v-model="lastFrame" type="url" placeholder="https://..." /><small v-if="lastFrameName">已上传：{{ lastFrameName }}</small><input type="file" accept=".jpg,.jpeg,.png,.webp,.heic,.heif" :disabled="uploading.last" @change="onFrameUpload($event, 'last')" /></label>
          </div>
          <p class="help">图片不超过 30MB，边长 256–5760px，宽高比 0.4–2.5。</p>
        </div>

        <div v-if="mode === 'multimodal_reference'" class="reference-section">
          <div v-for="mediaType in (['image', 'video', 'audio'] as MiniMaxH3MediaType[])" :key="mediaType" class="media-block">
            <div class="media-head"><strong>{{ mediaType === 'image' ? '参考图片' : mediaType === 'video' ? '参考视频' : '参考音频' }}</strong><span>{{ references[mediaType].length }}/{{ MEDIA_LIMITS[mediaType].count }}</span></div>
            <div class="url-row"><input v-model="manualUrls[mediaType]" type="url" placeholder="粘贴 HTTP/HTTPS 素材 URL" /><button class="secondary" type="button" @click="addManualUrl(mediaType)">添加 URL</button></div>
            <label class="upload-box">{{ uploading[mediaType] ? '上传中…' : '选择本地文件上传' }}<input type="file" multiple :accept="mediaType === 'image' ? '.jpg,.jpeg,.png,.webp,.heic,.heif' : mediaType === 'video' ? '.mp4,.mov' : '.wav,.mp3'" :disabled="uploading[mediaType]" @change="onReferenceUpload($event, mediaType)" /></label>
            <ul v-if="references[mediaType].length" class="media-list"><li v-for="(item, index) in references[mediaType]" :key="item.url"><span>{{ item.name }}<small v-if="item.duration"> · {{ item.duration.toFixed(1) }} 秒</small></span><button type="button" @click="removeReference(mediaType, index)">移除</button></li></ul>
            <p v-if="mediaType !== 'image'" class="help">每个 2–15 秒；本地文件已添加总时长 {{ totalDuration(mediaType).toFixed(1) }}/15 秒。</p>
          </div>
          <p class="help warning">视频应为 MP4/MOV、H.264/H.265、23.976–60 FPS。手工 URL 的文件属性由 ephone 上游校验。</p>
        </div>

        <p v-if="error" class="error-box">{{ error }}</p>
        <button class="primary" type="submit" :disabled="isBusy">{{ submitting ? '正在提交…' : polling ? '生成处理中…' : '使用 MiniMax-H3 生成' }}</button>
      </form>

      <aside class="panel result-panel">
        <div class="panel-head"><div><h2>生成结果</h2><p>提交后每 10 秒查询一次任务状态，最长等待 20 分钟。</p></div><span v-if="taskStatus" class="status">{{ taskStatus }}</span></div>
        <div v-if="taskId" class="task-id"><span>任务 ID</span><code>{{ taskId }}</code></div>
        <video v-if="resultUrl" class="result-video" :src="resultUrl" controls playsinline />
        <div v-else class="result-empty"><span v-if="polling" class="spinner" /><p>{{ polling ? 'MiniMax-H3 正在生成视频，请保持页面打开。' : '生成结果将在这里显示。' }}</p></div>
        <div v-if="resultUrl" class="result-actions"><a class="secondary" :href="resultUrl" target="_blank" rel="noreferrer">打开视频</a></div>
        <details v-if="prettyOutputs"><summary>查看上游输出</summary><pre>{{ prettyOutputs }}</pre></details>
      </aside>
    </section>
  </main>
</template>

<style scoped>
.h3-shell{min-height:100vh;padding:40px 28px 64px;color:#e2e8f0;background:radial-gradient(circle at top right,rgba(124,58,237,.18),transparent 34%),#070b16}.hero,.model-switch,.mode-grid,.workspace-grid{width:min(1400px,100%);margin:0 auto 18px}.hero{display:flex;justify-content:space-between;gap:24px;align-items:center}.hero h1{margin:4px 0 8px;font-size:clamp(30px,4vw,52px);color:#fff}.hero p{margin:0;color:#aebbd0}.eyebrow{font-size:12px!important;font-weight:800;letter-spacing:.16em;text-transform:uppercase;color:#a78bfa!important}.hero-badge,.panel,.model-card,.mode-card{border:1px solid rgba(148,163,184,.18);background:rgba(15,23,42,.84);border-radius:20px}.hero-badge{padding:16px 24px;display:grid;gap:4px}.hero-badge span,.model-card span,.mode-card span,.help{font-size:13px;color:#94a3b8}.model-switch{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.model-card{padding:16px 18px;color:#e2e8f0;text-align:left;text-decoration:none;display:grid;gap:4px;cursor:pointer}.model-card.active{border-color:#8b5cf6;box-shadow:0 0 0 3px rgba(139,92,246,.13)}.mode-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.mode-card{padding:18px;color:#e2e8f0;text-align:left;display:grid;gap:7px;cursor:pointer}.mode-card.active{border-color:#60a5fa;background:rgba(30,58,138,.22)}.workspace-grid{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(360px,.85fr);gap:18px;align-items:start}.panel{padding:22px}.panel-head{display:flex;justify-content:space-between;gap:16px;align-items:start;margin-bottom:18px}.panel-head h2{margin:0 0 5px;color:#fff}.panel-head p{margin:0;color:#94a3b8}.counter,.status{padding:6px 10px;border-radius:999px;background:rgba(139,92,246,.15);color:#c4b5fd;font-size:12px;white-space:nowrap}.field{display:grid;gap:7px;margin-bottom:16px}.field span,.media-head strong{font-weight:700;color:#f8fafc}.field input,.field textarea,.field select,.url-row input{width:100%;box-sizing:border-box;border:1px solid rgba(148,163,184,.22);border-radius:12px;padding:11px 12px;color:#f8fafc;background:rgba(2,6,23,.6);font:inherit}.field textarea{resize:vertical}.parameter-grid,.frame-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.check-field{display:flex;gap:9px;align-items:center;padding-top:27px}.reference-section{margin:8px 0 18px;padding:16px;border:1px solid rgba(148,163,184,.14);border-radius:16px;background:rgba(2,6,23,.28)}.media-block+ .media-block{margin-top:18px;padding-top:18px;border-top:1px solid rgba(148,163,184,.14)}.media-head{display:flex;justify-content:space-between;margin-bottom:9px}.url-row{display:flex;gap:8px}.url-row input{flex:1}.upload-box{display:block;margin-top:9px;padding:11px;border:1px dashed rgba(96,165,250,.45);border-radius:12px;text-align:center;color:#bfdbfe;cursor:pointer}.upload-box input{display:none}.media-list{list-style:none;padding:0;margin:10px 0 0;display:grid;gap:7px}.media-list li{display:flex;justify-content:space-between;gap:10px;padding:8px 10px;border-radius:10px;background:rgba(30,41,59,.72);word-break:break-all}.media-list button{border:0;background:none;color:#fca5a5;cursor:pointer}.help{margin:8px 0 0}.warning{color:#fbbf24}.primary,.secondary{border:1px solid rgba(148,163,184,.25);border-radius:12px;padding:11px 16px;font:inherit;font-weight:750;cursor:pointer;text-decoration:none}.primary{width:100%;border-color:#7c3aed;color:#fff;background:linear-gradient(135deg,#7c3aed,#2563eb)}.primary:disabled{opacity:.55;cursor:not-allowed}.secondary{color:#e2e8f0;background:rgba(30,41,59,.72);white-space:nowrap}.error-box{padding:12px;border:1px solid rgba(248,113,113,.35);border-radius:12px;color:#fecaca;background:rgba(127,29,29,.22)}.result-panel{position:sticky;top:20px}.task-id{display:grid;gap:5px;margin-bottom:14px}.task-id span{font-size:12px;color:#94a3b8}.task-id code{word-break:break-all}.result-empty{min-height:320px;display:grid;place-content:center;justify-items:center;text-align:center;color:#94a3b8}.spinner{width:34px;height:34px;border:3px solid rgba(148,163,184,.25);border-top-color:#8b5cf6;border-radius:50%;animation:spin .8s linear infinite}.result-video{width:100%;max-height:600px;border-radius:14px;background:#000}.result-actions{display:flex;margin-top:12px}details{margin-top:16px}summary{cursor:pointer;color:#c4b5fd}pre{overflow:auto;max-height:280px;padding:12px;border-radius:12px;background:#020617;color:#cbd5e1;white-space:pre-wrap;word-break:break-word}@keyframes spin{to{transform:rotate(360deg)}}@media(max-width:900px){.workspace-grid{grid-template-columns:1fr}.result-panel{position:static}}@media(max-width:680px){.h3-shell{padding:24px 14px 48px}.hero{align-items:flex-start;flex-direction:column}.model-switch,.mode-grid,.parameter-grid,.frame-grid{grid-template-columns:1fr}.url-row{flex-direction:column}}
</style>
