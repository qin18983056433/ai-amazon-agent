<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import {
  analyzeKeywordFile,
  analyzeKeywords,
  analyzeReviewFile,
  analyzeReviews,
  analyzeRufus,
  createListingWorkflow,
  generateListing,
  getListingWorkflow,
  previewKeywords,
  updateListingWorkflowStep,
  type KeywordFilterResult,
  type ListingResult,
  type ReviewAnalysisResult,
  type RufusAnalysisResult,
  type ListingWorkflowDetailResponse,
} from '../api/listing'

const STORAGE_KEY = 'listing_workbench_draft_v1'
const WORKFLOW_KEY = 'listing_workflow_id_v1'

const asin = ref('')
const competitorAsins = ref('')
const reviewFile = ref<File | null>(null)
const keywordFile = ref<File | null>(null)
const productName = ref('')
const market = ref('US')
const brand = ref('')
const category = ref('')
const material = ref('')
const dimensions = ref('')
const featuresText = ref('')
const scenesText = ref('')
const reviewText = ref('')
const reviewRawCount = ref(0)
const reviewUniqueCount = ref(0)
const keywordRawCount = ref(0)
const keywordUniqueCount = ref(0)
const reviewAnalysis = ref<ReviewAnalysisResult | null>(null)
const keywordAnalysis = ref<KeywordFilterResult | null>(null)
const rufusAnalysis = ref<RufusAnalysisResult | null>(null)
const result = ref<ListingResult | null>(null)
const workflowId = ref<number | null>(null)
const loading = ref(false)
const error = ref('')
const message = ref('')
const requestStage = ref('')
const activePanel = ref<'basic' | 'review' | 'rufus' | 'keywords' | 'listing'>('basic')
const reviewDone = ref(false)
const rufusDone = ref(false)
const keywordDone = ref(false)
const listingDone = ref(false)
const reviewStepStatus = ref<'pending' | 'running' | 'success' | 'failed'>('pending')
const rufusStepStatus = ref<'pending' | 'running' | 'success' | 'failed'>('pending')
const keywordStepStatus = ref<'pending' | 'running' | 'success' | 'failed'>('pending')
const listingStepStatus = ref<'pending' | 'running' | 'success' | 'failed'>('pending')
const reviewStepError = ref('')
const rufusStepError = ref('')
const keywordStepError = ref('')
const listingStepError = ref('')
const copied = ref('')
const copiedField = ref('')
const toastMessage = ref('')
const toastVisible = ref(false)
const toastType = ref<'success' | 'error'>('success')
const toastTimer = ref<number | null>(null)
const manualQuestions = ref<string[]>([])
const reviewFileFormat = computed(() => {
  if (!reviewFile.value) return ''
  const name = reviewFile.value.name.toLowerCase()
  if (name.endsWith('.xlsx')) return 'XLSX'
  if (name.endsWith('.csv')) return 'CSV'
  if (name.endsWith('.txt')) return 'TXT'
  return '未知格式'
})
const keywordFileFormat = computed(() => {
  if (!keywordFile.value) return ''
  const name = keywordFile.value.name.toLowerCase()
  if (name.endsWith('.xlsx')) return 'XLSX'
  if (name.endsWith('.csv')) return 'CSV'
  if (name.endsWith('.txt')) return 'TXT'
  return '未知格式'
})

const features = computed(() => featuresText.value.split('\n').map((item) => item.trim()).filter(Boolean))
const scenes = computed(() => scenesText.value.split('\n').map((item) => item.trim()).filter(Boolean))
const competitorAsinList = computed(() => competitorAsins.value.split(/[，,\n]/).map((item) => item.trim()).filter(Boolean))
const canRunReview = computed(() => (!!asin.value.trim() || !!reviewFile.value) && !loading.value)
const canRunRufus = computed(() => !!reviewAnalysis.value && !loading.value)
const canRunKeywords = computed(() => !!keywordFile.value && !!reviewAnalysis.value && !!rufusAnalysis.value && !loading.value)
const canRunBasic = computed(() => !!productName.value.trim() && !!asin.value.trim() && !!material.value.trim() && !loading.value)
const canGenerate = computed(() => (reviewStepStatus.value === 'success' || !!reviewAnalysis.value) && (rufusStepStatus.value === 'success' || !!rufusAnalysis.value) && (keywordStepStatus.value === 'success' || !!keywordAnalysis.value) && !loading.value)
const basicMissingFields = computed(() => {
  const missing: string[] = []
  if (!productName.value.trim()) missing.push('产品名称')
  if (!asin.value.trim()) missing.push('ASIN')
  if (!material.value.trim()) missing.push('材质')
  return missing
})

const trafficKeywords = computed(() => keywordAnalysis.value?.classification?.traffic ?? [])
const attributeMaterialKeywords = computed(() => keywordAnalysis.value?.classification?.attribute_material ?? [])
const attributeSizeKeywords = computed(() => keywordAnalysis.value?.classification?.attribute_size ?? [])
const attributeSceneKeywords = computed(() => keywordAnalysis.value?.classification?.attribute_scene ?? [])
const attributeAudienceKeywords = computed(() => keywordAnalysis.value?.classification?.attribute_audience ?? [])
const attributeFunctionKeywords = computed(() => keywordAnalysis.value?.classification?.attribute_function ?? [])
const unsureKeywords = computed(() => keywordAnalysis.value?.classification?.unsure ?? [])
const removedKeywords = computed(() => keywordAnalysis.value?.removed ?? [])
const keywordCoreTop = computed(() => keywordAnalysis.value?.core_keywords?.slice(0, 5) ?? [])
const positiveTop = computed(() => reviewAnalysis.value?.positive_top5 ?? [])
const negativeTop = computed(() => reviewAnalysis.value?.negative_top5 ?? [])
const userPersonas = computed(() => reviewAnalysis.value?.user_personas ?? [])
const usageScenes = computed(() => reviewAnalysis.value?.usage_scenes ?? [])
const sceneSuggestions = computed(() => reviewAnalysis.value?.scene_image_suggestions ?? [])
const rufusRankings = computed(() => rufusAnalysis.value?.feature_ranking ?? [])
const rufusQaList = computed(() => rufusAnalysis.value?.rufus_qa_simulation ?? [])
const rufusQaCount = computed(() => rufusQaList.value.length)
const rufusQaSourceFilter = ref<'all' | 'manual_input' | 'ai_simulated'>('all')
const rufusQaExpanded = ref(false)
const filteredRufusQaList = computed(() => rufusQaList.value.filter((item) => rufusQaSourceFilter.value === 'all' ? true : item.source === rufusQaSourceFilter.value))
const visibleRufusQaList = computed(() => (rufusQaExpanded.value ? filteredRufusQaList.value : filteredRufusQaList.value.slice(0, 5)))
const rufusQaHasMore = computed(() => filteredRufusQaList.value.length > 5)
const placementStrategy = computed(() => keywordAnalysis.value?.placement_strategy ?? {
  title_front: [],
  bullet_top2: [],
  bullet_mid_bottom: [],
  description: [],
  search_terms: [],
  qa: [],
})
const reviewKeywords = computed(() => reviewAnalysis.value?.positive_top5?.slice(0, 10)?.map((item) => String(item.word ?? item.keywords?.[0] ?? '')).filter(Boolean) ?? [])
const displayKeywords = computed(() => keywordAnalysis.value?.core_keywords?.map((item) => item.keyword).filter(Boolean) ?? [])
const productInfoDone = computed(() => !!productName.value.trim() && !!asin.value.trim())
const progressPercent = computed(() => [productInfoDone.value, reviewDone.value, rufusDone.value, keywordDone.value, listingDone.value].filter(Boolean).length / 5 * 100)
const currentStageLabel = computed(() => {
  if (requestStage.value) return requestStage.value
  if (loading.value) return '处理中'
  return '准备就绪'
})
const lockedPanel = computed(() => {
  if (activePanel.value === 'basic') return 'review'
  if (activePanel.value === 'review') return 'rufus'
  if (activePanel.value === 'rufus') return 'keywords'
  return 'listing'
})

