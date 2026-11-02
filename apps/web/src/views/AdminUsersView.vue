<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { createAdminUser, deleteAdminUser, fetchAdminUsers, syncAdminUserWecomIds, updateAdminUser, type AdminUserItem } from '../api/adminUsers'
import AdminUserGroupsPanel from '../components/AdminUserGroupsPanel.vue'

const MODULES = [
  ['market_competitor', '市场调研与竞对分析'], ['review_demand', '评论与需求'],
  ['offsite_product', '站外与产品改进'], ['listing_draft', 'Listing 粗稿'],
  ['keyword_promotion', '关键词库与推广计划'], ['visual', '视觉'],
  ['listing_final', 'Listing 终稿'], ['advertising', '广告'],
  ['reports', '报告'], ['logistics_automation', '后勤流程自动化'],
] as const

const router = useRouter()
const users = ref<AdminUserItem[]>([])
const loading = ref(false)
const saving = ref(false)
const syncingWecom = ref(false)
const error = ref('')
const keyword = ref('')
const modalOpen = ref(false)
const editingUser = ref<AdminUserItem | null>(null)
const formUsername = ref('')
const formEmail = ref('')
const formPassword = ref('')
const formActive = ref(true)
const formSuperuser = ref(false)
const formPermissions = ref<Record<string, boolean>>({})
const formQuota = ref('')
const formReportPerson = ref('')
const formWecomUserId = ref('')

function defaultPermissions(): Record<string, boolean> {
  return Object.fromEntries(MODULES.map(([key]) => [key, true]))
}

async function loadUsers() {
  loading.value = true
  error.value = ''
  try { users.value = await fetchAdminUsers() }
  catch (e) { error.value = e instanceof Error ? e.message : '加载用户失败' }
  finally { loading.value = false }
}

const filteredUsers = computed(() => {
  const query = keyword.value.trim().toLowerCase()
  if (!query) return users.value
  return users.value.filter(user => `${user.username} ${user.email || ''} ${user.report_person_name || ''} ${user.wecom_user_id || ''}`.toLowerCase().includes(query))
})

function openCreate() {
  editingUser.value = null
  formUsername.value = ''
  formEmail.value = ''
  formPassword.value = ''
  formActive.value = true
  formSuperuser.value = false
  formPermissions.value = defaultPermissions()
  formQuota.value = ''
  formReportPerson.value = ''
  formWecomUserId.value = ''
  modalOpen.value = true
}

function openEdit(user: AdminUserItem) {
  editingUser.value = user
  formUsername.value = user.username
  formEmail.value = user.email || ''
  formPassword.value = ''
  formActive.value = user.is_active
  formSuperuser.value = user.is_superuser
  formPermissions.value = { ...defaultPermissions(), ...user.module_permissions }
  formQuota.value = user.gpt_image_2_monthly_limit === null ? '' : String(user.gpt_image_2_monthly_limit)
  formReportPerson.value = user.report_person_name || ''
  formWecomUserId.value = user.wecom_user_id || ''
  modalOpen.value = true
}

function closeModal() { modalOpen.value = false; editingUser.value = null }

async function saveUser() {
  if (saving.value) return
  if (!editingUser.value && formPassword.value.trim().length < 6) { error.value = '新账号密码至少需要 6 个字符'; return }
  saving.value = true
  error.value = ''
  const payload = {
    username: formUsername.value.trim(), password: formPassword.value.trim() || undefined,
    email: formEmail.value.trim() || null, is_active: formActive.value,
    is_superuser: formSuperuser.value, module_permissions: formPermissions.value,
    gpt_image_2_monthly_limit: formQuota.value === '' ? null : Number(formQuota.value), report_person_name: formReportPerson.value.trim() || null,
    wecom_user_id: formWecomUserId.value.trim() || null,
  }
  try {
    if (editingUser.value) await updateAdminUser(editingUser.value.id, payload)
    else await createAdminUser({ ...payload, password: formPassword.value.trim() })
    closeModal()
    await loadUsers()
  } catch (e) { error.value = e instanceof Error ? e.message : '保存用户失败' }
  finally { saving.value = false }
}

async function deactivateUser(user: AdminUserItem) {
  if (!window.confirm(`确认停用用户「${user.username}」吗？之后可以在编辑中重新启用。`)) return
  error.value = ''
  try { await deleteAdminUser(user.id); await loadUsers() }
  catch (e) { error.value = e instanceof Error ? e.message : '停用用户失败' }
}

async function syncWecomUserIds() {
  if (syncingWecom.value) return
  syncingWecom.value = true
  error.value = ''
  try {
    const result = await syncAdminUserWecomIds()
    await loadUsers()
    const lines = [
      `企业微信可见成员：${result.member_count}`,
      `本次回填 UserID：${result.updated}`,
      `姓名重复未回填：${result.ambiguous}`,
      `未匹配到姓名：${result.unmatched}`,
    ]
    if (result.ambiguous_users.length) {
      lines.push('', '姓名重复：', ...result.ambiguous_users.slice(0, 5).map(item => `${item.username}（${item.report_person_name || '无日报人员名'}）`))
    }
    if (result.unmatched_users.length) {
      lines.push('', '未匹配：', ...result.unmatched_users.slice(0, 5).map(item => `${item.username}（${item.report_person_name || '无日报人员名'}）`))
    }
    window.alert(lines.join('\n'))
  } catch (e) {
    const message = e instanceof Error ? e.message : '企业微信成员同步失败'
    error.value = message
    window.alert(`企业微信成员同步失败：${message}`)
  } finally {
    syncingWecom.value = false
  }
}

