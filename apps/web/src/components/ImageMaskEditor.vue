<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

export type ImageEditMode = 'outpaint' | 'inpaint'

export type ImageEditExport = {
  sourceFile: File
  maskFile: File
  width: number
  height: number
  size: string
  editablePixels: number
}

const props = defineProps<{ mode: ImageEditMode }>()
const emit = defineEmits<{
  readyChange: [ready: boolean]
  sizeChange: [size: string]
}>()

const fileInput = ref<HTMLInputElement | null>(null)
const sourceCanvas = ref<HTMLCanvasElement | null>(null)
const overlayCanvas = ref<HTMLCanvasElement | null>(null)
const maskCanvas = document.createElement('canvas')
const sourceImage = ref<HTMLImageElement | null>(null)
const sourceName = ref('')
const sourceWidth = ref(0)
const sourceHeight = ref(0)
const left = ref(256)
const right = ref(256)
const top = ref(0)
const bottom = ref(0)
const brushSize = ref(80)
const brushMode = ref<'edit' | 'protect'>('edit')
const editorError = ref('')
const drawing = ref(false)
const lastPoint = ref<{ x: number; y: number } | null>(null)
const editablePixels = ref(0)
const history = ref<ImageData[]>([])
const historyIndex = ref(-1)
let sourceObjectUrl = ''

// Outpainting needs a strip inside the source image that the model may
// regenerate.  If the mask changes from protected to editable exactly at the
// old image edge, restoring the protected pixels after generation creates a
// hard seam whenever the model makes even a tiny global composition change.
const OUTPAINT_OVERLAP_MAX = 96

function outpaintOverlap(length: number, expandedSides: number) {
  if (!expandedSides || length <= 1) return 0
  const desired = Math.min(OUTPAINT_OVERLAP_MAX, Math.max(32, Math.round(length * 0.06)))
  return Math.min(desired, Math.floor((length - 1) / expandedSides))
}

function boundedPadding(value: number) {
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return 0
  return Math.min(2048, Math.max(0, Math.round(numeric)))
}

const padLeft = computed(() => boundedPadding(left.value))
const padRight = computed(() => boundedPadding(right.value))
const padTop = computed(() => boundedPadding(top.value))
const padBottom = computed(() => boundedPadding(bottom.value))
const inpaintScale = computed(() => {
  if (!sourceWidth.value || !sourceHeight.value) return 1
  return Math.max(1, Math.sqrt(655360 / (sourceWidth.value * sourceHeight.value)))
})

const canvasWidth = computed(() => {
  if (!sourceWidth.value) return 0
  if (props.mode === 'inpaint') return Math.ceil((sourceWidth.value * inpaintScale.value) / 16) * 16
  return Math.ceil((sourceWidth.value + padLeft.value + padRight.value) / 16) * 16
})

const canvasHeight = computed(() => {
  if (!sourceHeight.value) return 0
  if (props.mode === 'inpaint') return Math.ceil((sourceHeight.value * inpaintScale.value) / 16) * 16
  return Math.ceil((sourceHeight.value + padTop.value + padBottom.value) / 16) * 16
})

const actualRight = computed(() => Math.max(0, canvasWidth.value - sourceWidth.value - padLeft.value))
const actualBottom = computed(() => Math.max(0, canvasHeight.value - sourceHeight.value - padTop.value))

const dimensionError = computed(() => {
  const width = canvasWidth.value
  const height = canvasHeight.value
  if (!width || !height) return ''
  if ([left.value, right.value, top.value, bottom.value].some((value) => !Number.isFinite(Number(value)) || Number(value) < 0 || Number(value) > 2048)) {
    return '单方向扩展范围必须在 0–2048px 之间'
  }
  if (width > 3840 || height > 3840) return '画布最大边长不能超过 3840px'
  const pixels = width * height
  if (props.mode === 'outpaint' && pixels < 655360) return '扩图画布总像素不能低于 655,360，请增加扩展范围'
  if (pixels > 8294400) return '画布总像素不能超过 8,294,400'
  if (Math.max(width, height) / Math.min(width, height) > 3) return '画布长短边比例不能超过 3:1'
  if (props.mode === 'outpaint' && padLeft.value + actualRight.value + padTop.value + actualBottom.value <= 0) return '扩图至少需要增加一个方向的画布'
  return ''
})

