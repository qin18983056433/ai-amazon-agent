<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  createVideoTemplate,
  deleteVideoHistory,
  deleteVideoTemplate,
  generateVideo,
  listVideoHistory,
  listVideoTemplates,
  uploadImageToCos,
  type PromptTemplate,
  type VideoGenerationRequest,
  type VideoHistoryItem,
  type WorkflowType,
} from '../api/video'

const WORKFLOWS: Array<{ value: WorkflowType; label: string; description: string; accent: string }> = [
  { value: 'text_to_video', label: '文生视频', description: '输入场景描述，生成完整视频。', accent: '#60a5fa' },
  { value: 'image_to_video', label: '图生视频', description: '上传参考图，驱动画面动态化。', accent: '#a78bfa' },
  { value: 'start_end_frame_video', label: '首尾帧视频', description: '上传首尾帧，生成平滑过渡视频。', accent: '#34d399' },
  { value: 'image_audio_video', label: '图片语音合成视频', description: '图像 + 文本/音频，生成带声音的视频。', accent: '#f59e0b' },
]

const currentWorkflow = ref<WorkflowType>('text_to_video')
const prompt = ref('')
const negativePrompt = ref('')
const duration = ref(5)
const frameRate = ref(24)
const width = ref(1280)
const height = ref(720)
const seed = ref<number | null>(null)
const referenceImageUrl = ref('')
const startFrameUrl = ref('')
const endFrameUrl = ref('')
const audioUrl = ref('')
const audioFileName = ref('')
const resultPayload = ref<string>('')
const resultVideoUrl = ref('')
const downloadVideoUrl = computed(() => resultVideoUrl.value)
const loading = ref(false)
const resultPolling = ref(false)
const error = ref('')
const isGenerating = computed(() => loading.value || resultPolling.value)
const generatingHint = computed(() => {
  switch (currentWorkflow.value) {
    case 'text_to_video':
      return '正在生成视频帧并合成中…'
    case 'image_to_video':
      return '正在读取参考图并生成动态视频…'
    case 'start_end_frame_video':
      return '正在对齐首尾帧并做平滑过渡…'
    case 'image_audio_video':
      return '正在合成图片、音频和视频内容…'
  }
})
const templates = ref<PromptTemplate[]>([])
const history = ref<VideoHistoryItem[]>([])
const historyPage = ref(1)
const historyPageSize = 8
const templateName = ref('')
const templateDescription = ref('')
const templateContent = ref('')
const templateTags = ref('')
const templateType = ref<'image' | 'video'>('video')
const promptTemplateModalOpen = ref(false)
const imageTemplateModalOpen = ref(false)
const promptTemplateMode = ref<'preview' | 'upload' | 'manage'>('preview')
const imageTemplateMode = ref<'preview' | 'upload' | 'manage'>('preview')
const templateQuery = ref('')
const referencePreviewUrl = ref('')
const referenceUploading = ref(false)
const referenceFileName = ref('')
const referenceInputRef = ref<HTMLInputElement | null>(null)
const audioInputRef = ref<HTMLInputElement | null>(null)
const audioUploading = ref(false)
const imageLightboxUrl = ref('')
const resultSectionRef = ref<HTMLElement | null>(null)
const copiedVideoUrl = ref(false)

const activeWorkflow = computed(() => WORKFLOWS.find((item) => item.value === currentWorkflow.value) ?? WORKFLOWS[0])
const canGenerate = computed(() => !!prompt.value.trim() && !loading.value)
const historyTotalPages = computed(() => Math.max(1, Math.ceil(history.value.length / historyPageSize)))
const pagedHistory = computed(() => history.value.slice((historyPage.value - 1) * historyPageSize, historyPage.value * historyPageSize))
const historySummary = (item: VideoHistoryItem) => {
  const input = item.input_params as Record<string, unknown>
  const parts: string[] = []
  if (item.workflow_type) parts.push(item.workflow_type)
  if (typeof input.reference_image_url === 'string' && input.reference_image_url) parts.push('参考图')
  if (typeof input.start_frame_url === 'string' && input.start_frame_url) parts.push('首帧')
  if (typeof input.end_frame_url === 'string' && input.end_frame_url) parts.push('尾帧')
  if (typeof input.audio_url === 'string' && input.audio_url) parts.push('音频')
  return parts.slice(0, 4)
}
const suggestedPrompt = computed(() => {
  switch (currentWorkflow.value) {
    case 'text_to_video':
      return '例：一辆复古跑车沿着海岸公路驶过，镜头平稳跟拍，电影感，黄昏光线'
    case 'image_to_video':
      return '例：让参考图中的主体缓慢转身并向前移动，保持镜头稳定，细节自然'
    case 'start_end_frame_video':
      return '例：从第一帧的远景逐渐推进到最后一帧的特写，过渡自然柔和'
    case 'image_audio_video':
      return '例：人物边说边轻微手势，镜头缓慢横移，配合轻柔背景音乐'
  }
})

const filteredTemplates = computed(() => {
  const keyword = templateQuery.value.trim().toLowerCase()
  return templates.value.filter((item) => {
    const matchesWorkflow = item.workflow_type === currentWorkflow.value
    const matchesType = item.template_type === (imageTemplateModalOpen.value ? 'image' : 'video')
    const matchesKeyword = !keyword || [item.name, item.description, item.content, ...(item.tags ?? [])].join(' ').toLowerCase().includes(keyword)
    return matchesWorkflow && matchesType && matchesKeyword
  })
})

