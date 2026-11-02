<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  createAdminUserGroup,
  deleteAdminUserGroup,
  fetchAdminUserGroups,
  fetchAdminUsers,
  fetchFeaturePermissions,
  renameAdminUserGroup,
  replaceAdminUserGroupMembers,
  replaceAdminUserGroupPermissions,
  type AdminUserGroupItem,
  type AdminUserItem,
  type FeaturePermissionItem,
} from '../api/adminUsers'

const emit = defineEmits<{ error: [message: string]; changed: [] }>()

const groups = ref<AdminUserGroupItem[]>([])
const users = ref<AdminUserItem[]>([])
const permissions = ref<FeaturePermissionItem[]>([])
const selectedGroupId = ref<number | null>(null)
const draftName = ref('')
const draftMemberIds = ref<number[]>([])
const draftPermissionCodes = ref<string[]>([])
const newGroupName = ref('')
const loading = ref(false)
const saving = ref(false)

const selectedGroup = computed(() => groups.value.find(group => group.id === selectedGroupId.value) ?? null)

function selectGroup(group: AdminUserGroupItem) {
  selectedGroupId.value = group.id
  draftName.value = group.name
  const activeIds = new Set(users.value.filter(user => user.is_active).map(user => user.id))
  draftMemberIds.value = group.member_ids.filter(userId => activeIds.has(userId))
  draftPermissionCodes.value = [...group.permission_codes]
}

function syncSelected(updated: AdminUserGroupItem) {
  groups.value = groups.value.map(group => group.id === updated.id ? updated : group)
  selectGroup(updated)
}

async function load() {
  loading.value = true
  try {
    const [groupItems, userItems, permissionItems] = await Promise.all([
      fetchAdminUserGroups(),
      fetchAdminUsers(),
      fetchFeaturePermissions(),
    ])
    groups.value = groupItems
    users.value = userItems
    permissions.value = permissionItems
    if (groupItems.length) selectGroup(groupItems[0])
  } catch (e) {
    emit('error', e instanceof Error ? e.message : '加载用户组失败')
  } finally {
    loading.value = false
  }
}

async function createGroup() {
  const name = newGroupName.value.trim()
  if (!name || saving.value) return
  saving.value = true
  try {
    const group = await createAdminUserGroup(name)
    groups.value = [...groups.value, group]
    newGroupName.value = ''
    selectGroup(group)
  } catch (e) {
    emit('error', e instanceof Error ? e.message : '新增用户组失败')
  } finally {
    saving.value = false
  }
}

async function saveGroup() {
  const group = selectedGroup.value
  const name = draftName.value.trim()
  if (!group || !name || saving.value) return
  saving.value = true
  try {
    let updated = group
    if (name !== group.name) updated = await renameAdminUserGroup(group.id, name)
    updated = await replaceAdminUserGroupMembers(group.id, draftMemberIds.value)
    updated = await replaceAdminUserGroupPermissions(group.id, draftPermissionCodes.value)
    syncSelected(updated)
    emit('changed')
  } catch (e) {
    emit('error', e instanceof Error ? e.message : '保存用户组失败')
  } finally {
    saving.value = false
  }
}