const ready = computed(() => Boolean(
  sourceImage.value
  && !dimensionError.value
  && (props.mode === 'outpaint' || editablePixels.value > 0),
))

const editorSize = computed(() => `${canvasWidth.value}x${canvasHeight.value}`)
const canUndo = computed(() => historyIndex.value > 0)
const canRedo = computed(() => historyIndex.value >= 0 && historyIndex.value < history.value.length - 1)

watch(ready, (value) => emit('readyChange', value), { immediate: true })
watch(editorSize, (value) => emit('sizeChange', value), { immediate: true })
watch(() => props.mode, async () => {
  if (sourceImage.value) await rebuildCanvases()
})
watch([left, right, top, bottom], async () => {
  if (props.mode === 'outpaint' && sourceImage.value) await rebuildCanvases()
})

function revokeSourceUrl() {
  if (sourceObjectUrl) URL.revokeObjectURL(sourceObjectUrl)
  sourceObjectUrl = ''
}

onBeforeUnmount(revokeSourceUrl)

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('无法读取图片，请换一张 PNG、JPG 或 WEBP 图片'))
    image.src = url
  })
}

async function onSourceSelected(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  editorError.value = ''
  if (!file.type.startsWith('image/')) {
    editorError.value = '请选择图片文件'
    return
  }
  if (file.size > 50 * 1024 * 1024) {
    editorError.value = '源图不能超过 50MB'
    return
  }
  try {
    const candidateUrl = URL.createObjectURL(file)
    let image: HTMLImageElement
    try {
      image = await loadImage(candidateUrl)
      if (image.naturalWidth > 3840 || image.naturalHeight > 3840 || image.naturalWidth * image.naturalHeight > 8294400) {
        throw new Error('源图超出编辑器支持范围：最大边长 3840px、总像素不超过 8,294,400')
      }
    } catch (error) {
      URL.revokeObjectURL(candidateUrl)
      throw error
    }
    revokeSourceUrl()
    sourceObjectUrl = candidateUrl
    sourceImage.value = image
    sourceName.value = file.name
    sourceWidth.value = image.naturalWidth
    sourceHeight.value = image.naturalHeight
    await rebuildCanvases()
  } catch (error) {
    editorError.value = error instanceof Error ? error.message : '图片读取失败'
  } finally {
    input.value = ''
  }
}

function setCanvasDimensions(canvas: HTMLCanvasElement, width: number, height: number) {
  canvas.width = width
  canvas.height = height
}

async function rebuildCanvases() {
  await nextTick()
  const image = sourceImage.value
  const source = sourceCanvas.value
  const overlay = overlayCanvas.value
  const width = canvasWidth.value
  const height = canvasHeight.value
  if (!image || !source || !overlay || !width || !height) return

  setCanvasDimensions(source, width, height)
  setCanvasDimensions(overlay, width, height)
  setCanvasDimensions(maskCanvas, width, height)

  const sourceContext = source.getContext('2d')
  const maskContext = maskCanvas.getContext('2d', { willReadFrequently: true })
  if (!sourceContext || !maskContext) return

  sourceContext.clearRect(0, 0, width, height)
  const offsetX = props.mode === 'outpaint' ? padLeft.value : 0
  const offsetY = props.mode === 'outpaint' ? padTop.value : 0
  const renderedWidth = props.mode === 'inpaint' ? width : sourceWidth.value
  const renderedHeight = props.mode === 'inpaint' ? height : sourceHeight.value
  sourceContext.drawImage(image, offsetX, offsetY, renderedWidth, renderedHeight)

  maskContext.clearRect(0, 0, width, height)
  maskContext.fillStyle = 'rgba(255,255,255,1)'
  if (props.mode === 'outpaint') {
    const expandsLeft = padLeft.value > 0
    const expandsRight = actualRight.value > 0
    const expandsTop = padTop.value > 0
    const expandsBottom = actualBottom.value > 0
    const overlapX = outpaintOverlap(sourceWidth.value, Number(expandsLeft) + Number(expandsRight))
    const overlapY = outpaintOverlap(sourceHeight.value, Number(expandsTop) + Number(expandsBottom))
    const protectLeft = offsetX + (expandsLeft ? overlapX : 0)
    const protectTop = offsetY + (expandsTop ? overlapY : 0)
    const protectRight = offsetX + sourceWidth.value - (expandsRight ? overlapX : 0)
    const protectBottom = offsetY + sourceHeight.value - (expandsBottom ? overlapY : 0)
    maskContext.fillRect(
      protectLeft,
      protectTop,
      Math.max(0, protectRight - protectLeft),
      Math.max(0, protectBottom - protectTop),
    )
  } else {
    maskContext.fillRect(0, 0, width, height)
  }
  resetHistory()
  updateOverlay()
}