function goToPanel(panel: 'basic' | 'review' | 'rufus' | 'keywords' | 'listing') {
  activePanel.value = panel
  error.value = ''
  message.value = ''
}

function fmtDate(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}


function setStepState(doneRef: typeof reviewDone, stepName: string, successMessage?: string) {
  doneRef.value = true
  requestStage.value = ''
  loading.value = false
  if (successMessage) message.value = successMessage
  activePanel.value = stepName as typeof activePanel.value
}

function beginRequest(stage: string) {
  requestStage.value = stage
  loading.value = true
  error.value = ''
  message.value = ''
}

function endRequest(successMessage?: string) {
  loading.value = false
  requestStage.value = ''
  if (successMessage) message.value = successMessage
}

async function syncWorkflowStep(stepName: string, status: string, input_json?: Record<string, unknown> | null, output_json?: Record<string, unknown> | null, error_message?: string | null) {
  if (!workflowId.value) return
  try {
    await updateListingWorkflowStep(workflowId.value, stepName, { status, input_json, output_json, error_message })
  } catch (e) {
    console.warn('sync workflow step failed', e)
  }
}

async function loadWorkflowFromStorage() {
  if (typeof window === 'undefined') return
  const savedWorkflowId = Number(window.localStorage.getItem(WORKFLOW_KEY) || 0)
  if (!savedWorkflowId) return
  workflowId.value = savedWorkflowId
  try {
    const detail = await getListingWorkflow(savedWorkflowId)
    applyWorkflowDetail(detail)
  } catch {
    window.localStorage.removeItem(WORKFLOW_KEY)
    workflowId.value = null
  }
}

async function ensureWorkflowExists() {
  if (workflowId.value) return workflowId.value
  if (typeof window !== 'undefined') {
    const savedWorkflowId = Number(window.localStorage.getItem(WORKFLOW_KEY) || 0)
    if (savedWorkflowId) {
      workflowId.value = savedWorkflowId
      return savedWorkflowId
    }
  }
  const workflow = await createListingWorkflow({
    product_name: productName.value || null,
    asin: asin.value || null,
    market: market.value || 'US',
    brand: brand.value || null,
    category: category.value || null,
    material: material.value || null,
    dimensions: dimensions.value || null,
    features_text: featuresText.value || null,
    scenes_text: scenesText.value || null,
    competitor_asins: competitorAsinList.value,
    active_panel: activePanel.value,
  })
  workflowId.value = workflow.id
  if (typeof window !== 'undefined') window.localStorage.setItem(WORKFLOW_KEY, String(workflow.id))
  return workflow.id
}

function applyWorkflowDetail(detail: ListingWorkflowDetailResponse) {
  workflowId.value = detail.id
  asin.value = detail.asin ?? asin.value
  productName.value = detail.product_name ?? productName.value
  market.value = detail.market ?? market.value
  brand.value = detail.brand ?? brand.value
  category.value = detail.category ?? category.value
  material.value = detail.material ?? material.value
  dimensions.value = detail.dimensions ?? dimensions.value
  featuresText.value = detail.features_text ?? featuresText.value
  scenesText.value = detail.scenes_text ?? scenesText.value
  reviewDone.value = false
  rufusDone.value = false
  keywordDone.value = false
  listingDone.value = false
  reviewStepStatus.value = 'pending'
  rufusStepStatus.value = 'pending'
  keywordStepStatus.value = 'pending'
  listingStepStatus.value = 'pending'
  reviewStepError.value = ''
  rufusStepError.value = ''
  keywordStepError.value = ''
  listingStepError.value = ''

  let latestPanel: typeof activePanel.value = 'basic'
  const panelOrder = { basic: 0, review: 1, rufus: 2, keywords: 3, listing: 4 } as const
  const advancePanel = (panel: typeof activePanel.value) => {
    if (panelOrder[panel] > panelOrder[latestPanel]) latestPanel = panel
  }

  for (const step of detail.steps) {
    const isSuccess = step.status === 'success' || !!step.output_json
    if (step.step_name === 'review') {
      reviewStepStatus.value = (step.status as typeof reviewStepStatus.value) || (isSuccess ? 'success' : 'pending')
      reviewStepError.value = step.error_message ?? ''
      if (isSuccess) {
        reviewDone.value = true
        if (step.output_json) reviewAnalysis.value = step.output_json as unknown as ReviewAnalysisResult
        advancePanel('review')
      }
    }
    if (step.step_name === 'rufus') {
      rufusStepStatus.value = (step.status as typeof rufusStepStatus.value) || (isSuccess ? 'success' : 'pending')
      rufusStepError.value = step.error_message ?? ''
      if (isSuccess) {
        rufusDone.value = true
        if (step.output_json) rufusAnalysis.value = step.output_json as unknown as RufusAnalysisResult
        advancePanel('rufus')
      }
    }
    if (step.step_name === 'keywords') {
      keywordStepStatus.value = (step.status as typeof keywordStepStatus.value) || (isSuccess ? 'success' : 'pending')
      keywordStepError.value = step.error_message ?? ''
      if (isSuccess) {
        keywordDone.value = true
        if (step.output_json) keywordAnalysis.value = step.output_json as unknown as KeywordFilterResult
        advancePanel('keywords')
      }
    }
    if (step.step_name === 'listing') {
      listingStepStatus.value = (step.status as typeof listingStepStatus.value) || (isSuccess ? 'success' : 'pending')
      listingStepError.value = step.error_message ?? ''
      if (isSuccess) {
        listingDone.value = true
        if (step.output_json?.result) result.value = step.output_json.result as ListingResult
        advancePanel('listing')
      }
    }
  }

  activePanel.value = latestPanel
}

function addQuestion() {
  manualQuestions.value.push('')
}

function stepStatusText(status: 'pending' | 'running' | 'success' | 'failed') {
  if (status === 'running') return '进行中'
  if (status === 'success') return '已完成'
  if (status === 'failed') return '失败，可重试'
  return '待开始'
}

function isStepFailed(status: 'pending' | 'running' | 'success' | 'failed') {
  return status === 'failed'
}

async function retryStep(step: 'review' | 'rufus' | 'keywords' | 'listing') {
  if (step === 'review') return runReviewAnalysis()
  if (step === 'rufus') return runRufusAnalysis()
  if (step === 'keywords') return runKeywordAnalysis()
  return submit()
}

function getStepError(step: 'review' | 'rufus' | 'keywords' | 'listing') {
  if (step === 'review') return reviewStepError.value
  if (step === 'rufus') return rufusStepError.value
  if (step === 'keywords') return keywordStepError.value
  return listingStepError.value
}

function removeQuestion(index: number) {
  manualQuestions.value.splice(index, 1)
}

function persistDraft() {
  if (typeof window === 'undefined') return
  const payload = {
    asin: asin.value,
    competitorAsins: competitorAsins.value,
    productName: productName.value,
    market: market.value,
    brand: brand.value,
    category: category.value,
    material: material.value,
    dimensions: dimensions.value,
    featuresText: featuresText.value,
    scenesText: scenesText.value,
    reviewText: reviewText.value,
    reviewRawCount: reviewRawCount.value,
    reviewUniqueCount: reviewUniqueCount.value,
    keywordRawCount: keywordRawCount.value,
    keywordUniqueCount: keywordUniqueCount.value,
    reviewAnalysis: reviewAnalysis.value,
    keywordAnalysis: keywordAnalysis.value,
    rufusAnalysis: rufusAnalysis.value,
    result: result.value,
    reviewDone: reviewDone.value,
    rufusDone: rufusDone.value,
    keywordDone: keywordDone.value,
    listingDone: listingDone.value,
    activePanel: activePanel.value,
    manualQuestions: manualQuestions.value,
    reviewFileMeta: reviewFile.value ? { name: reviewFile.value.name, size: reviewFile.value.size, type: reviewFile.value.type, lastModified: reviewFile.value.lastModified } : null,
    keywordFileMeta: keywordFile.value ? { name: keywordFile.value.name, size: keywordFile.value.size, type: keywordFile.value.type, lastModified: keywordFile.value.lastModified } : null,
  }
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(payload))
  if (workflowId.value) {
    window.localStorage.setItem(WORKFLOW_KEY, String(workflowId.value))
  }
}