function goBack() { window.history.length > 1 ? router.back() : void router.push('/workspace') }
function showGroupError(message: string) { error.value = message }
onMounted(loadUsers)
</script>

<template>
  <main class="admin-users-shell">
    <section class="hero">
      <div><p class="eyebrow">Admin Center</p><h1>用户与权限管理</h1><p>由管理员统一创建账号、绑定邮箱，并配置十个工作模块和 GPT Image 2 月度图片额度。</p></div>
      <button class="back-link" type="button" @click="goBack">返回</button>
    </section>
    <section class="toolbar"><input v-model="keyword" type="text" class="search-input" placeholder="搜索用户名、邮箱、日报人员或企业微信 UserID" /><button class="ghost-btn" type="button" :disabled="syncingWecom" @click="syncWecomUserIds">{{ syncingWecom ? '同步中…' : '从企微同步 UserID' }}</button><button class="primary-btn" type="button" @click="openCreate">＋ 创建新账号</button></section>
    <p v-if="error" class="state error">{{ error }}</p>
    <section v-if="loading" class="state">正在加载用户…</section>
    <section v-else class="user-grid">
      <article v-for="user in filteredUsers" :key="user.id" class="user-card" :class="{ inactive: !user.is_active }">
        <header><div><strong>{{ user.username }}</strong><span>{{ user.is_superuser ? '管理员' : user.permission_mode === 'group' ? '普通用户 · 用户组策略' : '普通用户 · 个人策略' }}</span></div><i>{{ user.is_active ? '已启用' : '已停用' }}</i></header>
        <dl><div><dt>邮箱</dt><dd>{{ user.email || '未绑定' }}</dd></div><div><dt>日报人员</dt><dd>{{ user.report_person_name || '未关联' }}</dd></div><div><dt>企业微信 UserID</dt><dd>{{ user.wecom_user_id || '未绑定' }}</dd></div><div><dt>图片额度</dt><dd v-if="user.is_superuser">不限</dd><dd v-else-if="user.gpt_image_2_monthly_limit === null">系统默认</dd><dd v-else>{{ user.gpt_image_2_monthly_limit }} 张/月</dd></div><div><dt>模块权限</dt><dd>{{ user.is_superuser ? 10 : Object.values(user.module_permissions).filter(Boolean).length }} / 10</dd></div></dl>
        <div class="permission-chips"><span v-for="[key, label] in MODULES" :key="key" :class="{ allowed: user.is_superuser || user.module_permissions[key] }">{{ label }}</span></div>
        <footer><button class="ghost-btn" type="button" @click="openEdit(user)">编辑账号与权限</button><button v-if="user.is_active" class="danger-btn" type="button" @click="deactivateUser(user)">停用</button></footer>
      </article>
      <div v-if="!filteredUsers.length" class="empty">暂无匹配用户。</div>
    </section>

    <AdminUserGroupsPanel @error="showGroupError" @changed="loadUsers" />

    <teleport to="body">
      <div v-if="modalOpen" class="modal-mask" @click.self="closeModal">
        <div class="modal-panel">
          <div class="modal-head"><div><p class="eyebrow">User Policy</p><h2>{{ editingUser ? '编辑用户' : '创建新账号' }}</h2></div><button type="button" class="ghost-btn" @click="closeModal">关闭</button></div>
          <div class="form-grid">
            <label class="field"><span>用户名</span><input v-model="formUsername" type="text" /></label>
            <label class="field"><span>邮箱（可选）</span><input v-model="formEmail" type="email" placeholder="name@example.com" /></label>
            <label class="field"><span>{{ editingUser ? '新密码（留空不修改）' : '初始密码' }}</span><input v-model="formPassword" type="password" autocomplete="new-password" /></label>
            <label class="field"><span>日报人员名称（可选）</span><input v-model="formReportPerson" type="text" placeholder="例如：王玉轩" /></label>
            <label class="field"><span>企业微信 UserID（评论分析推送）</span><input v-model="formWecomUserId" type="text" placeholder="例如：ZhangSan；多个用 | 分隔" /></label>
            <label class="field"><span>GPT Image 2 每月图片额度</span><input v-model="formQuota" type="number" min="0" max="10000" placeholder="留空使用系统默认" /></label>
          </div>
          <div class="switches"><label><input v-model="formActive" type="checkbox" />启用账号</label><label><input v-model="formSuperuser" type="checkbox" />管理员权限（自动拥有全部模块且图片不限额）</label></div>
          <section class="module-policy"><div><h3>十个模块访问权限</h3><button type="button" class="text-btn" :disabled="editingUser?.permission_mode === 'group'" @click="formPermissions = defaultPermissions()">全部允许</button></div><p v-if="editingUser?.permission_mode === 'group'" class="policy-note">该用户已由用户组策略管理，请在下方用户组区域修改权限。</p><div class="module-checks"><label v-for="[key, label] in MODULES" :key="key"><input v-model="formPermissions[key]" type="checkbox" :disabled="formSuperuser || editingUser?.permission_mode === 'group'" /><span>{{ label }}</span></label></div></section>
          <div class="modal-actions"><button type="button" class="ghost-btn" @click="closeModal">取消</button><button type="button" class="primary-btn" :disabled="saving" @click="saveUser">{{ saving ? '保存中…' : '保存账号' }}</button></div>
        </div>
      </div>
    </teleport>
  </main>
