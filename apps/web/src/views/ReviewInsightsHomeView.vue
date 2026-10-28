<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchAdminSkills, type SkillSummaryItem } from '../api/adminSkills'
import { fetchMe, hasToken } from '../api/auth'

const adminSkills = ref<SkillSummaryItem[]>([])
const skillLoadError = ref('')

function shortHash(value: string): string {
  return value.slice(0, 10)
}

onMounted(() => {
  if (!hasToken()) return
  // 异步加载，不阻塞页面渲染，页面先出来，Skill说明后台慢慢加载
  (async () => {
    try {
      const user = await fetchMe()
      if (!user.is_superuser) return
      const allSkills = await fetchAdminSkills()
      adminSkills.value = allSkills.filter(s => 
        s.name.includes('review') || 
        s.name.includes('alexa') || 
        s.name.includes('rufus') ||
        s.module_key === 'review'
      )
    } catch (err) {
      skillLoadError.value = err instanceof Error ? err.message : 'Skill 运行说明加载失败'
    }
  })()
})
</script>

<template>
  <main class="research-workspace review-workspace">
    <div class="research-container">
      <div class="research-topline">
        <RouterLink class="research-back" to="/workspace">← 返回工作台</RouterLink>
        <span class="research-badge">Review Intelligence</span>
      </div>

      <section class="research-hero hub-hero">
        <div>
          <p class="eyebrow">Review Command Center</p>
          <h1>评论分析建议</h1>
          <p>从评论中挖掘用户痛点、爽点和痒点，结合 Rufus/Alex 问答交叉验证，生成可执行的产品改进建议。</p>
        </div>
        <div class="source-stack"><span>Hermes Agent</span><span>Local Qwen</span><span>DeepSeek</span></div>
      </section>

      <section v-if="adminSkills.length || skillLoadError" class="admin-agent-map">
        <div class="agent-map-heading">
          <div>
            <p class="eyebrow">Administrator · Agent Transparency</p>
            <h2>评论分析智能体如何工作</h2>
            <p>以下内容仅管理员可见，用于说明评论分析工作流调用的 Skill、执行边界和数据依赖。</p>
          </div>
          <RouterLink v-if="adminSkills.length" to="/workspace/admin-skills">查看全部 Skill 文件 →</RouterLink>
        </div>
        <p v-if="skillLoadError" class="skill-load-error">{{ skillLoadError }}</p>
        <div v-else class="agent-map-grid">
          <article v-for="skill in adminSkills" :key="skill.name" class="agent-map-card">
            <div class="skill-title-row">
              <div><span>Skill</span><h3>{{ skill.name }}</h3></div>
              <small>{{ skill.version }}</small>
            </div>
            <p class="principle">{{ skill.operating_principle }}</p>
            <ol>
              <li v-for="(step, index) in skill.workflow_steps" :key="step"><b>{{ index + 1 }}</b><span>{{ step }}</span></li>
            </ol>
            <div class="skill-responsibilities">
              <strong>Skill 承担</strong>
              <span v-for="item in skill.responsibilities" :key="item">{{ item }}</span>
            </div>
            <div class="dependency-chips">
              <span v-for="item in skill.dependencies" :key="item.name" :title="item.role">{{ item.kind }} · {{ item.name }}</span>
            </div>
            <footer>
              <small>SHA-256 {{ shortHash(skill.sha256) }}… · {{ skill.file_count }} 个文件</small>
              <RouterLink :to="`/workspace/admin-skills/${skill.name}`">打开 Skill 内容 →</RouterLink>
            </footer>
          </article>
        </div>
        <p v-if="adminSkills.length" class="runtime-note">{{ adminSkills[0].source_label }}。{{ adminSkills[0].runtime_status }}。</p>
      </section>

      <section class="module-grid">
        <RouterLink class="module-choice operations" to="/workspace/review-insights/operations">
          <span class="choice-index">01</span>
          <div>
            <p>Review Analysis</p>
            <h2>评论分析操作</h2>
            <span>上传评论或输入 ASIN，运行标签归一、产品竞品对比，生成痛点/爽点/痒点洞察报告。</span>
          </div>
          <strong>进入工作区 →</strong>
        </RouterLink>
        <RouterLink class="module-choice history" to="/workspace/review-insights/history">
          <span class="choice-index">02</span>
          <div>
            <p>History</p>
            <h2>历史分析记录</h2>
            <span>查看以往的评论分析任务，随时调取报告与证据，也可以删除不再需要的记录。</span>
          </div>
          <strong>查看记录 →</strong>
        </RouterLink>
      </section>

      <aside class="scope-note">
        <strong>数据口径</strong>
        <p>评论数据来自 SellerSprite MCP；问答数据来自 Amazon Rufus/Alexa（Hermes 浏览器自动采集）。本地 Qwen 用于标签分类和翻译，DeepSeek 用于复杂推理。</p>
      </aside>
    </div>
  </main>