function restoreDraft() {
  if (typeof window === 'undefined') return
  const raw = window.localStorage.getItem(STORAGE_KEY)
  if (!raw) return
  try {
    const parsed = JSON.parse(raw)
    asin.value = parsed.asin ?? ''
    competitorAsins.value = parsed.competitorAsins ?? ''
    productName.value = parsed.productName ?? ''
    market.value = parsed.market ?? 'US'
    brand.value = parsed.brand ?? ''
    category.value = parsed.category ?? ''
    material.value = parsed.material ?? ''
    dimensions.value = parsed.dimensions ?? ''
    featuresText.value = parsed.featuresText ?? ''
    scenesText.value = parsed.scenesText ?? ''
    reviewText.value = parsed.reviewText ?? ''
    reviewRawCount.value = parsed.reviewRawCount ?? 0
    reviewUniqueCount.value = parsed.reviewUniqueCount ?? 0
    keywordRawCount.value = parsed.keywordRawCount ?? 0
    keywordUniqueCount.value = parsed.keywordUniqueCount ?? 0
    reviewAnalysis.value = parsed.reviewAnalysis ?? null
    keywordAnalysis.value = parsed.keywordAnalysis ?? null
    rufusAnalysis.value = parsed.rufusAnalysis ?? null
    result.value = parsed.result ?? null
    reviewDone.value = !!parsed.reviewDone
    rufusDone.value = !!parsed.rufusDone
    keywordDone.value = !!parsed.keywordDone
    listingDone.value = !!parsed.listingDone
    activePanel.value = parsed.activePanel ?? 'basic'
    manualQuestions.value = Array.isArray(parsed.manualQuestions) ? parsed.manualQuestions : []
    workflowId.value = Number(parsed.workflowId) || null
  } catch {
    window.localStorage.removeItem(STORAGE_KEY)
  }
}

function clearDraft() {
  if (typeof window !== 'undefined') {
    window.localStorage.removeItem(STORAGE_KEY)
  }
}

watch(
  [asin, competitorAsins, productName, market, brand, category, material, dimensions, featuresText, scenesText, reviewText, reviewRawCount, reviewUniqueCount, keywordRawCount, keywordUniqueCount, reviewAnalysis, keywordAnalysis, rufusAnalysis, result, reviewDone, rufusDone, keywordDone, listingDone, activePanel, manualQuestions],
  persistDraft,
  { deep: true }
)

onMounted(async () => {
  restoreDraft()
  try {
    await loadWorkflowFromStorage()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '工作流恢复失败'
  }
})

function showToast(text: string, type: 'success' | 'error' = 'success') {
  toastMessage.value = text
  toastType.value = type
  toastVisible.value = true
  if (toastTimer.value) window.clearTimeout(toastTimer.value)
  toastTimer.value = window.setTimeout(() => {
    toastVisible.value = false
    toastMessage.value = ''
  }, 1800)
}

async function copyText(value: string, label: string) {
  if (!value) return
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(value)
    } else {
      const textarea = document.createElement('textarea')
      textarea.value = value
      textarea.setAttribute('readonly', 'true')
      textarea.style.position = 'fixed'
      textarea.style.left = '-9999px'
      document.body.appendChild(textarea)
      textarea.select()
      const ok = document.execCommand('copy')
      document.body.removeChild(textarea)
      if (!ok) throw new Error('复制失败')
    }
    copied.value = label
    copiedField.value = value
    showToast(`${label}已复制`, 'success')
    error.value = ''
    window.setTimeout(() => {
      copied.value = ''
      copiedField.value = ''
    }, 1600)
  } catch {
    message.value = ''
    showToast('复制失败，请手动复制', 'error')
    error.value = '复制失败，请手动复制'
  }
}

function resetListingFlow() {
  if (typeof window !== 'undefined') {
    const ok = window.confirm('确定要再次生成吗？当前填写内容和已生成结果都会清空。')
    if (!ok) return
    window.localStorage.removeItem(STORAGE_KEY)
    window.localStorage.removeItem(WORKFLOW_KEY)
  }
  asin.value = ''
  competitorAsins.value = ''
  reviewFile.value = null
  keywordFile.value = null
  productName.value = ''
  market.value = 'US'
  brand.value = ''
  category.value = ''
  material.value = ''
  dimensions.value = ''
  featuresText.value = ''
  scenesText.value = ''
  reviewText.value = ''
  reviewRawCount.value = 0
  reviewUniqueCount.value = 0
  keywordRawCount.value = 0
  keywordUniqueCount.value = 0
  reviewAnalysis.value = null
  keywordAnalysis.value = null
  rufusAnalysis.value = null
  result.value = null
  workflowId.value = null
  loading.value = false
  error.value = ''
  message.value = '已重置，可以重新开始生成 Listing。'
  requestStage.value = ''
  activePanel.value = 'basic'
  reviewDone.value = false
  rufusDone.value = false
  keywordDone.value = false
  listingDone.value = false
  reviewStepStatus.value = 'pending'
  rufusStepStatus.value = 'pending'
  keywordStepStatus.value = 'pending'
  listingStepStatus.value = 'pending'
  reviewStepError.value = ''
  rufusStepError.value = ''
  keywordStepError.value = ''
  listingStepError.value = ''
  manualQuestions.value = []
}

async function copyAllListing() {
  if (!result.value) return
  const text = [
    `Title: ${result.value.title}`,
    'Bullet Points:',
    ...result.value.bullet_points.map((item) => `- ${item}`),
    `Description: ${result.value.description}`,
    `Search Terms: ${result.value.search_terms}`,
  ].join('\n')
  await copyText(text, '完整 Listing')
}

function copyBulletPoints() {
  if (!result.value) return
  copyText(result.value.bullet_points.join('\n\n'), '五点')
}

async function onReviewFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  reviewFile.value = file
  beginRequest('正在读取评论文件…')
  try {
    const preview = await previewKeywords(file)
    reviewRawCount.value = preview.total_rows
    reviewUniqueCount.value = preview.unique_count
    message.value = `评论文件已读取 ${preview.total_rows} 行，清洗后 ${preview.unique_count} 条。`
  } catch (e) {
    error.value = e instanceof Error ? e.message : '评论文件解析失败'
  } finally {
    loading.value = false
    requestStage.value = ''
  }
}

async function onKeywordFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  keywordFile.value = file
  beginRequest('正在读取关键词文件…')
  try {
    const preview = await previewKeywords(file)
    keywordRawCount.value = preview.total_rows
    keywordUniqueCount.value = preview.unique_count
    message.value = `关键词已读取 ${preview.total_rows} 行，去重后 ${preview.unique_count} 个。`
  } catch (e) {
    error.value = e instanceof Error ? e.message : '文件解析失败'
  } finally {
    loading.value = false
    requestStage.value = ''
  }
}

