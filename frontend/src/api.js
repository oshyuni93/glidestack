import { reactive } from 'vue'

const TOKEN_STORAGE_KEY = 'glidestack_p2v_access_token'
const USER_STORAGE_KEY = 'glidestack_p2v_user'

function loadStoredUser() {
  try {
    const raw = localStorage.getItem(USER_STORAGE_KEY)
    return raw ? JSON.parse(raw) : null
  } catch (_) {
    return null
  }
}

const storedToken = typeof localStorage !== 'undefined' ? localStorage.getItem(TOKEN_STORAGE_KEY) || '' : ''
const storedUser = typeof localStorage !== 'undefined' ? loadStoredUser() : null

export const authState = reactive({
  token: storedToken,
  isAuthenticated: Boolean(storedToken && storedUser),
  userId: storedUser?.id || '',
  username: storedUser?.username || '',
  displayName: storedUser?.display_name || storedUser?.username || '',
  roles: Array.isArray(storedUser?.roles) ? storedUser.roles : [],
})

export const ALL_RBAC_ROLES = [
  'Administrator',
  'Migration Operator',
  'Cutover Approver',
  'Cutover Operator',
  'Auditor',
  'Viewer',
]

export function hasRole(roleName) {
  return authState.roles.includes('Administrator') || authState.roles.includes(roleName)
}

export function setAuthSession(token, user) {
  authState.token = token
  authState.userId = user.id || ''
  authState.username = user.username || ''
  authState.displayName = user.display_name || user.username || ''
  authState.roles = Array.isArray(user.roles) ? user.roles : []
  authState.isAuthenticated = true
  localStorage.setItem(TOKEN_STORAGE_KEY, token)
  localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user))
}

export function clearAuthSession() {
  authState.token = ''
  authState.userId = ''
  authState.username = ''
  authState.displayName = ''
  authState.roles = []
  authState.isAuthenticated = false
  localStorage.removeItem(TOKEN_STORAGE_KEY)
  localStorage.removeItem(USER_STORAGE_KEY)
}

export async function loginUser(username, password) {
  const resp = await fetch('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    throw new Error(data.detail || `로그인 실패 (${resp.status})`)
  }
  setAuthSession(data.access_token, data.user)
  return data
}

export async function verifySession() {
  if (!authState.token) {
    clearAuthSession()
    return false
  }
  try {
    const me = await apiRequest('/auth/me')
    setAuthSession(authState.token, {
      id: me.id,
      username: me.username,
      display_name: me.display_name || me.username,
      roles: me.roles || [],
    })
    return true
  } catch (_) {
    clearAuthSession()
    return false
  }
}

export async function logoutUser() {
  if (authState.token) {
    try {
      await fetch('/api/v1/auth/logout', {
        method: 'POST',
        headers: { Authorization: `Bearer ${authState.token}` },
      })
    } catch (_) {}
  }
  clearAuthSession()
}

export async function apiRequest(path, options = {}) {
  const headers = {
    'Content-Type': 'application/json',
    ...(authState.token ? { Authorization: `Bearer ${authState.token}` } : {}),
    ...(options.headers || {}),
  }
  const resp = await fetch(`/api/v1${path}`, {
    ...options,
    headers,
  })
  const rawText = await resp.text().catch(() => '')
  let data = {}
  if (rawText) {
    try {
      data = JSON.parse(rawText)
    } catch (_) {
      data = {}
    }
  }
  const formatDetail = () => {
    if (typeof data?.detail === 'string' && data.detail.trim()) return data.detail.trim()
    if (Array.isArray(data?.detail) && data.detail.length) {
      return data.detail
        .map(item => {
          const loc = Array.isArray(item?.loc) ? item.loc.filter(Boolean).join('.') : ''
          return loc ? `${loc}: ${item?.msg || JSON.stringify(item)}` : (item?.msg || JSON.stringify(item))
        })
        .join(' / ')
    }
    if (typeof data?.message === 'string' && data.message.trim()) return data.message.trim()
    if (typeof data?.error === 'string' && data.error.trim()) return data.error.trim()
    const plain = rawText.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
    return plain ? plain.slice(0, 300) : ''
  }
  if (resp.status === 401) {
    clearAuthSession()
    throw new Error(formatDetail() || '인증이 만료되었습니다. 다시 로그인해 주세요.')
  }
  if (!resp.ok) {
    const detailMsg = formatDetail()
    if (detailMsg) {
      throw new Error(resp.status >= 500 ? `API Error (${resp.status}): ${detailMsg}` : detailMsg)
    }
    throw new Error(`API Error (${resp.status})`)
  }
  return data
}

export function formatBytes(bytes) {
  const b = Number(bytes || 0)
  if (b === 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  const i = Math.floor(Math.log(b) / Math.log(k))
  return `${(b / Math.pow(k, i)).toFixed(1)} ${sizes[i]}`
}
