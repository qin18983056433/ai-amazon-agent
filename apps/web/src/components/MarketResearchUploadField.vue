<script setup lang="ts">
import { ref } from 'vue'
import {
  uploadMarketResearchFile,
  type ResearchFileRole,
  type UploadedResearchFile,
} from '../api/marketResearch'

const props = defineProps<{
  modelValue: UploadedResearchFile[]
  researchType: 'operations' | 'product_selection'
  compact?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: UploadedResearchFile[]] }>()

const input = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
const error = ref('')
const roles: Array<{ value: ResearchFileRole; label: string }> = [
  { value: 'market_dataset', label: '市场/类目数据' },
  { value: 'keyword_dataset', label: '关键词数据' },
  { value: 'competitor_dataset', label: '竞品数据' },
  { value: 'product_definition', label: '产品规格/排除规则' },
]

function chooseFiles() { input.value?.click() }
function readableSize(size: number) { return size < 1024 * 1024 ? `${(size / 1024).toFixed(1)} KB` : `${(size / 1024 / 1024).toFixed(1)} MB` }

async function onFiles(event: Event) {
  const target = event.target as HTMLInputElement
  const selected = Array.from(target.files || [])
  target.value = ''
  error.value = ''
  if (!selected.length) return
  if (props.modelValue.length + selected.length > 5) { error.value = '每个任务最多上传 5 个文件'; return }
  const invalid = selected.find((file) => !/\.(xlsx|csv)$/i.test(file.name) || file.size > 20 * 1024 * 1024)
  if (invalid) { error.value = `${invalid.name} 格式不支持或超过 20MB`; return }
  uploading.value = true
  const uploaded = [...props.modelValue]
  try {
    for (const file of selected) uploaded.push(await uploadMarketResearchFile(file, 'market_dataset'))
    emit('update:modelValue', uploaded)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '文件上传失败'
  } finally {
    uploading.value = false
  }
}

function updateRole(index: number, role: ResearchFileRole) {
  const next = props.modelValue.map((item, itemIndex) => itemIndex === index ? { ...item, role } : item)
  emit('update:modelValue', next)
}
function onRoleChange(index: number, event: Event) { updateRole(index, (event.target as HTMLSelectElement).value as ResearchFileRole) }
function remove(index: number) { emit('update:modelValue', props.modelValue.filter((_, itemIndex) => itemIndex !== index)) }
</script>

<template>
  <section class="upload-field" :class="{ 'compact-upload-field': compact }">
    <div class="upload-heading">
      <div v-if="!compact"><strong>上传原始市场数据（可选）</strong><span>.xlsx / .csv · 单文件不超过 20MB · 最多 5 个</span></div>
      <button type="button" :disabled="uploading || modelValue.length >= 5" @click="chooseFiles">{{ uploading ? '正在上传…' : compact ? '＋ 添加文件' : '选择文件' }}</button>
    </div>
    <input ref="input" class="hidden-file-input" type="file" accept=".xlsx,.csv" multiple @change="onFiles" />
    <div v-if="!compact" class="upload-guidance">
      <template v-if="researchType === 'operations'">
        <b>运营调研流程：</b>上传卖家精灵原始商品数据后必须填写“数据清洗关键词”。智能体只先完成清洗并保留B列图片，等待人工审核通过后才会获取市场数据和生成最终报告。未上传文件时可直接通过参数和 MCP 调研。
      </template>
      <template v-else>
        <b>选品分析建议：</b>上传卖家精灵或西柚导出的市场商品明细，至少包含 ASIN；建议包含品牌、价格、月销量、Review 数量、评分、上架日期、Parent ASIN 和 BuyBox Seller，缺失字段由 MCP 补充。
      </template>
      <p>请上传原始导出数据，不要上传已经生成的市场调研报告。包含宏、外部链接或公式的工作簿会被拒绝。</p>
    </div>
    <div v-if="modelValue.length" class="upload-list">
      <article v-for="(item, index) in modelValue" :key="item.file_id">
        <div><strong>{{ item.original_name }}</strong><span>{{ readableSize(item.size_bytes) }} · 已通过 SHA-256 校验</span></div>
        <select v-if="!compact" :value="item.role" @change="onRoleChange(index, $event)">
          <option v-for="role in roles" :key="role.value" :value="role.value">{{ role.label }}</option>
        </select>
        <button type="button" class="remove-upload" @click="remove(index)">{{ compact ? '×' : '移除' }}</button>
      </article>
    </div>
    <p v-if="error" class="form-error">{{ error }}</p>
  </section>
</template>