function snapshotMask(): ImageData | null {
  const context = maskCanvas.getContext('2d', { willReadFrequently: true })
  if (!context || !maskCanvas.width || !maskCanvas.height) return null
  return context.getImageData(0, 0, maskCanvas.width, maskCanvas.height)
}

function resetHistory() {
  const snapshot = snapshotMask()
  history.value = snapshot ? [snapshot] : []
  historyIndex.value = snapshot ? 0 : -1
}

function pushHistory() {
  const snapshot = snapshotMask()
  if (!snapshot) return
  history.value = history.value.slice(0, historyIndex.value + 1)
  history.value.push(snapshot)
  if (history.value.length > 20) history.value.shift()
  historyIndex.value = history.value.length - 1
}

function restoreHistory(index: number) {
  const snapshot = history.value[index]
  const context = maskCanvas.getContext('2d')
  if (!snapshot || !context) return
  context.putImageData(snapshot, 0, 0)
  historyIndex.value = index
  updateOverlay()
}

function undo() {
  if (canUndo.value) restoreHistory(historyIndex.value - 1)
}

function redo() {
  if (canRedo.value) restoreHistory(historyIndex.value + 1)
}

function updateOverlay() {
  const overlay = overlayCanvas.value
  const maskContext = maskCanvas.getContext('2d', { willReadFrequently: true })
  const overlayContext = overlay?.getContext('2d')
  if (!overlay || !maskContext || !overlayContext) return
  const mask = maskContext.getImageData(0, 0, maskCanvas.width, maskCanvas.height)
  const visual = overlayContext.createImageData(maskCanvas.width, maskCanvas.height)
  let count = 0
  for (let index = 0; index < mask.data.length; index += 4) {
    if (mask.data[index + 3] < 128) {
      visual.data[index] = 244
      visual.data[index + 1] = 63
      visual.data[index + 2] = 94
      visual.data[index + 3] = 92
      count += 1
    }
  }
  overlayContext.clearRect(0, 0, overlay.width, overlay.height)
  overlayContext.putImageData(visual, 0, 0)
  editablePixels.value = count
}

function pointerPosition(event: PointerEvent) {
  const canvas = overlayCanvas.value
  if (!canvas) return null
  const rect = canvas.getBoundingClientRect()
  return {
    x: (event.clientX - rect.left) * (canvas.width / rect.width),
    y: (event.clientY - rect.top) * (canvas.height / rect.height),
  }
}

function paintBetween(from: { x: number; y: number }, to: { x: number; y: number }) {
  const context = maskCanvas.getContext('2d')
  const visualContext = overlayCanvas.value?.getContext('2d')
  if (!context || !visualContext) return
  context.save()
  context.lineCap = 'round'
  context.lineJoin = 'round'
  context.lineWidth = brushSize.value
  context.globalCompositeOperation = brushMode.value === 'edit' ? 'destination-out' : 'source-over'
  context.strokeStyle = 'rgba(255,255,255,1)'
  context.beginPath()
  context.moveTo(from.x, from.y)
  context.lineTo(to.x, to.y)
  context.stroke()
  context.restore()

  // Keep pointer movement responsive on large images. The exact alpha count is
  // recomputed once at stroke end; during the stroke only the touched pixels are
  // mirrored to the visible overlay.
  visualContext.save()
  visualContext.lineCap = 'round'
  visualContext.lineJoin = 'round'
  visualContext.lineWidth = brushSize.value
  visualContext.globalCompositeOperation = brushMode.value === 'edit' ? 'source-over' : 'destination-out'
  visualContext.strokeStyle = 'rgba(244,63,94,.36)'
  visualContext.beginPath()
  visualContext.moveTo(from.x, from.y)
  visualContext.lineTo(to.x, to.y)
  visualContext.stroke()
  visualContext.restore()
}

