<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { cancelFluxJob, createImageJob, getImageJob, type ImageJob } from '../api/imageWorkspace'
import { fetchImageQuota } from '../api/imageQuota'
import { uploadReferenceImages } from '../api/image'
import ImageMaskEditor, { type ImageEditExport, type ImageEditMode } from '../components/ImageMaskEditor.vue'
import {
  createPromptTemplate,
  createImageReferenceTemplate,
  deletePromptTemplate,
  deleteImageReferenceTemplate,
  listPromptTemplates,
  listImageReferenceTemplates,
  updatePromptTemplate,
  updateImageReferenceTemplate,
  type PromptTemplateItem,
  type ImageReferenceTemplateItem,
} from '../api/templateManagement'
import {
  controlImageTaskBatch,
  createImageTaskBatch,
  deleteImageTaskBatch,
  fetchImageTaskBatch,
  fetchImageTaskBatches,
  updateImageTaskBatch,
  type ImageTaskBatch,
  type ImageTaskBatchItem,
  type ImageTaskBatchPayload,
} from '../api/imageQueue'

const mode = ref<'single' | 'queue'>('single')
const imageOperation = ref<'generate' | ImageEditMode>('generate')
const prompt = ref('')
const selectedModel = ref('gpt-image-2')
const quality = ref('auto')
const size = ref('1600x1600')
const n = ref(1)
const sizeOptions = ['1600x1600', '1920x1088', '1088x1920', '2048x2048']
const loading = ref(false)
const uploading = ref(false)
const uploadProgress = ref('')
const error = ref('')
const fluxCancelling = ref(false)
const fluxJobId = ref('')
let activeFluxController: AbortController | null = null
const quotaRemaining = ref<number | null>(null)
const quotaMonthlyLimit = ref<number | null>(null)
const quotaUnlimited = ref(false)
const uploadedImages = ref<string[]>([])
const resultImages = ref<string[]>([])
const resultCountInfo = ref('')
const fileInputRef = ref<HTMLInputElement | null>(null)
const lightboxUrl = ref('')
const editReady = ref(false)
const editUploading = ref(false)
const editUploadProgress = ref('')
type ImageMaskEditorHandle = { exportFiles: () => Promise<ImageEditExport>; reset: () => void }
const imageMaskEditorRef = ref<ImageMaskEditorHandle | null>(null)
const isEditOperation = computed(() => imageOperation.value !== 'generate')

watch(imageOperation, (operation, previousOperation) => {
  if (operation !== 'generate') {
    selectedModel.value = 'gpt-image-2'
    uploadedImages.value = []
  } else if (previousOperation && previousOperation !== 'generate') {
    size.value = '1600x1600'
  }
})

type SizeInspection = {
  normalized: string
  error: string
  gptImage2Compatible: boolean
  incompatibilityReason: string
  suggestion: string
}

function inspectSizeInput(value: string): SizeInspection {
  const text = value.trim()
  if (!text) {
    return { normalized: '', error: '请输入图片尺寸', gptImage2Compatible: false, incompatibilityReason: '', suggestion: '' }
  }
  if (text.toLowerCase() === 'auto') {
    return { normalized: 'auto', error: '', gptImage2Compatible: true, incompatibilityReason: '', suggestion: '' }
  }

  const match = text.match(/^\s*(\d+)\s*[xX×*]\s*(\d+)\s*$/)
  if (!match) {
    return {
      normalized: '',
      error: '尺寸格式错误，请输入“宽x高”，例如 1600x1600',
      gptImage2Compatible: false,
      incompatibilityReason: '',
      suggestion: '',
    }
  }

  const width = Number(match[1])
  const height = Number(match[2])
  const normalized = `${width}x${height}`
  if (width <= 0 || height <= 0) {
    return { normalized, error: '图片宽度和高度必须大于 0', gptImage2Compatible: false, incompatibilityReason: '', suggestion: '' }
  }
  if (width > 3840 || height > 3840) {
    return { normalized, error: '图片最大边长不能超过 3840px', gptImage2Compatible: false, incompatibilityReason: '', suggestion: '' }
  }
  if (width * height > 8294400) {
    return { normalized, error: '图片总像素不能超过 8,294,400', gptImage2Compatible: false, incompatibilityReason: '', suggestion: '' }
  }

  if (width % 16 !== 0 || height % 16 !== 0) {
    const suggestedWidth = Math.max(16, Math.round(width / 16) * 16)
    const suggestedHeight = Math.max(16, Math.round(height / 16) * 16)
    return {
      normalized,
      error: '',
      gptImage2Compatible: false,
      incompatibilityReason: '宽度和高度必须都是 16 的倍数',
      suggestion: `${suggestedWidth}x${suggestedHeight}`,
    }
  }
  if (width * height < 655360) {
    return { normalized, error: '', gptImage2Compatible: false, incompatibilityReason: '总像素不能低于 655,360', suggestion: '' }
  }
  if (Math.max(width, height) / Math.min(width, height) > 3) {
    return { normalized, error: '', gptImage2Compatible: false, incompatibilityReason: '长短边比例不能超过 3:1', suggestion: '' }
  }

  return { normalized, error: '', gptImage2Compatible: true, incompatibilityReason: '', suggestion: '' }
}

const sizeInspection = computed(() => inspectSizeInput(size.value))
const sizeRoutingWarning = computed(() => {
  if (selectedModel.value !== 'gpt-image-2' || sizeInspection.value.error || sizeInspection.value.gptImage2Compatible) return ''
  const suggestion = sizeInspection.value.suggestion ? ` 如需使用 GPT Image 2，可改为 ${sizeInspection.value.suggestion}。` : ''
  return `${sizeInspection.value.normalized} 不符合 GPT Image 2 要求（${sizeInspection.value.incompatibilityReason}），本次将直接使用 GPT Image 2 Develop。${suggestion}`
})

function normalizeSizeField() {
  const inspection = inspectSizeInput(size.value)
  if (inspection.normalized) size.value = inspection.normalized
}

const promptTemplateModalOpen = ref(false)
const imageTemplateModalOpen = ref(false)
const promptTemplates = ref<PromptTemplateItem[]>([])
const imageTemplates = ref<ImageReferenceTemplateItem[]>([])
const templateLoading = ref(false)
const templateError = ref('')
const quotaLoading = ref(false)
const quotaError = ref('')
const templatePageSize = 8
const promptTemplatePage = ref(1)
const imageTemplatePage = ref(1)

const promptTemplateName = ref('')
const promptTemplateContent = ref('')
const promptTemplateDescription = ref('')
const editingPromptTemplateId = ref<number | null>(null)
const imageTemplateName = ref('')
const imageTemplateContent = ref('')
const imageTemplateDescription = ref('')
const editingImageTemplateId = ref<number | null>(null)
const imageTemplateUploading = ref(false)
const imageTemplateFileInputRef = ref<HTMLInputElement | null>(null)

const queueLoading = ref(false)
const queueSaving = ref(false)
const queueActing = ref(false)
const queueError = ref('')
const queueSuccess = ref('')
const queueName = ref('')
const selectedBatchId = ref<number | null>(null)
const queueBatches = ref<ImageTaskBatch[]>([])
const queuePollTimer = ref<number | null>(null)
const queueItemCounter = ref(1)
const expandedResultIds = ref<number[]>([])
const queueDraftDirty = ref(false)
const queueImportFileRef = ref<HTMLInputElement | null>(null)
const queueImportPreviewOpen = ref(false)
const queueImportMode = ref<'replace' | 'append'>('replace')
const queueImportRows = ref<QueueDraftItem[]>([])
const queueImportSummary = ref('')
const queueImportWarnings = ref<string[]>([])
const queueImportErrors = ref<string[]>([])

type QueueDraftItem = {
  localId: number
  prompt: string
  images: string[]
  quality: string
  size: string
  model: string
  n: number
  flux_job_id: string
  expanded: boolean
}

const queueItems = ref<QueueDraftItem[]>([])

function createQueueDraftItem(partial?: Partial<QueueDraftItem>): QueueDraftItem {
  const item: QueueDraftItem = {
    localId: queueItemCounter.value++,
    prompt: partial?.prompt ?? '',
    images: partial?.images ? [...partial.images] : [],
    quality: partial?.quality ?? quality.value,
    size: partial?.size ?? size.value,
    model: partial?.model ?? selectedModel.value,
    n: partial?.n ?? 1,
    flux_job_id: partial?.flux_job_id ?? '',
    expanded: partial?.expanded ?? false,
  }
  return item
}

const promptTemplateTotalPages = computed(() => Math.max(1, Math.ceil(promptTemplates.value.length / templatePageSize)))
const imageTemplateTotalPages = computed(() => Math.max(1, Math.ceil(imageTemplates.value.length / templatePageSize)))
const pagedPromptTemplates = computed(() => {
  const start = (promptTemplatePage.value - 1) * templatePageSize
  return promptTemplates.value.slice(start, start + templatePageSize)
})
const pagedImageTemplates = computed(() => {
  const start = (imageTemplatePage.value - 1) * templatePageSize
  return imageTemplates.value.slice(start, start + templatePageSize)
})

const activeBatch = computed(() => queueBatches.value.find((item) => item.id === selectedBatchId.value) || null)
const activeBatchItems = computed(() => activeBatch.value?.items || [])
const queueBatchSummary = computed(() => {
  const batch = activeBatch.value
  if (!batch) return '未选择队列'
  return `共 ${batch.total_count} 条，成功 ${batch.success_count}，失败 ${batch.failed_count}，运行中 ${batch.running_count}`
})
const runningBatchExists = computed(() => queueBatches.value.some((item) => item.status === 'running' || item.status === 'queued'))

