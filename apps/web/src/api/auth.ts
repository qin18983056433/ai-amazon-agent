const TOKEN_KEY = 'amazon_agent_token'

export interface CurrentUser {
  id: number
  username: string
  email: string | null
  is_superuser: boolean
  module_permissions: Record<string, boolean>
  permission_mode: 'admin' | 'individual' | 'group'
  gpt_image_2_monthly_limit: number | null
  report_person_name: string | null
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

async function readError(res: Response, fallback: string): Promise<Error> {
  const err = await res.json().catch(() => ({}))
  const detail = (err as { detail?: string }).detail ?? res.statusText
  return new Error(typeof detail === 'string' ? detail : fallback)
}

async function saveAuthResponse(res: Response, fallback: string): Promise<void> {
  if (!res.ok) throw await readError(res, fallback)
  const data = (await res.json()) as { access_token: string }
  setToken(data.access_token)
}

export async function login(username: string, password: string): Promise<void> {
  const res = await fetch('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  return saveAuthResponse(res, '登录失败')
}

export async function requestEmailCode(email: string, purpose: 'login' | 'reset'): Promise<string> {
  const res = await fetch('/api/v1/auth/email-code', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, purpose }),
  })
  if (!res.ok) throw await readError(res, '验证码发送失败')
  const data = await res.json() as { message?: string }
  return data.message || '验证码已发送'
}

export async function loginWithEmail(email: string, code: string): Promise<void> {
  const res = await fetch('/api/v1/auth/email-login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, code }),
  })
  return saveAuthResponse(res, '邮箱验证码登录失败')
}

export async function forgotPassword(email: string, code: string, newPassword: string): Promise<void> {
  const res = await fetch('/api/v1/auth/forgot-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, code, new_password: newPassword }),
  })
  if (!res.ok) throw await readError(res, '重置密码失败')
}

async function authenticatedPost<T>(path: string, body: object): Promise<T> {
  const token = getToken()
  if (!token) throw new Error('请先登录')
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw await readError(res, '请求失败')
  return res.json()
}

export async function requestBindEmailCode(email: string): Promise<string> {
  const data = await authenticatedPost<{ message?: string }>('/api/v1/auth/email/bind-code', { email })
  return data.message || '验证码已发送'
}

export async function bindEmail(email: string, code: string): Promise<CurrentUser> {
  return authenticatedPost<CurrentUser>('/api/v1/auth/email/bind', { email, code })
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