async function runReviewAnalysis() {
  if (!canRunReview.value) return
  beginRequest('正在请求评论分析…')
  const input_json = {
    asin: asin.value.trim() || 'sample-asin',
    competitor_asins: competitorAsinList.value,
    has_review_file: !!reviewFile.value,
    review_text_lines: reviewText.value.split(/\r?\n/).filter((line) => line.trim()).length,
  }
  await syncWorkflowStep('review', 'running', input_json, null, null)
  try {
    if (reviewFile.value) {
      const form = new FormData()
      form.append('file', reviewFile.value)
      form.append('asin', asin.value.trim() || 'sample-asin')
      form.append('competitor_asins', competitorAsinList.value.join(','))
      reviewAnalysis.value = await analyzeReviewFile(form)
    } else {
      const content = reviewText.value
      reviewAnalysis.value = await analyzeReviews({
        asin: asin.value.trim() || 'sample-asin',
        competitor_asins: competitorAsinList.value,
        reviews: content
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean)
          .map((line, index) => ({
            asin: asin.value.trim() || 'sample-asin',
            star: 5,
            title: `review-${index + 1}`,
            content: line,
            is_vp: 0,
            is_vine: 0,
            date: new Date().toISOString().slice(0, 10),
            source: 'manual',
          })),
      })
    }
    await syncWorkflowStep('review', 'success', input_json, reviewAnalysis.value as Record<string, unknown>, null)
    reviewStepStatus.value = 'success'
    reviewStepError.value = ''
    reviewDone.value = true
    goToPanel('rufus')
    endRequest('评论分析已完成，Rufus 已可用。')
  } catch (e) {
    const detail = e instanceof Error ? e.message : '评论分析失败'
    await syncWorkflowStep('review', 'failed', input_json, null, detail)
    error.value = detail
    loading.value = false
    requestStage.value = ''
  }
}

async function runRufusAnalysis() {
  if (!canRunRufus.value) return
  beginRequest('正在请求 Rufus 分析…')
  const input_json = {
    product_info: {
      asin: asin.value.trim(),
      product_name: productName.value,
      market: market.value,
      brand: brand.value,
      category: category.value,
      material: material.value,
      dimensions: dimensions.value,
      features: features.value,
      scenes: scenes.value,
    },
    review_analysis: reviewAnalysis.value,
    manual_rufus_questions: manualQuestions.value.map((item) => item.trim()).filter(Boolean),
  }
  await syncWorkflowStep('rufus', 'running', input_json, null, null)
  try {
    rufusAnalysis.value = await analyzeRufus(input_json)
    await syncWorkflowStep('rufus', 'success', input_json, rufusAnalysis.value as Record<string, unknown>, null)
    rufusDone.value = true
    goToPanel('keywords')
    endRequest('Rufus 分析已完成，关键词步骤已可用。')
  } catch (e) {
    const detail = e instanceof Error ? e.message : 'Rufus 分析失败'
    await syncWorkflowStep('rufus', 'failed', input_json, null, detail)
    error.value = detail
    loading.value = false
    requestStage.value = ''
  }
}

async function runKeywordAnalysis() {
  if (!canRunKeywords.value) return
  beginRequest('正在请求关键词筛选…')
  const input_json = {
    product_name: productName.value,
    brand: brand.value,
    category: category.value,
    product_params: {
      material: material.value,
      dimensions: dimensions.value,
      features: features.value,
      scenes: scenes.value,
    },
    review_analysis: reviewAnalysis.value,
    rufus_analysis: rufusAnalysis.value,
    keywords: keywordFile.value ? [] : reviewKeywords.value,
    has_keyword_file: !!keywordFile.value,
  }
  await syncWorkflowStep('keywords', 'running', input_json, null, null)
  try {
    if (keywordFile.value) {
      const form = new FormData()
      form.append('file', keywordFile.value)
      keywordAnalysis.value = await analyzeKeywordFile(form, {
        product_name: productName.value,
        brand: brand.value,
        category: category.value,
        material: material.value,
        dimensions: dimensions.value,
        features: features.value,
        scenes: scenes.value,
      })
    } else {
      const response = await analyzeKeywords({
        product_name: productName.value,
        brand: brand.value,
        category: category.value,
        product_params: {
          material: material.value,
          dimensions: dimensions.value,
          features: features.value,
          scenes: scenes.value,
        },
        review_analysis: reviewAnalysis.value,
        rufus_analysis: rufusAnalysis.value,
        keywords: reviewKeywords.value,
        max_core_keywords: 5,
      })
      keywordAnalysis.value = response
    }
    await syncWorkflowStep('keywords', 'success', input_json, keywordAnalysis.value as Record<string, unknown>, null)
    keywordStepStatus.value = 'success'
    keywordStepError.value = ''
    keywordDone.value = true
    listingStepStatus.value = 'pending'
    goToPanel('listing')
    endRequest('关键词筛选已完成，Listing 已可用。')
  } catch (e) {
    const detail = e instanceof Error ? e.message : '关键词筛选失败'
    await syncWorkflowStep('keywords', 'failed', input_json, null, detail)
    error.value = detail
    loading.value = false
    requestStage.value = ''
  }
}

async function submit() {
  if (!canGenerate.value) {
    error.value = '请先完成评论分析、Rufus 洞察和关键词筛选。'
    return
  }
  beginRequest('正在生成 Listing…')
  await ensureWorkflowExists()
  const input_json = {
    product_name: productName.value.trim(),
    asin: asin.value.trim() || null,
    market: market.value.trim() || 'US',
    brand: brand.value.trim() || null,
    category: category.value.trim() || null,
    material: material.value.trim() || null,
    dimensions: dimensions.value.trim() || null,
    features: features.value,
    scenes: scenes.value,
    keywords: keywordAnalysis.value?.core_keywords.map((item) => item.keyword) ?? [],
    selling_points: [...features.value, ...scenes.value, reviewText.value.trim()].filter(Boolean),
    tone: 'professional',
    review_analysis: reviewAnalysis.value,
    rufus_analysis: rufusAnalysis.value,
    keyword_analysis: keywordAnalysis.value,
  }
  await syncWorkflowStep('listing', 'running', input_json, null, null)
  listingStepStatus.value = 'running'
  listingStepError.value = ''
  try {
    const res = await generateListing({
      product_name: productName.value.trim(),
      asin: asin.value.trim() || undefined,
      market: market.value.trim() || 'US',
      brand: brand.value.trim() || undefined,
      category: category.value.trim() || undefined,
      material: material.value.trim() || undefined,
      dimensions: dimensions.value.trim() || undefined,
      features: features.value,
      scenes: scenes.value,
      keywords: keywordAnalysis.value?.core_keywords.map((item) => item.keyword) ?? [],
      selling_points: [...features.value, ...scenes.value, reviewText.value.trim()].filter(Boolean),
      tone: 'professional',
      review_analysis: reviewAnalysis.value,
      rufus_analysis: rufusAnalysis.value,
      keyword_analysis: keywordAnalysis.value,
    })
    result.value = res.result
    await syncWorkflowStep('listing', 'success', input_json, res as unknown as Record<string, unknown>, null)
    listingDone.value = true
    goToPanel('listing')
    endRequest(`草稿已生成，任务 ID：${res.task_id}`)
  } catch (e) {
    const detail = e instanceof Error ? e.message : '生成失败'
    await syncWorkflowStep('listing', 'failed', input_json, null, detail)
    error.value = detail
    loading.value = false
    requestStage.value = ''
  }
}
</script>

