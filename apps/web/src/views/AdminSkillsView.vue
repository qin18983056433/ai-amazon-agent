<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import {
  fetchAdminSkill,
  fetchAdminSkillFile,
  fetchAdminSkills,
  type SkillDetail,
  type SkillFileContent,
  type SkillSummaryItem,
} from '../api/adminSkills'

const route = useRoute()
const skills = ref<SkillSummaryItem[]>([])
const detail = ref<SkillDetail | null>(null)
const selectedFile = ref<SkillFileContent | null>(null)
const loading = ref(true)
const fileLoading = ref(false)
const error = ref('')

const skillName = computed(() => typeof route.params.skillName === 'string' ? route.params.skillName : '')
const groupedFiles = computed(() => {
  const groups = new Map<string, SkillDetail['files']>()
  for (const file of detail.value?.files || []) {
    const list = groups.get(file.category) || []
    list.push(file)
    groups.set(file.category, list)
  }
  return Array.from(groups.entries())
})

function shortHash(value: string): string {
  return value.slice(0, 12)
}

async function loadFile(path: string) {
  if (!detail.value) return
  fileLoading.value = true
  error.value = ''
  try {
    selectedFile.value = await fetchAdminSkillFile(detail.value.name, path)
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Skill 文件读取失败'
  } finally {
    fileLoading.value = false
  }
}