async function loadTemplates() {
  templateLoading.value = true
  templateError.value = ''
  try {
    const [promptItems, imageItems] = await Promise.all([listPromptTemplates(), listImageReferenceTemplates()])
    promptTemplates.value = promptItems
    imageTemplates.value = imageItems
  } catch (e) {
    templateError.value = e instanceof Error ? e.message : '模板加载失败'
  } finally {
    templateLoading.value = false
  }
}

async function loadQuota() {
  quotaLoading.value = true
  quotaError.value = ''
  try {
    const quota = await fetchImageQuota()
    quotaRemaining.value = quota.remaining_count
    quotaMonthlyLimit.value = quota.monthly_limit
    quotaUnlimited.value = quota.unlimited
  } catch (e) {
    quotaError.value = e instanceof Error ? e.message : '额度加载失败'
  } finally {
    quotaLoading.value = false
  }
}

async function submitJob() {
  if (!prompt.value.trim() || loading.value) return
  error.value = ''
  if (isEditOperation.value && !editReady.value) {
    error.value = imageOperation.value === 'inpaint' ? '请上传源图并涂抹需要修改的区域' : '请上传源图并设置有效的扩图范围'
    return
  }
  let inspectedSize = inspectSizeInput(size.value)
  if (inspectedSize.error) {
    error.value = inspectedSize.error
    return
  }
  size.value = inspectedSize.normalized
  // Do not keep the previous batch in the result panel while a new request is
  // uploading/processing. The API returns only once, after final persistence;
  // retaining these URLs made an old image look like an interim result.
  resultImages.value = []
  resultCountInfo.value = ''
  loading.value = true
  try {
    let jobImages = uploadedImages.value
    let maskUrl: string | null = null
    if (isEditOperation.value) {
      const editor = imageMaskEditorRef.value
      if (!editor) throw new Error('图片编辑器尚未准备好')
      editUploading.value = true
      editUploadProgress.value = '正在导出源图与 Mask…'
      const editPackage = await editor.exportFiles()
      inspectedSize = inspectSizeInput(editPackage.size)
      if (inspectedSize.error || !inspectedSize.gptImage2Compatible) {
        throw new Error(inspectedSize.error || `GPT Image 2 不支持该编辑尺寸：${inspectedSize.incompatibilityReason}`)
      }
      size.value = inspectedSize.normalized
      const uploaded = await uploadReferenceImages([editPackage.sourceFile, editPackage.maskFile], (progress) => {
        const stage = { preparing: '准备凭证', uploading: '直传 COS', verifying: '校验文件', fallback: '兼容上传', completed: '已完成' }[progress.stage]
        editUploadProgress.value = `${stage}：${progress.fileName} · ${progress.completed}/${progress.total} · ${progress.percent}%`
      })
      const sourceUrl = uploaded.items[0]?.url
      maskUrl = uploaded.items[1]?.url || null
      if (!sourceUrl || !maskUrl) throw new Error('源图或 Mask 上传后未返回有效地址')
      jobImages = [sourceUrl]
    }
    const requestedCount = Math.min(3, Math.max(1, Number(n.value) || 1))
    if (selectedModel.value === 'gpt-image-2' && !quotaUnlimited.value && (quotaRemaining.value ?? 0) <= 0) {
      error.value = '本月运营 AI 作图额度已用完，请等待下月刷新或联系领导审批增加额度'
      return
    }
    if (selectedModel.value === 'gpt-image-2' && !quotaUnlimited.value && quotaRemaining.value !== null && requestedCount > quotaRemaining.value) {
      error.value = `本月仅剩 ${quotaRemaining.value} 张图片额度，请将生成张数调低后重试`
      return
    }
    const controller = selectedModel.value === 'FLUX2' ? new AbortController() : null
    activeFluxController = controller
    if (selectedModel.value === 'FLUX2') {
      fluxJobId.value = (crypto.randomUUID && crypto.randomUUID()) ||
        'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
          const r = Math.random() * 16 | 0
          return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16)
        })
    } else {
      fluxJobId.value = ''
    }
    let job = await createImageJob({
      prompt: prompt.value.trim(),
      images: jobImages,
      operation: imageOperation.value,
      mask: maskUrl,
      quality: selectedModel.value === 'FLUX2' ? 'auto' : quality.value.trim() || 'auto',
      size: inspectedSize.normalized,
      model: selectedModel.value,
      flux_job_id: fluxJobId.value || undefined,
      n: requestedCount,
      folder_id: null,
    }, controller?.signal)
    if (selectedModel.value === 'FLUX2') {
      job = await waitForFluxJob(job, controller?.signal)
    }
    resultImages.value = job.output_images
    const operationLabel = imageOperation.value === 'outpaint' ? '扩图' : imageOperation.value === 'inpaint' ? '局部修改' : '生图'
    resultCountInfo.value = `${operationLabel}请求 ${requestedCount} 张，实际返回 ${job.output_images.length} 张；使用模型：${job.model_used}`
    if (job.model_used === 'gpt-image-2' && !quotaUnlimited.value && quotaRemaining.value !== null) {
      quotaRemaining.value = Math.max(0, quotaRemaining.value - job.output_images.length)
    }
    if (selectedModel.value === 'gpt-image-2') {
      await loadQuota()
    }
  } catch (e) {
    if (e instanceof Error && (e.message.includes('499') || e.message.includes('cancelled'))) {
      error.value = 'FLUX2 生成已停止'
    } else if (e instanceof DOMException && e.name === 'AbortError') {
      error.value = 'FLUX2 生成已停止'
    } else {
      error.value = e instanceof Error ? e.message : '生成失败'
    }
  } finally {
    activeFluxController = null
    fluxCancelling.value = false
    editUploading.value = false
    editUploadProgress.value = ''
    loading.value = false
    fluxJobId.value = ''
  }
}

function waitForPollDelay(signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const onAbort = () => {
      window.clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, 2500)
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

async function waitForFluxJob(initialJob: ImageJob, signal?: AbortSignal): Promise<ImageJob> {
  let job = initialJob
  while (['queued', 'running', 'cancelling'].includes(job.status)) {
    await waitForPollDelay(signal)
    job = await getImageJob(job.id, signal)
  }
  if (job.status === 'cancelled') throw new Error('cancelled')
  if (job.status !== 'completed') throw new Error(job.error_message || 'FLUX2 生成失败')
  return job
}

async function stopFluxGeneration() {
  if (!activeFluxController || fluxCancelling.value || !fluxJobId.value) return
  fluxCancelling.value = true
  try {
    await cancelFluxJob(fluxJobId.value)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '停止 FLUX2 失败'
  } finally {
    activeFluxController.abort()
  }
}

async function onUploadImages(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (!files.length) return
  uploading.value = true
  uploadProgress.value = '正在准备上传…'
  error.value = ''
  try {
    const res = await uploadReferenceImages(files, (progress) => {
      const stage = { preparing: '准备凭证', uploading: '直传 COS', verifying: '校验文件', fallback: '兼容上传', completed: '已完成' }[progress.stage]
      uploadProgress.value = `${stage}：${progress.fileName} · ${progress.completed}/${progress.total} · ${progress.percent}%`
    })
    uploadedImages.value = res.items.map((item) => item.url)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '上传失败'
  } finally {
    uploading.value = false
    uploadProgress.value = ''
    if (fileInputRef.value) fileInputRef.value.value = ''
  }
}

function resetPromptTemplateForm() {
  promptTemplateName.value = ''
  promptTemplateContent.value = ''
  promptTemplateDescription.value = ''
  editingPromptTemplateId.value = null
}

function resetImageTemplateForm() {
  imageTemplateName.value = ''
  imageTemplateContent.value = ''
  imageTemplateDescription.value = ''
  editingImageTemplateId.value = null
}

async function savePromptTemplate() {
  if (!promptTemplateName.value.trim() || !promptTemplateContent.value.trim()) return
  try {
    const payload = {
      name: promptTemplateName.value.trim(),
      content: promptTemplateContent.value.trim(),
      description: promptTemplateDescription.value.trim() || null,
    }
    if (editingPromptTemplateId.value) {
      const updated = await updatePromptTemplate(editingPromptTemplateId.value, payload)
      promptTemplates.value = promptTemplates.value.map((item) => (item.id === updated.id ? updated : item))
    } else {
      const item = await createPromptTemplate(payload)
      promptTemplates.value.unshift(item)
    }
    resetPromptTemplateForm()
  } catch (e) {
    templateError.value = e instanceof Error ? e.message : '保存提示词模板失败'
  }
}

function editPromptTemplate(item: PromptTemplateItem) {
  editingPromptTemplateId.value = item.id
  promptTemplateName.value = item.name
  promptTemplateContent.value = item.content
  promptTemplateDescription.value = item.description || ''
}

async function removePromptTemplate(id: number) {
  try {
    await deletePromptTemplate(id)
    promptTemplates.value = promptTemplates.value.filter((item) => item.id !== id)
    if (editingPromptTemplateId.value === id) resetPromptTemplateForm()
  } catch (e) {
    templateError.value = e instanceof Error ? e.message : '删除提示词模板失败'
  }
}

async function saveImageTemplate() {
  if (!imageTemplateName.value.trim() || !imageTemplateContent.value.trim()) return
  try {
    const payload = {
      name: imageTemplateName.value.trim(),
      content: imageTemplateContent.value.trim(),
      description: imageTemplateDescription.value.trim() || null,
    }
    if (editingImageTemplateId.value) {
      const updated = await updateImageReferenceTemplate(editingImageTemplateId.value, payload)
      imageTemplates.value = imageTemplates.value.map((item) => (item.id === updated.id ? updated : item))
    } else {
      const item = await createImageReferenceTemplate(payload)
      imageTemplates.value.unshift(item)
    }
    resetImageTemplateForm()
  } catch (e) {
    templateError.value = e instanceof Error ? e.message : '保存参考图模板失败'
  }
}

function editImageTemplate(item: ImageReferenceTemplateItem) {
  editingImageTemplateId.value = item.id
  imageTemplateName.value = item.name
  imageTemplateContent.value = item.content
  imageTemplateDescription.value = item.description || ''
}

async function removeImageTemplate(id: number) {
  try {
    await deleteImageReferenceTemplate(id)
    imageTemplates.value = imageTemplates.value.filter((item) => item.id !== id)
    if (editingImageTemplateId.value === id) resetImageTemplateForm()
  } catch (e) {
    templateError.value = e instanceof Error ? e.message : '删除参考图模板失败'
  }
}

async function onUploadImageTemplateFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  imageTemplateUploading.value = true
  templateError.value = ''
  try {
    const res = await uploadReferenceImages([file])
    imageTemplateContent.value = res.items[0]?.url || ''
  } catch (e) {
    templateError.value = e instanceof Error ? e.message : '上传参考图模板失败'
  } finally {
    imageTemplateUploading.value = false
    if (imageTemplateFileInputRef.value) imageTemplateFileInputRef.value.value = ''
  }
}

