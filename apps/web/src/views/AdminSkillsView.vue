<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import {
  fetchAdminSkill,
  fetchAdminSkillFile,
  fetchAdminSkills,
  fetchSkillDraft,
  fetchSkillDraftDiff,
  fetchSkillVersions,
  fetchSkillRuntime,
  fetchSkillReleases,
  fetchSkillRuntimeVersions,
  publishSkillDraft,
  rollbackSkill,
  syncSkillReleaseGit,
  saveSkillDraft,
  validateSkillDraft,
  type SkillDetail,
  type SkillDiff,
  type SkillDraft,
  type SkillFileContent,
  type SkillSummaryItem,
  type SkillValidationResult,
  type SkillVersionItem,
  type SkillRuntimeStatus,
  type SkillReleaseItem,
  type SkillManagerVersionItem,
} from '../api/adminSkills'

const route = useRoute()
const skills = ref<SkillSummaryItem[]>([])
const detail = ref<SkillDetail | null>(null)
const selectedFile = ref<SkillFileContent | null>(null)
const ruleLocale = ref<'original' | 'zh-CN'>('zh-CN')
const isMainRule = computed(() => selectedFile.value?.path === 'SKILL.md')
const chineseAvailable = computed(() => {
  const file = selectedFile.value
  return file?.translation?.status === 'available'
    && file.translation.source_sha256 === file.sha256 && !!file.translation.content
})
const displayedContent = computed(() => isMainRule.value && ruleLocale.value === 'zh-CN' && chineseAvailable.value
  ? selectedFile.value?.translation?.content : selectedFile.value?.content)
let fileRequest = 0
const loading = ref(true)
const fileLoading = ref(false)
const error = ref('')
const actionError = ref('')
const actionMessage = ref('')
const versions = ref<SkillVersionItem[]>([])
const selectedDraft = ref<SkillDraft | null>(null)
const selectedDiff = ref<SkillDiff | null>(null)
const validation = ref<SkillValidationResult | null>(null)
const editorOpen = ref(false)
const editorContent = ref('')
const changeNote = ref('')
const saving = ref(false)
const versionLoading = ref(false)
const publishLoading = ref(false)
const runtime = ref<SkillRuntimeStatus | null>(null)
const releases = ref<SkillReleaseItem[]>([])
const runtimeVersions = ref<SkillManagerVersionItem[]>([])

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