async function load() {
  loading.value = true
  error.value = ''
  detail.value = null
  selectedFile.value = null
  try {
    if (skillName.value) {
      detail.value = await fetchAdminSkill(skillName.value)
      const initial = detail.value.files.find((item) => item.path === 'SKILL.md' && item.viewable)
        || detail.value.files.find((item) => item.viewable)
      if (initial) await loadFile(initial.path)
    } else {
      skills.value = await fetchAdminSkills()
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Skill 信息加载失败'
  } finally {
    loading.value = false
  }
}

watch(skillName, () => { void load() })
onMounted(() => { void load() })
</script>

<template>
  <main class="skills-shell">
    <div class="skills-container">
      <div class="skills-topline">
        <RouterLink class="back-link" to="/workspace/market-research">← 返回市场调研</RouterLink>
        <span>管理员只读视图</span>
      </div>

      <section class="skills-hero">
        <p class="eyebrow">Agent Skill Catalog</p>
        <h1>{{ detail?.display_name || '市场调研 Skills' }}</h1>
        <p>{{ detail?.description || '查看两个市场调研智能体的运行规则、职责、依赖与项目版本内容。' }}</p>
      </section>

      <p v-if="loading" class="state-card">正在读取 Skill 内容…</p>
      <p v-else-if="error" class="state-card error">{{ error }}</p>

      <section v-else-if="!detail" class="skill-overview-grid">
        <RouterLink
          v-for="skill in skills"
          :key="skill.name"
          class="skill-overview-card"
          :to="`/workspace/admin-skills/${skill.name}`"
        >
          <span>{{ skill.module_key === 'operations' ? '运营调研' : '选品调研' }}</span>
          <h2>{{ skill.display_name }}</h2>
          <code>{{ skill.name }}</code>
          <p>{{ skill.description }}</p>
          <small>{{ skill.version }} · {{ skill.file_count }} 个文件</small>
          <strong>查看内容 →</strong>
        </RouterLink>
      </section>

      <template v-else>
        <section class="skill-meta-grid">
          <article>
            <span>当前展示版本</span>
            <strong>{{ detail.version }}</strong>
            <small>SHA-256 {{ shortHash(detail.sha256) }}…</small>
          </article>
          <article>
            <span>内容来源</span>
            <strong>{{ detail.source_label }}</strong>
            <small>{{ detail.runtime_status }}</small>
          </article>
          <article>
            <span>文件数量</span>
            <strong>{{ detail.file_count }}</strong>
            <small>文本内容只读，二进制模板仅显示摘要</small>
          </article>
        </section>

        <section class="principle-card">
          <div>
            <p class="section-label">运作思路</p>
            <h2>先证据、后审核、再结论</h2>
          </div>
          <p>{{ detail.operating_principle }}</p>
          <ol>
            <li v-for="(step, index) in detail.workflow_steps" :key="step">
              <span>{{ String(index + 1).padStart(2, '0') }}</span>{{ step }}
            </li>
          </ol>
        </section>

        <section class="responsibility-grid">
          <article>
            <p class="section-label">Skill 承担功能</p>
            <ul><li v-for="item in detail.responsibilities" :key="item">{{ item }}</li></ul>
          </article>
          <article>
            <p class="section-label">MCP 与工具依赖</p>
            <div v-for="item in detail.dependencies" :key="item.name" class="dependency-row">
              <div><strong>{{ item.name }}</strong><span>{{ item.kind }}</span></div>
              <p>{{ item.role }}</p>
            </div>
          </article>
        </section>

        <section class="file-browser">
          <aside class="file-tree">
            <div v-for="([category, files]) in groupedFiles" :key="category" class="file-group">
              <h3>{{ category }}</h3>
              <button
                v-for="file in files"
                :key="file.path"
                type="button"
                :disabled="!file.viewable"
                :class="{ active: selectedFile?.path === file.path }"
                @click="file.viewable && loadFile(file.path)"
              >
                <span>{{ file.path }}</span>
                <small>{{ file.viewable ? `${Math.ceil(file.size_bytes / 1024)} KB` : '二进制' }}</small>
              </button>
            </div>
          </aside>
          <article class="file-content">
            <div v-if="selectedFile" class="file-heading">
              <div><span>{{ selectedFile.category }}</span><h2>{{ selectedFile.path }}</h2></div>
              <code>{{ shortHash(selectedFile.sha256) }}…</code>
            </div>
            <p v-if="fileLoading" class="file-state">正在读取文件…</p>
            <pre v-else-if="selectedFile"><code>{{ selectedFile.content }}</code></pre>
            <p v-else class="file-state">请选择可查看的文本文件。</p>
          </article>
        </section>
      </template>
    </div>
  </main>
</template>

<style scoped>
.skills-shell { min-height: calc(100vh - 84px); padding: 32px 20px 72px; color: #f8fafc; background: radial-gradient(circle at 12% 0%,rgba(14,116,144,.18),transparent 32%),#070b18; }
.skills-container { width: min(1440px,100%); margin: 0 auto; }
.skills-topline { display:flex; justify-content:space-between; gap:16px; margin-bottom:18px; color:#94a3b8; font-size:13px; font-weight:800; }
.back-link { color:#a5f3fc; text-decoration:none; }
.skills-hero { border:1px solid rgba(103,232,249,.16); border-radius:26px; padding:clamp(24px,4vw,42px); background:linear-gradient(135deg,rgba(8,47,73,.72),rgba(15,23,42,.82)); }
.eyebrow,.section-label { margin:0 0 9px; color:#67e8f9; font-size:12px; font-weight:900; letter-spacing:.12em; text-transform:uppercase; }
.skills-hero h1 { margin:0 0 10px; font-size:clamp(32px,5vw,58px); }
.skills-hero > p:last-child { max-width:900px; margin:0; color:#cbd5e1; line-height:1.75; }
.state-card { margin-top:18px; border:1px solid rgba(148,163,184,.16); border-radius:18px; padding:20px; color:#cbd5e1; background:rgba(15,23,42,.7); }
.state-card.error { color:#fecaca; border-color:rgba(248,113,113,.28); }
.skill-overview-grid,.skill-meta-grid,.responsibility-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:18px; margin-top:18px; }
.skill-overview-card,.skill-meta-grid article,.responsibility-grid article,.principle-card,.file-browser { border:1px solid rgba(148,163,184,.16); border-radius:22px; background:rgba(15,23,42,.72); }
.skill-overview-card { display:grid; min-height:270px; gap:12px; padding:26px; color:inherit; text-decoration:none; transition:.2s ease; }
.skill-overview-card:hover { transform:translateY(-3px); border-color:rgba(103,232,249,.45); }
.skill-overview-card > span,.skill-meta-grid span { color:#67e8f9; font-size:12px; font-weight:900; }
.skill-overview-card h2 { margin:0; font-size:28px; }
.skill-overview-card code { color:#fde68a; }
.skill-overview-card p,.skill-overview-card small,.skill-meta-grid small { margin:0; color:#94a3b8; line-height:1.65; }
.skill-overview-card strong { align-self:end; color:#a5f3fc; }
.skill-meta-grid { grid-template-columns:repeat(3,minmax(0,1fr)); }
.skill-meta-grid article { display:grid; gap:8px; padding:20px; }
.skill-meta-grid strong { line-height:1.45; }
.principle-card { margin-top:18px; padding:26px; }
.principle-card > p { color:#cbd5e1; line-height:1.75; }
.principle-card h2 { margin:0; }
.principle-card ol { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; margin:20px 0 0; padding:0; list-style:none; }
.principle-card li { display:flex; gap:12px; border:1px solid rgba(103,232,249,.12); border-radius:15px; padding:14px; color:#cbd5e1; line-height:1.55; background:rgba(2,6,23,.34); }
.principle-card li span { color:#67e8f9; font-weight:900; }
.responsibility-grid article { padding:24px; }
.responsibility-grid ul { display:grid; gap:10px; margin:16px 0 0; padding-left:20px; color:#cbd5e1; line-height:1.6; }
.dependency-row { padding:12px 0; border-bottom:1px solid rgba(148,163,184,.12); }
.dependency-row:last-child { border-bottom:0; }
.dependency-row div { display:flex; align-items:center; justify-content:space-between; gap:12px; }
.dependency-row span { border-radius:999px; padding:3px 8px; color:#a5f3fc; background:rgba(8,145,178,.14); font-size:11px; }
.dependency-row p { margin:5px 0 0; color:#94a3b8; }
.file-browser { display:grid; grid-template-columns:minmax(250px,330px) minmax(0,1fr); min-height:620px; margin-top:18px; overflow:hidden; }
.file-tree { max-height:760px; overflow:auto; padding:16px; border-right:1px solid rgba(148,163,184,.14); }
.file-group h3 { margin:14px 8px 8px; color:#94a3b8; font-size:12px; text-transform:uppercase; }
.file-group button { display:flex; width:100%; justify-content:space-between; gap:8px; border:0; border-radius:11px; padding:10px; color:#cbd5e1; background:transparent; text-align:left; cursor:pointer; }
.file-group button:hover:not(:disabled),.file-group button.active { color:#fff; background:rgba(14,116,144,.22); }
.file-group button:disabled { opacity:.48; cursor:not-allowed; }
.file-group button span { overflow-wrap:anywhere; }
.file-group button small { flex:none; color:#64748b; }
.file-content { min-width:0; padding:22px; }
.file-heading { display:flex; justify-content:space-between; gap:18px; margin-bottom:16px; }
.file-heading span { color:#67e8f9; font-size:12px; font-weight:900; }
.file-heading h2 { margin:5px 0 0; font-size:20px; overflow-wrap:anywhere; }
.file-heading code { color:#94a3b8; }
.file-content pre { max-height:670px; margin:0; overflow:auto; border-radius:14px; padding:18px; color:#dbeafe; background:#020617; line-height:1.6; white-space:pre-wrap; overflow-wrap:anywhere; }
.file-state { color:#94a3b8; }
@media (max-width:900px){.skill-meta-grid,.responsibility-grid{grid-template-columns:1fr}.principle-card ol{grid-template-columns:1fr 1fr}.file-browser{grid-template-columns:1fr}.file-tree{max-height:340px;border-right:0;border-bottom:1px solid rgba(148,163,184,.14)}}
@media (max-width:620px){.skills-shell{padding:22px 12px 56px}.skill-overview-grid,.principle-card ol{grid-template-columns:1fr}.skills-topline{align-items:flex-start}.file-content{padding:15px}.file-heading{display:grid}}
</style>