function templateImageUrl(template: PromptTemplate): string {
  const urls = template.content.trim().split(/\s+/).filter((item) => /^https?:\/\//i.test(item))
  return urls[0] ?? template.content
}

function closeModals() {
  promptTemplateModalOpen.value = false
  imageTemplateModalOpen.value = false
  promptTemplateMode.value = 'preview'
  imageTemplateMode.value = 'preview'
  templateQuery.value = ''
}

function openPromptTemplateModal(mode: 'preview' | 'upload' | 'manage' = 'preview') {
  imageTemplateModalOpen.value = false
  promptTemplateModalOpen.value = true
  promptTemplateMode.value = mode
  templateQuery.value = ''
}

function openImageTemplateModal(mode: 'preview' | 'upload' | 'manage' = 'preview') {
  promptTemplateModalOpen.value = false
  imageTemplateModalOpen.value = true
  imageTemplateMode.value = mode
  templateQuery.value = ''
}

function prevHistoryPage() {
  historyPage.value = Math.max(1, historyPage.value - 1)
}

function nextHistoryPage() {
  historyPage.value = Math.min(historyTotalPages.value, historyPage.value + 1)
}

function applyTemplate(template: PromptTemplate) {
  if (template.template_type === 'video' || template.content.includes('{prompt}')) prompt.value = template.content
  if (template.tags?.length) negativePrompt.value = negativePrompt.value || template.tags.join(', ')
  if (template.template_type === 'image') {
    const urls = template.content.split(/\s+/).filter((item) => /^https?:\/\//i.test(item))
    if (currentWorkflow.value === 'image_to_video' || currentWorkflow.value === 'image_audio_video') {
      referenceImageUrl.value = urls[0] ?? template.content
      referencePreviewUrl.value = referenceImageUrl.value
    }
    if (currentWorkflow.value === 'start_end_frame_video') {
      startFrameUrl.value = urls[0] ?? template.content
      endFrameUrl.value = urls[1] ?? template.content
    }
  }
  closeModals()
}

async function deleteTemplate(template: PromptTemplate) {
  if (!window.confirm(`确认删除模板「${template.name}」吗？`)) return
  try {
    await deleteVideoTemplate(template.id)
    templates.value = templates.value.filter((item) => item.id !== template.id)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除模板失败'
  }
}

function applyHistory(item: VideoHistoryItem) {
  currentWorkflow.value = item.workflow_type
  prompt.value = item.prompt
  negativePrompt.value = typeof item.input_params.negative_prompt === 'string' ? item.input_params.negative_prompt : ''
  duration.value = typeof item.input_params.duration === 'number' ? item.input_params.duration : duration.value
  frameRate.value = typeof item.input_params.frame_rate === 'number' ? item.input_params.frame_rate : frameRate.value
  width.value = typeof item.input_params.width === 'number' ? item.input_params.width : width.value
  height.value = typeof item.input_params.height === 'number' ? item.input_params.height : height.value
  referenceImageUrl.value = typeof item.input_params.reference_image_url === 'string' ? item.input_params.reference_image_url : ''
  startFrameUrl.value = typeof item.input_params.start_frame_url === 'string' ? item.input_params.start_frame_url : ''
  endFrameUrl.value = typeof item.input_params.end_frame_url === 'string' ? item.input_params.end_frame_url : ''
  audioUrl.value = typeof item.input_params.audio_url === 'string' ? item.input_params.audio_url : ''
  referencePreviewUrl.value = referenceImageUrl.value
  referenceFileName.value = ''
  audioFileName.value = ''
  resultPayload.value = JSON.stringify({ workflow_type: item.workflow_type, prompt: item.prompt, status: item.status, created_at: item.created_at }, null, 2)
  resultVideoUrl.value = typeof item.result_url === 'string' ? item.result_url : ''
}

async function removeHistory(item: VideoHistoryItem) {
  await deleteVideoHistory(item.id)
  await refreshHistory()
}

async function downloadVideo() {
  if (!downloadVideoUrl.value) return
  try {
    window.open(downloadVideoUrl.value, '_blank', 'noreferrer')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '下载视频失败'
  }
}

async function copyVideoUrl() {
  if (!downloadVideoUrl.value) return
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(downloadVideoUrl.value)
    } else {
      const textarea = document.createElement('textarea')
      textarea.value = downloadVideoUrl.value
      textarea.style.position = 'fixed'
      textarea.style.opacity = '0'
      document.body.appendChild(textarea)
      textarea.focus()
      textarea.select()
      document.execCommand('copy')
      textarea.remove()
    }
    copiedVideoUrl.value = true
    window.setTimeout(() => { copiedVideoUrl.value = false }, 1800)
  } catch {
    error.value = '复制下载地址失败，请手动复制页面中的下载地址'
  }
}