async function removeGroup() {
  const group = selectedGroup.value
  if (!group || saving.value || !window.confirm(`确认删除用户组「${group.name}」吗？`)) return
  saving.value = true
  try {
    await deleteAdminUserGroup(group.id)
    groups.value = groups.value.filter(item => item.id !== group.id)
    selectedGroupId.value = null
    draftName.value = ''
    draftMemberIds.value = []
    draftPermissionCodes.value = []
    if (groups.value.length) selectGroup(groups.value[0])
    emit('changed')
  } catch (e) {
    emit('error', e instanceof Error ? e.message : '删除用户组失败')
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="group-panel">
    <div class="section-head">
      <div>
        <h2>用户组与功能权限</h2>
        <p>用户加入组后，按所在用户组权限的并集生效；管理员始终拥有全部权限。</p>
      </div>
      <div class="create-row">
        <input v-model="newGroupName" maxlength="64" placeholder="新用户组名称" @keyup.enter="createGroup" />
        <button class="primary-btn" type="button" :disabled="saving || !newGroupName.trim()" @click="createGroup">新增用户组</button>
      </div>
    </div>

    <div v-if="loading" class="state">正在加载用户组…</div>
    <div v-else class="group-layout">
      <aside class="group-list">
        <button
          v-for="group in groups"
          :key="group.id"
          type="button"
          :class="{ active: group.id === selectedGroupId }"
          @click="selectGroup(group)"
        >
          <strong>{{ group.name }}</strong>
          <span>{{ group.member_ids.length }} 名成员 · {{ group.permission_codes.length }} 项权限</span>
        </button>
        <div v-if="!groups.length" class="empty">尚未创建用户组。</div>
      </aside>

      <div v-if="selectedGroup" class="group-editor">
        <label class="field">
          <span>用户组名称</span>
          <input v-model="draftName" maxlength="64" />
        </label>

        <fieldset>
          <legend>选择成员</legend>
          <label v-for="user in users" :key="user.id" class="check-card">
            <input v-model="draftMemberIds" type="checkbox" :value="user.id" :disabled="!user.is_active" />
            <span><strong>{{ user.username }}</strong><small>{{ !user.is_active ? '已停用（不可加入）' : user.is_superuser ? '管理员（权限不受组限制）' : '普通用户' }}</small></span>
          </label>
        </fieldset>

        <fieldset>
          <legend>批量配置组功能权限</legend>
          <label v-for="permission in permissions" :key="permission.code" class="check-card">
            <input v-model="draftPermissionCodes" type="checkbox" :value="permission.code" />
            <span><strong>{{ permission.label }}</strong><small>{{ permission.description }}</small></span>
          </label>
        </fieldset>

        <div class="editor-actions">
          <button class="danger-btn" type="button" :disabled="saving" @click="removeGroup">删除用户组</button>
          <button class="primary-btn" type="button" :disabled="saving || !draftName.trim()" @click="saveGroup">
            {{ saving ? '保存中…' : '保存成员与权限' }}
          </button>
        </div>
      </div>
      <div v-else class="editor-placeholder">新增或选择一个用户组后进行配置。</div>
    </div>
  </section>
</template>

<style scoped>
.group-panel { margin-top:1.25rem; border:1px solid rgba(148,163,184,.18); border-radius:24px; padding:1.2rem; background:rgba(15,23,42,.86); }
.section-head { display:flex; align-items:end; justify-content:space-between; gap:1rem; margin-bottom:1rem; }
.section-head h2 { margin:0 0 .4rem; }
.section-head p { margin:0; color:#94a3b8; }
.create-row { display:flex; gap:.65rem; min-width:min(100%, 440px); }
input { min-height:44px; border:1px solid rgba(148,163,184,.18); border-radius:14px; padding:.7rem .9rem; color:#f8fafc; background:rgba(2,6,23,.45); }
.create-row input { flex:1; }
.group-layout { display:grid; grid-template-columns:260px minmax(0,1fr); gap:1rem; }
.group-list { display:grid; align-content:start; gap:.6rem; }
.group-list button { display:grid; gap:.25rem; border:1px solid rgba(148,163,184,.18); border-radius:16px; padding:.85rem; color:#e2e8f0; background:rgba(2,6,23,.35); text-align:left; cursor:pointer; }
.group-list button.active { border-color:#60a5fa; background:rgba(59,130,246,.14); }
.group-list span, small { color:#94a3b8; }
.group-editor { display:grid; gap:1rem; }
.field { display:grid; gap:.45rem; }
fieldset { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:.65rem; margin:0; border:1px solid rgba(148,163,184,.15); border-radius:18px; padding:1rem; }
legend { padding:0 .4rem; color:#cbd5e1; font-weight:800; }
.check-card { display:flex; align-items:flex-start; gap:.65rem; border:1px solid rgba(148,163,184,.12); border-radius:14px; padding:.75rem; background:rgba(2,6,23,.28); }
.check-card span { display:grid; gap:.2rem; }
.editor-actions { display:flex; justify-content:space-between; gap:.75rem; }
.primary-btn,.danger-btn { border:0; border-radius:999px; padding:.72rem 1rem; color:#fff; cursor:pointer; }
.primary-btn { background:linear-gradient(135deg,#60a5fa,#a78bfa); }
.danger-btn { border:1px solid rgba(248,113,113,.3); background:transparent; color:#fca5a5; }
button:disabled { cursor:not-allowed; opacity:.55; }
.state,.empty,.editor-placeholder { padding:1rem; color:#94a3b8; }
@media(max-width:900px){.section-head,.create-row,.editor-actions{align-items:stretch;flex-direction:column}.group-layout{grid-template-columns:1fr}fieldset{grid-template-columns:1fr}}
</style>
