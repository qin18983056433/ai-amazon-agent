<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import MarketResearchJobPanel from '../components/MarketResearchJobPanel.vue'
import MarketResearchUploadField from '../components/MarketResearchUploadField.vue'
import { createProductSelectionResearch, getMarketResearchJob, listMarketResearchJobs, type MarketResearchJob, type UploadedResearchFile } from '../api/marketResearch'

const form = reactive({ productName: '', marketplace: 'US', asin: '', category: '', keyword: '', competitors: '', newProductDays: 180 })
const currentJob = ref<MarketResearchJob | null>(null)
const uploadedFiles = ref<UploadedResearchFile[]>([])
const history = ref<MarketResearchJob[]>([])
const submitting = ref(false)
const error = ref('')
let pollTimer: ReturnType<typeof setInterval> | null = null
const finalStatuses = new Set(['completed', 'partial', 'needs_input', 'failed'])
function splitValues(value: string) { return value.split(/[\n,，;；]+/).map(item=>item.trim()).filter(Boolean) }
function stopPolling(){ if(pollTimer) clearInterval(pollTimer); pollTimer=null }
async function refreshJob(){ if(!currentJob.value)return; try{currentJob.value=await getMarketResearchJob(currentJob.value.id);if(finalStatuses.has(currentJob.value.status)){stopPolling();await loadHistory()}}catch(err){error.value=err instanceof Error?err.message:'任务状态获取失败'} }
function startPolling(){stopPolling();pollTimer=setInterval(()=>void refreshJob(),5000)}
async function submit(){
  if(!form.productName.trim()){error.value='请输入产品名称';return}
  if(!form.asin.trim()&&!form.category.trim()&&!form.keyword.trim()&&!uploadedFiles.value.length){error.value='ASIN、类目、关键词或上传文件至少提供一项';return}
  submitting.value=true;error.value=''
  try{currentJob.value=await createProductSelectionResearch({product_name:form.productName.trim(),marketplace:form.marketplace,asin:form.asin.trim().toUpperCase()||undefined,category:form.category.trim()||undefined,keyword:form.keyword.trim()||undefined,competitor_asins:splitValues(form.competitors).map(item=>item.toUpperCase()),new_product_days:form.newProductDays,input_mode:uploadedFiles.value.length?'hybrid':'mcp_only',input_files:uploadedFiles.value.map(({file_id,role})=>({file_id,role}))});startPolling();await loadHistory()}
  catch(err){error.value=err instanceof Error?err.message:'任务创建失败'}finally{submitting.value=false}
}
async function loadHistory(){try{history.value=await listMarketResearchJobs('product_selection')}catch{/* 主表单仍可使用 */}}
function openHistory(job:MarketResearchJob){currentJob.value=job;error.value='';if(!finalStatuses.has(job.status))startPolling();else stopPolling();window.scrollTo({top:0,behavior:'smooth'})}
onMounted(()=>void loadHistory());onUnmounted(stopPolling)
</script>

<template>
  <main class="research-workspace selection-workspace">
    <div class="research-container">
      <div class="research-topline"><RouterLink class="research-back" to="/workspace/market-research">← 市场调研</RouterLink><span class="research-badge">Product Selection</span></div>
      <section class="research-hero"><div><p class="eyebrow">Market Access Analysis</p><h1>市场调研－选品</h1><p>分析品牌、价格、Review、评分和新品表现，形成带条件的进入、谨慎进入或避免进入结论。</p></div><div class="source-stack"><span>Market Analysis</span><span>新品定义可配置</span><span>证据审计</span></div></section>
      <div class="research-layout">
        <div>
          <section class="form-panel">
            <div class="panel-title"><h2>创建选品分析</h2><p>支持 ASIN、类目、关键词和原始市场数据文件；上传数据会优先使用，缺失字段再由 MCP 补充。</p></div>
            <form @submit.prevent="submit"><div class="field-grid">
              <div class="field full"><label>产品名称 *</label><input v-model="form.productName" placeholder="例如：庭院固定钉" /></div>
              <div class="field"><label>目标站点 *</label><select v-model="form.marketplace"><option v-for="code in ['US','JP','UK','DE','FR','IT','ES','CA']" :key="code" :value="code">{{ code }}</option></select></div>
              <div class="field"><label>新品周期</label><select v-model.number="form.newProductDays"><option :value="90">90 天</option><option :value="180">180 天</option><option :value="365">365 天</option></select></div>
              <div class="field"><label>ASIN</label><input v-model="form.asin" maxlength="10" placeholder="10 位 ASIN" /></div>
              <div class="field"><label>类目</label><input v-model="form.category" placeholder="类目名称或 ID" /></div>
              <div class="field full"><label>关键词</label><input v-model="form.keyword" placeholder="用于建立市场样本的核心关键词" /></div>
              <div class="field full"><label>竞品 ASIN（可选）</label><textarea v-model="form.competitors" placeholder="每行或逗号分隔，最多 30 个"></textarea></div>
              <div class="field full"><MarketResearchUploadField v-model="uploadedFiles" research-type="product_selection" /></div>
            </div><button class="submit-button" type="submit" :disabled="submitting">{{ submitting?'正在创建…':'开始选品分析' }}</button><p v-if="error" class="form-error">{{ error }}</p></form>
          </section>
          <MarketResearchJobPanel :job="currentJob" />
        </div>
        <aside class="history-panel"><div class="panel-title"><h2>最近任务</h2><p>保留每次分析的输入、状态和结构化结果。</p></div><div class="history-list"><button v-for="job in history" :key="job.id" class="history-item" @click="openHistory(job)"><strong>{{ job.product_name }}</strong><span>{{ job.status }} · {{ new Date(job.created_at).toLocaleString('zh-CN') }}</span></button><p v-if="!history.length" class="empty-history">暂无选品分析任务</p></div></aside>
      </div>
    </div>
  </main>
</template>

<style>
@import '../styles/market-research.css';
.selection-workspace { --accent: #a78bfa; --accent-rgb: 167,139,250; }
</style>