async function scrollResultIntoView() {
  await new Promise((resolve) => setTimeout(resolve, 50))
  resultSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

async function refreshTemplates() { templates.value = await listVideoTemplates() }
async function refreshHistory() {
  history.value = await listVideoHistory()
  historyPage.value = 1
}

async function pollResultUrl(initialUrl: string) {
  if (!initialUrl) return ''
  resultPolling.value = true
  try {
    return initialUrl
  } finally {
    resultPolling.value = false
  }
}

async function submit() {
  if (!canGenerate.value) return
  loading.value = true
  error.value = ''
  resultVideoUrl.value = ''
  resultPayload.value = ''
  try {
    const payload: VideoGenerationRequest = {
      workflow_type: currentWorkflow.value,
      prompt: prompt.value.trim(),
      negative_prompt: negativePrompt.value.trim() || null,
      duration: duration.value,
      frame_rate: frameRate.value,
      width: width.value,
      height: height.value,
      seed: seed.value,
      reference_image_url: referenceImageUrl.value.trim() || null,
      start_frame_url: startFrameUrl.value.trim() || null,
      end_frame_url: endFrameUrl.value.trim() || null,
    }
    const res = await generateVideo(payload)
    resultPayload.value = JSON.stringify({ workflow_type: res.workflow_type, prompt_id: res.prompt_id, job_id: res.job_id, status: res.status }, null, 2)
    resultVideoUrl.value = res.result_url ?? res.download_url ?? ''
    await refreshHistory()
    await scrollResultIntoView()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '视频生成失败'
  } finally {
    loading.value = false
  }
}

async function saveTemplate() {
  const content = templateContent.value.trim() || referenceImageUrl.value.trim() || referencePreviewUrl.value.trim()
  if (!templateName.value.trim() || !content) return
  await createVideoTemplate({
    name: templateName.value.trim(),
    workflow_type: currentWorkflow.value,
    template_type: templateType.value,
    content,
    description: templateDescription.value.trim() || null,
    tags: templateTags.value.split(',').map((item) => item.trim()).filter(Boolean),
  })
  templateName.value = ''
  templateDescription.value = ''
  templateContent.value = ''
  templateTags.value = ''
  await refreshTemplates()
}

async function onReferenceUpload(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  referenceUploading.value = true
  error.value = ''
  try {
    const res = await uploadImageToCos(file)
    referenceImageUrl.value = res.url
    referencePreviewUrl.value = res.url
    referenceFileName.value = res.name || file.name
  } catch (e) {
    error.value = e instanceof Error ? e.message : '参考图上传失败'
  } finally {
    referenceUploading.value = false
    if (referenceInputRef.value) referenceInputRef.value.value = ''
  }
}

async function onAudioUpload(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  audioUploading.value = true
  error.value = ''
  try {
    const res = await uploadImageToCos(file)
    audioUrl.value = res.url
    audioFileName.value = res.name || file.name
  } catch (e) {
    error.value = e instanceof Error ? e.message : '音频上传失败'
  } finally {
    audioUploading.value = false
    if (audioInputRef.value) audioInputRef.value.value = ''
  }
}

function clearReferenceImage() {
  referenceImageUrl.value = ''
  referencePreviewUrl.value = ''
  referenceFileName.value = ''
}

function clearAudioFile() {
  audioUrl.value = ''
  audioFileName.value = ''
}

function openLightbox() { if (referencePreviewUrl.value) imageLightboxUrl.value = referencePreviewUrl.value }
function closeLightbox() { imageLightboxUrl.value = '' }

watch(currentWorkflow, () => {
  prompt.value = ''
  negativePrompt.value = ''
  if (currentWorkflow.value === 'text_to_video') { width.value = 1280; height.value = 720 }
})

onMounted(async () => {
  await Promise.all([refreshTemplates(), refreshHistory()])
  prompt.value = suggestedPrompt.value
})
</script>

<template>
  <main class="video-shell">
    <section class="hero">
      <div>
        <p class="eyebrow">Video Generation Studio</p>
        <h1>视频生成页面</h1>
        <p>基于你提供的 4 份 ComfyUI 工作流，统一在这里进行参数配置、模板复用和历史回看。</p>
      </div>
      <div class="hero-card">
        <p class="eyebrow">当前工作流</p>
        <strong>{{ activeWorkflow.label }}</strong>
        <span>{{ activeWorkflow.description }}</span>
      </div>
    </section>

    <section class="model-switch">
      <button class="model-card active" type="button">
        <span>当前模型</span>
        <strong>ComfyUI 工作流</strong>
      </button>
      <RouterLink class="model-card" to="/workspace/video-generation/minimax-h3">
        <span>新模型</span>
        <strong>MiniMax-H3</strong>
      </RouterLink>
    </section>

    <section class="workflow-grid">
      <button v-for="workflow in WORKFLOWS" :key="workflow.value" class="workflow-card" :class="{ active: workflow.value === currentWorkflow }" type="button" @click="currentWorkflow = workflow.value">
        <p class="chip" :style="{ '--chip': workflow.accent }">{{ workflow.label }}</p>
        <strong>{{ workflow.description }}</strong>
      </button>
    </section>

    <section class="content-grid">
      <div class="panel">
        <div class="panel-head inline-head">
          <div>
            <h2>参数配置</h2>
            <p>根据当前工作流调整提示词与输入参数。</p>
          </div>
          <div class="inline-actions">
            <button class="ghost tiny" type="button" @click="openPromptTemplateModal('preview')">提示词模板</button>
            <button class="ghost tiny" type="button" @click="openImageTemplateModal('preview')">参考图片模板</button>
          </div>
        </div>

        <div class="field-grid">
          <label>
            <span>提示词</span>
            <textarea v-model="prompt" rows="6" :placeholder="suggestedPrompt" />
          </label>
          <label>
            <span>反向提示词</span>
            <textarea v-model="negativePrompt" rows="4" placeholder="例如：模糊、抖动、畸变、低质量..." />
          </label>
        </div>

        <div class="param-grid">
          <label><span>时长（秒）</span><input v-model.number="duration" type="number" min="1" max="120" /></label>
          <label><span>帧率</span><input v-model.number="frameRate" type="number" min="1" max="120" /></label>
          <label><span>宽度</span><input v-model.number="width" type="number" min="64" max="4096" /></label>
          <label><span>高度</span><input v-model.number="height" type="number" min="64" max="4096" /></label>
          <label><span>Seed</span><input v-model.number="seed" type="number" placeholder="可选" /></label>
        </div>

        <div class="conditional-grid">
          <label v-if="currentWorkflow === 'image_to_video' || currentWorkflow === 'image_audio_video'">
            <div class="label-row">
              <span>参考图</span>
              <div class="inline-actions">
                <button class="ghost tiny" type="button" @click="openImageTemplateModal('preview')">模板选择</button>
                <button class="ghost tiny" type="button" :disabled="referenceUploading" @click="referenceInputRef?.click()">{{ referenceUploading ? '上传中…' : '图片上传' }}</button>
              </div>
            </div>
            <input v-model="referenceImageUrl" type="text" placeholder="参考图地址 / 模板地址" />
            <input ref="referenceInputRef" class="hidden-file" type="file" accept="image/*" @change="onReferenceUpload" />
          </label>
          <label v-if="currentWorkflow === 'start_end_frame_video'">
            <div class="label-row">
              <span>首帧</span>
              <div class="inline-actions">
                <button class="ghost tiny" type="button" @click="openImageTemplateModal('preview')">模板选择</button>
                <button class="ghost tiny" type="button" :disabled="referenceUploading" @click="referenceInputRef?.click()">{{ referenceUploading ? '上传中…' : '图片上传' }}</button>
              </div>
            </div>
            <input v-model="startFrameUrl" type="text" placeholder="首帧地址 / 模板地址" />
            <input ref="referenceInputRef" class="hidden-file" type="file" accept="image/*" @change="onReferenceUpload" />
          </label>
          <label v-if="currentWorkflow === 'start_end_frame_video'">
            <div class="label-row">
              <span>尾帧</span>
              <div class="inline-actions">
                <button class="ghost tiny" type="button" @click="openImageTemplateModal('preview')">模板选择</button>
                <button class="ghost tiny" type="button" :disabled="referenceUploading" @click="referenceInputRef?.click()">{{ referenceUploading ? '上传中…' : '图片上传' }}</button>
              </div>
            </div>
            <input v-model="endFrameUrl" type="text" placeholder="尾帧地址 / 模板地址" />
            <input ref="referenceInputRef" class="hidden-file" type="file" accept="image/*" @change="onReferenceUpload" />
          </label>
          <label v-if="currentWorkflow === 'image_audio_video'">
            <div class="label-row">
              <span>音频</span>
              <div class="inline-actions">
                <button class="ghost tiny" type="button" :disabled="audioUploading" @click="audioInputRef?.click()">{{ audioUploading ? '上传中…' : '音频上传' }}</button>
                <button class="ghost tiny" type="button" @click="clearAudioFile">清除</button>
              </div>
            </div>
            <input v-model="audioUrl" type="text" placeholder="音频地址" />
            <input ref="audioInputRef" class="hidden-file" type="file" accept="audio/*" @change="onAudioUpload" />
          </label>
        </div>

        <div v-if="referencePreviewUrl" class="reference-preview">
          <div class="preview-top">
            <strong>参考图预览</strong>
            <div class="inline-actions">
              <button class="ghost tiny" type="button" @click="openLightbox">放大预览</button>
              <button class="ghost tiny" type="button" @click="clearReferenceImage">清除</button>
            </div>
          </div>
          <img :src="referencePreviewUrl" :alt="referenceFileName || '参考图预览'" @click="openLightbox" />
          <p>{{ referenceFileName || referenceImageUrl }}</p>
        </div>

        <div class="actions">
          <button class="primary" type="button" :disabled="!canGenerate" @click="submit">{{ loading ? '生成中…' : '开始生成' }}</button>
          <button class="ghost" type="button" @click="prompt = suggestedPrompt">填入示例提示词</button>
        </div>

        <p v-if="error" class="error">{{ error }}</p>
      </div>

      <div class="panel result-panel" ref="resultSectionRef">
        <div class="panel-head">
          <h2>生成结果</h2>
          <p>提交后会返回任务状态和视频地址。</p>
        </div>
        <div v-if="isGenerating" class="result-waiting-box">
          <div class="waiting-orb"></div>
          <div class="waiting-content">
            <strong>{{ generatingHint }}</strong>
            <p>{{ loading ? '系统正在生成并等待视频结果，请稍候…' : '视频文件已返回，正在准备展示…' }}</p>
            <div class="waiting-bars">
              <span></span><span></span><span></span><span></span>
            </div>
          </div>
        </div>
        <div v-else-if="resultVideoUrl" class="result-video-box">
          <p class="result-video-hint">视频已生成，可直接下载。</p>
          <p class="result-video-hint">下载地址：{{ resultVideoUrl }}</p>
          <div class="result-video-actions">
            <button class="action-pill primary-action" type="button" @click="downloadVideo">下载视频</button>
            <button class="action-pill" type="button" @click="copyVideoUrl">{{ copiedVideoUrl ? '已复制' : '复制下载地址' }}</button>
          </div>
        </div>
        <div v-else-if="resultPayload" class="result-box">
          <pre>{{ resultPayload }}</pre>
        </div>
        <div v-else class="empty-box">等待生成任务。</div>
      </div>
    </section>

    <section class="history-panel">
      <div class="panel-head">
        <h2>历史记录</h2>
        <p>点击卡片可恢复历史参数。</p>
      </div>
      <div v-if="pagedHistory.length" class="history-grid">
        <article v-for="item in pagedHistory" :key="item.id" class="history-card">
          <div class="history-topline">
            <div class="history-meta">
              <strong>{{ item.workflow_type }}</strong>
              <span class="history-time">{{ item.created_at }}</span>
            </div>
            <span class="history-status">{{ item.status }}</span>
          </div>
          <p class="history-prompt">{{ item.prompt }}</p>
          <div class="history-tags">
            <span v-for="tag in historySummary(item)" :key="tag" class="history-tag">{{ tag }}</span>
          </div>
          <div class="history-actions">
            <button type="button" class="history-pill" @click="applyHistory(item)">恢复记录</button>
            <button type="button" class="history-pill danger" @click="removeHistory(item)">删除记录</button>
          </div>
        </article>
      </div>
      <div v-else class="empty-box">暂无历史记录，先生成一次视频吧。</div>
      <div v-if="history.length > historyPageSize" class="history-pagination">
        <button class="ghost tiny" type="button" :disabled="historyPage <= 1" @click="prevHistoryPage">上一页</button>
        <span>第 {{ historyPage }} / {{ historyTotalPages }} 页</span>
        <button class="ghost tiny" type="button" :disabled="historyPage >= historyTotalPages" @click="nextHistoryPage">下一页</button>
      </div>
    </section>

    <teleport to="body">
      <transition name="fade">
        <div v-if="promptTemplateModalOpen || imageTemplateModalOpen" class="modal-mask" @click.self="closeModals">
          <div class="modal-card">
            <div class="modal-head">
              <div>
                <p class="eyebrow">Template Library</p>
                <h3>{{ imageTemplateModalOpen ? '参考图片模板' : '提示词模板' }}</h3>
              </div>
              <button class="ghost tiny" type="button" @click="closeModals">关闭</button>
            </div>
            <div class="template-tabs">
              <button class="template-tab" :class="{ active: imageTemplateMode === 'preview' }" type="button" @click="openImageTemplateModal('preview')">查看/选择</button>
              <button class="template-tab" :class="{ active: imageTemplateMode === 'upload' }" type="button" @click="openImageTemplateModal('upload')">上传模板</button>
              <button class="template-tab" :class="{ active: imageTemplateMode === 'manage' }" type="button" @click="openImageTemplateModal('manage')">管理/删除</button>
            </div>
            <div class="template-modal-tools">
              <label>
                <span>搜索模板</span>
                <input v-model="templateQuery" type="text" placeholder="输入关键词过滤模板" />
              </label>
            </div>
            <div v-if="imageTemplateMode === 'upload'" class="template-form-modal">
              <div class="template-row">
                <label><span>模板名</span><input v-model="templateName" type="text" placeholder="请输入模板名" /></label>
                <label>
                  <span>模板类型</span>
                  <select v-model="templateType">
                    <option value="image">参考图片模板</option>
                  </select>
                </label>
              </div>
              <label><span>模板说明</span><input v-model="templateDescription" type="text" placeholder="模板用途说明" /></label>
              <label><span>模板内容</span><textarea v-model="templateContent" rows="4" placeholder="粘贴图片 URL 或上传后回填的 COS 地址" /></label>
              <label><span>标签</span><input v-model="templateTags" type="text" placeholder="商品,电影感,主图" /></label>
              <div class="upload-preview-grid" v-if="referencePreviewUrl">
                <strong>上传预览</strong>
                <img :src="referencePreviewUrl" :alt="referenceFileName || '模板上传预览'" />
                <p>{{ referenceFileName || referencePreviewUrl }}</p>
              </div>
              <div class="actions compact">
                <button class="ghost" type="button" :disabled="referenceUploading" @click="referenceInputRef?.click()">{{ referenceUploading ? '上传中…' : '重新上传图片' }}</button>
                <button class="ghost" type="button" @click="templateContent = referenceImageUrl">用当前参考图填充</button>
                <button class="ghost" type="button" @click="templateContent = referencePreviewUrl">用当前预览图填充</button>
                <button class="primary" type="button" @click="saveTemplate">保存模板</button>
              </div>
            </div>
            <input v-if="imageTemplateModalOpen && imageTemplateMode === 'upload'" ref="referenceInputRef" class="hidden-file" type="file" accept="image/*" @change="onReferenceUpload" />
            <div v-if="imageTemplateMode === 'manage'" class="modal-list manage-list">
              <div v-if="filteredTemplates.length">
                <article v-for="template in filteredTemplates" :key="template.id" class="template-asset-card">
                  <img v-if="template.template_type === 'image'" :src="templateImageUrl(template)" :alt="template.name" class="modal-thumb asset-thumb" />
                  <div class="template-asset-body">
                    <div class="template-asset-head">
                      <div>
                        <strong>{{ template.name }}</strong>
                        <p>{{ template.description || template.content }}</p>
                      </div>
                      <span class="template-badge">{{ template.template_type === 'image' ? '图片' : '视频' }}</span>
                    </div>
                    <div class="template-asset-meta">
                      <span>{{ template.workflow_type }}</span>
                      <span v-if="template.tags?.length">{{ template.tags.join(' · ') }}</span>
                    </div>
                    <div class="manage-item-actions">
                      <button class="ghost tiny" type="button" @click="applyTemplate(template)">选择</button>
                      <button class="ghost tiny danger-text" type="button" @click="deleteTemplate(template)">删除</button>
                    </div>
                  </div>
                </article>
              </div>
              <div v-else class="empty-box empty-box-soft">暂无可管理模板，可以先上传一个模板。</div>
            </div>
            <div v-else-if="filteredTemplates.length" class="modal-list">
              <button v-for="template in filteredTemplates" :key="template.id" type="button" class="modal-item" @click="applyTemplate(template)">
                <img v-if="template.template_type === 'image'" :src="templateImageUrl(template)" :alt="template.name" class="modal-thumb" />
                <div class="modal-item-body">
                  <strong>{{ template.name }}</strong>
                  <span>{{ template.description || template.content }}</span>
                </div>
              </button>
            </div>
            <div v-else class="empty-box empty-box-soft">暂无匹配模板，可以先保存一个。</div>
          </div>
        </div>
      </transition>
    </teleport>

    <teleport to="body">
      <transition name="fade">
        <div v-if="imageLightboxUrl" class="modal-mask" @click.self="closeLightbox">
          <div class="modal-card lightbox-card">
            <div class="modal-head">
              <div>
                <p class="eyebrow">Preview</p>
                <h3>参考图放大预览</h3>
              </div>
              <button class="ghost tiny" type="button" @click="closeLightbox">关闭</button>
            </div>
            <img :src="imageLightboxUrl" alt="参考图放大预览" class="lightbox-image" />
          </div>
        </div>
      </transition>
    </teleport>
  </main>
</template>

<style scoped>
.video-shell { min-height: calc(100vh - 84px); padding: 32px 24px 64px; color: #f8fafc; background: radial-gradient(circle at top, rgba(59, 130, 246, 0.16), transparent 36%), linear-gradient(180deg, #07111f 0%, #0f172a 56%, #08111f 100%); }
.hero, .model-switch, .workflow-grid, .content-grid, .history-panel { width: min(1400px, 100%); margin: 0 auto 1rem; }
.model-switch { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.85rem; }
.model-card { display: grid; gap: 0.3rem; padding: 1rem; text-align: left; text-decoration: none; cursor: pointer; color: #e2e8f0; border: 1px solid rgba(148, 163, 184, 0.18); background: rgba(15, 23, 42, 0.82); border-radius: 18px; }
.model-card span { color: #94a3b8; font-size: 0.8rem; }
.model-card.active { border-color: rgba(96, 165, 250, 0.7); box-shadow: 0 0 0 4px rgba(96, 165, 250, 0.12); }
.hero { display: flex; justify-content: space-between; gap: 1rem; align-items: end; padding-bottom: 0.5rem; }
.hero-card, .panel, .workflow-card, .history-card { border: 1px solid rgba(148, 163, 184, 0.18); background: rgba(15, 23, 42, 0.82); border-radius: 22px; }
.hero-card { min-width: 260px; padding: 1rem; }
.hero-card strong { display: block; font-size: 1.15rem; margin-bottom: 0.4rem; color: #fff; }
.hero-card span { color: #cbd5e1; }
.eyebrow { margin: 0 0 0.6rem; color: #93c5fd; font-size: 0.78rem; font-weight: 900; letter-spacing: 0.14em; text-transform: uppercase; }
h1 { margin: 0 0 0.8rem; font-size: clamp(2.4rem, 5vw, 4.5rem); line-height: 1; color: #fff; }
p { color: #cbd5e1; line-height: 1.8; }
strong, h2, h3, .workflow-card strong, .template-item strong, .modal-item strong, .history-headline strong { color: #fff; }
.workflow-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0.85rem; }
.workflow-card { padding: 1rem; text-align: left; cursor: pointer; }
.workflow-card.active { border-color: rgba(96, 165, 250, 0.7); box-shadow: 0 0 0 4px rgba(96, 165, 250, 0.12); }
.chip { display: inline-flex; margin: 0 0 0.65rem; padding: 0.3rem 0.6rem; border-radius: 999px; background: color-mix(in srgb, var(--chip) 18%, transparent); color: var(--chip); font-weight: 800; }
.content-grid { display: grid; grid-template-columns: 1.35fr 0.95fr; gap: 1rem; align-items: start; }
.panel { padding: 1.2rem; }
.panel-head h2, .modal-head h3 { margin: 0 0 0.35rem; color: #fff; }
.panel-head p, .history-prompt, .template-item span, .modal-item span, .history-headline span, .reference-preview p { color: #cbd5e1; }
.inline-head { display: flex; align-items: start; justify-content: space-between; gap: 1rem; }
.inline-actions { display: flex; gap: 0.5rem; flex-wrap: wrap; }
.field-grid, .param-grid, .conditional-grid { display: grid; gap: 0.9rem; margin-bottom: 0.9rem; }
.field-grid { grid-template-columns: 1fr; }
.param-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.conditional-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
label { display: grid; gap: 0.45rem; }
.label-row { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; }
label span { color: #f8fafc; font-size: 0.78rem; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase; }
input, textarea, select { width: 100%; box-sizing: border-box; border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 14px; padding: 0.85rem 0.95rem; color: #f8fafc; background: rgba(2, 6, 23, 0.42); font: inherit; }
textarea { min-height: 120px; }
.actions { display: flex; gap: 0.75rem; flex-wrap: wrap; }
.actions.compact { margin-top: 0.6rem; }
.primary, .ghost { min-height: 44px; border-radius: 999px; padding: 0 1rem; font: inherit; font-weight: 800; cursor: pointer; }
.primary { border: 0; color: #fff; background: linear-gradient(135deg, #60a5fa, #a78bfa); }
.ghost { border: 1px solid rgba(148, 163, 184, 0.22); color: #f8fafc; background: rgba(2, 6, 23, 0.34); }
.tiny { min-height: 34px; padding: 0 0.8rem; font-size: 0.88rem; }
.error { color: #f87171; margin-top: 0.8rem; }
.result-panel { min-height: 900px; }
.result-box, .empty-box, .history-card { padding: 1rem; }
.result-waiting-box { min-height: 520px; display: grid; place-items: center; gap: 1rem; text-align: center; padding: 1.5rem; border: 1px solid rgba(148, 163, 184, 0.18); border-radius: 22px; background: linear-gradient(180deg, rgba(2, 6, 23, 0.42), rgba(15, 23, 42, 0.78)); }
.waiting-orb { width: 74px; height: 74px; border-radius: 999px; background: radial-gradient(circle at 30% 30%, rgba(255,255,255,0.9), rgba(96,165,250,0.9) 35%, rgba(167,139,250,0.2) 65%, transparent 70%); box-shadow: 0 0 0 0 rgba(96,165,250,0.28); animation: orbPulse 1.8s ease-in-out infinite; }
.waiting-content strong { display: block; margin-bottom: 0.35rem; font-size: 1.05rem; color: #fff; }
.waiting-content p { margin: 0 0 1rem; color: #cbd5e1; }
.waiting-bars { display: flex; align-items: end; justify-content: center; gap: 0.35rem; height: 42px; }
.waiting-bars span { width: 10px; border-radius: 999px; background: linear-gradient(180deg, #60a5fa, #a78bfa); animation: barBounce 1.1s ease-in-out infinite; }
.waiting-bars span:nth-child(1) { height: 12px; animation-delay: 0s; }
.waiting-bars span:nth-child(2) { height: 24px; animation-delay: 0.12s; }
.waiting-bars span:nth-child(3) { height: 18px; animation-delay: 0.24s; }
.waiting-bars span:nth-child(4) { height: 30px; animation-delay: 0.36s; }
@keyframes orbPulse { 0%, 100% { transform: scale(0.98); box-shadow: 0 0 0 0 rgba(96,165,250,0.18); } 50% { transform: scale(1.04); box-shadow: 0 0 0 20px rgba(96,165,250,0); } }
@keyframes barBounce { 0%, 100% { transform: scaleY(0.8); opacity: 0.55; } 50% { transform: scaleY(1.2); opacity: 1; } }
.result-box pre, .history-card pre { margin: 0; white-space: pre-wrap; color: #cbd5e1; font-family: inherit; font-size: 0.88rem; }
.history-panel { padding: 1.2rem; border: 1px solid rgba(148, 163, 184, 0.18); border-radius: 22px; background: rgba(15, 23, 42, 0.82); }
.history-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.85rem; }
.history-card { cursor: default; }
.history-actions { display: flex; gap: 0.5rem; flex-wrap: wrap; margin: 0.2rem 0 0.5rem; }
.reuse-btn.danger { border-color: rgba(248, 113, 113, 0.35); color: #fecaca; }
.result-video-box { display: grid; gap: 0.85rem; padding: 1rem; border: 1px solid rgba(148, 163, 184, 0.18); border-radius: 20px; background: linear-gradient(180deg, rgba(2, 6, 23, 0.36), rgba(15, 23, 42, 0.58)); }
.result-video-box video { width: 100%; border-radius: 16px; background: #020617; box-shadow: 0 18px 42px rgba(0, 0, 0, 0.24); }
.result-video-actions { display: flex; gap: 0.65rem; flex-wrap: wrap; }
.action-pill, .history-pill { min-height: 40px; border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 999px; padding: 0 0.95rem; color: #e2e8f0; background: rgba(2, 6, 23, 0.34); font: inherit; font-weight: 800; cursor: pointer; transition: transform 0.2s ease, border-color 0.2s ease, background 0.2s ease; }
.action-pill:hover, .history-pill:hover { transform: translateY(-1px); border-color: rgba(96, 165, 250, 0.45); background: rgba(96, 165, 250, 0.12); }
.primary-action { border-color: rgba(96, 165, 250, 0.55); background: linear-gradient(135deg, rgba(96, 165, 250, 0.24), rgba(167, 139, 250, 0.18)); }
.history-pill.danger { border-color: rgba(248, 113, 113, 0.3); color: #fecaca; }
.history-headline { display: flex; justify-content: space-between; gap: 1rem; margin-bottom: 0.6rem; }
.history-prompt { margin: 0 0 0.7rem; }
.modal-mask { position: fixed; inset: 0; z-index: 1000; display: grid; place-items: center; padding: 24px; background: rgba(2, 6, 23, 0.78); backdrop-filter: blur(12px); }
.modal-card { width: min(900px, 92vw); max-height: 86vh; overflow: auto; padding: 1.2rem; border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 24px; background: rgba(15, 23, 42, 0.98); }
.lightbox-card { width: min(1100px, 94vw); }
.lightbox-image { width: 100%; max-height: 72vh; object-fit: contain; border-radius: 18px; border: 1px solid rgba(148, 163, 184, 0.18); background: rgba(2, 6, 23, 0.34); }
.modal-head { display: flex; align-items: start; justify-content: space-between; gap: 1rem; margin-bottom: 0.8rem; }
.template-tabs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.6rem; margin-bottom: 0.9rem; }
.template-tab { min-height: 44px; border-radius: 14px; border: 1px solid rgba(148, 163, 184, 0.22); background: rgba(2, 6, 23, 0.34); color: #cbd5e1; font: inherit; font-weight: 800; cursor: pointer; }
.template-tab.active { color: #fff; border-color: rgba(96, 165, 250, 0.75); background: linear-gradient(135deg, rgba(96, 165, 250, 0.2), rgba(167, 139, 250, 0.16)); box-shadow: 0 0 0 4px rgba(96, 165, 250, 0.1); }
.template-modal-tools { display: grid; grid-template-columns: 1fr auto; gap: 0.75rem; align-items: end; }
.template-upload-box { display: flex; gap: 0.5rem; flex-wrap: wrap; }
.template-upload-box .active { border-color: rgba(96, 165, 250, 0.7); }
.template-form-modal { margin-top: 0.9rem; padding: 1rem; border: 1px solid rgba(148, 163, 184, 0.14); border-radius: 18px; background: rgba(2, 6, 23, 0.24); }
.upload-preview-grid { margin-top: 0.75rem; padding: 0.75rem; border-radius: 16px; border: 1px solid rgba(148, 163, 184, 0.14); background: rgba(15, 23, 42, 0.7); display: grid; gap: 0.5rem; }
.upload-preview-grid strong { color: #fff; }
.upload-preview-grid img { width: 100%; max-height: 220px; object-fit: contain; border-radius: 14px; border: 1px solid rgba(148, 163, 184, 0.18); background: rgba(2, 6, 23, 0.4); }
.upload-preview-grid p { margin: 0; color: #cbd5e1; word-break: break-all; font-size: 0.88rem; }
.modal-list { display: grid; gap: 0.75rem; margin-top: 0.9rem; }
.modal-item { display: flex; align-items: center; gap: 0.9rem; width: 100%; text-align: left; padding: 0.85rem; border: 1px solid rgba(148, 163, 184, 0.18); border-radius: 16px; background: rgba(2, 6, 23, 0.28); cursor: pointer; }
.modal-item:hover { border-color: rgba(96, 165, 250, 0.45); background: rgba(96, 165, 250, 0.08); }
.modal-thumb { width: 72px; height: 72px; border-radius: 12px; object-fit: cover; flex: 0 0 auto; border: 1px solid rgba(148, 163, 184, 0.18); background: rgba(2, 6, 23, 0.42); }
.modal-item-body { display: grid; gap: 0.2rem; min-width: 0; }
.manage-list { display: grid; gap: 0.75rem; }
.manage-item { align-items: start; }
.manage-item-actions { display: flex; gap: 0.5rem; margin-top: 0.35rem; flex-wrap: wrap; }
.danger-text { color: #fecaca; }
.empty-box-soft { color: #f8fafc; }
.template-row { display: grid; grid-template-columns: 1fr 220px; gap: 0.75rem; }
.reference-preview { margin: 0 0 0.9rem; padding: 1rem; border: 1px solid rgba(148, 163, 184, 0.18); border-radius: 18px; background: rgba(2, 6, 23, 0.34); }
.preview-top { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; margin-bottom: 0.8rem; }
.reference-preview img { width: 100%; max-height: 260px; object-fit: cover; border-radius: 16px; border: 1px solid rgba(148, 163, 184, 0.18); cursor: zoom-in; }
.reference-preview p { margin: 0.65rem 0 0; font-size: 0.9rem; word-break: break-all; }
.hidden-file { display: none; }
.fade-enter-active, .fade-leave-active { transition: opacity 0.2s ease; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
@media (max-width: 1180px) { .workflow-grid, .history-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } .content-grid { grid-template-columns: 1fr; } .param-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 720px) { .hero { flex-direction: column; align-items: start; } .model-switch, .workflow-grid, .history-grid, .conditional-grid, .param-grid, .template-modal-tools, .template-row { grid-template-columns: 1fr; } .video-shell { padding: 24px 14px 48px; } .inline-head, .modal-head { flex-direction: column; } }
</style>