</template>

<style scoped>
@import '../styles/market-research.css';
.review-workspace {
  --page-accent: #10b981;
  --page-accent-rgb: 16, 185, 129;
}
.hub-hero { min-height: 250px; }
.admin-agent-map { margin-top:18px; border:1px solid rgba(250,204,21,.2); border-radius:24px; padding:24px; background:linear-gradient(135deg,rgba(120,53,15,.18),rgba(15,23,42,.76)); }
.agent-map-heading { display:flex; align-items:flex-end; justify-content:space-between; gap:20px; }
.agent-map-heading h2 { margin:0 0 8px; font-size:clamp(24px,3vw,36px); }
.agent-map-heading p:last-child { margin:0; color:#94a3b8; line-height:1.65; }
.agent-map-heading > a { flex:none; color:#fde68a; font-weight:850; text-decoration:none; }
.agent-map-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; margin-top:20px; }
.agent-map-card { display:grid; gap:16px; border:1px solid rgba(148,163,184,.16); border-radius:19px; padding:20px; background:rgba(2,6,23,.42); }
.skill-title-row { display:flex; justify-content:space-between; gap:14px; }
.skill-title-row span { color:#facc15; font-size:11px; font-weight:900; letter-spacing:.08em; }
.skill-title-row h3 { margin:5px 0 0; color:#f8fafc; font-size:17px; overflow-wrap:anywhere; }
.skill-title-row small { align-self:flex-start; border-radius:999px; padding:5px 9px; color:#a5f3fc; background:rgba(8,145,178,.14); }
.agent-map-card .principle { margin:0; color:#cbd5e1; line-height:1.7; }
.agent-map-card ol { display:grid; gap:8px; margin:0; padding:0; list-style:none; }
.agent-map-card li { display:flex; align-items:flex-start; gap:10px; color:#94a3b8; line-height:1.5; }
.agent-map-card li b { display:grid; flex:0 0 24px; height:24px; place-items:center; border-radius:50%; color:#67e8f9; background:rgba(8,145,178,.17); font-size:11px; }
.skill-responsibilities { display:flex; flex-wrap:wrap; gap:7px; }
.skill-responsibilities strong { width:100%; color:#f8fafc; font-size:12px; }
.skill-responsibilities span,.dependency-chips span { border:1px solid rgba(148,163,184,.14); border-radius:999px; padding:6px 9px; color:#cbd5e1; background:rgba(15,23,42,.6); font-size:11px; }
.dependency-chips { display:flex; flex-wrap:wrap; gap:7px; }
.dependency-chips span { color:#ddd6fe; border-color:rgba(167,139,250,.18); }
.agent-map-card footer { display:flex; align-items:center; justify-content:space-between; gap:12px; padding-top:13px; border-top:1px solid rgba(148,163,184,.12); }
.agent-map-card footer small { color:#64748b; }
.agent-map-card footer a { color:#a5f3fc; font-weight:850; text-decoration:none; }
.runtime-note { margin:14px 0 0; color:#94a3b8; font-size:12px; line-height:1.6; }
.skill-load-error { margin:18px 0 0; color:#fecaca; }
.module-grid { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 18px; margin-top: 18px; }
.module-choice { position: relative; display: grid; min-height: 270px; gap: 24px; padding: 28px; color: inherit; text-decoration: none; transition: transform .22s ease, border-color .22s ease; }
.module-choice:hover { transform: translateY(-4px); border-color: rgba(34,211,238,.5); }
.choice-index { color: #64748b; font-size: 13px; font-weight: 900; letter-spacing: .12em; }
.module-choice p { margin: 0 0 9px; color: #67e8f9; font-size: 12px; font-weight: 900; letter-spacing: .1em; text-transform: uppercase; }
.module-choice h2 { margin: 0 0 12px; font-size: clamp(24px,3vw,34px); }
.module-choice div > span { color: #94a3b8; line-height: 1.7; }
.module-choice > strong { align-self: end; color: #a5f3fc; }
.operations { background: linear-gradient(180deg,rgba(6,95,70,.62),rgba(15,23,42,.67)); }
.history { background: linear-gradient(180deg,rgba(30,64,175,.5),rgba(15,23,42,.67)); }
.scope-note { margin-top: 18px; border: 1px solid rgba(148,163,184,.14); border-radius: 18px; padding: 16px 18px; color: #cbd5e1; background: rgba(2,6,23,.28); }
.scope-note p { margin: 6px 0 0; color: #94a3b8; line-height: 1.7; }
@media (max-width:900px){.agent-map-grid{grid-template-columns:1fr}.agent-map-heading{align-items:flex-start;flex-direction:column}.agent-map-card footer{align-items:flex-start;flex-direction:column}}
@media (max-width:760px){.admin-agent-map{padding:18px}.module-grid{grid-template-columns:1fr}.module-choice{min-height:230px;padding:22px}}
</style>