function usePromptTemplate(content: string) {
  prompt.value = content
  promptTemplateModalOpen.value = false
}

function useImageTemplate(content: string) {
  uploadedImages.value = [content]
  imageTemplateModalOpen.value = false
}

function resetForm() {
  prompt.value = ''
  imageOperation.value = 'generate'
  selectedModel.value = 'gpt-image-2'
  quality.value = 'auto'
  size.value = '1600x1600'
  n.value = 1
  uploadedImages.value = []
  resultImages.value = []
  resultCountInfo.value = ''
  editReady.value = false
  imageMaskEditorRef.value?.reset()
}

function applySizeOption(option: string) {
  size.value = option
}

function changePromptTemplatePage(delta: number) {
  promptTemplatePage.value = Math.min(promptTemplateTotalPages.value, Math.max(1, promptTemplatePage.value + delta))
}

function changeImageTemplatePage(delta: number) {
  imageTemplatePage.value = Math.min(imageTemplateTotalPages.value, Math.max(1, imageTemplatePage.value + delta))
}

function openLightbox(url: string) {
  lightboxUrl.value = url
}

function resetQueueEditor() {
  queueName.value = ''
  selectedBatchId.value = null
  queueItems.value = [createQueueDraftItem({ n: 1 })]
  expandedResultIds.value = []
  queueDraftDirty.value = false
  queueError.value = ''
  queueSuccess.value = ''
}

function addQueueItem(seed?: Partial<QueueDraftItem>) {
  queueItems.value.push(createQueueDraftItem(seed))
  queueDraftDirty.value = true
}

function copyQueueItem(item: QueueDraftItem) {
  addQueueItem({ ...item, prompt: item.prompt })
}

function removeQueueItem(localId: number) {
  if (queueItems.value.length <= 1) return
  queueItems.value = queueItems.value.filter((item) => item.localId !== localId)
  queueDraftDirty.value = true
}

function fillQueueItemFromCurrent(item: QueueDraftItem) {
  item.prompt = prompt.value
  item.images = [...uploadedImages.value]
  item.quality = selectedModel.value === 'FLUX2' ? 'auto' : quality.value
  item.size = size.value
  item.model = selectedModel.value
  item.n = Math.min(3, Math.max(1, Number(n.value) || 1))
  queueDraftDirty.value = true
}

function appendPromptLinesToQueue() {
  const lines = prompt.value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  if (!lines.length) {
    queueError.value = '请输入多行提示词后再一键导入队列'
    return
  }
  queueError.value = ''
  queueItems.value = lines.map((line) => createQueueDraftItem({
    prompt: line,
    images: [...uploadedImages.value],
    quality: selectedModel.value === 'FLUX2' ? 'auto' : quality.value,
    size: size.value,
    model: selectedModel.value,
    n: Math.min(3, Math.max(1, Number(n.value) || 1)),
  }))
  queueDraftDirty.value = true
}

function normalizeImportedRow(raw: Record<string, unknown>, rowIndex: number): { item: QueueDraftItem | null; warnings: string[]; errors: string[] } {
  const warnings: string[] = []
  const errors: string[] = []
  const lineNumber = rowIndex + 2

  const promptValue = String(raw.prompt ?? raw.Prompt ?? raw['提示词'] ?? '').trim()
  if (!promptValue) {
    errors.push(`第 ${lineNumber} 行缺少 prompt/提示词，已跳过`)
    return { item: null, warnings, errors }
  }

  const imagesValue = String(raw.images ?? raw.Images ?? raw['参考图'] ?? raw['参考图URL'] ?? '').trim()
  const rawModel = String(raw.model ?? raw.Model ?? raw['模型'] ?? '').trim()
  const rawSize = String(raw.size ?? raw.Size ?? raw['尺寸'] ?? '').trim()
  const rawQuality = String(raw.quality ?? raw.Quality ?? raw['质量'] ?? '').trim()
  const rawN = String(raw.n ?? raw.N ?? raw['张数'] ?? '').trim()

  let modelValue = rawModel || selectedModel.value
  if (!rawModel) warnings.push(`第 ${lineNumber} 行未填写 model，已使用当前默认模型 ${selectedModel.value}`)
  if (!['gpt-image-2', 'FLUX2'].includes(modelValue)) {
    warnings.push(`第 ${lineNumber} 行模型 ${modelValue} 不在支持范围内，已回退为 ${selectedModel.value}`)
    modelValue = selectedModel.value
  }

  let sizeValue = rawSize || size.value
  if (!rawSize) warnings.push(`第 ${lineNumber} 行未填写 size，已使用当前默认尺寸 ${size.value}`)
  if (!/^\d+x\d+$/i.test(sizeValue)) {
    warnings.push(`第 ${lineNumber} 行尺寸 ${sizeValue} 格式不正确，已回退为 ${size.value}`)
    sizeValue = size.value
  }

  let qualityValue = rawQuality || quality.value
  if (!rawQuality) warnings.push(`第 ${lineNumber} 行未填写 quality，已使用当前默认质量 ${quality.value}`)
  if (!['auto', 'high', 'medium', 'low'].includes(qualityValue)) {
    warnings.push(`第 ${lineNumber} 行质量 ${qualityValue} 不合法，已回退为 ${quality.value}`)
    qualityValue = quality.value
  }
  if (modelValue === 'FLUX2') {
    qualityValue = 'auto'
  }

  let nValue = Number(rawN || 1)
  if (!rawN) warnings.push(`第 ${lineNumber} 行未填写 n/张数，已使用默认值 1`)
  if (!Number.isFinite(nValue) || nValue < 1 || nValue > 4) {
    warnings.push(`第 ${lineNumber} 行张数 ${rawN || '(空)'} 超出范围，已回退为 1`)
    nValue = 1
  }
  nValue = Math.min(3, Math.max(1, Math.round(nValue)))

  return {
    item: createQueueDraftItem({
      prompt: promptValue,
      images: imagesValue ? imagesValue.split(',').map(v => v.trim()).filter(Boolean) : [],
      model: modelValue,
      size: sizeValue,
      quality: qualityValue,
      n: nValue,
      expanded: rowIndex < 3,
    }),
    warnings,
    errors,
  }
}

async function onImportQueueSheet(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  queueError.value = ''
  queueSuccess.value = ''
  try {
    const XLSX = await import('xlsx')
    const buffer = await file.arrayBuffer()
    const workbook = XLSX.read(buffer, { type: 'array' })
    const sheetName = workbook.SheetNames[0]
    const sheet = workbook.Sheets[sheetName]
    const rows = XLSX.utils.sheet_to_json<Record<string, unknown>>(sheet, { defval: '' })
    const normalized = rows.map((row, index) => normalizeImportedRow(row, index))
    const imported = normalized.map((entry) => entry.item).filter((item): item is QueueDraftItem => Boolean(item))
    const warnings = normalized.flatMap((entry) => entry.warnings)
    const errors = normalized.flatMap((entry) => entry.errors)
    if (!imported.length) {
      throw new Error(errors[0] || '未识别到有效数据，请确认表头包含 prompt 列')
    }
    queueImportRows.value = imported
    queueImportWarnings.value = warnings
    queueImportErrors.value = errors
    queueImportSummary.value = `已识别 ${imported.length} 条任务，来源文件：${file.name}`
    queueImportPreviewOpen.value = true
  } catch (e) {
    queueError.value = e instanceof Error ? e.message : '导入 Excel/CSV 失败'
  } finally {
    input.value = ''
  }
}