function startDrawing(event: PointerEvent) {
  if (props.mode !== 'inpaint' || !sourceImage.value) return
  const point = pointerPosition(event)
  if (!point) return
  drawing.value = true
  lastPoint.value = point
  overlayCanvas.value?.setPointerCapture(event.pointerId)
  paintBetween(point, point)
}

function continueDrawing(event: PointerEvent) {
  if (!drawing.value || !lastPoint.value) return
  const point = pointerPosition(event)
  if (!point) return
  paintBetween(lastPoint.value, point)
  lastPoint.value = point
}

function finishDrawing(event: PointerEvent) {
  if (!drawing.value) return
  drawing.value = false
  lastPoint.value = null
  if (overlayCanvas.value?.hasPointerCapture(event.pointerId)) overlayCanvas.value.releasePointerCapture(event.pointerId)
  pushHistory()
  updateOverlay()
}

function clearLocalMask() {
  if (props.mode !== 'inpaint' || !sourceImage.value) return
  const context = maskCanvas.getContext('2d')
  if (!context) return
  context.globalCompositeOperation = 'source-over'
  context.fillStyle = 'rgba(255,255,255,1)'
  context.fillRect(0, 0, maskCanvas.width, maskCanvas.height)
  pushHistory()
  updateOverlay()
}

function canvasToFile(canvas: HTMLCanvasElement, name: string): Promise<File> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (!blob) {
        reject(new Error('画布导出失败'))
        return
      }
      resolve(new File([blob], name, { type: 'image/png' }))
    }, 'image/png')
  })
}

async function exportFiles(): Promise<ImageEditExport> {
  if (!ready.value || !sourceCanvas.value) {
    throw new Error(dimensionError.value || (props.mode === 'inpaint' ? '请先涂抹需要修改的区域' : '请先上传源图并设置扩图范围'))
  }
  const sourceFile = await canvasToFile(sourceCanvas.value, `${props.mode}-source.png`)
  const maskFile = await canvasToFile(maskCanvas, `${props.mode}-mask.png`)
  if (sourceFile.size > 50 * 1024 * 1024 || maskFile.size > 50 * 1024 * 1024) {
    throw new Error('导出的源图或 Mask 超过 50MB，请减小画布')
  }
  return {
    sourceFile,
    maskFile,
    width: sourceCanvas.value.width,
    height: sourceCanvas.value.height,
    size: editorSize.value,
    editablePixels: editablePixels.value,
  }
}

function reset() {
  revokeSourceUrl()
  sourceImage.value = null
  sourceName.value = ''
  sourceWidth.value = 0
  sourceHeight.value = 0
  history.value = []
  historyIndex.value = -1
  editablePixels.value = 0
  editorError.value = ''
  if (sourceCanvas.value) sourceCanvas.value.width = 0
  if (overlayCanvas.value) overlayCanvas.value.width = 0
  maskCanvas.width = 0
}

defineExpose({ exportFiles, reset })
</script>