<template>
  <section class="page">
    <teleport to="body">
      <div v-if="toastVisible" class="toast" :class="toastType">{{ toastMessage }}</div>
    </teleport>
    <div class="hero">
      <div>
        <p class="eyebrow">Hermes Skills Workbench</p>
        <h1>Listing 生成工作台</h1>
      </div>
      <div class="hero-meta">
        <span>评论文件：{{ reviewFile ? `${reviewFile.name} (${reviewFileFormat})` : '未上传' }}</span>
        <span>关键词文件：{{ keywordFile ? `${keywordFile.name} (${keywordFileFormat})` : '未上传' }}</span>
        <span v-if="copied">已复制：{{ copied }}</span>
      </div>
      <div class="hero-actions">
        <button type="button" class="secondary small action-button" @click="resetListingFlow">再次生成</button>
        <RouterLink to="/listing/history" class="secondary small link-btn">进入历史记录页</RouterLink>
      </div>
      <div class="progress-shell">
        <div class="progress-bar">
          <div class="progress-bar-fill" :style="{ width: `${progressPercent}%` }"></div>
        </div>
        <div class="progress-status">
          <span class="status-pill">{{ currentStageLabel }}</span>
          <span v-if="loading" class="status-text">请求已发送，正在分析中…</span>
        </div>
        <div class="progress-labels">
          <span :class="{ done: productInfoDone, current: activePanel === 'basic' }" @click="goToPanel('basic')">0 基础信息</span>
          <span :class="{ done: reviewDone, current: activePanel === 'review' }" @click="goToPanel('review')" :title="productInfoDone ? '' : '请先完成基础信息'">1 评论分析</span>
          <span :class="{ done: rufusDone, current: activePanel === 'rufus' }" @click="goToPanel('rufus')" :title="reviewDone ? '' : '请先完成评论分析'">2 Rufus</span>
          <span :class="{ done: keywordDone, current: activePanel === 'keywords' }" @click="goToPanel('keywords')" :title="rufusDone ? '' : '请先完成 Rufus 洞察'">3 关键词</span>
          <span :class="{ done: listingDone, current: activePanel === 'listing' }" @click="goToPanel('listing')" :title="canGenerate ? '' : '请先完成前序步骤'">4 Listing</span>
        </div>
      </div>
    </div>

    <div class="stepper">
      <button type="button" :class="{ active: activePanel === 'basic', completed: productInfoDone }" @click="goToPanel('basic')">0. 基础信息</button>
      <button type="button" :class="{ active: activePanel === 'review', completed: reviewDone }" @click="goToPanel('review')">1. 评论分析</button>
      <button type="button" :class="{ active: activePanel === 'rufus', completed: rufusDone }" @click="goToPanel('rufus')">2. Rufus 洞察</button>
      <button type="button" :class="{ active: activePanel === 'keywords', completed: keywordDone }" @click="goToPanel('keywords')">3. 关键词筛选与埋词</button>
      <button type="button" :class="{ active: activePanel === 'listing', completed: listingDone }" @click="goToPanel('listing')">4. 生成 Listing</button>
    </div>

    <div class="grid">
      <form class="card" @submit.prevent="submit">
        <template v-if="activePanel === 'basic'">
          <div class="step-status-card">
            <span class="status-pill" :class="{ failed: isStepFailed(reviewStepStatus) }">基础信息</span>
            <span>{{ stepStatusText(productInfoDone ? 'success' : 'pending') }}</span>
          </div>
          <label>
            产品名称
            <input v-model="productName" placeholder="例如：Magnetic Spice Rack" />
          </label>
          <label>
            ASIN
            <input v-model="asin" placeholder="例如：B0XXXXXXX" />
          </label>
          <label>
            站点
            <input v-model="market" placeholder="US / UK / DE" />
          </label>
          <label>
            品牌名，可选
            <input v-model="brand" placeholder="Brand" />
          </label>
          <label>
            类目
            <input v-model="category" placeholder="例如：Kitchen Storage" />
          </label>
          <label>
            材质
            <input v-model="material" placeholder="例如：Galvanized Steel" />
          </label>
          <label>
            尺寸
            <input v-model="dimensions" placeholder="例如：6 inch" />
          </label>
          <label>
            核心特性，每行一个
            <textarea v-model="featuresText" rows="5" placeholder="节省空间\n安装简单\n承重稳定" />
          </label>
          <label>
            使用场景，每行一个
            <textarea v-model="scenesText" rows="4" placeholder="厨房收纳\n卧室整理\n出租屋改造" />
          </label>
          <div class="actions-left">
            <button class="secondary" type="button" :disabled="loading" @click="goToPanel('review')">下一步：进入评论分析</button>
            <span v-if="loading" class="inline-status"><span class="spinner"></span>{{ currentStageLabel }}</span>
          </div>
          <p v-if="basicMissingFields.length" class="err">缺少字段：{{ basicMissingFields.join('、') }}，但你仍然可以直接浏览后续页面。</p>
          <p v-else class="muted">基础信息已保存草稿，下一步会自动带入评论分析、Rufus 和 Listing 生成。</p>
        </template>
        <template v-else-if="activePanel === 'review'">
          <div class="step-status-card">
            <span class="status-pill" :class="{ failed: reviewStepStatus === 'failed' }">评论分析</span>
            <span>{{ stepStatusText(reviewStepStatus) }}</span>
            <button v-if="reviewStepStatus === 'failed'" type="button" class="secondary small" @click="retryStep('review')">重试</button>
          </div>
          <label>
            竞品 ASIN（可选，逗号或换行分隔）
            <textarea v-model="competitorAsins" rows="3" placeholder="B0AAAAAAA\nB0BBBBBBB" />
            <small class="muted">不填写也可以直接分析，填写后会提升竞品对比准确度。</small>
          </label>
          <label>
            评论 CSV / TXT / XLSX（请上传竞品评论文件）
            <input class="file-input" type="file" accept=".csv,.txt,.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" @change="onReviewFileChange" />
          </label>
          <div class="actions-left">
            <button class="secondary" type="button" :disabled="!canRunReview || loading" @click="runReviewAnalysis">开始分析</button>
            <span v-if="requestStage" class="inline-status"><span class="spinner"></span>{{ currentStageLabel }}</span>
          </div>
          <p class="muted">评论分析完成后，Rufus 将自动可用，并带入评论结果。</p>
          <p v-if="reviewStepStatus === 'failed'" class="err">{{ getStepError('review') }}</p>
          <details v-if="reviewAnalysis" open class="analysis-collapsible">
            <summary>
              <span>评论分析结果</span>
              <span class="badge">review-analysis</span>
            </summary>
            <div class="analysis-expanded">
              <div class="analysis-card soft-card">
                <h3>TOP 好评点</h3>
                <ol>
                  <li v-for="item in positiveTop" :key="String(item.point || item.word || item.rank)">
                    <strong>{{ item.point || item.word || '—' }}</strong>
                    <span class="meta">{{ (item.mention_count ?? item.count) ? `×${item.mention_count ?? item.count}` : '' }}</span>
                    <p v-if="item.point_en" class="en-hint">{{ item.point_en }}</p>
                    <p v-if="item.representative_quote" class="quote">「{{ item.representative_quote }}」</p>
                  </li>
                </ol>
                <h4>评论样本关键词</h4>
                <div class="chips"><span v-for="word in reviewKeywords" :key="word">{{ word }}</span></div>
              </div>
              <div class="analysis-card soft-card">
                <h3>TOP 差评点</h3>
                <ol>
                  <li v-for="item in negativeTop" :key="String(item.point || item.word || item.rank)">
                    <strong>{{ item.point || item.word || '—' }}</strong>
                    <span class="meta">{{ (item.mention_count ?? item.count) ? `×${item.mention_count ?? item.count}` : '' }}</span>
                    <p v-if="item.point_en" class="en-hint">{{ item.point_en }}</p>
                    <p v-if="item.representative_quote" class="quote">「{{ item.representative_quote }}」</p>
                  </li>
                </ol>
              </div>
              <div class="analysis-card soft-card">
                <h3>用户画像</h3>
                <ul>
                  <li v-for="item in userPersonas" :key="String(item.profile || item.evidence)">{{ item.profile || '—' }}</li>
                </ul>
              </div>
              <div class="analysis-card soft-card">
                <h3>场景排名</h3>
                <ul>
                  <li v-for="item in usageScenes" :key="String(item.scene || item.frequency)">{{ item.scene || '—' }}</li>
                </ul>
              </div>
            </div>
          </details>
        </template>

        <template v-else-if="activePanel === 'rufus'">
          <div class="step-status-card">
            <span class="status-pill" :class="{ failed: rufusStepStatus === 'failed' }">Rufus 分析</span>
            <span>{{ stepStatusText(rufusStepStatus) }}</span>
            <button v-if="rufusStepStatus === 'failed'" type="button" class="secondary small" @click="retryStep('rufus')">重试</button>
          </div>
          <div v-if="rufusStepStatus === 'failed'" class="err">{{ getStepError('rufus') }}</div>
          <div class="manual-questions">
            <h4>自定义问题（可选）</h4>
            <p class="muted">输入你在亚马逊页面看到的 Rufus 问题，AI 会整合到分析结果中</p>
            <div v-for="(q, i) in manualQuestions" :key="i" class="question-row">
              <input v-model="manualQuestions[i]" :placeholder="'问题 ' + (i + 1)" />
              <button type="button" class="question-remove" @click="removeQuestion(i)">✕</button>
            </div>
            <button type="button" class="secondary small" @click="addQuestion">+ 添加问题</button>
          </div>
          <div class="analysis-actions">
            <button class="secondary" type="button" :disabled="!canRunRufus || loading" @click="runRufusAnalysis">运行 Rufus 分析</button>
            <span v-if="requestStage" class="inline-status"><span class="spinner"></span>{{ currentStageLabel }}</span>
          </div>
          <p class="muted">Rufus 完成后，关键词筛选将自动可用，并带入评论与产品信息。</p>
          <div class="analysis-grid">
            <details class="analysis-card" v-if="rufusAnalysis" open>
              <summary class="analysis-head summary-head">
                <h3>Rufus 洞察</h3>
                <span class="badge">rufus-analysis</span>
              </summary>
              <div class="rufus-qa-toolbar">
                <div class="qa-stats">
                  <span class="stat-pill">共 {{ rufusQaCount }} 组</span>
                  <span class="stat-pill">当前显示 {{ visibleRufusQaList.length }} 组</span>
                </div>
                <div class="qa-filters">
                  <button type="button" class="filter-chip" :class="{ active: rufusQaSourceFilter === 'all' }" @click="rufusQaSourceFilter = 'all'; rufusQaExpanded = false">全部</button>
                  <button type="button" class="filter-chip" :class="{ active: rufusQaSourceFilter === 'manual_input' }" @click="rufusQaSourceFilter = 'manual_input'; rufusQaExpanded = false">手动输入</button>
                  <button type="button" class="filter-chip" :class="{ active: rufusQaSourceFilter === 'ai_simulated' }" @click="rufusQaSourceFilter = 'ai_simulated'; rufusQaExpanded = false">AI 模拟</button>
                </div>
              </div>
              <div class="qa-preview-note">
                <span>默认先展示前 5 组，避免列表过长；你可以点击“展开全部”查看完整内容。</span>
                <button v-if="rufusQaHasMore && !rufusQaExpanded" type="button" class="secondary small" @click="rufusQaExpanded = true">展开全部（{{ filteredRufusQaList.length }}）</button>
                <button v-else-if="rufusQaExpanded && rufusQaHasMore" type="button" class="secondary small" @click="rufusQaExpanded = false">收起</button>
              </div>
              <div class="qa-scroll-grid">
                <div class="qa-list-panel">
                  <div v-for="(item, i) in visibleRufusQaList" :key="i" class="qa-item">
                    <div class="qa-q">
                      <strong>Q{{ i + 1 }}:</strong>
                      <span>{{ item.question_cn || item.question || '—' }}</span>
                      <small v-if="item.question && item.question_cn" class="qa-en">({{ item.question }})</small>
                    </div>
                    <div class="qa-a">
                      <strong>A:</strong>
                      <span>{{ item.answer_cn || item.answer || '—' }}</span>
                      <small v-if="item.answer && item.answer_cn" class="qa-en">({{ item.answer }})</small>
                    </div>
                    <div class="qa-meta">
                      <span class="badge">{{ item.insight_type || '' }}</span>
                      <span class="badge-secondary">{{ item.source || '' }}</span>
                    </div>
                  </div>
                </div>
                <div class="qa-side-panel">
                  <div class="analysis-card soft-card sticky-side">
                    <h4>卖点排名</h4>
                    <ol>
                      <li v-for="item in rufusRankings" :key="String(item.feature_en || item.rank)">{{ item.feature_cn || item.feature_en || '—' }}</li>
                    </ol>
                  </div>
                  <div class="analysis-card soft-card sticky-side">
                    <h4>被忽略场景</h4>
                    <ul>
                      <li v-for="item in rufusAnalysis.overlooked_scenes" :key="String(item.scene || item.frequency)">{{ item.scene || '—' }}</li>
                    </ul>
                  </div>
                </div>
              </div>
            </details>
          </div>
        </template>

        <template v-else-if="activePanel === 'keywords'">
          <div class="step-status-card">
            <span class="status-pill" :class="{ failed: keywordStepStatus === 'failed' }">关键词筛选</span>
            <span>{{ stepStatusText(keywordStepStatus) }}</span>
            <button v-if="keywordStepStatus === 'failed'" type="button" class="secondary small" @click="retryStep('keywords')">重试</button>
          </div>
          <div v-if="keywordStepStatus === 'failed'" class="err">{{ getStepError('keywords') }}</div>
          <label>
            关键词 CSV / TXT / XLSX
            <input type="file" accept=".csv,.txt,.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" @change="onKeywordFileChange" />
          </label>
          <div class="analysis-columns small-grid">
            <div class="analysis-card soft-card">
              <h4>原始数量</h4>
              <p>{{ keywordRawCount || displayKeywords.length }}</p>
            </div>
            <div class="analysis-card soft-card">
              <h4>去重后数量</h4>
              <p>{{ keywordUniqueCount || displayKeywords.length }}</p>
            </div>
          </div>
          <div class="actions-left">
            <button class="secondary" type="button" :disabled="!canRunKeywords || loading" @click="runKeywordAnalysis">运行关键词筛选</button>
            <span v-if="requestStage" class="inline-status"><span class="spinner"></span>{{ currentStageLabel }}</span>
          </div>
          <p class="muted">关键词筛选完成后，Listing 将自动可用，并带入埋词策略。</p>
          <details v-if="keywordAnalysis" open class="analysis-collapsible">
            <summary>
              <span>关键词筛选结果</span>
              <span class="badge">{{ keywordAnalysis.summary.total }} / {{ keywordAnalysis.summary.kept }}</span>
            </summary>
            <div class="analysis-expanded">
              <div class="analysis-card soft-card">
                <h3>流量词 traffic</h3>
                <ol>
                  <li v-for="item in trafficKeywords" :key="item.keyword">
                    {{ item.keyword }} <span v-if="item.aba_rank">ABA {{ item.aba_rank }}</span>
                  </li>
                </ol>
              </div>
              <div class="analysis-card soft-card">
                <h3>属性词</h3>
                <p><strong>材质</strong></p>
                <ul><li v-for="item in attributeMaterialKeywords" :key="item.keyword">{{ item.keyword }}</li></ul>
                <p><strong>尺寸</strong></p>
                <ul><li v-for="item in attributeSizeKeywords" :key="item.keyword">{{ item.keyword }}</li></ul>
                <p><strong>场景</strong></p>
                <ul><li v-for="item in attributeSceneKeywords" :key="item.keyword">{{ item.keyword }}</li></ul>
                <p><strong>人群</strong></p>
                <ul><li v-for="item in attributeAudienceKeywords" :key="item.keyword">{{ item.keyword }}</li></ul>
                <p><strong>功能</strong></p>
                <ul><li v-for="item in attributeFunctionKeywords" :key="item.keyword">{{ item.keyword }}</li></ul>
              </div>
              <div class="analysis-card soft-card">
                <h3>待验证 / 剔除</h3>
                <p><strong>待验证</strong></p>
                <ul><li v-for="item in unsureKeywords" :key="item.keyword">{{ item.keyword }}</li></ul>
                <p><strong>剔除词</strong></p>
                <ul><li v-for="item in removedKeywords" :key="item.keyword">{{ item.keyword }} - {{ item.reason }}</li></ul>
              </div>
              <div class="analysis-card soft-card">
                <h3>核心词选择</h3>
                <div class="chips">
                  <span v-for="item in keywordCoreTop" :key="item.keyword">{{ item.keyword }}<em v-if="item.aba_rank"> ABA {{ item.aba_rank }}</em></span>
                </div>
              </div>
              <div class="analysis-card soft-card">
                <h3>埋词策略</h3>
                <div class="strategy-block">
                  <h4>标题前部 / 五点前两条 / 主图文案</h4>
                  <div class="chips"><span v-for="item in placementStrategy.title_front" :key="item">{{ item }}</span></div>
                  <div class="chips"><span v-for="item in placementStrategy.bullet_top2" :key="item">{{ item }}</span></div>
                  <h4>五点中后部 / 产品描述</h4>
                  <div class="chips"><span v-for="item in placementStrategy.bullet_mid_bottom" :key="item">{{ item }}</span></div>
                  <div class="chips"><span v-for="item in placementStrategy.description" :key="item">{{ item }}</span></div>
                  <h4>Search Terms / QA</h4>
                  <div class="chips"><span v-for="item in placementStrategy.search_terms" :key="item">{{ item }}</span></div>
                  <div class="chips"><span v-for="item in placementStrategy.qa" :key="item">{{ item }}</span></div>
                </div>
              </div>
            </div>
          </details>
        </template>

        <template v-else>
          <div class="step-status-card">
            <span class="status-pill" :class="{ failed: listingStepStatus === 'failed' }">Listing 生成</span>
            <span>{{ stepStatusText(listingStepStatus) }}</span>
            <button v-if="listingStepStatus === 'failed'" type="button" class="secondary small" @click="retryStep('listing')">重试</button>
          </div>
          <div v-if="listingStepStatus === 'failed'" class="err">{{ getStepError('listing') }}</div>
          <div class="analysis-actions">
            <button class="primary" type="button" :disabled="!canGenerate || loading" @click="submit">生成 Listing</button>
          </div>
          <p class="muted">Listing 生成会自动带入评论分析、Rufus 洞察和关键词埋词策略。</p>
          <div class="result-preview" v-if="result">
            <div class="result-toolbar">
              <h2>Listing 结果</h2>
              <div class="toolbar-actions">
                <button type="button" class="secondary small" @click="copyText(result.title, '标题')">复制标题</button>
                <button type="button" class="secondary small" @click="copyBulletPoints">复制五点</button>
                <button type="button" class="secondary small" @click="copyText(result.search_terms, '搜索词')">复制搜索词</button>
                <button type="button" class="primary small" @click="copyAllListing">一键复制全部</button>
                <button type="button" class="secondary small" @click="resetListingFlow">重新开始</button>
              </div>
            </div>
            <div class="result-layout">
              <div class="result-column left-column">
                <article class="result-card-item">
                  <p class="label">Title</p>
                  <p>{{ result.title }}</p>
                </article>
                <article class="result-card-item">
                  <p class="label">Bullet Points</p>
                  <ol>
                    <li v-for="item in result.bullet_points" :key="item">{{ item }}</li>
                  </ol>
                </article>
                <article class="result-card-item">
                  <p class="label">Description</p>
                  <p>{{ result.description }}</p>
                </article>
              </div>
              <div class="result-column right-column">
                <article class="result-card-item sticky-card">
                  <p class="label">Search Terms</p>
                  <p>{{ result.search_terms }}</p>
                  <div class="toolbar-actions compact-copy">
                    <button type="button" class="secondary small" @click="copyText(result.title, '标题')">复制标题</button>
                    <button type="button" class="secondary small" @click="copyBulletPoints">复制五点</button>
                    <button type="button" class="secondary small" @click="copyText(result.search_terms, '搜索词')">复制搜索词</button>
                    <button type="button" class="primary small" @click="copyAllListing">一键复制全部</button>
                  </div>
                  <div class="summary-box compact-summary">
                    <h3>已用关键词</h3>
                    <div class="chips"><span v-for="keyword in result.used_keywords" :key="keyword">{{ keyword }}</span></div>
                  </div>
                </article>
              </div>
            </div>
          </div>
          <div v-else class="empty-state">
            <h2>等待生成</h2>
            <p>先完成评论分析、Rufus 洞察和关键词筛选，再点击生成按钮。</p>
          </div>
        </template>

        <div class="actions">
          <button class="secondary" type="button" @click="goToPanel(lockedPanel)">切换下一步</button>
        </div>
        <p v-if="message" class="ok">{{ message }}</p>
        <p v-if="error" class="err">{{ error }}</p>
      </form>

      <aside class="card side">
        <h2>实时输入摘要</h2>
        <p class="muted">评论原始数：{{ reviewRawCount }} / 去重后：{{ reviewUniqueCount }}</p>
        <p class="muted">关键词原始数：{{ keywordRawCount }} / 去重后：{{ keywordUniqueCount }}</p>
        <div class="chips">
          <span v-for="keyword in displayKeywords.slice(0, 60)" :key="keyword">{{ keyword }}</span>
        </div>
        <div class="summary-box">
          <h3>基础信息</h3>
          <p><strong>产品名称：</strong>{{ productName || '未填写' }}</p>
          <p><strong>ASIN：</strong>{{ asin || '未填写' }}</p>
          <p><strong>品牌：</strong>{{ brand || '未填写' }}</p>
          <p><strong>类目：</strong>{{ category || '未填写' }}</p>
          <p><strong>材质：</strong>{{ material || '未填写' }}</p>
          <p><strong>尺寸：</strong>{{ dimensions || '未填写' }}</p>
          <p><strong>核心特性：</strong>{{ features.length }}</p>
          <p><strong>使用场景：</strong>{{ scenes.length }}</p>
        </div>
        <div class="summary-box" v-if="productInfoDone">
          <h3>基础信息完成</h3>
          <p><strong>状态：</strong>已可进入评论分析</p>
        </div>
        <div class="summary-box" v-if="reviewAnalysis">
          <h3>评论分析概览</h3>
          <p><strong>好评点：</strong>{{ reviewAnalysis.positive_top5[0]?.point || reviewAnalysis.positive_top5[0]?.word || '—' }}</p>
          <p><strong>差评点：</strong>{{ reviewAnalysis.negative_top5[0]?.point || reviewAnalysis.negative_top5[0]?.word || '—' }}</p>
        </div>
        <div class="summary-box" v-if="keywordAnalysis">
          <h3>关键词分类概览</h3>
          <p><strong>Traffic：</strong>{{ keywordAnalysis.classification.traffic.length }}</p>
          <p><strong>属性词：</strong>{{ keywordAnalysis.classification.attribute_function.length + keywordAnalysis.classification.attribute_material.length + keywordAnalysis.classification.attribute_scene.length + keywordAnalysis.classification.attribute_size.length + keywordAnalysis.classification.attribute_audience.length }}</p>
          <p><strong>待验证：</strong>{{ keywordAnalysis.classification.unsure.length }}</p>
          <p><strong>剔除：</strong>{{ keywordAnalysis.removed.length }}</p>
        </div>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
  color: #f8fafc;
}
.hero {
  display: flex;
  justify-content: space-between;
  gap: 1rem;
  padding: 1.5rem;
  border-radius: 1.4rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background:
    linear-gradient(135deg, rgba(15, 23, 42, 0.92), rgba(15, 23, 42, 0.72)),
    radial-gradient(circle at top right, rgba(96, 165, 250, 0.2), transparent 28%);
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.26);
}
.hero-meta {
  display: grid;
  gap: 0.35rem;
  align-content: start;
  color: rgba(255, 255, 255, 0.82);
  font-size: 0.92rem;
}
.progress-shell {
  display: grid;
  gap: 0.45rem;
  align-self: end;
  min-width: 240px;
}
.progress-bar {
  height: 8px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.18);
  overflow: hidden;
}
.progress-bar-fill {
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #60a5fa, #a78bfa);
  transition: width 0.25s ease;
}
.progress-labels {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.progress-labels span {
  font-size: 0.82rem;
  padding: 0.3rem 0.55rem;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.6);
  border: 1px solid rgba(148, 163, 184, 0.14);
  cursor: pointer;
}
.progress-labels span.current {
  border-color: rgba(96, 165, 250, 0.6);
  background: rgba(59, 130, 246, 0.18);
}
.progress-labels span.done {
  color: #dcfce7;
}
.eyebrow {
  margin: 0 0 0.35rem;
  color: #93c5fd;
  opacity: 0.92;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
h1,
h2,
h3,
h4,
p {
  margin-top: 0;
}
.stepper {
  display: flex;
  gap: 0.75rem;
  flex-wrap: wrap;
}
.stepper button {
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(15, 23, 42, 0.8);
  color: #cbd5e1;
  padding: 0.6rem 0.9rem;
  border-radius: 999px;
  cursor: pointer;
}
.stepper button.active {
  color: #fff;
  background: linear-gradient(135deg, rgba(96, 165, 250, 0.42), rgba(167, 139, 250, 0.26));
  border-color: rgba(96, 165, 250, 0.35);
}
.stepper button.completed {
  color: #dcfce7;
}
.grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(300px, 0.78fr);
  gap: 1rem;
  align-items: start;
}
.card {
  padding: 1.25rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 1.35rem;
  background: rgba(15, 23, 42, 0.84);
  box-shadow: 0 18px 55px rgba(0, 0, 0, 0.22);
}
form {
  display: grid;
  gap: 1rem;
}
label {
  display: grid;
  gap: 0.4rem;
  color: #cbd5e1;
  font-weight: 600;
}
input,
textarea {
  padding: 0.7rem 0.8rem;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 0.8rem;
  color: #f8fafc;
  background: rgba(2, 6, 23, 0.46);
  font: inherit;
}
.actions,
.actions-left,
.toolbar-actions {
  display: flex;
  gap: 0.75rem;
  justify-content: flex-end;
  flex-wrap: wrap;
}
.primary,
.secondary {
  padding: 0.8rem 1rem;
  border: 0;
  border-radius: 0.9rem;
  cursor: pointer;
}
.primary {
  color: #fff;
  background: linear-gradient(135deg, #60a5fa, #a78bfa);
}
.secondary {
  background: rgba(15, 23, 42, 0.78);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.18);
}
.small {
  padding: 0.55rem 0.8rem;
}
.action-button {
  background: rgba(96, 165, 250, 0.14);
  color: #dbeafe;
  border: 1px solid rgba(96, 165, 250, 0.22);
}
.action-button:hover {
  background: rgba(96, 165, 250, 0.22);
}
.toast {
  position: fixed;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  z-index: 9999;
  min-width: 220px;
  max-width: min(92vw, 420px);
  padding: 0.95rem 1.2rem;
  border-radius: 1rem;
  text-align: center;
  font-weight: 600;
  letter-spacing: 0.01em;
  backdrop-filter: blur(14px);
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.34);
  animation: toast-pop 0.18s ease-out;
}
.toast.success {
  background: rgba(6, 95, 70, 0.92);
  border: 1px solid rgba(52, 211, 153, 0.38);
  color: #dcfce7;
}
.toast.error {
  background: rgba(127, 29, 29, 0.94);
  border: 1px solid rgba(248, 113, 113, 0.38);
  color: #fee2e2;
}
@keyframes toast-pop {
  from {
    opacity: 0;
    transform: translate(-50%, -45%) scale(0.96);
  }
  to {
    opacity: 1;
    transform: translate(-50%, -50%) scale(1);
  }
}
.danger {
  background: rgba(127, 29, 29, 0.8);
  color: #fff;
}
.muted {
  color: #94a3b8;
}
.ok {
  color: #86efac;
}
.err {
  color: #fda4af;
}
.summary-box,
.result-card-item,
.analysis-card,
.empty-state,
.manual-questions {
  border: 1px solid rgba(148, 163, 184, 0.14);
  border-radius: 1rem;
  background: rgba(2, 6, 23, 0.38);
  padding: 1rem;
}
.summary-box {
  margin-top: 0.8rem;
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
}
.chips span {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.35rem 0.6rem;
  border-radius: 999px;
  background: rgba(96, 165, 250, 0.16);
  border: 1px solid rgba(96, 165, 250, 0.18);
}
.analysis-collapsible summary,
.summary-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.8rem;
  cursor: pointer;
}
.badge {
  padding: 0.25rem 0.5rem;
  border-radius: 999px;
  background: rgba(96, 165, 250, 0.16);
  color: #bfdbfe;
  font-size: 0.8rem;
}
.analysis-expanded,
.analysis-grid,
.analysis-columns,
.result-layout {
  display: grid;
  gap: 0.85rem;
}
.analysis-columns {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.small-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.rufus-qa-toolbar {
  display: flex;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  margin-bottom: 0.9rem;
}
.qa-stats,
.qa-filters {
  display: flex;
  gap: 0.45rem;
  flex-wrap: wrap;
}
.stat-pill,
.filter-chip {
  padding: 0.35rem 0.65rem;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(15, 23, 42, 0.55);
  color: #cbd5e1;
}
.filter-chip.active {
  background: rgba(96, 165, 250, 0.2);
  border-color: rgba(96, 165, 250, 0.45);
  color: #fff;
}
.qa-preview-note {
  display: flex;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  margin-bottom: 0.8rem;
  color: #94a3b8;
  font-size: 0.9rem;
}
.qa-scroll-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(280px, 0.7fr);
  gap: 0.85rem;
  align-items: start;
}
.qa-list-panel {
  max-height: 520px;
  overflow: auto;
  padding-right: 0.25rem;
}
.qa-side-panel {
  display: grid;
  gap: 0.75rem;
  max-height: 520px;
  overflow: auto;
}
.sticky-side {
  position: static;
}
.result-layout {
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 0.8fr);
}
.result-column {
  display: grid;
  gap: 0.75rem;
}
.sticky-card {
  position: sticky;
  top: 1rem;
}
.compact-summary {
  margin-top: 0.8rem;
}
.manual-questions {
  display: grid;
  gap: 0.6rem;
}
.qa-item {
  padding: 0.75rem;
  margin-bottom: 0.5rem;
  border: 1px solid rgba(148, 163, 184, 0.15);
  border-radius: 0.6rem;
  background: rgba(15, 23, 42, 0.4);
}
.qa-q {
  margin-bottom: 0.4rem;
}
.qa-a {
  margin-bottom: 0.3rem;
}
.qa-en {
  color: #94a3b8;
  font-size: 0.85rem;
  margin-left: 0.3rem;
}
.qa-meta {
  display: flex;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.badge-secondary {
  padding: 0.15rem 0.4rem;
  border-radius: 4px;
  background: rgba(148, 163, 184, 0.15);
  color: #94a3b8;
  font-size: 0.75rem;
}
.question-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.5rem;
}
.question-remove {
  min-width: 40px;
  height: 48px;
  border-radius: 0.8rem;
  border: 1px solid rgba(239, 68, 68, 0.28);
  background: rgba(127, 29, 29, 0.85);
  color: #fff;
  cursor: pointer;
}
.file-input {
  padding: 0.9rem 1rem;
  border: 1px dashed rgba(148, 163, 184, 0.28);
  border-radius: 0.9rem;
  background: rgba(2, 6, 23, 0.32);
}
.empty-state {
  display: grid;
  place-items: center;
  min-height: 220px;
  text-align: center;
}
@media (max-width: 1100px) {
  .grid,
  .result-layout,
  .analysis-columns,
  .small-grid {
    grid-template-columns: 1fr;
  }
  .hero {
    flex-direction: column;
  }
}
</style>