function applyImportedQueueRows() {
  if (!queueImportRows.value.length) return
  queueItems.value = queueImportMode.value === 'replace'
    ? queueImportRows.value.map(item => createQueueDraftItem(item))
    : [...queueItems.value, ...queueImportRows.value.map(item => createQueueDraftItem(item))]
  queueDraftDirty.value = true
  queueImportPreviewOpen.value = false
  queueSuccess.value = queueImportMode.value === 'replace' ? '已用表格内容覆盖当前任务列表' : '已将表格内容追加到当前任务列表'
}

async function downloadQueueTemplate() {
  const XLSX = await import('xlsx')
  const rows = [
    {
      prompt: '一张极简风格客厅海报图，柔和自然光，电商主图质感',
      images: 'https://example.com/reference-1.jpg,https://example.com/reference-2.jpg',
      model: 'gpt-image-2',
      size: '1024x1024',
      quality: 'high',
      n: 1,
    },
    {
      prompt: '夏季连衣裙模特图，纯白背景，品牌广告风格',
      images: 'https://example.com/model-reference.jpg',
      model: 'FLUX2',
      size: '1024x1536',
      quality: 'auto',
      n: 2,
    },
  ]
  const sheet = XLSX.utils.json_to_sheet(rows)
  const workbook = XLSX.utils.book_new()
  XLSX.utils.book_append_sheet(workbook, sheet, 'queue-template')
  XLSX.writeFile(workbook, 'text-to-image-queue-template.xlsx')
}

function usePromptTemplateForQueue(content: string) {
  prompt.value = content
  appendPromptLinesToQueue()
  promptTemplateModalOpen.value = false
}

function buildQueuePayload(): ImageTaskBatchPayload {
  const items = queueItems.value
    .map((item) => ({
      prompt: item.prompt.trim(),
      images: item.images,
      quality: item.model === 'FLUX2' ? 'auto' : (item.quality || 'auto'),
      size: item.size.trim() || '1024x1024',
      model: item.model,
      n: Math.min(3, Math.max(1, Number(item.n) || 1)),
      flux_job_id: item.flux_job_id.trim() || undefined,
    }))
    .filter((item) => item.prompt)

  if (!queueName.value.trim()) {
    throw new Error('请先填写队列名称')
  }
  if (!items.length) {
    throw new Error('请至少保留一条有效任务')
  }

  return {
    name: queueName.value.trim(),
    model: selectedModel.value,
    default_quality: selectedModel.value === 'FLUX2' ? 'auto' : quality.value,
    default_size: size.value.trim() || '1024x1024',
    items,
  }
}

function syncQueueEditorFromBatch(batch: ImageTaskBatch) {
  queueName.value = batch.name
  selectedModel.value = batch.model
  quality.value = batch.default_quality
  size.value = batch.default_size
  queueItems.value = batch.items.map((item) => createQueueDraftItem({
    prompt: item.prompt,
    images: item.images,
    quality: item.quality,
    size: item.size,
    model: item.model,
    n: item.n,
    flux_job_id: item.flux_job_id || '',
  }))
  if (!queueItems.value.length) {
    queueItems.value = [createQueueDraftItem({ n: 1 })]
  }
  queueDraftDirty.value = false
}

async function loadQueueBatches(preserveSelection = true) {
  queueLoading.value = true
  try {
    const items = await fetchImageTaskBatches()
    queueBatches.value = items
    if (!preserveSelection) {
      selectedBatchId.value = items[0]?.id ?? null
    } else if (selectedBatchId.value && !items.some((item) => item.id === selectedBatchId.value)) {
      selectedBatchId.value = items[0]?.id ?? null
    }
  } catch (e) {
    queueError.value = e instanceof Error ? e.message : '加载队列失败'
  } finally {
    queueLoading.value = false
  }
}

async function loadQueueBatchDetail(batchId: number) {
  const batch = await fetchImageTaskBatch(batchId)
  queueBatches.value = queueBatches.value.map((item) => (item.id === batch.id ? batch : item))
  if (!queueBatches.value.some((item) => item.id === batch.id)) {
    queueBatches.value.unshift(batch)
  }
  return batch
}

async function saveQueueBatch() {
  queueSaving.value = true
  queueError.value = ''
  queueSuccess.value = ''
  try {
    const payload = buildQueuePayload()
    const isUpdate = Boolean(selectedBatchId.value)
    const batch = isUpdate
      ? await updateImageTaskBatch(selectedBatchId.value!, payload)
      : await createImageTaskBatch(payload)
    selectedBatchId.value = batch.id
    queueSuccess.value = isUpdate ? '队列已保存' : '队列已创建'
    await loadQueueBatches(true)
    syncQueueEditorFromBatch(batch)
  } catch (e) {
    queueError.value = e instanceof Error ? e.message : '保存队列失败'
  } finally {
    queueSaving.value = false
  }
}

async function selectQueueBatch(batchId: number) {
  if (queueDraftDirty.value && !window.confirm('当前队列草稿尚未保存，切换后将丢失修改，确认继续吗？')) return
  queueError.value = ''
  queueSuccess.value = ''
  try {
    const batch = await loadQueueBatchDetail(batchId)
    selectedBatchId.value = batchId
    syncQueueEditorFromBatch(batch)
  } catch (e) {
    queueError.value = e instanceof Error ? e.message : '加载队列详情失败'
  }
}

async function performQueueAction(action: 'start' | 'pause' | 'resume' | 'cancel' | 'retry_failed') {
  if (!selectedBatchId.value || queueActing.value) return
  queueActing.value = true
  queueError.value = ''
  queueSuccess.value = ''
  try {
    const batch = await controlImageTaskBatch(selectedBatchId.value, action)
    queueBatches.value = queueBatches.value.map((item) => (item.id === batch.id ? batch : item))
    syncQueueEditorFromBatch(batch)
    queueSuccess.value = action === 'start'
      ? '队列已开始执行'
      : action === 'pause'
        ? '队列已暂停'
        : action === 'resume'
          ? '队列已恢复'
          : action === 'cancel'
            ? '队列已取消'
            : '失败项已重新入队'
  } catch (e) {
    queueError.value = e instanceof Error ? e.message : '队列操作失败'
  } finally {
    queueActing.value = false
  }
}

async function removeQueueBatch() {
  if (!selectedBatchId.value) return
  if (!window.confirm('确认删除当前队列吗？已执行成功的生成结果会保留在个人图库中。')) return
  queueActing.value = true
  queueError.value = ''
  queueSuccess.value = ''
  try {
    await deleteImageTaskBatch(selectedBatchId.value)
    await loadQueueBatches(false)
    resetQueueEditor()
    queueSuccess.value = '队列已删除'
  } catch (e) {
    queueError.value = e instanceof Error ? e.message : '删除队列失败'
  } finally {
    queueActing.value = false
  }
}

function toggleResultExpanded(id: number) {
  expandedResultIds.value = expandedResultIds.value.includes(id)
    ? expandedResultIds.value.filter((item) => item !== id)
    : [...expandedResultIds.value, id]
}

function isResultExpanded(id: number) {
  return expandedResultIds.value.includes(id)
}

async function onUploadQueueItemImages(event: Event, item: QueueDraftItem) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (!files.length) return
  queueError.value = ''
  try {
    const res = await uploadReferenceImages(files)
    item.images = res.items.map((entry) => entry.url)
    queueDraftDirty.value = true
  } catch (e) {
    queueError.value = e instanceof Error ? e.message : '上传任务参考图失败'
  } finally {
    input.value = ''
  }
}

function startQueuePolling() {
  if (queuePollTimer.value) window.clearInterval(queuePollTimer.value)
  queuePollTimer.value = window.setInterval(async () => {
    if (!runningBatchExists.value) return
    const previousSelection = selectedBatchId.value
    await loadQueueBatches(true)
    if (previousSelection) {
      try {
        const batch = await loadQueueBatchDetail(previousSelection)
        if (selectedBatchId.value === previousSelection) {
          syncQueueEditorFromBatch(batch)
        }
      } catch {
        // ignore polling detail errors; list refresh already happened
      }
    }
  }, 5000)
}

onMounted(async () => {
  queueItems.value = [createQueueDraftItem({ n: 1 })]
  await Promise.all([loadTemplates(), loadQuota(), loadQueueBatches(false)])
  startQueuePolling()
})

onUnmounted(() => {
  if (queuePollTimer.value) window.clearInterval(queuePollTimer.value)
  activeFluxController?.abort()
})
</script>

