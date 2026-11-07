<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { fetchModelVersions } from '../api/modelVersions'
const count = ref(0)
let disposed = false, busy = false
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined
async function refresh() {
  if (disposed || busy || document.hidden) return
  clearTimeout(timer); busy = true; controller = new AbortController()
  const timeout = setTimeout(() => controller?.abort(),10000)
  try { count.value = (await fetchModelVersions(controller.signal)).unread_count }
  catch { /* A badge failure must not break navigation or fabricate zero. */ }
  finally { busy = false; clearTimeout(timeout); if (!disposed && !document.hidden) timer = setTimeout(refresh,60000) }
}
function visibility() { clearTimeout(timer); if (!document.hidden) void refresh() }
onMounted(() => { void refresh(); document.addEventListener('visibilitychange',visibility); window.addEventListener('model-version-notices-changed',refresh) })
onUnmounted(() => { disposed = true; controller?.abort(); clearTimeout(timer); document.removeEventListener('visibilitychange',visibility); window.removeEventListener('model-version-notices-changed',refresh) })
</script>
<template><span v-if="count" class="model-version-badge" :aria-label="`${count} 条未读模型版本提醒`">{{ count > 99 ? '99+':count }}</span></template>
<style scoped>.model-version-badge{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:9px;color:#172531;background:#f2c17d;font-size:10px;font-weight:800;margin-left:6px;vertical-align:middle}</style>