function formatTime(value: string): string {
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

async function loadFile(path: string) {
  if (!detail.value) return
  const request = ++fileRequest
  const name = detail.value.name
  fileLoading.value = true
  error.value = ''
  try {
    const file = await fetchAdminSkillFile(name, path)
    if (request !== fileRequest || detail.value?.name !== name) return
    selectedFile.value = file
    ruleLocale.value = 'zh-CN'
    selectedDraft.value = null
    selectedDiff.value = null
    validation.value = null
    editorOpen.value = false
    editorContent.value = selectedFile.value.content
    changeNote.value = ''
  } catch (err) {
    if (request !== fileRequest) return
    error.value = err instanceof Error ? err.message : 'Skill 文件读取失败'
  } finally {
    if (request === fileRequest) fileLoading.value = false
  }
}

function beginEdit() {
  if (!selectedFile.value?.editable) return
  ruleLocale.value = 'original'
  editorContent.value = selectedFile.value.content
  changeNote.value = ''
  actionError.value = ''
  actionMessage.value = ''
  editorOpen.value = true
}

function cancelEdit() {
  editorOpen.value = false
  editorContent.value = selectedFile.value?.content || ''
  changeNote.value = ''
}

async function refreshVersions() {
  if (!detail.value) return
  versions.value = await fetchSkillVersions(detail.value.name)
}

async function refreshReleaseState() {
  if (!detail.value) return
  const name = detail.value.name
  runtime.value = await fetchSkillRuntime(name)
  releases.value = await fetchSkillReleases(name)
  runtimeVersions.value = runtime.value.available ? await fetchSkillRuntimeVersions(name) : []
}

async function publishSelectedDraft() {
  if (!detail.value || !selectedDraft.value || !validation.value?.valid || !runtime.value?.available) return
  if (!window.confirm(`确认发布草稿 ${selectedDraft.value.version_id}？发布期间该调研模块会短暂停止接收新任务。`)) return
  publishLoading.value = true
  actionError.value = ''
  actionMessage.value = ''
  try {
    const release = await publishSkillDraft(detail.value.name, selectedDraft.value.version_id)
    actionMessage.value = `发布成功：${release.manager_release_id || release.id}。Hermes 已 reload 并通过健康检查；Git 同步进入待处理队列。`
    await Promise.all([refreshVersions(), refreshReleaseState()])
    const currentPath = selectedFile.value?.path || 'SKILL.md'
    await loadFile(currentPath)
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : 'Skill 发布失败；正式版本未改变或已自动回滚'
    await refreshReleaseState().catch(() => undefined)
  } finally {
    publishLoading.value = false
  }
}

async function rollbackRuntimeVersion(version: SkillManagerVersionItem) {
  if (!detail.value || version.active) return
  if (!window.confirm(`确认回滚到 ${version.version_id}？当前运行版本会先自动归档。`)) return
  publishLoading.value = true
  actionError.value = ''
  actionMessage.value = ''
  try {
    const release = await rollbackSkill(detail.value.name, version.version_id, `管理员回滚到 ${version.version_id}`)
    actionMessage.value = `回滚成功：当前运行版本为 ${release.manager_release_id || release.id}。`
    await refreshReleaseState()
    await loadFile(selectedFile.value?.path || 'SKILL.md')
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : 'Skill 回滚失败；系统已保留原运行版本'
    await refreshReleaseState().catch(() => undefined)
  } finally {
    publishLoading.value = false
  }
}

async function syncReleaseGit(release: SkillReleaseItem) {
  if (!detail.value || release.status !== 'completed' || release.git_status === 'pr_created') return
  publishLoading.value = true
  actionError.value = ''
  actionMessage.value = ''
  try {
    const updated = await syncSkillReleaseGit(detail.value.name, release.id)
    const pullUrl = typeof updated.result?.github_pull_url === 'string' ? updated.result.github_pull_url : ''
    actionMessage.value = pullUrl ? `GitHub PR 已创建：${pullUrl}` : 'GitHub PR 已创建。'
    await refreshReleaseState()
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : 'GitHub 同步失败；Hermes 当前运行版本不受影响'
    await refreshReleaseState().catch(() => undefined)
  } finally {
    publishLoading.value = false
  }
}

async function saveDraft() {
  if (!detail.value || !selectedFile.value) return
  actionError.value = ''
  actionMessage.value = ''
  if (editorContent.value === selectedFile.value.content) {
    actionError.value = '内容没有变化，无需保存草稿。'
    return
  }
  if (changeNote.value.trim().length < 2) {
    actionError.value = '请填写至少 2 个字符的修改说明。'
    return
  }
  saving.value = true
  try {
    const draft = await saveSkillDraft(detail.value.name, {
      file_path: selectedFile.value.path,
      content: editorContent.value,
      base_sha256: selectedFile.value.sha256,
      change_note: changeNote.value.trim(),
    })
    selectedDraft.value = draft
    selectedDiff.value = await fetchSkillDraftDiff(detail.value.name, draft.version_id)
    validation.value = await validateSkillDraft(detail.value.name, draft.version_id)
    await refreshVersions()
    editorOpen.value = false
    actionMessage.value = validation.value.valid
      ? '草稿已保存并通过离线校验；尚未发布，不会影响员工任务。'
      : '草稿已保存，但离线校验未通过；第三期发布功能将禁止发布此草稿。'
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '草稿保存失败'
  } finally {
    saving.value = false
  }
}

async function openVersion(version: SkillVersionItem) {
  if (!detail.value || version.kind !== 'draft') return
  versionLoading.value = true
  actionError.value = ''
  try {
    const [draft, diff] = await Promise.all([
      fetchSkillDraft(detail.value.name, version.version_id),
      fetchSkillDraftDiff(detail.value.name, version.version_id),
    ])
    selectedDraft.value = draft
    selectedDiff.value = diff
    validation.value = draft.validation || null
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '草稿版本读取失败'
  } finally {
    versionLoading.value = false
  }
}

async function runValidation() {
  if (!detail.value || !selectedDraft.value) return
  versionLoading.value = true
  actionError.value = ''
  try {
    validation.value = await validateSkillDraft(detail.value.name, selectedDraft.value.version_id)
    await refreshVersions()
    actionMessage.value = validation.value.valid ? '离线校验通过。' : '离线校验未通过，请根据问题修改后另存新草稿。'
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '离线校验失败'
  } finally {
    versionLoading.value = false
  }
}

async function load() {
  ++fileRequest
  loading.value = true
  error.value = ''
  detail.value = null
  selectedFile.value = null
  try {
    if (skillName.value) {
      detail.value = await fetchAdminSkill(skillName.value)
      await Promise.all([refreshVersions(), refreshReleaseState()])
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
        <span>管理员 Skill 管理 · 第三期</span>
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
          <article>
            <span>Hermes 运行状态</span>
            <strong>{{ runtime?.available ? (runtime.version_id || '已连接') : '未连接，禁止发布' }}</strong>
            <small v-if="runtime?.available">reload {{ runtime.reload_status || '未知' }} · health {{ runtime.health_status || '未知' }}</small>
            <small v-else>{{ runtime?.detail || 'Skill Manager 未配置' }}</small>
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
              <div class="file-heading-actions">
                <code>{{ shortHash(selectedFile.sha256) }}…</code>
                <div v-if="isMainRule" class="rule-language-switch" role="group" aria-label="主规则语言">
                  <button type="button" :aria-pressed="ruleLocale === 'zh-CN' && chineseAvailable" :disabled="editorOpen || fileLoading || !chineseAvailable" @click="ruleLocale = 'zh-CN'">中文</button>
                  <button type="button" :aria-pressed="ruleLocale === 'original' || !chineseAvailable" :disabled="editorOpen || fileLoading" @click="ruleLocale = 'original'">原文</button>
                </div>
                <button v-if="selectedFile.editable && !editorOpen" type="button" :disabled="fileLoading" @click="beginEdit">{{ isMainRule ? '编辑原文' : '编辑 Markdown' }}</button>
              </div>
            </div>
            <p v-if="fileLoading" class="file-state">正在读取文件…</p>
            <div v-else-if="selectedFile && editorOpen" class="skill-editor">
              <div class="safety-note"><strong>草稿模式</strong><span>保存后不会修改正式 Skill，也不会触发 Hermes reload。</span></div>
              <textarea v-model="editorContent" spellcheck="false" :aria-label="`编辑 ${selectedFile.path}`"></textarea>
              <label>修改说明<input v-model="changeNote" maxlength="240" placeholder="例如：补充数据审核失败时的处理规则"></label>
              <div class="editor-actions">
                <button type="button" class="ghost" :disabled="saving" @click="cancelEdit">取消</button>
                <button type="button" class="primary" :disabled="saving" @click="saveDraft">{{ saving ? '保存并校验中…' : '保存草稿并离线校验' }}</button>
              </div>
            </div>
            <template v-else-if="selectedFile">
              <p v-if="isMainRule" class="translation-note" role="status">
                <template v-if="!chineseAvailable">{{ selectedFile.translation?.status === 'stale' ? '原文已更新，中文版本待同步；当前显示原文。' : '当前版本暂无中文译文，显示原文。' }}</template>
                <template v-else-if="ruleLocale === 'zh-CN'">中文阅读版 · 与当前原文对应，仅供阅读；运行、编辑和发布均以原文为准。</template>
                <template v-else>原文 · Skill 实际执行规则。中文切换不修改任何文件。</template>
              </p>
              <pre :lang="isMainRule && ruleLocale === 'zh-CN' && chineseAvailable ? 'zh-CN' : undefined"><code>{{ displayedContent }}</code></pre>
            </template>
            <p v-else class="file-state">请选择可查看的文本文件。</p>
          </article>
        </section>

        <p v-if="actionError" class="action-banner error">{{ actionError }}</p>
        <p v-if="actionMessage" class="action-banner success">{{ actionMessage }}</p>

        <section class="version-workspace">
          <aside class="version-list">
            <div class="version-title"><div><p class="section-label">版本历史</p><h2>基线与草稿</h2></div><span>{{ versions.length }}</span></div>
            <p>基线永久保留。草稿通过校验后可发布；正式切换由独立 Skill Manager 原子执行。</p>
            <button
              v-for="version in versions"
              :key="version.version_id"
              type="button"
              :disabled="version.kind === 'baseline'"
              :class="{ active: selectedDraft?.version_id === version.version_id, baseline: version.kind === 'baseline' }"
              @click="openVersion(version)"
            >
              <div><strong>{{ version.kind === 'baseline' ? '初始基线' : version.change_note }}</strong><small>{{ version.version_id }}</small></div>
              <span>{{ version.kind === 'baseline' ? '不可变' : (version.validation?.valid ? '校验通过' : version.validation ? '校验失败' : '待校验') }}</span>
              <small>{{ formatTime(version.created_at) }} · {{ version.created_by }}</small>
            </button>
          </aside>
          <article class="diff-panel">
            <div class="diff-heading">
              <div><p class="section-label">Draft Review</p><h2>{{ selectedDraft ? selectedDraft.change_note : '选择一个草稿查看差异' }}</h2></div>
              <div class="diff-actions" v-if="selectedDraft">
                <button type="button" :disabled="versionLoading || publishLoading" @click="runValidation">{{ versionLoading ? '处理中…' : '重新离线校验' }}</button>
                <button class="publish" type="button" :disabled="publishLoading || !validation?.valid || !runtime?.available" @click="publishSelectedDraft">{{ publishLoading ? '发布处理中…' : '发布到 Hermes' }}</button>
              </div>
            </div>
            <div v-if="validation" :class="['validation-box', validation.valid ? 'passed' : 'failed']">
              <strong>{{ validation.valid ? '离线校验通过' : '离线校验未通过' }}</strong>
              <span>已执行 {{ validation.checks.length }} 项检查 · {{ formatTime(validation.validated_at) }}</span>
              <ul v-if="validation.issues.length"><li v-for="issue in validation.issues" :key="`${issue.code}-${issue.message}`"><b>{{ issue.severity === 'error' ? '错误' : '提醒' }}</b>{{ issue.message }}</li></ul>
            </div>
            <pre v-if="selectedDiff" class="diff-content"><code>{{ selectedDiff.unified_diff || '草稿与当前镜像没有文本差异。' }}</code></pre>
            <p v-else class="diff-empty">选择左侧草稿后查看 Diff。只有离线校验通过、任务已排空且 Skill Manager 健康时才允许发布。</p>
          </article>
        </section>

        <section class="release-workspace">
          <article>
            <div class="release-heading"><div><p class="section-label">Runtime Versions</p><h2>可回滚运行版本</h2></div><span>{{ runtimeVersions.length }}</span></div>
            <p v-if="!runtime?.available" class="diff-empty">Skill Manager 不可用，发布与回滚入口已自动关闭；员工现有任务不受影响。</p>
            <div v-else class="release-list">
              <div v-for="version in runtimeVersions" :key="version.version_id" :class="['release-row', { active: version.active }]">
                <div><strong>{{ version.version_id }}</strong><small>{{ version.change_note }} · {{ formatTime(version.created_at) }}</small><code>{{ shortHash(version.sha256) }}…</code></div>
                <button type="button" :disabled="version.active || publishLoading" @click="rollbackRuntimeVersion(version)">{{ version.active ? '当前版本' : '回滚到此版本' }}</button>
              </div>
            </div>
          </article>
          <article>
            <div class="release-heading"><div><p class="section-label">Audit Log</p><h2>发布审计</h2></div><span>{{ releases.length }}</span></div>
            <div class="release-list">
              <div v-for="release in releases" :key="release.id" class="release-row audit">
                <div><strong>{{ release.action === 'publish' ? '发布' : '回滚' }} · {{ release.status }}</strong><small>{{ release.change_note }} · {{ release.created_by }} · {{ formatTime(release.created_at) }}</small><code>{{ release.id }} · Git {{ release.git_status }}</code><a v-if="typeof release.result?.github_pull_url === 'string'" :href="release.result.github_pull_url" target="_blank" rel="noopener">查看 GitHub PR</a><em v-if="release.error_message">{{ release.error_message }}</em></div>
                <button v-if="release.status === 'completed' && release.git_status !== 'pr_created'" type="button" :disabled="publishLoading" @click="syncReleaseGit(release)">同步 GitHub PR</button>
              </div>
              <p v-if="!releases.length" class="diff-empty">尚无发布记录。</p>
            </div>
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
.skill-meta-grid { grid-template-columns:repeat(4,minmax(0,1fr)); }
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
.file-heading-actions { display:flex; align-items:center; justify-content:flex-end; flex-wrap:wrap; gap:12px; }
.rule-language-switch { display:inline-flex; gap:3px; padding:3px; border:1px solid rgba(148,163,184,.25); border-radius:12px; }
.rule-language-switch button[aria-pressed="true"] { background:#155e75; color:#fff; border-color:#22d3ee; }
.file-heading-actions button:disabled { opacity:.45; cursor:not-allowed; }
.translation-note { padding:10px 14px; border-radius:10px; background:rgba(8,145,178,.1); color:#a5dce7; font-size:13px; line-height:1.7; }
.file-heading-actions button,.diff-heading button { border:1px solid rgba(103,232,249,.28); border-radius:10px; padding:8px 11px; color:#cffafe; background:rgba(8,145,178,.16); font-weight:800; cursor:pointer; }
.file-content pre { max-height:670px; margin:0; overflow:auto; border-radius:14px; padding:18px; color:#dbeafe; background:#020617; line-height:1.6; white-space:pre-wrap; overflow-wrap:anywhere; }
.file-state { color:#94a3b8; }
.skill-editor { display:grid; gap:14px; }
.safety-note { display:flex; align-items:center; gap:10px; border:1px solid rgba(250,204,21,.22); border-radius:12px; padding:11px 13px; color:#fde68a; background:rgba(120,53,15,.15); font-size:13px; }
.safety-note span { color:#cbd5e1; }
.skill-editor textarea { width:100%; min-height:560px; resize:vertical; border:1px solid rgba(103,232,249,.22); border-radius:14px; padding:17px; color:#e0f2fe; background:#020617; font:13px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace; box-sizing:border-box; }
.skill-editor label { display:grid; gap:7px; color:#cbd5e1; font-size:13px; font-weight:800; }
.skill-editor input { border:1px solid rgba(148,163,184,.24); border-radius:11px; padding:11px 13px; color:#f8fafc; background:#0f172a; }
.editor-actions { display:flex; justify-content:flex-end; gap:10px; }
.editor-actions button { border-radius:11px; padding:10px 15px; font-weight:850; cursor:pointer; }
.editor-actions .ghost { border:1px solid rgba(148,163,184,.2); color:#cbd5e1; background:transparent; }
.editor-actions .primary { border:0; color:#042f2e; background:#67e8f9; }
.editor-actions button:disabled,.diff-heading button:disabled { opacity:.55; cursor:wait; }
.action-banner { margin:14px 0 0; border-radius:13px; padding:12px 15px; }
.action-banner.error { border:1px solid rgba(248,113,113,.3); color:#fecaca; background:rgba(127,29,29,.18); }
.action-banner.success { border:1px solid rgba(52,211,153,.3); color:#a7f3d0; background:rgba(6,78,59,.18); }
.version-workspace { display:grid; grid-template-columns:minmax(280px,390px) minmax(0,1fr); min-height:520px; margin-top:18px; overflow:hidden; border:1px solid rgba(148,163,184,.16); border-radius:22px; background:rgba(15,23,42,.72); }
.version-list { max-height:720px; overflow:auto; padding:19px; border-right:1px solid rgba(148,163,184,.14); }
.version-title,.diff-heading { display:flex; align-items:flex-start; justify-content:space-between; gap:14px; }
.version-title h2,.diff-heading h2 { margin:0; font-size:21px; }
.version-title > span { display:grid; min-width:30px; height:30px; place-items:center; border-radius:50%; color:#67e8f9; background:rgba(8,145,178,.18); font-weight:900; }
.version-list > p { color:#94a3b8; font-size:12px; line-height:1.55; }
.version-list > button { display:grid; width:100%; gap:8px; margin-top:9px; border:1px solid rgba(148,163,184,.12); border-radius:13px; padding:12px; color:#cbd5e1; background:rgba(2,6,23,.38); text-align:left; cursor:pointer; }
.version-list > button.active { border-color:rgba(103,232,249,.45); background:rgba(8,145,178,.16); }
.version-list > button.baseline { cursor:default; border-color:rgba(250,204,21,.18); }
.version-list button div { display:grid; gap:4px; }
.version-list button div small { color:#64748b; overflow-wrap:anywhere; }
.version-list button > span { justify-self:start; border-radius:999px; padding:3px 7px; color:#a5f3fc; background:rgba(8,145,178,.13); font-size:10px; font-weight:850; }
.version-list button > small { color:#64748b; }
.diff-panel { min-width:0; padding:22px; }
.diff-actions { display:flex; gap:9px; }
.diff-actions .publish { border-color:rgba(52,211,153,.38); color:#a7f3d0; background:rgba(6,78,59,.28); }
.validation-box { display:grid; gap:6px; margin-top:15px; border-radius:13px; padding:13px 15px; }
.validation-box.passed { border:1px solid rgba(52,211,153,.28); color:#a7f3d0; background:rgba(6,78,59,.18); }
.validation-box.failed { border:1px solid rgba(248,113,113,.28); color:#fecaca; background:rgba(127,29,29,.18); }
.validation-box span { color:#94a3b8; font-size:12px; }
.validation-box ul { display:grid; gap:6px; margin:6px 0 0; padding-left:20px; }
.validation-box li b { margin-right:8px; }
.diff-content { max-height:560px; margin:16px 0 0; overflow:auto; border-radius:14px; padding:18px; color:#dbeafe; background:#020617; font:13px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace; white-space:pre-wrap; overflow-wrap:anywhere; }
.diff-empty { margin-top:18px; color:#94a3b8; line-height:1.7; }
.release-workspace { display:grid; grid-template-columns:1fr 1fr; gap:18px; margin-top:18px; }
.release-workspace > article { min-width:0; border:1px solid rgba(148,163,184,.16); border-radius:22px; padding:21px; background:rgba(15,23,42,.72); }
.release-heading { display:flex; justify-content:space-between; gap:12px; }
.release-heading h2 { margin:0; font-size:21px; }
.release-heading > span { color:#67e8f9; font-weight:900; }
.release-list { display:grid; gap:10px; margin-top:16px; }
.release-row { display:flex; align-items:center; justify-content:space-between; gap:14px; border:1px solid rgba(148,163,184,.12); border-radius:13px; padding:13px; background:rgba(2,6,23,.38); }
.release-row.active { border-color:rgba(52,211,153,.35); }
.release-row > div { display:grid; min-width:0; gap:5px; }
.release-row small,.release-row code { color:#64748b; overflow-wrap:anywhere; }
.release-row em { color:#fecaca; font-style:normal; }
.release-row button { flex:none; border:1px solid rgba(103,232,249,.25); border-radius:9px; padding:8px 10px; color:#cffafe; background:rgba(8,145,178,.14); cursor:pointer; }
.release-row button:disabled { opacity:.55; cursor:default; }
@media (max-width:1100px){.skill-meta-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.release-workspace{grid-template-columns:1fr}}
@media (max-width:900px){.responsibility-grid{grid-template-columns:1fr}.principle-card ol{grid-template-columns:1fr 1fr}.file-browser,.version-workspace{grid-template-columns:1fr}.file-tree{max-height:340px;border-right:0;border-bottom:1px solid rgba(148,163,184,.14)}.version-list{max-height:380px;border-right:0;border-bottom:1px solid rgba(148,163,184,.14)}}
@media (max-width:620px){.skills-shell{padding:22px 12px 56px}.skill-overview-grid,.principle-card ol{grid-template-columns:1fr}.skills-topline{align-items:flex-start}.file-content,.diff-panel{padding:15px}.file-heading,.diff-heading{display:grid}.file-heading-actions{align-items:flex-start;flex-direction:column}.safety-note{align-items:flex-start;flex-direction:column}.skill-editor textarea{min-height:430px}}
</style>
