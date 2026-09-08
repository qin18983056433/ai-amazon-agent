import { computed, ref } from 'vue'

export type PollConnectionState = 'idle' | 'connected' | 'reconnecting'

const NORMAL_POLL_DELAY_MS = 5_000
const RETRY_DELAYS_MS = [5_000, 10_000, 20_000, 30_000]

export function useResilientPolling(poll: () => Promise<boolean>) {
  const connectionState = ref<PollConnectionState>('idle')
  const consecutiveFailures = ref(0)
  const lastError = ref('')
  const retryDelaySeconds = ref(0)
  const lastSyncedAt = ref<Date | null>(null)
  let timer: ReturnType<typeof setTimeout> | null = null
  let generation = 0
  let running = false

  const isReconnecting = computed(() => connectionState.value === 'reconnecting')
  const connectionMessage = computed(() => {
    if (!isReconnecting.value) return ''
    const suffix = retryDelaySeconds.value > 0
      ? `将在 ${retryDelaySeconds.value} 秒后自动重连`
      : '正在重新连接'
    return `暂时无法获取任务状态，页面上显示的阶段可能已过期。${suffix}。`
  })

  function clearTimer() {
    if (timer) clearTimeout(timer)
    timer = null
  }

  function schedule(token: number, delayMs: number) {
    clearTimer()
    timer = setTimeout(() => void attempt(token), delayMs)
  }

  async function attempt(token: number) {
    if (token !== generation || running) return
    running = true
    retryDelaySeconds.value = 0
    try {
      const keepPolling = await poll()
      if (token !== generation) return
      consecutiveFailures.value = 0
      lastError.value = ''
      lastSyncedAt.value = new Date()
      connectionState.value = 'connected'
      if (keepPolling) schedule(token, NORMAL_POLL_DELAY_MS)
    } catch (error) {
      if (token !== generation) return
      consecutiveFailures.value += 1
      const rawMessage = error instanceof Error ? error.message : '任务状态获取失败'
      lastError.value = /failed to fetch|networkerror|load failed/i.test(rawMessage)
        ? '无法连接服务，请检查网络或前后端服务是否正在运行'
        : rawMessage
      connectionState.value = 'reconnecting'
      const delayMs = RETRY_DELAYS_MS[Math.min(consecutiveFailures.value - 1, RETRY_DELAYS_MS.length - 1)]
      retryDelaySeconds.value = Math.ceil(delayMs / 1000)
      schedule(token, delayMs)
    } finally {
      running = false
    }
  }

  function start() {
    generation += 1
    clearTimer()
    consecutiveFailures.value = 0
    lastError.value = ''
    retryDelaySeconds.value = 0
    connectionState.value = 'connected'
    schedule(generation, NORMAL_POLL_DELAY_MS)
  }

  function retryNow() {
    generation += 1
    clearTimer()
    connectionState.value = 'reconnecting'
    retryDelaySeconds.value = 0
    void attempt(generation)
  }

  function stop() {
    generation += 1
    clearTimer()
    connectionState.value = 'idle'
    retryDelaySeconds.value = 0
  }

  return {
    connectionState,
    connectionMessage,
    consecutiveFailures,
    isReconnecting,
    lastError,
    lastSyncedAt,
    retryNow,
    start,
    stop,
  }
}