<template>
  <main class="workspace-shell">
    <section class="hero">
      <div>
        <p class="eyebrow">Image Workspace</p>
        <h1>新版文生图工作区</h1>
      </div>
      <div class="hero-actions">
        <button type="button" class="ghost-btn" @click="promptTemplateModalOpen = true">提示词模板</button>
        <button type="button" class="ghost-btn" @click="imageTemplateModalOpen = true">参考图模板</button>
        <RouterLink class="gallery-entry" to="/workspace/text-to-image/gallery">个人图库</RouterLink>
      </div>
    </section>

    <section class="mode-tabs">
      <button type="button" class="mode-tab" :class="{ active: mode === 'single' }" @click="mode = 'single'">单任务模式</button>
      <button type="button" class="mode-tab" :class="{ active: mode === 'queue' }" @click="mode = 'queue'">任务队列模式</button>
    </section>

    <section v-if="mode === 'single'" class="workspace-grid">
      <div class="panel form-panel">
        <div class="panel-head compact">
          <h2>生图参数</h2>
        </div>

        <div class="field">
          <span>任务类型</span>
          <div class="operation-tabs">
            <button type="button" class="operation-tab" :class="{ active: imageOperation === 'generate' }" @click="imageOperation = 'generate'">文字/参考图生成</button>
            <button type="button" class="operation-tab" :class="{ active: imageOperation === 'outpaint' }" @click="imageOperation = 'outpaint'">扩图</button>
            <button type="button" class="operation-tab" :class="{ active: imageOperation === 'inpaint' }" @click="imageOperation = 'inpaint'">局部修改</button>
          </div>
          <small v-if="isEditOperation" class="field-tip">扩图和局部修改固定使用 GPT Image 2，不会调用或回退到 FLUX2。</small>
        </div>

        <label class="field">
          <span>模型</span>
          <select v-model="selectedModel" :disabled="isEditOperation">
            <option value="gpt-image-2">gpt-image-2</option>
            <option value="FLUX2">FLUX2</option>
          </select>
        </label>

        <div class="notice-card">
          <p class="notice-text">运营 AI 作图单次默认 1 张，生成张数最多手动填写 3 张，单个运营每月最多生成 50 张图片。默认不能透支下月的量，超量需要领导批准。一个自然年循环一次。AI 作图水平高的可以增加额度；如果高频差图，将降低月额度。</p>
          <p class="notice-text">FLUX2为公司的本地模型，为了防止服务器崩溃做了并发限制，如遇生成时间较长请耐心等待。😊</p>
          <p class="quota-text" v-if="selectedModel === 'gpt-image-2'">
            <template v-if="quotaLoading">本月剩余图片：加载中…</template>
            <template v-else-if="quotaError">本月图片额度：获取失败，请刷新重试</template>
            <template v-else-if="quotaUnlimited">当前账号为管理员账号，运营 AI 作图张数不限。</template>
            <template v-else>本月剩余图片：{{ quotaRemaining ?? '--' }} / {{ quotaMonthlyLimit ?? 50 }} 张</template>
          </p>
        </div>

        <label class="field">
          <span>提示词</span>
          <textarea v-model="prompt" rows="6" placeholder="请输入完整生图提示词" />
        </label>

        <div class="field-row two-columns">
          <label class="field">
            <span>质量</span>
            <select v-model="quality" :disabled="selectedModel === 'FLUX2'">
              <option value="auto">auto</option>
              <option value="high">high</option>
              <option value="medium">medium</option>
              <option value="low">low</option>
            </select>
          </label>

          <div v-if="!isEditOperation" class="field">
            <span>尺寸</span>
            <small v-if="selectedModel === 'FLUX2'" class="field-tip">FLUX2 建议使用 1024x1024 左右尺寸</small>
            <small class="field-tip subtle-tip">支持 x、X、×、* 分隔符，输入后会自动统一为“宽x高”格式。</small>
            <div class="size-picker">
              <div class="size-chips">
                <button v-for="option in sizeOptions" :key="option" type="button" class="size-chip" :class="{ active: size === option }" @click="applySizeOption(option)">
                  {{ option }}
                </button>
              </div>
              <input v-model="size" type="text" placeholder="支持自定义尺寸，例如 1792x1024" :class="{ 'input-invalid': sizeInspection.error }" @blur="normalizeSizeField" @keyup.enter="normalizeSizeField" />
            </div>
            <small v-if="sizeInspection.error" class="size-message size-error">{{ sizeInspection.error }}</small>
            <small v-else-if="sizeRoutingWarning" class="size-message size-warning">{{ sizeRoutingWarning }}</small>
          </div>
          <div v-else class="field">
            <span>输出尺寸</span>
            <div class="derived-size">{{ size || '由编辑画布确定' }}</div>
            <small class="field-tip">源图会规范化为 GPT Image 2 支持的 16px 倍数尺寸；扩图尺寸由扩展画布计算。</small>
          </div>
        </div>

        <div class="field-row two-columns">
          <label class="field">
            <span>生成张数</span>
            <input v-model.number="n" type="number" min="1" max="3" />
          </label>

          <div v-if="!isEditOperation" class="field">
            <span>参考图</span>
            <div class="upload-box">
              <div class="upload-head">
                <strong>图片素材</strong>
                <button type="button" class="ghost-btn" :disabled="uploading" @click="fileInputRef?.click()">{{ uploading ? '上传中…' : '上传图片' }}</button>
              </div>
              <input ref="fileInputRef" class="hidden-input" type="file" accept="image/*" multiple @change="onUploadImages" />
              <p class="muted">已上传 {{ uploadedImages.length }} 张</p>
              <p v-if="uploadProgress" class="muted upload-progress">{{ uploadProgress }}</p>
            </div>
          </div>
          <div v-else class="field edit-mode-note">
            <span>编辑输入</span>
            <small>编辑器会导出同尺寸 PNG 源图与 Alpha Mask，并在提交时分别上传。</small>
          </div>
        </div>

        <div v-if="!isEditOperation && uploadedImages.length" class="thumb-grid">
          <img v-for="url in uploadedImages" :key="url" :src="url" alt="参考图" @click="openLightbox(url)" />
        </div>

        <ImageMaskEditor
          v-if="isEditOperation"
          ref="imageMaskEditorRef"
          :mode="imageOperation as ImageEditMode"
          @ready-change="editReady = $event"
          @size-change="size = $event"
        />
        <p v-if="editUploadProgress" class="muted upload-progress">{{ editUploadProgress }}</p>

        <div class="action-row">
          <button class="ghost-btn" type="button" @click="resetForm">重置参数</button>
          <div class="generate-actions">
            <button
              v-if="selectedModel === 'FLUX2' && loading"
              class="stop-btn"
              type="button"
              :disabled="fluxCancelling"
              @click="stopFluxGeneration"
            >
              <span class="stop-icon">◉</span>
              {{ fluxCancelling ? '停止中…' : '停止' }}
            </button>
            <button class="primary-btn" type="button" :disabled="loading || editUploading || !prompt.trim() || !!sizeInspection.error || (isEditOperation && !editReady)" @click="submitJob">
              {{ loading ? (editUploading ? '准备图片中…' : '生成中…') : imageOperation === 'outpaint' ? '开始扩图' : imageOperation === 'inpaint' ? '开始局部修改' : '开始生成' }}
            </button>
          </div>
        </div>
        <p v-if="error" class="error">{{ error }}</p>
      </div>

      <div class="panel result-panel">
        <div class="panel-head compact">
          <h2>结果预览</h2>
        </div>
        <p v-if="resultCountInfo" class="result-count">{{ resultCountInfo }}</p>
        <div v-if="resultImages.length" class="result-grid">
          <button v-for="url in resultImages" :key="url" type="button" class="preview-card" @click="openLightbox(url)">
            <img :src="url" alt="生成结果" />
          </button>
        </div>
        <div v-else-if="loading" class="empty-state">正在处理最新任务，完成后将直接显示最终结果。</div>
        <div v-else class="empty-state">完成生成后，这里会显示最新一批图片结果。</div>
      </div>
    </section>

    <section v-else class="queue-grid">
      <div class="panel queue-editor-panel">
        <div class="panel-head compact">
          <h2>队列编辑器</h2>
          <button type="button" class="ghost-btn" @click="resetQueueEditor">新建空队列</button>
        </div>

        <div class="notice-card queue-notice-card">
          <p class="notice-text">队列模式会把整批任务保存到后端，并按顺序自动执行。</p>
          <p class="notice-text">建议先整理好多行提示词，再一键导入任务列表，减少重复操作。</p>
          <p class="notice-text">点击暂停或取消后，后续任务会停止继续执行；如果当前这一条已经在生成中，通常会在本次请求结束后才真正停下。</p>
        </div>

        <label class="field">
          <span>队列名称</span>
          <input v-model="queueName" type="text" placeholder="例如：618 海报批量图 / 夏季模特图" />
        </label>

        <div class="field-row three-columns">
          <label class="field">
            <span>默认模型</span>
            <select v-model="selectedModel">
              <option value="gpt-image-2">gpt-image-2</option>
              <option value="FLUX2">FLUX2</option>
            </select>
          </label>
          <label class="field">
            <span>默认质量</span>
            <select v-model="quality" :disabled="selectedModel === 'FLUX2'">
              <option value="auto">auto</option>
              <option value="high">high</option>
              <option value="medium">medium</option>
              <option value="low">low</option>
            </select>
          </label>
          <div class="field">
            <span>默认尺寸</span>
            <input v-model="size" type="text" placeholder="1024x1024" />
            <small class="field-tip subtle-tip">提醒：上传的参数长宽都必须能被 16 整除</small>
          </div>
        </div>

        <label class="field">
          <span>提示词草稿 / 批量导入</span>
          <textarea v-model="prompt" rows="6" placeholder="支持粘贴多行提示词，每行一条任务" />
        </label>

        <div class="queue-toolbar">
          <button type="button" class="ghost-btn" @click="appendPromptLinesToQueue">多行提示词导入为任务</button>
          <button type="button" class="ghost-btn" @click="addQueueItem({ n: 1, model: selectedModel, quality, size })">新增空任务</button>
          <button type="button" class="ghost-btn" @click="downloadQueueTemplate">下载导入模板</button>
          <button type="button" class="ghost-btn" @click="queueImportFileRef?.click()">导入 Excel / CSV</button>
          <button type="button" class="ghost-btn" :disabled="uploading" @click="fileInputRef?.click()">{{ uploading ? '上传中…' : '上传公共参考图' }}</button>
          <input ref="fileInputRef" class="hidden-input" type="file" accept="image/*" multiple @change="onUploadImages" />
          <input ref="queueImportFileRef" class="hidden-input" type="file" accept=".csv,.xlsx,.xls" @change="onImportQueueSheet" />
        </div>

        <div class="notice-card queue-import-hint-card">
          <p class="notice-text">如需导入参考图，请先使用上方“上传公共参考图”获取图片 URL，再填写到模板的 images 列中。</p>
          <p class="notice-text">建议先点击“下载导入模板”，按模板填写提示词、参考图 URL 和参数内容，再上传 Excel / CSV。</p>
        </div>

        <div v-if="uploadedImages.length" class="thumb-grid queue-shared-images">
          <img v-for="url in uploadedImages" :key="url" :src="url" alt="公共参考图" @click="openLightbox(url)" />
        </div>

        <div class="queue-item-list">
          <article v-for="(item, index) in queueItems" :key="item.localId" class="queue-item-card">
            <div class="queue-item-head">
              <strong>任务 {{ index + 1 }}</strong>
              <div class="queue-item-actions">
                <button type="button" class="ghost-btn small-btn" @click="item.expanded = !item.expanded">{{ item.expanded ? '收起' : '展开' }}</button>
                <button type="button" class="ghost-btn small-btn" @click="fillQueueItemFromCurrent(item)">套用当前参数</button>
                <button type="button" class="ghost-btn small-btn" @click="copyQueueItem(item)">复制</button>
                <button type="button" class="danger-link" :disabled="queueItems.length <= 1" @click="removeQueueItem(item.localId)">删除</button>
              </div>
            </div>
            <label class="field">
              <span>提示词</span>
              <textarea v-model="item.prompt" rows="3" placeholder="请输入这条任务的提示词" @input="queueDraftDirty = true" />
            </label>
            <div class="field-row two-columns">
              <label class="field">
                <span>模型</span>
                <select v-model="item.model" @change="queueDraftDirty = true">
                  <option value="gpt-image-2">gpt-image-2</option>
                  <option value="FLUX2">FLUX2</option>
                </select>
              </label>
              <label class="field">
                <span>张数</span>
                <input v-model.number="item.n" type="number" min="1" max="3" @input="queueDraftDirty = true" />
              </label>
            </div>
            <div v-if="item.expanded" class="queue-item-detail-block">
              <div class="field-row two-columns">
                <label class="field">
                  <span>质量</span>
                  <select v-model="item.quality" :disabled="item.model === 'FLUX2'" @change="queueDraftDirty = true">
                    <option value="auto">auto</option>
                    <option value="high">high</option>
                    <option value="medium">medium</option>
                    <option value="low">low</option>
                  </select>
                </label>
                <label class="field">
                  <span>尺寸</span>
                  <input v-model="item.size" type="text" placeholder="1024x1024" @input="queueDraftDirty = true" />
                </label>
              </div>
              <div class="field">
                <span>单条任务参考图</span>
                <div class="queue-item-upload-row">
                  <button type="button" class="ghost-btn small-btn" @click="($refs[`queueFileInput-${item.localId}`] as HTMLInputElement[] | undefined)?.[0]?.click()">上传本地图片</button>
                  <input :ref="`queueFileInput-${item.localId}`" class="hidden-input" type="file" accept="image/*" multiple @change="onUploadQueueItemImages($event, item)" />
                  <small class="muted">也可直接填写 URL，多个用英文逗号分隔</small>
                </div>
                <input :value="item.images.join(', ')" @input="item.images = String(($event.target as HTMLInputElement).value || '').split(',').map(v => v.trim()).filter(Boolean); queueDraftDirty = true" type="text" placeholder="多个 URL 用英文逗号分隔" />
              </div>
              <div v-if="item.images.length" class="queue-item-image-grid">
                <img v-for="url in item.images" :key="url" :src="url" alt="任务参考图" @click="openLightbox(url)" />
              </div>
            </div>
          </article>
        </div>

        <div class="queue-submit-row">
          <button type="button" class="ghost-btn" :disabled="queueSaving" @click="saveQueueBatch">{{ queueSaving ? '保存中…' : selectedBatchId ? '更新当前队列' : '保存为新队列' }}</button>
          <span class="muted">先保存，再启动自动执行。</span>
        </div>
        <p v-if="queueError" class="error">{{ queueError }}</p>
        <p v-if="queueSuccess" class="success-text">{{ queueSuccess }}</p>
      </div>

      <div class="panel queue-status-panel">
        <div class="panel-head compact">
          <h2>队列状态台</h2>
          <span class="muted">{{ queueBatchSummary }}</span>
        </div>

        <div class="queue-control-row">
          <button type="button" class="primary-btn" :disabled="!selectedBatchId || queueActing" @click="performQueueAction('start')">开始</button>
          <button type="button" class="ghost-btn" :disabled="!selectedBatchId || queueActing" @click="performQueueAction('pause')">暂停</button>
          <button type="button" class="ghost-btn" :disabled="!selectedBatchId || queueActing" @click="performQueueAction('resume')">继续</button>
          <button type="button" class="ghost-btn" :disabled="!selectedBatchId || queueActing" @click="performQueueAction('retry_failed')">重试失败项</button>
          <button type="button" class="ghost-btn" :disabled="!selectedBatchId || queueActing" @click="performQueueAction('cancel')">取消</button>
          <button type="button" class="danger-link" :disabled="!selectedBatchId || queueActing" @click="removeQueueBatch">删除队列</button>
        </div>

        <div v-if="queueLoading" class="empty-state">正在加载队列…</div>
        <div v-else-if="queueBatches.length" class="batch-list">
          <button v-for="batch in queueBatches" :key="batch.id" type="button" class="batch-card" :class="{ active: selectedBatchId === batch.id }" @click="selectQueueBatch(batch.id)">
            <div class="batch-card-top">
              <strong>{{ batch.name }}</strong>
              <span class="status-chip" :class="batch.status">{{ batch.status }}</span>
            </div>
            <p>{{ batch.model }} · {{ batch.default_size }}</p>
            <small>共 {{ batch.total_count }} 条 / 成功 {{ batch.success_count }} / 失败 {{ batch.failed_count }}</small>
          </button>
        </div>
        <div v-else class="empty-state">还没有保存过的队列，先在左侧创建一个。</div>

        <div v-if="activeBatch" class="queue-result-list">
          <article v-for="item in activeBatchItems" :key="item.id" class="queue-result-card">
            <div class="queue-result-top">
              <strong>#{{ item.sort_order + 1 }}</strong>
              <div class="queue-result-actions">
                <span class="status-chip" :class="item.status">{{ item.status }}</span>
                <button type="button" class="ghost-btn small-btn" @click="toggleResultExpanded(item.id)">{{ isResultExpanded(item.id) ? '收起详情' : '展开详情' }}</button>
              </div>
            </div>
            <p class="queue-result-prompt">{{ item.prompt }}</p>
            <small>{{ item.model }} · {{ item.size }} · {{ item.n }} 张</small>
            <div v-if="item.result_preview_images.length" class="queue-result-image-grid">
              <img v-for="url in item.result_preview_images.slice(0, 4)" :key="url" :src="url" alt="结果缩略图" @click="openLightbox(url)" />
            </div>
            <div v-if="isResultExpanded(item.id)" class="queue-result-detail-block">
              <small v-if="item.error_message" class="error-inline">错误信息：{{ item.error_message }}</small>
              <small>开始时间：{{ item.started_at || '—' }}</small>
              <small>结束时间：{{ item.finished_at || '—' }}</small>
              <small v-if="item.result_job_id">结果任务 ID：{{ item.result_job_id }}</small>
              <RouterLink v-if="item.gallery_url" class="gallery-inline-link" :to="item.gallery_url">查看个人图库</RouterLink>
            </div>
          </article>
        </div>
      </div>
    </section>

    <teleport to="body">
      <div v-if="promptTemplateModalOpen" class="modal-overlay" @click.self="promptTemplateModalOpen = false">
        <div class="modal-panel large-modal">
          <div class="modal-head">
            <h3>提示词模板</h3>
            <button type="button" class="ghost-btn" @click="promptTemplateModalOpen = false">关闭</button>
          </div>
          <div class="modal-form">
            <input v-model="promptTemplateName" type="text" placeholder="模板名称" />
            <textarea v-model="promptTemplateContent" rows="5" placeholder="模板内容" />
            <input v-model="promptTemplateDescription" type="text" placeholder="模板描述（可选）" />
            <div class="template-form-actions">
              <button type="button" class="ghost-btn" @click="resetPromptTemplateForm">清空</button>
              <button type="button" class="primary-btn" @click="savePromptTemplate">{{ editingPromptTemplateId ? '保存修改' : '保存提示词模板' }}</button>
            </div>
          </div>
          <p v-if="templateError" class="error">{{ templateError }}</p>
          <div v-if="templateLoading" class="empty-state">正在加载模板…</div>
          <div v-else class="template-grid prompt-template-grid">
            <article v-for="item in pagedPromptTemplates" :key="item.id" class="template-card prompt-template-card">
              <div>
                <h4>{{ item.name }}</h4>
                <p>{{ item.description || '未填写描述' }}</p>
              </div>
              <pre class="template-preview-text">{{ item.content }}</pre>
              <div class="template-actions">
                <button type="button" class="ghost-btn" @click="mode === 'queue' ? usePromptTemplateForQueue(item.content) : usePromptTemplate(item.content)">使用</button>
                <button type="button" class="ghost-btn" @click="editPromptTemplate(item)">编辑</button>
                <button type="button" class="danger-link" @click="removePromptTemplate(item.id)">删除</button>
              </div>
            </article>
          </div>
          <div v-if="promptTemplates.length > templatePageSize" class="template-pagination">
            <button type="button" class="ghost-btn" :disabled="promptTemplatePage <= 1" @click="changePromptTemplatePage(-1)">上一页</button>
            <span>第 {{ promptTemplatePage }} / {{ promptTemplateTotalPages }} 页</span>
            <button type="button" class="ghost-btn" :disabled="promptTemplatePage >= promptTemplateTotalPages" @click="changePromptTemplatePage(1)">下一页</button>
          </div>
        </div>
      </div>

      <div v-if="queueImportPreviewOpen" class="modal-overlay" @click.self="queueImportPreviewOpen = false">
        <div class="modal-panel large-modal">
          <div class="modal-head">
            <h3>导入预览</h3>
            <button type="button" class="ghost-btn" @click="queueImportPreviewOpen = false">关闭</button>
          </div>
          <p class="muted">{{ queueImportSummary }}</p>
          <div v-if="queueImportErrors.length" class="import-feedback import-errors">
            <strong>已跳过的错误行</strong>
            <ul>
              <li v-for="message in queueImportErrors" :key="message">{{ message }}</li>
            </ul>
          </div>
          <div v-if="queueImportWarnings.length" class="import-feedback import-warnings">
            <strong>自动回退说明</strong>
            <ul>
              <li v-for="message in queueImportWarnings" :key="message">{{ message }}</li>
            </ul>
          </div>
          <label class="field">
            <span>导入方式</span>
            <select v-model="queueImportMode">
              <option value="replace">覆盖当前任务列表</option>
              <option value="append">追加到当前任务列表</option>
            </select>
          </label>
          <div class="queue-import-preview-list">
            <article v-for="(item, index) in queueImportRows.slice(0, 20)" :key="item.localId" class="queue-result-card">
              <div class="queue-result-top">
                <strong>#{{ index + 1 }}</strong>
                <span class="status-chip pending">待导入</span>
              </div>
              <p class="queue-result-prompt">{{ item.prompt }}</p>
              <small>{{ item.model }} · {{ item.size }} · {{ item.n }} 张</small>
              <small v-if="item.images.length">参考图：{{ item.images.join(', ') }}</small>
            </article>
          </div>
          <p v-if="queueImportRows.length > 20" class="muted">仅预览前 20 条，实际将导入 {{ queueImportRows.length }} 条任务。</p>
          <div class="template-form-actions">
            <button type="button" class="ghost-btn" @click="queueImportPreviewOpen = false">取消</button>
            <button type="button" class="primary-btn" @click="applyImportedQueueRows">确认导入</button>
          </div>
        </div>
      </div>

      <div v-if="imageTemplateModalOpen" class="modal-overlay" @click.self="imageTemplateModalOpen = false">
        <div class="modal-panel large-modal">
          <div class="modal-head">
            <h3>参考图模板</h3>
            <button type="button" class="ghost-btn" @click="imageTemplateModalOpen = false">关闭</button>
          </div>
          <div class="modal-form">
            <input v-model="imageTemplateName" type="text" placeholder="模板名称" />
            <div class="upload-template-box">
              <input v-model="imageTemplateContent" type="text" placeholder="参考图 URL，或上传本地图片自动填写" />
              <button type="button" class="ghost-btn" :disabled="imageTemplateUploading" @click="imageTemplateFileInputRef?.click()">{{ imageTemplateUploading ? '上传中…' : '上传本地图片' }}</button>
              <input ref="imageTemplateFileInputRef" class="hidden-input" type="file" accept="image/*" @change="onUploadImageTemplateFile" />
            </div>
            <input v-model="imageTemplateDescription" type="text" placeholder="模板描述（可选）" />
            <div class="template-form-actions">
              <button type="button" class="ghost-btn" @click="resetImageTemplateForm">清空</button>
              <button type="button" class="primary-btn" @click="saveImageTemplate">{{ editingImageTemplateId ? '保存修改' : '保存参考图模板' }}</button>
            </div>
          </div>
          <p v-if="templateError" class="error">{{ templateError }}</p>
          <div v-if="templateLoading" class="empty-state">正在加载模板…</div>
          <div v-else class="template-grid image-template-grid compact-grid">
            <article v-for="item in pagedImageTemplates" :key="item.id" class="template-card image-template-card compact-card">
              <div class="image-template-preview-wrap compact-preview-wrap">
                <img class="image-template-preview compact-preview" :src="item.content" :alt="item.name" @click="openLightbox(item.content)" />
              </div>
              <div class="image-template-body compact-body">
                <div>
                  <h4>{{ item.name }}</h4>
                  <p>{{ item.description || '未填写描述' }}</p>
                </div>
                <div class="template-actions compact-actions">
                  <button type="button" class="ghost-btn" @click="useImageTemplate(item.content)">使用</button>
                  <button type="button" class="ghost-btn" @click="editImageTemplate(item)">编辑</button>
                  <button type="button" class="danger-link" @click="removeImageTemplate(item.id)">删除</button>
                </div>
              </div>
            </article>
          </div>
          <div v-if="imageTemplates.length > templatePageSize" class="template-pagination">
            <button type="button" class="ghost-btn" :disabled="imageTemplatePage <= 1" @click="changeImageTemplatePage(-1)">上一页</button>
            <span>第 {{ imageTemplatePage }} / {{ imageTemplateTotalPages }} 页</span>
            <button type="button" class="ghost-btn" :disabled="imageTemplatePage >= imageTemplateTotalPages" @click="changeImageTemplatePage(1)">下一页</button>
          </div>
        </div>
      </div>

      <div v-if="lightboxUrl" class="lightbox" @click.self="lightboxUrl = ''">
        <div class="lightbox-panel">
          <button type="button" class="ghost-btn" @click="lightboxUrl = ''">关闭</button>
          <img :src="lightboxUrl" alt="预览大图" />
        </div>
      </div>
    </teleport>
  </main>
