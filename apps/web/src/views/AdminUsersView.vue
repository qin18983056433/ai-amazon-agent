<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { deleteAdminUser, fetchAdminUsers, updateAdminUser, type AdminUserItem } from '../api/adminUsers'

const router = useRouter()
const users = ref<AdminUserItem[]>([])
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const keyword = ref('')
const editingUser = ref<AdminUserItem | null>(null)
const formUsername = ref('')
const formPassword = ref('')
const formActive = ref(true)
const formSuperuser = ref(false)

async function loadUsers() {
  loading.value = true
  error.value = ''
  try {
    users.value = await fetchAdminUsers()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载用户失败'
  } finally {
    loading.value = false
  }
}

const filteredUsers = computed(() => {
  const query = keyword.value.trim().toLowerCase()
  if (!query) return users.value
  return users.value.filter(user => user.username.toLowerCase().includes(query))
})

function openEdit(user: AdminUserItem) {
  editingUser.value = user
  formUsername.value = user.username
  formPassword.value = ''
  formActive.value = user.is_active
  formSuperuser.value = user.is_superuser
}

function closeEdit() {
  editingUser.value = null
  formUsername.value = ''
  formPassword.value = ''
}

async function saveUser() {
  if (!editingUser.value || saving.value) return
  saving.value = true
  error.value = ''
  try {
    await updateAdminUser(editingUser.value.id, {
      username: formUsername.value.trim(),
      password: formPassword.value.trim() || undefined,
      is_active: formActive.value,
      is_superuser: formSuperuser.value,
    })
    closeEdit()
    await loadUsers()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存用户失败'
  } finally {
    saving.value = false
  }
}

async function removeUser(user: AdminUserItem) {
  if (!window.confirm(`确认删除用户「${user.username}」吗？此操作不可恢复。`)) return
  error.value = ''
  try {
    await deleteAdminUser(user.id)
    if (editingUser.value?.id === user.id) {
      closeEdit()
    }
    await loadUsers()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除用户失败'
  }
}

function goBack() {
  if (window.history.length > 1) {
    router.back()
    return
  }
  void router.push('/workspace')
}

onMounted(loadUsers)
</script>

<template>
  <main class="admin-users-shell">
    <section class="hero">
      <div>
        <p class="eyebrow">Admin Center</p>
        <h1>用户管理</h1>
        <p>管理员可在这里管理用户的用户名、密码、启用状态和管理员权限。</p>
      </div>
      <button class="back-link" type="button" @click="goBack">返回</button>
    </section>

    <section class="toolbar">
      <input v-model="keyword" type="text" class="search-input" placeholder="搜索用户名" />
    </section>

    <section v-if="loading" class="state">正在加载用户…</section>
    <section v-else-if="error" class="state error">{{ error }}</section>
    <section v-else class="table-wrap">
      <table class="user-table">
        <thead>
          <tr>
            <th>ID</th>
            <th>用户名</th>
            <th>状态</th>
            <th>权限</th>
            <th>创建时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="user in filteredUsers" :key="user.id">
            <td>{{ user.id }}</td>
            <td>{{ user.username }}</td>
            <td>{{ user.is_active ? '启用' : '禁用' }}</td>
            <td>{{ user.is_superuser ? '管理员' : '普通用户' }}</td>
            <td>{{ user.created_at }}</td>
            <td class="action-cell">
              <button type="button" class="ghost-btn" @click="openEdit(user)">编辑</button>
              <button type="button" class="danger-btn" @click="removeUser(user)">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="!filteredUsers.length" class="empty">暂无用户。</div>
    </section>

    <teleport to="body">
      <div v-if="editingUser" class="modal-mask" @click.self="closeEdit">
        <div class="modal-panel">
          <div class="modal-head">
            <h2>编辑用户</h2>
            <button type="button" class="ghost-btn" @click="closeEdit">关闭</button>
          </div>
          <label class="field">
            <span>用户名</span>
            <input v-model="formUsername" type="text" />
          </label>
          <label class="field">
            <span>新密码（可选）</span>
            <input v-model="formPassword" type="password" placeholder="不填写则不修改" />
          </label>
          <label class="check-row">
            <input v-model="formActive" type="checkbox" />
            <span>启用账号</span>
          </label>
          <label class="check-row">
            <input v-model="formSuperuser" type="checkbox" />
            <span>管理员权限</span>
          </label>
          <div class="modal-actions">
            <button type="button" class="ghost-btn" @click="closeEdit">取消</button>
            <button type="button" class="primary-btn" :disabled="saving" @click="saveUser">{{ saving ? '保存中…' : '保存' }}</button>
          </div>
        </div>
      </div>
    </teleport>
  </main>
</template>

<style scoped>
.admin-users-shell { width:min(1440px, calc(100% - 32px)); margin:0 auto; padding:32px 0 64px; color:#f8fafc; }
.hero { display:flex; align-items:end; justify-content:space-between; gap:1rem; margin-bottom:1rem; }
.eyebrow { color:#93c5fd; font-size:.78rem; font-weight:900; letter-spacing:.14em; text-transform:uppercase; }
h1 { margin:0 0 .75rem; font-size:clamp(2rem, 4vw, 3.5rem); }
p { color:#cbd5e1; line-height:1.8; }
.back-link, .ghost-btn, .primary-btn, .danger-btn { border:1px solid rgba(148,163,184,.18); border-radius:999px; padding:.72rem 1rem; font:inherit; cursor:pointer; }
.back-link, .ghost-btn { background:rgba(15,23,42,.86); color:#fff; }
.primary-btn { background:linear-gradient(135deg, #60a5fa, #a78bfa); color:#fff; border:0; }
.danger-btn { background:transparent; color:#fca5a5; }
.toolbar { display:flex; gap:.75rem; margin-bottom:1rem; }
.search-input, .field input { width:100%; min-height:44px; border:1px solid rgba(148,163,184,.18); border-radius:16px; padding:.75rem .95rem; color:#f8fafc; background:rgba(2,6,23,.4); }
.table-wrap { overflow:auto; border:1px solid rgba(148,163,184,.18); border-radius:24px; background:rgba(15,23,42,.86); }
.user-table { width:100%; border-collapse:collapse; }
.user-table th, .user-table td { padding:1rem; border-bottom:1px solid rgba(148,163,184,.12); text-align:left; }
.user-table th { color:#94a3b8; font-weight:700; }
.action-cell { display:flex; gap:.6rem; align-items:center; flex-wrap:wrap; }
.state { padding:1rem 0; color:#cbd5e1; }
.error { color:#fca5a5; }
.empty { padding:1rem; color:#94a3b8; }
.modal-mask { position:fixed; inset:0; z-index:90; display:grid; place-items:center; background:rgba(2,6,23,.92); }
.modal-panel { width:min(520px, calc(100% - 32px)); display:grid; gap:1rem; border:1px solid rgba(148,163,184,.18); border-radius:24px; padding:1.25rem; background:rgba(15,23,42,.96); }
.modal-head, .modal-actions { display:flex; align-items:center; justify-content:space-between; gap:1rem; }
.field { display:grid; gap:.5rem; }
.field span, .check-row span { color:#cbd5e1; }
.check-row { display:flex; align-items:center; gap:.65rem; }
@media (max-width: 960px) { .hero, .toolbar, .modal-head, .modal-actions { flex-direction:column; align-items:stretch; } }
</style>