</template>

<style scoped>
.admin-users-shell{width:min(1440px,calc(100% - 32px));margin:auto;padding:32px 0 64px;color:#f8fafc}.hero{display:flex;align-items:end;justify-content:space-between;gap:1rem}.eyebrow{margin:0 0 6px;color:#93c5fd;font-size:.76rem;font-weight:900;letter-spacing:.14em;text-transform:uppercase}h1{margin:0 0 10px;font-size:clamp(2.2rem,5vw,4.3rem)}h2,h3,p{margin-top:0}.hero p{color:#cbd5e1}.toolbar{display:grid;grid-template-columns:1fr auto auto;gap:12px;margin:22px 0}.search-input,.field input{box-sizing:border-box;width:100%;min-height:46px;border:1px solid rgba(148,163,184,.18);border-radius:14px;padding:0 14px;color:#fff;background:rgba(2,6,23,.45);font:inherit}.back-link,.ghost-btn,.primary-btn,.danger-btn,.text-btn{border:1px solid rgba(148,163,184,.2);border-radius:13px;padding:.72rem 1rem;color:#fff;background:rgba(15,23,42,.86);font:inherit;font-weight:800;cursor:pointer}.primary-btn{border:0;background:linear-gradient(135deg,#3b82f6,#8b5cf6)}.ghost-btn:disabled{opacity:.5;cursor:not-allowed}.danger-btn{color:#fca5a5;background:rgba(127,29,29,.16)}.text-btn{border:0;padding:0;color:#93c5fd;background:none}.state{padding:14px;color:#cbd5e1}.error{border-radius:14px;color:#fecaca;background:rgba(127,29,29,.24)}.user-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.user-card{display:grid;gap:16px;border:1px solid rgba(148,163,184,.17);border-radius:22px;padding:18px;background:rgba(15,23,42,.82)}.user-card.inactive{opacity:.58}.user-card header,.user-card footer,.modal-head,.modal-actions,.module-policy>div:first-child{display:flex;align-items:center;justify-content:space-between;gap:12px}.user-card header div{display:grid;gap:3px}.user-card header strong{font-size:1.25rem}.user-card header span,.user-card header i{color:#94a3b8;font-size:.82rem;font-style:normal}.user-card dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:0}.user-card dl div{min-width:0;border-radius:12px;padding:10px;background:rgba(2,6,23,.32)}dt{color:#64748b;font-size:.75rem}dd{overflow:hidden;margin:4px 0 0;text-overflow:ellipsis}.permission-chips{display:flex;flex-wrap:wrap;gap:6px}.permission-chips span{border-radius:999px;padding:4px 8px;color:#64748b;background:rgba(51,65,85,.35);font-size:.72rem}.permission-chips span.allowed{color:#a7f3d0;background:rgba(5,150,105,.16)}.empty{padding:22px;color:#94a3b8}.modal-mask{position:fixed;inset:0;z-index:90;display:grid;place-items:center;padding:18px;background:rgba(2,6,23,.9);overflow:auto}.modal-panel{box-sizing:border-box;width:min(880px,100%);max-height:calc(100vh - 36px);overflow:auto;border:1px solid rgba(148,163,184,.2);border-radius:24px;padding:22px;color:#fff;background:#0f172a}.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.field{display:grid;gap:7px;color:#cbd5e1;font-weight:700}.switches{display:flex;flex-wrap:wrap;gap:18px;margin:18px 0}.switches label{display:flex;gap:8px;color:#cbd5e1}.module-policy{border:1px solid rgba(148,163,184,.14);border-radius:18px;padding:16px;background:rgba(2,6,23,.28)}.module-policy h3{margin:0}.module-checks{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:14px}.module-checks label{display:flex;gap:8px;border-radius:11px;padding:9px;background:rgba(30,41,59,.55)}.modal-actions{margin-top:18px}@media(max-width:800px){.hero,.toolbar,.modal-head,.modal-actions{align-items:stretch;grid-template-columns:1fr;flex-direction:column}.user-grid,.form-grid,.module-checks{grid-template-columns:1fr}.user-card dl{grid-template-columns:1fr}}
.policy-note{margin:10px 0 0;color:#fbbf24;font-size:.86rem}
</style>