<template>
  <section class="mask-editor">
    <div class="editor-heading">
      <div>
        <strong>{{ mode === 'outpaint' ? '扩图画布' : '局部修改画布' }}</strong>
        <small>{{ mode === 'outpaint' ? '红色区域将由 GPT Image 2 扩展生成' : '用画笔涂出需要修改的红色区域' }}</small>
      </div>
      <button type="button" class="editor-button" @click="fileInput?.click()">{{ sourceImage ? '更换源图' : '选择源图' }}</button>
      <input ref="fileInput" class="hidden-input" type="file" accept="image/png,image/jpeg,image/webp" @change="onSourceSelected" />
    </div>

    <div v-if="sourceImage" class="editor-meta">
      <span>{{ sourceName }}</span>
      <span>源图 {{ sourceWidth }}×{{ sourceHeight }}</span>
      <span>输出 {{ canvasWidth }}×{{ canvasHeight }}</span>
    </div>

    <div v-if="sourceImage && mode === 'outpaint'" class="padding-grid">
      <label><span>左</span><input v-model.number="left" type="number" min="0" max="2048" step="16" /></label>
      <label><span>右</span><input v-model.number="right" type="number" min="0" max="2048" step="16" /></label>
      <label><span>上</span><input v-model.number="top" type="number" min="0" max="2048" step="16" /></label>
      <label><span>下</span><input v-model.number="bottom" type="number" min="0" max="2048" step="16" /></label>
      <small>最终右侧 {{ actualRight }}px、下侧 {{ actualBottom }}px；画布自动补齐为 16 的倍数，并在扩图边缘保留平滑过渡带。</small>
    </div>

    <div v-if="sourceImage && mode === 'inpaint'" class="brush-toolbar">
      <button type="button" class="editor-button" :class="{ active: brushMode === 'edit' }" @click="brushMode = 'edit'">涂抹修改区</button>
      <button type="button" class="editor-button" :class="{ active: brushMode === 'protect' }" @click="brushMode = 'protect'">恢复保护区</button>
      <label><span>画笔 {{ brushSize }}px</span><input v-model.number="brushSize" type="range" min="12" max="320" step="4" /></label>
      <button type="button" class="editor-button" :disabled="!canUndo" @click="undo">撤销</button>
      <button type="button" class="editor-button" :disabled="!canRedo" @click="redo">重做</button>
      <button type="button" class="editor-button" @click="clearLocalMask">清空涂抹</button>
    </div>

    <div v-if="sourceImage" class="canvas-shell" :class="{ drawable: mode === 'inpaint' }">
      <canvas ref="sourceCanvas" />
      <canvas
        ref="overlayCanvas"
        @pointerdown="startDrawing"
        @pointermove="continueDrawing"
        @pointerup="finishDrawing"
        @pointercancel="finishDrawing"
        @pointerleave="finishDrawing"
      />
    </div>
    <div v-else class="editor-empty">上传一张源图后开始编辑。</div>

    <p v-if="dimensionError || editorError" class="editor-error">{{ editorError || dimensionError }}</p>
    <p v-else-if="sourceImage && mode === 'inpaint' && !editablePixels" class="editor-hint">请在图片上涂抹至少一个需要修改的区域。</p>
    <p v-else-if="ready" class="editor-ready">源图和 Mask 已准备好；提交时将上传为同尺寸 PNG。</p>
    <p v-if="sourceImage" class="editor-hint">Mask 是模型编辑引导，不保证生成边界像素级精确；红色区域越清晰，结果越稳定。</p>
  </section>
</template>

<style scoped>
.mask-editor{display:grid;gap:.85rem;border:1px solid rgba(96,165,250,.24);border-radius:20px;padding:1rem;background:rgba(2,6,23,.28)}
.editor-heading,.editor-meta,.brush-toolbar{display:flex;align-items:center;gap:.7rem;flex-wrap:wrap}.editor-heading{justify-content:space-between}.editor-heading>div{display:grid;gap:.25rem}.editor-heading small,.editor-meta,.editor-hint{color:#94a3b8}.hidden-input{display:none}.editor-button{border:1px solid rgba(148,163,184,.2);border-radius:999px;padding:.55rem .8rem;color:#e2e8f0;background:rgba(15,23,42,.85);font:inherit;cursor:pointer}.editor-button.active{border-color:rgba(96,165,250,.65);color:#dbeafe;background:rgba(59,130,246,.18)}.editor-button:disabled{opacity:.45;cursor:not-allowed}.padding-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.65rem}.padding-grid label,.brush-toolbar label{display:grid;gap:.35rem;color:#cbd5e1;font-size:.82rem}.padding-grid input{width:100%;box-sizing:border-box;border:1px solid rgba(148,163,184,.18);border-radius:10px;padding:.55rem;color:#f8fafc;background:rgba(2,6,23,.45)}.padding-grid small{grid-column:1/-1;color:#94a3b8}.brush-toolbar label{min-width:180px;flex:1}.canvas-shell{position:relative;overflow:hidden;border:1px solid rgba(148,163,184,.2);border-radius:16px;background:repeating-conic-gradient(#1e293b 0 25%,#334155 0 50%) 50%/20px 20px;line-height:0}.canvas-shell canvas{display:block;width:100%;height:auto}.canvas-shell canvas+canvas{position:absolute;inset:0}.canvas-shell.drawable canvas+canvas{cursor:crosshair;touch-action:none}.editor-empty{display:grid;min-height:180px;place-items:center;border:1px dashed rgba(148,163,184,.24);border-radius:16px;color:#94a3b8}.editor-error{margin:0;color:#fca5a5}.editor-ready{margin:0;color:#86efac}.editor-hint{margin:0}@media(max-width:720px){.padding-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.editor-heading{align-items:flex-start;flex-direction:column}}
</style>
