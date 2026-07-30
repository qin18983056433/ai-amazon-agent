const TOKEN_KEY = 'amazon_agent_token'

export interface CurrentUser {
  id: number
  username: string
  is_superuser: boolean
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token)
  window.dispatchEvent(new Event('auth-restored'))
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY)
}

export function notifyAuthExpired(): void {
  window.dispatchEvent(new CustomEvent('auth-expired', { detail: { message: '会话已失效，请重新登录' } }))
}

export function hasToken(): boolean {
  return Boolean(getToken())
}

async function submitAuth(endpoint: 'login' | 'register', username: string, password: string): Promise<void> {
  const res = await fetch(`/api/v1/auth/${endpoint}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : endpoint === 'login' ? '登录失败' : '注册失败')
  }
  const data = (await res.json()) as { access_token: string }
  setToken(data.access_token)
}

export async function login(username: string, password: string): Promise<void> {
  return submitAuth('login', username, password)
}

export async function register(username: string, password: string): Promise<void> {
  return submitAuth('register', username, password)
}

export async function forgotPassword(username: string, newPassword: string): Promise<void> {
  const res = await fetch('/api/v1/auth/forgot-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, new_password: newPassword }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = (err as { detail?: string }).detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : '重置密码失败')
  }
}

export async function fetchMe(): Promise<CurrentUser> {
  const token = getToken()
  if (!token) throw new Error('未登录')
  const res = await fetch('/api/v1/auth/me', {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) {
    clearToken()
    notifyAuthExpired()
    throw new Error('会话已失效，请重新登录')
  }
  return res.json()
}
