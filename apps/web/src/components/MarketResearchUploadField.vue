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
  uploadRole?: ResearchFileRole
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
  { value: 'reviewed_cleaned', label: '人工审核后的清洗表' },
  { value: 'reviewed_data_summary', label: '人工审核后的数据汇总' },
]

function chooseFiles() { input.value?.click() }
function readableSize(size: number) { return size < 1024 * 1024 ? `${(size / 1024).toFixed(1)} KB` : `${(size / 1024 / 1024).toFixed(1)} MB` }

async function onFiles(event: Event) {
  const target = event.target as HTMLInputElement
  const selected = Array.from(target.files || [])
  target.value = ''
  error.value = ''
  if (!selected.length) return
  const selectedRole = props.uploadRole || 'market_dataset'
  const isReviewed = selectedRole === 'reviewed_cleaned' || selectedRole === 'reviewed_data_summary'
  const maxFiles = isReviewed ? 1 : 5
  if (props.modelValue.length + selected.length > maxFiles) { error.value = isReviewed ? '请只上传一份人工审核后的 .xlsx 表格' : '每个任务最多上传 5 个文件'; return }
  const allowedPattern = isReviewed ? /\.xlsx$/i : /\.(xlsx|csv)$/i
  const invalid = selected.find((file) => !allowedPattern.test(file.name) || file.size > 20 * 1024 * 1024)
  if (invalid) { error.value = `${invalid.name} 格式不支持或超过 20MB`; return }
  uploading.value = true
  const uploaded = [...props.modelValue]
  try {
    for (const file of selected) uploaded.push(await uploadMarketResearchFile(file, selectedRole))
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
      <button type="button" :disabled="uploading || modelValue.length >= (uploadRole === 'reviewed_cleaned' || uploadRole === 'reviewed_data_summary' ? 1 : 5)" @click="chooseFiles">{{ uploading ? '正在上传…' : uploadRole === 'reviewed_data_summary' ? '＋ 上传审核后的数据汇总' : uploadRole === 'reviewed_cleaned' ? '＋ 上传审核后的清洗表' : compact ? '＋ 添加文件' : '选择文件' }}</button>
    </div>
    <input ref="input" class="hidden-file-input" type="file" :accept="uploadRole === 'reviewed_cleaned' || uploadRole === 'reviewed_data_summary' ? '.xlsx' : '.xlsx,.csv'" :multiple="uploadRole !== 'reviewed_cleaned' && uploadRole !== 'reviewed_data_summary'" @change="onFiles" />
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
        <div>
          <strong>{{ item.original_name }}</strong>
          <span>{{ readableSize(item.size_bytes) }} · 已通过 SHA-256 校验</span>
          <span v-if="item.role === 'reviewed_data_summary' && Number(item.inspection?.pending_review_cells) > 0" class="form-error">
            数据汇总仍有 {{ item.inspection.pending_review_cells }} 个待复核单元格<span v-if="item.inspection.pending_review_locations?.length">（如 {{ item.inspection.pending_review_locations.slice(0, 6).join('、') }}）</span>。可以修改待复核内容，或删除确认不相关的商品整行；保留商品全部处理完成后才能生成报告。
          </span>
          <span v-else-if="item.role === 'reviewed_data_summary'">人工审核校验通过；系统将以“数据汇总”中保留的 ASIN 作为最终报告范围。</span>
        </div>
        <select v-if="!compact" :value="item.role" @change="onRoleChange(index, $event)">
          <option v-for="role in roles" :key="role.value" :value="role.value">{{ role.label }}</option>
        </select>
        <button type="button" class="remove-upload" @click="remove(index)">{{ compact ? '×' : '移除' }}</button>
      </article>
    </div>
    <p v-if="error" class="form-error">{{ error }}</p>
  </section>
</template>