</template>

<style scoped>
.workspace-shell { min-height: calc(100vh - 84px); padding: 32px 24px 64px; color: #f8fafc; background: linear-gradient(180deg, #070b18 0%, #0f172a 58%, #08111f 100%); }
.hero, .workspace-grid, .queue-grid, .mode-tabs { width: min(1240px, 100%); margin: 0 auto; }
.hero { display: flex; justify-content: space-between; gap: 1rem; align-items: center; margin-bottom: 1rem; }
.hero-actions { display: flex; gap: .75rem; flex-wrap: wrap; }
.mode-tabs { display: flex; gap: .75rem; margin-bottom: 1rem; }
.mode-tab { border: 1px solid rgba(148,163,184,.18); border-radius: 999px; padding: .72rem 1rem; background: rgba(15,23,42,.86); color: #e2e8f0; font: inherit; cursor: pointer; }
.mode-tab.active { background: linear-gradient(135deg, rgba(96,165,250,.32), rgba(167,139,250,.28)); color: #fff; }
.eyebrow { color: #93c5fd; font-size: .78rem; font-weight: 900; letter-spacing: .14em; text-transform: uppercase; }
h1 { margin: 0; font-size: clamp(2.3rem, 5vw, 4.2rem); }
p { color: #cbd5e1; line-height: 1.7; }
pre { margin: 0; }
.gallery-entry, .primary-btn, .ghost-btn, .preview-card, .size-chip { border: 0; font: inherit; cursor: pointer; }
.gallery-entry, .ghost-btn { border-radius: 999px; padding: .75rem 1rem; border: 1px solid rgba(148,163,184,.18); background: rgba(15,23,42,.86); color: #e2e8f0; text-decoration: none; }
.primary-btn { border-radius: 999px; padding: .8rem 1.25rem; background: linear-gradient(135deg, #60a5fa, #a78bfa); color: #fff; font-weight: 800; }
.danger-link { background: transparent; color: #fca5a5; border: 0; cursor: pointer; font: inherit; }
.workspace-grid { display: grid; grid-template-columns: minmax(0, 580px) minmax(0, 1fr); align-items: start; gap: 1rem; }
.queue-grid { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, .85fr); align-items: start; gap: 1rem; }
.panel { border: 1px solid rgba(148,163,184,.18); border-radius: 28px; background: rgba(15,23,42,.86); padding: 1.25rem; box-shadow: 0 24px 80px rgba(0,0,0,.28); overflow: hidden; }
.form-panel, .modal-panel, .queue-editor-panel, .queue-status-panel { display: grid; gap: 1rem; }
.panel-head.compact, .modal-head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; }
.panel-head h2, .modal-head h3, .template-card h4 { margin: 0; color: #f8fafc; }
.field { display: grid; gap: .55rem; min-width: 0; }
.field > span { font-weight: 700; }
.field-tip { color: #94a3b8; font-size: .82rem; }
.operation-tabs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .6rem; }
.operation-tab { min-height: 44px; border: 1px solid rgba(148,163,184,.18); border-radius: 14px; padding: .65rem .75rem; color: #cbd5e1; background: rgba(2,6,23,.35); font: inherit; font-weight: 700; cursor: pointer; }
.operation-tab.active { border-color: rgba(96,165,250,.55); color: #dbeafe; background: linear-gradient(135deg,rgba(37,99,235,.24),rgba(124,58,237,.18)); }
.derived-size { min-height: 48px; display: flex; align-items: center; border: 1px solid rgba(148,163,184,.18); border-radius: 16px; padding: 0 .95rem; color: #dbeafe; background: rgba(2,6,23,.4); font-weight: 800; }
.edit-mode-note { align-content: start; min-height: 128px; border: 1px dashed rgba(96,165,250,.25); border-radius: 18px; padding: 1rem; background: rgba(59,130,246,.06); }
.edit-mode-note small { color: #cbd5e1; line-height: 1.6; }
.subtle-tip { margin-top: -.12rem; color: #cbd5e1; font-size: .8rem; line-height: 1.5; }
.notice-card { display: grid; gap: .45rem; padding: .9rem 1rem; border: 1px solid rgba(250,204,21,.18); border-radius: 18px; background: rgba(250,204,21,.06); }
.notice-text { margin: 0; color: #fde68a; line-height: 1.6; }
.notice-text a { color: #bfdbfe; word-break: break-all; }
.import-feedback { display: grid; gap: .45rem; padding: .85rem .95rem; border-radius: 16px; }
.import-feedback strong { color: #f8fafc; }
.import-feedback ul { margin: 0; padding-left: 1.2rem; color: #cbd5e1; }
.import-errors { border: 1px solid rgba(248,113,113,.18); background: rgba(127,29,29,.28); }
.import-warnings { border: 1px solid rgba(250,204,21,.18); background: rgba(120,53,15,.24); }
.quota-text { margin: 0; color: #f8fafc; font-weight: 700; }
.field-row { display: grid; gap: 1rem; align-items: start; }
.two-columns { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
.three-columns { grid-template-columns: repeat(3, minmax(0, 1fr)); }
textarea, input, select { width: 100%; max-width: 100%; min-height: 48px; border: 1px solid rgba(148,163,184,.18); border-radius: 16px; padding: .85rem .95rem; color: #f8fafc; background: rgba(2,6,23,.4); font: inherit; box-sizing: border-box; }
textarea { resize: vertical; min-height: 160px; }
.size-picker { display: grid; gap: .7rem; }
.size-chips { display: flex; flex-wrap: wrap; gap: .55rem; }
.size-chip { border: 1px solid rgba(148,163,184,.18); border-radius: 999px; padding: .55rem .85rem; background: rgba(15,23,42,.82); color: #e2e8f0; }
.size-chip.active { background: rgba(96,165,250,.18); border-color: rgba(96,165,250,.45); color: #dbeafe; }
.input-invalid { border-color: rgba(248,113,113,.75); }
.size-message { display: block; font-size: .8rem; line-height: 1.55; }
.size-error { color: #fca5a5; }
.size-warning { color: #fde68a; }
.upload-box { border: 1px dashed rgba(148,163,184,.2); border-radius: 18px; padding: 1rem; background: rgba(2,6,23,.24); min-height: 128px; box-sizing: border-box; }
.upload-template-box { display: grid; gap: .75rem; }
.upload-head, .action-row, .template-actions, .template-form-actions, .template-pagination, .queue-toolbar, .queue-control-row, .queue-submit-row { display: flex; gap: .75rem; align-items: center; justify-content: space-between; }
.queue-toolbar, .queue-control-row { flex-wrap: wrap; justify-content: flex-start; }
.generate-actions { display: flex; align-items: center; gap: .75rem; }
.stop-btn { display: inline-flex; align-items: center; gap: .55rem; min-height: 44px; padding: .72rem 1rem; border: 1px solid rgba(148,163,184,.18); border-radius: 999px; background: rgba(255,255,255,.92); color: #0f172a; font: inherit; font-weight: 700; cursor: pointer; box-shadow: 0 8px 24px rgba(15,23,42,.12); }
.stop-btn:disabled { opacity: .7; cursor: not-allowed; }
.stop-icon { display: inline-grid; place-items: center; width: 24px; height: 24px; border-radius: 999px; background: #fff; border: 1px solid rgba(15,23,42,.08); font-size: .82rem; }
.hidden-input { display: none; }
.thumb-grid, .result-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .75rem; }
.queue-shared-images { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.thumb-grid img, .preview-card img { width: 100%; aspect-ratio: 1 / 1; object-fit: cover; border-radius: 18px; cursor: pointer; }
.preview-card { padding: 0; background: transparent; }
.muted, .empty-state, .result-count { color: #94a3b8; }
.error { color: #fca5a5; margin: 0; }
.success-text { color: #86efac; margin: 0; }
.queue-item-list, .batch-list, .queue-result-list, .queue-import-preview-list { display: grid; gap: .85rem; }
.queue-item-card, .batch-card, .queue-result-card { border: 1px solid rgba(148,163,184,.16); border-radius: 20px; padding: .95rem; background: rgba(2,6,23,.28); }
.queue-item-head, .queue-item-actions, .batch-card-top, .queue-result-top, .queue-result-actions { display: flex; align-items: center; justify-content: space-between; gap: .75rem; }
.queue-item-actions, .queue-result-actions { flex-wrap: wrap; }
.queue-item-detail-block, .queue-result-detail-block { display: grid; gap: .75rem; margin-top: .85rem; }
.queue-item-upload-row { display: flex; align-items: center; gap: .75rem; flex-wrap: wrap; }
.queue-item-image-grid, .queue-result-image-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .65rem; }
.queue-item-image-grid img, .queue-result-image-grid img { width: 100%; aspect-ratio: 1 / 1; object-fit: cover; border-radius: 14px; cursor: pointer; }
.small-btn { padding: .48rem .72rem; font-size: .84rem; }
.batch-card { text-align: left; cursor: pointer; color: #f8fafc; }
.batch-card p { margin: 0; color: #cbd5e1; }
.batch-card small { color: #e2e8f0; }
.batch-card.active { border-color: rgba(96,165,250,.42); background: rgba(96,165,250,.08); }
.status-chip { display: inline-flex; align-items: center; padding: .24rem .58rem; border-radius: 999px; border: 1px solid rgba(148,163,184,.18); color: #e2e8f0; font-size: .8rem; }
.status-chip.running { color: #bfdbfe; border-color: rgba(96,165,250,.35); }
.status-chip.queued, .status-chip.pending { color: #fde68a; border-color: rgba(250,204,21,.25); }
.status-chip.completed { color: #86efac; border-color: rgba(74,222,128,.28); }
.status-chip.failed { color: #fca5a5; border-color: rgba(248,113,113,.28); }
.status-chip.paused, .status-chip.cancelled { color: #cbd5e1; }
.queue-result-prompt { margin: 0; color: #f8fafc; }
.gallery-inline-link { color: #93c5fd; text-decoration: none; }
.error-inline { color: #fca5a5; }
.modal-overlay, .lightbox { position: fixed; inset: 0; background: rgba(2,6,23,.74); display: grid; place-items: center; padding: 1rem; z-index: 50; }
.modal-panel, .lightbox-panel { width: min(960px, 100%); background: rgba(15,23,42,.98); border: 1px solid rgba(148,163,184,.18); border-radius: 24px; padding: 1rem; }
.large-modal { max-height: min(88vh, 980px); overflow: auto; }
.modal-form { display: grid; gap: .75rem; }
.template-grid { display: grid; gap: .9rem; }
.prompt-template-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.image-template-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.compact-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .75rem; }
.template-card { min-width: 0; gap: .75rem; padding: .9rem; border: 1px solid rgba(148,163,184,.16); border-radius: 20px; background: rgba(2,6,23,.28); overflow: hidden; }
.prompt-template-card { display: grid; align-content: start; }
.template-preview-text { max-height: 140px; overflow: auto; white-space: pre-wrap; color: #cbd5e1; background: rgba(15,23,42,.65); border-radius: 14px; padding: .8rem; }
.image-template-card { display: grid; gap: .8rem; align-content: start; }
.compact-card { padding: .7rem; gap: .6rem; border-radius: 18px; }
.image-template-body { display: grid; gap: .75rem; min-width: 0; }
.compact-body { gap: .55rem; }
.compact-body h4 { font-size: .95rem; }
.compact-body p { font-size: .82rem; line-height: 1.45; color: #94a3b8; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.image-template-preview-wrap { width: 110px; }
.compact-preview-wrap { width: 100%; }
.image-template-preview { width: 100%; aspect-ratio: 1 / 1; object-fit: cover; border-radius: 16px; border: 1px solid rgba(148,163,184,.18); cursor: pointer; background: rgba(15,23,42,.92); }
.compact-preview { aspect-ratio: 1 / 1; border-radius: 14px; }
.compact-actions { gap: .4rem; flex-wrap: wrap; justify-content: flex-start; }
.compact-actions .ghost-btn,
.compact-actions .danger-link { padding: .45rem .7rem; font-size: .8rem; }
.lightbox-panel img { width: 100%; max-height: 85vh; object-fit: contain; border-radius: 24px; background: rgba(15,23,42,.9); }
@media (max-width: 1180px) { .queue-grid, .workspace-grid { grid-template-columns: 1fr; } .prompt-template-grid { grid-template-columns: 1fr; } .compact-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } .three-columns { grid-template-columns: 1fr; } }
@media (max-width: 720px) { .workspace-shell { padding: 24px 14px 48px; } .hero { flex-direction: column; align-items: start; } .two-columns, .thumb-grid, .result-grid, .queue-shared-images, .operation-tabs { grid-template-columns: 1fr; } .compact-grid { grid-template-columns: 1fr; } .mode-tabs { flex-direction: column; } }
</style>
